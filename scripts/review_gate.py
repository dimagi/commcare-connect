"""Review gate: decide whether a pull request needs a human reviewer.

Reads `.review-gate/policy.yml` from the PR's base commit, runs the checks it names on the diff
between the merge base and the PR's head commit, and reports every reason a human should look.
No reasons means automated review only. In shadow mode it only reports; see the policy file.

    uv run python scripts/review_gate.py --base <base sha> --head <head sha>
    uv run python scripts/review_gate.py --base ... --head ... --pr 123 --repo dimagi/commcare-connect --post

Static checks read files out of git and never run the PR's code. `makemigrations_check` and
`openapi_diff` run `manage.py` at the head checkout (and at the merge base for the schema), so
they need the project's environment, as in CI; `--skip-django` leaves them out.
"""

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from functools import cache
from pathlib import Path

import yaml

POLICY_PATH = ".review-gate/policy.yml"
COMMENT_MARKER = "<!-- review-gate -->"
DJANGO_CHECKS = {"makemigrations_check", "openapi_diff"}
MIGRATION_DATA_OPERATIONS = {"RunPython", "RunSQL", "RemoveField", "DeleteModel"}
OUTBOUND_MODULES = {"httpx", "requests"}


@dataclass(frozen=True)
class Reason:
    trigger: str
    check: str
    detail: str


@dataclass
class Verdict:
    head_sha: str
    base_sha: str
    mode: str
    reasons: list[Reason] = field(default_factory=list)
    pr: int | None = None

    @property
    def needs_human(self):
        return bool(self.reasons)

    def as_log_entry(self):
        return {
            "pr": self.pr,
            "head_sha": self.head_sha,
            "base_sha": self.base_sha,
            "verdict": "human" if self.needs_human else "automated",
            "reasons": [asdict(reason) for reason in self.reasons],
            "policy_sha": self.base_sha,
            "mode": self.mode,
            "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
        }


def main(argv=None):
    args = parse_args(argv)
    repo = Repo(args.repo_dir)
    head = repo.rev_parse(args.head)
    merge_base = repo.merge_base(args.base, head)
    policy = load_policy(repo, merge_base)
    bootstrapping = policy is None
    if bootstrapping:
        # Only the PR that adds the gate has no policy on its base commit.
        policy = load_policy(repo, head) or {}
    verdict = evaluate(repo, policy, merge_base, head, run_django=not args.skip_django)
    verdict.pr = args.pr
    if bootstrapping:
        verdict.reasons.insert(
            0, Reason("meta", "policy", f"no `{POLICY_PATH}` on the base commit; used the PR's own")
        )

    report = render_comment(verdict)
    print(report)
    write_job_summary(report)
    if args.post:
        post_results(args.repo, verdict, report, policy)
    if policy.get("mode") == "enforce" and verdict.needs_human:
        return 1
    return 0


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", required=True, help="the PR's base commit")
    parser.add_argument("--head", required=True, help="the PR's head commit")
    parser.add_argument("--pr", type=int, help="pull request number, for the log entry and comment")
    parser.add_argument("--repo", help="owner/name, needed with --post")
    parser.add_argument("--repo-dir", default=".", help="checkout of the PR's head commit")
    parser.add_argument("--post", action="store_true", help="post the verdict on the PR and to the log issue")
    parser.add_argument("--skip-django", action="store_true", help="leave out checks that run manage.py")
    args = parser.parse_args(argv)
    if args.post and not (args.repo and args.pr):
        parser.error("--post needs --repo and --pr")
    return args


def load_policy(repo, rev):
    """The policy at `rev`, or None if that commit has none."""
    source = repo.show(rev, POLICY_PATH)
    return None if source is None else yaml.safe_load(source) or {}


def evaluate(repo, policy, base, head, run_django=True):
    """Run every trigger in the policy on the diff from `base` to `head`."""
    diff = Diff(repo, base, head)
    verdict = Verdict(head_sha=head, base_sha=base, mode=policy.get("mode", "shadow"))
    for trigger, config in (policy.get("triggers") or {}).items():
        if trigger == "protected_flows":
            verdict.reasons += protected_flow_reasons(diff, config)
            continue
        verdict.reasons += path_reasons(trigger, diff.changed_paths, config.get("paths", []))
        for check in config.get("checks", []):
            if check in DJANGO_CHECKS and not run_django:
                continue
            verdict.reasons += run_check(trigger, check, diff, policy.get("fail_closed", True))
    return verdict


