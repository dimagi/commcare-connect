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
import subprocess
import sys
import tempfile
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from functools import cache
from pathlib import Path

import yaml

POLICY_PATH = ".review-gate/policy.yml"
COMMENT_MARKER = "<!-- review-gate -->"
COMMENT_AUTHOR = "github-actions[bot]"
MAX_LISTED_REASONS = 50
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
    full_report = render_comment(verdict, limit=None)
    print(full_report)
    write_job_summary(full_report)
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
    if args.post and None in (args.repo, args.pr):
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
    fail_closed = policy.get("fail_closed", True)
    for trigger, config in (policy.get("triggers") or {}).items():
        verdict.reasons += trigger_reasons(trigger, config, diff, fail_closed, run_django)
    return verdict


def trigger_reasons(trigger, config, diff, fail_closed, run_django):
    if trigger == "protected_flows":
        return run_check(
            trigger, "core_flows_doc", diff, fail_closed, lambda diff: protected_flow_reasons(diff, config)
        )
    checks = [check for check in config.get("checks", []) if run_django or check not in DJANGO_CHECKS]
    reasons = path_reasons(trigger, diff.changed_paths, config.get("paths", []))
    for check in checks:
        reasons += run_check(trigger, check, diff, fail_closed)
    return reasons


def run_check(trigger, check, diff, fail_closed, check_function=None):
    check_function = check_function or CHECKS.get(check)
    try:
        if check_function is None:
            raise ValueError(f"unknown check {check!r}")
        return [
            reason if isinstance(reason, Reason) else Reason(trigger, check, reason) for reason in check_function(diff)
        ]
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
    source = config["source"]
    doc = diff.repo.show(diff.base, source)
    if doc is None:
        raise FileNotFoundError(f"`{source}` is missing on the base commit, so no core flow is protected")
    flows = flows_from_core_flows_doc(doc)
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
        if operations := sorted(called_names(diff.head_source(path)) & MIGRATION_DATA_OPERATIONS):
            details.append(f"`{path}` uses {', '.join(operations)}: it can rewrite or delete data")
    return details


def model_ast_diff(diff):
    details = []
    for path in diff.changed_python_files("commcare_connect/**/*.py"):
        if is_test_or_migration(path) or is_models_module(path):
            continue
        changed = changed_keys(model_classes(diff.base_source(path)), model_classes(diff.head_source(path)))
        details += [f"model `{name}` in `{path}` changed" for name in changed]
    return details


def makemigrations_check(diff):
    if not diff.changed_python_files("commcare_connect/**/*.py"):
        return []
    result = run_manage_py(diff.repo.path, ["makemigrations", "--check", "--dry-run"])
    if result.returncode == 0:
        return []
    if "Migrations for" not in result.stdout:
        raise RuntimeError(f"`manage.py makemigrations` failed: {result.stderr.strip()[-500:]}")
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
    schemas = changed_keys(schema_components(base_schema), schema_components(head_schema))
    return [f"the generated API schema changed: paths {format_names(paths)}; schemas {format_names(schemas)}"]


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
    first_seen = {}
    for path in diff.changed_python_files("commcare_connect/**/*.py"):
        for edge in new_app_imports(diff, path):
            first_seen.setdefault(edge, path)
    return [f"`{app}` now imports `{target}` (first seen in `{path}`)" for (app, target), path in first_seen.items()]


def new_app_imports(diff, path):
    """(app, imported app) pairs in `path` that the app never had on the base commit."""
    app = app_of(path)
    if app is None or is_test_or_migration(path):
        return []
    targets = imported_apps(path, diff.head_source(path)) - {app} - diff.base_app_imports(app)
    return [(app, target) for target in sorted(targets)]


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
        """Output of a git command; None if it fails and `check` is off."""
        result = subprocess.run(["git", "-C", str(self.path), *args], capture_output=True, text=True, check=check)
        return result.stdout if result.returncode == 0 else None

    def rev_parse(self, rev):
        return self.git("rev-parse", "--verify", f"{rev}^{{commit}}").strip()

    def merge_base(self, base, head):
        return self.git("merge-base", base, head).strip()

    def show(self, rev, path):
        return self.git("show", f"{rev}:{path}", check=False)

    def list_files(self, rev, directory):
        return self.git("ls-tree", "-r", "--name-only", rev, "--", directory).splitlines()

    @contextmanager
    def worktree(self, rev):
        """A temporary checkout of `rev`, removed afterwards."""
        with tempfile.TemporaryDirectory(prefix="review-gate-") as parent:
            directory = Path(parent) / "checkout"
            self.git("worktree", "add", "--detach", str(directory), rev)
            try:
                yield directory
            finally:
                self.git("worktree", "remove", "--force", str(directory), check=False)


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
        lines = self.repo.git("diff", "--name-status", "-M", self.base, self.head).splitlines()
        return list(dict.fromkeys(name for line in lines for name in line.split("\t")[1:]))

    def changed_python_files(self, pattern):
        return [path for path in self.changed_paths if path.endswith(".py") and matches(path, pattern)]

    def base_source(self, path):
        return self.repo.show(self.base, path)

    def head_source(self, path):
        return self.repo.show(self.head, path)

    def base_app_imports(self, app):
        if app not in self._base_app_imports:
            paths = self.repo.list_files(self.base, f"commcare_connect/{app}")
            modules = [path for path in paths if path.endswith(".py") and not is_test_or_migration(path)]
            self._base_app_imports[app] = set().union(*(imported_apps(p, self.base_source(p)) for p in modules)) - {
                app
            }
        return self._base_app_imports[app]