def run_check(trigger, check, diff, fail_closed):
    check_function = CHECKS.get(check)
    try:
        if check_function is None:
            raise ValueError(f"unknown check {check!r}")
        return [Reason(trigger, check, detail) for detail in check_function(diff)]
    except Exception as error:  # any failure must route the PR to a human
        if not fail_closed:
            raise
        return [Reason(trigger, check, f"check failed, so a human should look: {error}")]


def path_reasons(trigger, changed_paths, patterns):
    return [
        Reason(trigger, "paths", f"`{path}` matches `{pattern}`")
        for path in changed_paths
        if (pattern := first_match(path, patterns))
    ]


def protected_flow_reasons(diff, config):
    flows = flows_from_core_flows_doc(diff.repo.show(diff.base, config["source"]) or "")
    for name, patterns in (config.get("extra") or {}).items():
        flows.setdefault(name, []).extend(patterns)
    return [
        Reason("protected_flows", name, f"`{path}` is listed for this core flow")
        for name, patterns in flows.items()
        for path in diff.changed_paths
        if first_match(path, patterns)
    ]


# ---- Checks: each takes a Diff and returns a list of human-readable details ----


def migration_operations(diff):
    details = []
    for path in diff.changed_python_files("commcare_connect/**/migrations/*.py"):
        source = diff.head_source(path)
        if source is None or path.endswith("__init__.py"):
            continue
        operations = sorted(called_names(source) & MIGRATION_DATA_OPERATIONS)
        if operations:
            details.append(f"`{path}` uses {', '.join(operations)}: it can rewrite or delete data")
    return details


def model_ast_diff(diff):
    details = []
    for path in diff.changed_python_files("commcare_connect/**/*.py"):
        if is_test_or_migration(path) or diff.is_persistence_path(path):
            continue
        base_models = model_classes(diff.base_source(path))
        head_models = model_classes(diff.head_source(path))
        for name in sorted(base_models.keys() | head_models.keys()):
            if base_models.get(name) != head_models.get(name):
                details.append(f"model `{name}` in `{path}` changed")
    return details


def makemigrations_check(diff):
    if not diff.changed_python_files("commcare_connect/**/*.py"):
        return []
    result = run_manage_py(diff.repo.path, ["makemigrations", "--check", "--dry-run"])
    if result.returncode == 0:
        return []
    return ["`makemigrations --check` found model changes with no migration:\n" + result.stdout.strip()]


def openapi_diff(diff):
    if not diff.changed_python_files("**/*.py"):
        return []
    head_schema = generate_schema(diff.repo.path)
    with diff.repo.worktree(diff.base) as base_dir:
        base_schema = generate_schema(base_dir)
    if head_schema == base_schema:
        return []
    paths = changed_keys(base_schema.get("paths"), head_schema.get("paths"))
    components = changed_keys(
        (base_schema.get("components") or {}).get("schemas"), (head_schema.get("components") or {}).get("schemas")
    )
    listed = [
        f"paths {format_names(paths)}" if paths else "",
        f"schemas {format_names(components)}" if components else "",
    ]
    return [f"the generated API schema changed: {'; '.join(item for item in listed if item) or 'metadata only'}"]


def outbound_calls(diff):
    details = []
    for path in diff.changed_python_files("commcare_connect/**/*.py"):
        if is_test_or_migration(path):
            continue
        added = Counter(outbound_call_sources(diff.head_source(path))) - Counter(
            outbound_call_sources(diff.base_source(path))
        )
        details += [f"new or changed outbound call in `{path}`: `{call}`" for call in sorted(added)]
    return details


def app_import_graph_diff(diff):
    details = []
    new_edges = set()
    for path in diff.changed_python_files("commcare_connect/**/*.py"):
        app = app_of(path)
        if app is None or is_test_or_migration(path):
            continue
        head_targets = imported_apps(path, diff.head_source(path)) - {app}
        for target in sorted(head_targets - diff.base_app_imports(app)):
            if (app, target) not in new_edges:
                new_edges.add((app, target))
                details.append(f"`{app}` now imports `{target}` (first seen in `{path}`)")
    return details


CHECKS = {
    "migration_operations": migration_operations,
    "model_ast_diff": model_ast_diff,
    "makemigrations_check": makemigrations_check,
    "openapi_diff": openapi_diff,
    "outbound_calls": outbound_calls,
    "app_import_graph_diff": app_import_graph_diff,
}


# ---- Reading the diff and the code ----