def walk(source):
    """Every node of a module's syntax tree; none for a missing or unparsable file."""
    try:
        return list(ast.walk(ast.parse(source))) if source is not None else []
    except SyntaxError:
        return []


def called_names(source):
    return {name_of(node.func) for node in walk(source) if isinstance(node, ast.Call)}


def model_classes(source):
    """Map each Django model class name to a dump of its definition, to compare two versions."""
    return {
        node.name: ast.dump(node)
        for node in walk(source)
        if isinstance(node, ast.ClassDef) and any(name_of(base).endswith("Model") for base in node.bases)
    }


def name_of(node):
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return ""


def outbound_call_sources(source):
    return [ast.unparse(node) for node in walk(source) if isinstance(node, ast.Call) and is_outbound(node.func)]


def is_outbound(func):
    while isinstance(func, ast.Attribute):
        func = func.value
    return isinstance(func, ast.Name) and func.id in OUTBOUND_MODULES


def imported_apps(path, source):
    """The top-level `commcare_connect` apps a module imports, relative imports included."""
    package = path.removesuffix(".py").split("/")[:-1]
    modules = [module for node in walk(source) for module in imported_modules(node, package)]
    return {app for module in modules if (app := app_of_module(module))}


def imported_modules(node, package):
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom):
        return [resolve_import(package, node.module, node.level)]
    return []


def app_of_module(module):
    parts = module.split(".")
    return parts[1] if len(parts) > 1 and parts[0] == "commcare_connect" else None


def resolve_import(package, module, level):
    if level == 0:
        return module or ""
    parent = package[: len(package) - level + 1]
    return ".".join(parent + ([module] if module else []))


def app_of(path):
    parts = path.split("/")
    if len(parts) > 2 and parts[0] == "commcare_connect":
        return parts[1]
    return None


def is_models_module(path):
    parts = path.split("/")
    return parts[-1] == "models.py" or "models" in parts[:-1]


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
        if files := python_files_in_cell(cells[1]):
            flows[name.group(1)] = files
    return flows


def python_files_in_cell(cell):
    paths, folder = [], ""
    for token in re.findall(r"`([^`]+)`", cell):
        if "/" in token:
            folder = token.rsplit("/", 1)[0]
            paths.append(token)
        elif token.endswith(".py") and folder:
            paths.append(f"{folder}/{token}")
    return [f"commcare_connect/{path}" for path in paths if path.endswith(".py")]


# ---- Path patterns ----


def first_match(path, patterns):
    return next((pattern for pattern in patterns if matches(path, pattern)), None)


def matches(path, pattern):
    return glob_to_regex(pattern).fullmatch(path) is not None


GLOB_TOKENS = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}


@cache
def glob_to_regex(pattern):
    """`**` spans folders, `*` and `?` stay inside one."""
    tokens = re.findall(r"\*\*/|\*\*|\*|\?|[^*?]+", pattern)
    return re.compile("".join(GLOB_TOKENS.get(token) or re.escape(token) for token in tokens))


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


def schema_components(schema):
    return (schema.get("components") or {}).get("schemas")


def format_names(names, limit=10):
    if not names:
        return "none"
    listed = ", ".join(f"`{name}`" for name in names[:limit])
    return listed + (f" and {len(names) - limit} more" if len(names) > limit else "")


# ---- Reporting ----


def render_comment(verdict, limit=MAX_LISTED_REASONS):
    lines = [COMMENT_MARKER, "### Review gate"]
    if verdict.needs_human:
        lines.append(f"**Human review needed** for `{verdict.head_sha[:7]}`:")
        lines += [render_reason(reason) for reason in verdict.reasons[:limit]]
        if limit is not None and len(verdict.reasons) > limit:
            lines.append(f"- and {len(verdict.reasons) - limit} more; see the job summary")
    else:
        lines.append(f"**No human review needed** for `{verdict.head_sha[:7]}`: no trigger in the policy matched.")
    if verdict.mode == "shadow":
        lines.append("")
        lines.append("_Shadow mode: this verdict changes nothing. Review this PR as usual._")
    return "\n".join(lines)


def render_reason(reason):
    # Indent any further lines (makemigrations output) so they stay inside the bullet.
    detail = reason.detail.replace("\n", "\n  ")
    return f"- **{reason.trigger}** ({reason.check}): {detail}"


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
        if comment["body"].startswith(COMMENT_MARKER) and comment["user"]["login"] == COMMENT_AUTHOR
    ]
    if existing:
        gh("api", "--method", "PATCH", f"repos/{repo}/issues/comments/{existing[-1]}", "-f", f"body={body}")
    else:
        gh("api", f"repos/{repo}/issues/{pr}/comments", "-f", f"body={body}")


def gh(*args):
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=True).stdout


if __name__ == "__main__":
    sys.exit(main())