class Repo:
    def __init__(self, path):
        self.path = Path(path).resolve()

    def git(self, *args, check=True):
        return subprocess.run(["git", "-C", str(self.path), *args], capture_output=True, text=True, check=check).stdout

    def rev_parse(self, rev):
        return self.git("rev-parse", "--verify", f"{rev}^{{commit}}").strip()

    def merge_base(self, base, head):
        return self.git("merge-base", base, head).strip()

    def show(self, rev, path):
        result = subprocess.run(["git", "-C", str(self.path), "show", f"{rev}:{path}"], capture_output=True, text=True)
        return result.stdout if result.returncode == 0 else None

    def list_files(self, rev, directory):
        return self.git("ls-tree", "-r", "--name-only", rev, "--", directory).splitlines()

    def worktree(self, rev):
        return _Worktree(self, rev)


class _Worktree:
    def __init__(self, repo, rev):
        self.repo = repo
        self.rev = rev
        self.directory = None

    def __enter__(self):
        self.directory = Path(tempfile.mkdtemp(prefix="review-gate-")) / "base"
        self.repo.git("worktree", "add", "--detach", str(self.directory), self.rev)
        return self.directory

    def __exit__(self, *exc):
        self.repo.git("worktree", "remove", "--force", str(self.directory), check=False)
        shutil.rmtree(self.directory.parent, ignore_errors=True)


class Diff:
    """The changes between a merge base and a head commit, read from git."""

    def __init__(self, repo, base, head):
        self.repo = repo
        self.base = base
        self.head = head
        self.changed_paths = self._changed_paths()
        self._base_app_imports = {}

    def _changed_paths(self):
        # Both sides of a rename count: moving a protected file out of its folder is a change to it.
        paths = []
        for line in self.repo.git("diff", "--name-status", "-M", self.base, self.head).splitlines():
            status, *names = line.split("\t")
            paths += [name for name in names if name not in paths]
        return paths

    def changed_python_files(self, pattern):
        return [path for path in self.changed_paths if path.endswith(".py") and matches(path, pattern)]

    def base_source(self, path):
        return self.repo.show(self.base, path)

    def head_source(self, path):
        return self.repo.show(self.head, path)

    def is_persistence_path(self, path):
        return matches(path, "commcare_connect/**/models.py") or matches(path, "commcare_connect/**/models/*.py")

    def base_app_imports(self, app):
        if app not in self._base_app_imports:
            targets = set()
            for path in self.repo.list_files(self.base, f"commcare_connect/{app}"):
                if path.endswith(".py") and not is_test_or_migration(path):
                    targets |= imported_apps(path, self.base_source(path))
            self._base_app_imports[app] = targets - {app}
        return self._base_app_imports[app]


def parse(source):
    if source is None:
        return None
    try:
        return ast.parse(source)
    except SyntaxError:
        return None


def called_names(source):
    tree = parse(source)
    if tree is None:
        return set()
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            names.add(func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", ""))
    return names


def model_classes(source):
    """Map each Django model class name to a dump of its definition, to compare two versions."""
    tree = parse(source)
    if tree is None:
        return {}
    return {
        node.name: ast.dump(node)
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef) and any(base_name(base).endswith("Model") for base in node.bases)
    }


def base_name(node):
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return ""


def outbound_call_sources(source):
    tree = parse(source)
    if tree is None:
        return []
    return [ast.unparse(node) for node in ast.walk(tree) if isinstance(node, ast.Call) and is_outbound(node.func)]


def is_outbound(func):
    while isinstance(func, ast.Attribute):
        func = func.value
    return isinstance(func, ast.Name) and func.id in OUTBOUND_MODULES


def imported_apps(path, source):
    """The top-level `commcare_connect` apps a module imports, relative imports included."""
    tree = parse(source)
    if tree is None:
        return set()
    package = path.removesuffix(".py").split("/")[:-1]
    apps = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            modules = [resolve_import(package, node.module, node.level)]
        else:
            continue
        for module in modules:
            parts = module.split(".")
            if len(parts) > 1 and parts[0] == "commcare_connect":
                apps.add(parts[1])
    return apps


def resolve_import(package, module, level):
    if level == 0:
        return module or ""
    parent = package[: len(package) - (level - 1)] if level > 1 else package
    return ".".join(parent + ([module] if module else []))


def app_of(path):
    parts = path.split("/")
    if len(parts) > 2 and parts[0] == "commcare_connect":
        return parts[1]
    return None


def is_test_or_migration(path):
    parts = path.split("/")
    return "tests" in parts or "migrations" in parts or parts[-1].startswith("test_") or parts[-1] == "conftest.py"


# ---- Core flows doc ----


def flows_from_core_flows_doc(markdown):
    """Map each flow in docs/core-flows.md to the files its "Start from" cell lists.

    A bare file name (`invoice_line_items.py`) sits in the same folder as the path before it.
    """
    flows = {}
    for line in markdown.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) < 2 or not (name := re.match(r"\*\*(.+?)\*\*", cells[0])):
            continue
        paths, folder = [], ""
        for token in re.findall(r"`([^`]+)`", cells[1]):
            if "/" in token:
                folder = token.rsplit("/", 1)[0]
                paths.append(token)
            elif token.endswith(".py") and folder:
                paths.append(f"{folder}/{token}")
        files = [f"commcare_connect/{path}" for path in paths if path.endswith(".py")]
        if files:
            flows[name.group(1)] = files
    return flows


# ---- Path patterns ----


def first_match(path, patterns):
    return next((pattern for pattern in patterns if matches(path, pattern)), None)


def matches(path, pattern):
    return glob_to_regex(pattern).fullmatch(path) is not None


@cache
def glob_to_regex(pattern):
    """`**` spans folders, `*` and `?` stay inside one."""
    regex = ""
    index = 0
    while index < len(pattern):
        if pattern.startswith("**/", index):
            regex += "(?:.*/)?"
            index += 3
        elif pattern.startswith("**", index):
            regex += ".*"
            index += 2
        elif pattern[index] == "*":
            regex += "[^/]*"
            index += 1
        elif pattern[index] == "?":
            regex += "[^/]"
            index += 1
        else:
            regex += re.escape(pattern[index])
            index += 1
    return re.compile(regex)


# ---- Running manage.py ----


def run_manage_py(directory, args):
    env = {**os.environ, "DJANGO_SETTINGS_MODULE": os.environ.get("DJANGO_SETTINGS_MODULE", "config.settings.test")}
    return subprocess.run(
        [sys.executable, "manage.py", *args], cwd=directory, capture_output=True, text=True, env=env, timeout=600
    )


def generate_schema(directory):
    with tempfile.NamedTemporaryFile(suffix=".yml") as output:
        result = run_manage_py(directory, ["spectacular", "--file", output.name])
        if result.returncode != 0:
            raise RuntimeError(f"`manage.py spectacular` failed in {directory}: {result.stderr.strip()[-500:]}")
        return yaml.safe_load(Path(output.name).read_text()) or {}


def changed_keys(base, head):
    base, head = base or {}, head or {}
    return sorted(key for key in base.keys() | head.keys() if base.get(key) != head.get(key))


def format_names(names, limit=10):
    listed = ", ".join(f"`{name}`" for name in names[:limit])
    return listed + (f" and {len(names) - limit} more" if len(names) > limit else "")


# ---- Reporting ----


def render_comment(verdict):
    lines = [COMMENT_MARKER, "### Review gate"]
    if verdict.needs_human:
        lines.append(f"**Human review needed** for `{verdict.head_sha[:7]}`:")
        lines += [f"- **{reason.trigger}** ({reason.check}): {reason.detail}" for reason in verdict.reasons]
    else:
        lines.append(f"**No human review needed** for `{verdict.head_sha[:7]}`: no trigger in the policy matched.")
    if verdict.mode == "shadow":
        lines.append("")
        lines.append("_Shadow mode: this verdict changes nothing. Review this PR as usual._")
    return "\n".join(lines)


def write_job_summary(report):
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a") as file:
            file.write(report + "\n")


def post_results(repo, verdict, report, policy):
    upsert_pr_comment(repo, verdict.pr, report)
    log_issue = (policy.get("shadow") or {}).get("log_issue")
    if log_issue:
        entry = json.dumps(verdict.as_log_entry(), indent=2)
        gh("api", f"repos/{repo}/issues/{log_issue}/comments", "-f", f"body=```json\n{entry}\n```")


def upsert_pr_comment(repo, pr, body):
    """Replace the gate's earlier comment on the PR, so it always shows the latest commit's verdict."""
    comments = json.loads(gh("api", "--paginate", "--slurp", f"repos/{repo}/issues/{pr}/comments"))
    existing = [
        comment["id"]
        for page in comments
        for comment in page
        if comment["body"].startswith(COMMENT_MARKER) and comment["user"]["type"] == "Bot"
    ]
    if existing:
        gh("api", "--method", "PATCH", f"repos/{repo}/issues/comments/{existing[-1]}", "-f", f"body={body}")
    else:
        gh("api", f"repos/{repo}/issues/{pr}/comments", "-f", f"body={body}")


def gh(*args):
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=True).stdout


if __name__ == "__main__":
    sys.exit(main())
