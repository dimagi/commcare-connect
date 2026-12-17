import importlib.util
import subprocess
from pathlib import Path

import pytest
import yaml

spec = importlib.util.spec_from_file_location("review_gate", Path(__file__).parent / "review_gate.py")
review_gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review_gate)

ROOT = Path(__file__).parent.parent
POLICY = (ROOT / ".review-gate" / "policy.yml").read_text()

CORE_FLOWS = """
| Flow | Start from |
| --- | --- |
| **Claim an opportunity**: worker claims | `ClaimOpportunityView` in `opportunity/api/views/mobile.py` |
| **Invoicing**: billing | `opportunity/models/invoices.py`; `opportunity/utils/invoice.py`, `invoice_line_items.py` |
| **Form ingest**: HQ forwards a form | `process_xform` in `form_receiver/processor.py`; `form_receiver/README.md` |
"""

BASE_FILES = {
    ".review-gate/policy.yml": POLICY,
    "docs/core-flows.md": CORE_FLOWS,
    "commcare_connect/opportunity/models/visits.py": (
        "from django.db import models\n\n\nclass UserVisit(models.Model):\n    status = models.CharField()\n"
    ),
    "commcare_connect/opportunity/forms.py": "from commcare_connect.users.models import User\n\n\n"
    "class Thing(BaseModel):\n    name = models.CharField()\n",
    "commcare_connect/opportunity/utils/invoice.py": "def total():\n    return 1\n",
    "commcare_connect/reports/views.py": "import httpx\n\n\ndef fetch():\n"
    "    return httpx.get('https://example.org', timeout=5)\n",
    "commcare_connect/templates/home.html": "<p>hi</p>\n",
}


@pytest.fixture
def repo(tmp_path):
    """Commit BASE_FILES on `main`, then return a function that commits changes on `feature`."""
    return init_repo(tmp_path, BASE_FILES)


def init_repo(root, base_files):
    def git(*args):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)

    def commit(files):
        write_files(root, files)
        git("add", "-A")
        git("commit", "-q", "-m", "change")
        return review_gate.Repo(root)

    git("init", "-q", "-b", "main")
    git("config", "user.email", "gate@example.org")
    git("config", "user.name", "Gate")
    commit(base_files)
    git("checkout", "-q", "-b", "feature")
    return commit


def write_files(root, files):
    for path, content in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)


def evaluate(gate_repo):
    base = gate_repo.merge_base("main", "feature")
    policy = review_gate.load_policy(gate_repo, base)
    return review_gate.evaluate(gate_repo, policy, base, "feature", run_django=False)


def reasons_for(verdict, check):
    return [reason for reason in verdict.reasons if reason.check == check]


def test_template_only_change_needs_no_human(repo):
    verdict = evaluate(repo({"commcare_connect/templates/home.html": "<p>hello</p>\n"}))

    assert verdict.reasons == []
    assert not verdict.needs_human


def test_data_migration_is_flagged_by_path_and_operation(repo):
    migration = (
        "from django.db import migrations\n\n\nclass Migration(migrations.Migration):\n"
        "    operations = [migrations.RunPython(forwards), migrations.RemoveField('visit', 'old')]\n"
    )
    verdict = evaluate(repo({"commcare_connect/opportunity/migrations/0099_backfill.py": migration}))

    assert [r.trigger for r in reasons_for(verdict, "paths")] == ["persistence"]
    [operations] = reasons_for(verdict, "migration_operations")
    assert "RemoveField, RunPython" in operations.detail


def test_model_class_outside_models_module_is_flagged(repo):
    gate_repo = repo(
        {
            "commcare_connect/opportunity/forms.py": BASE_FILES["commcare_connect/opportunity/forms.py"]
            + "    extra = models.IntegerField()\n"
        }
    )

    [reason] = reasons_for(evaluate(gate_repo), "model_ast_diff")
    assert "`Thing`" in reason.detail


def test_new_outbound_call_is_flagged_but_unchanged_one_is_not(repo):
    source = BASE_FILES["commcare_connect/reports/views.py"] + "\n\ndef push():\n    return httpx.post('https://x')\n"
    verdict = evaluate(repo({"commcare_connect/reports/views.py": source}))

    [reason] = reasons_for(verdict, "outbound_calls")
    assert "httpx.post('https://x')" in reason.detail


@pytest.mark.parametrize(
    "imports, expected_targets",
    [
        ("from commcare_connect.program.models import Program\n", ["program"]),
        ("from ...program import helpers\n", ["program"]),  # relative import from opportunity/utils/
        ("from commcare_connect.users.models import User\n", []),  # opportunity already imports users
        ("from ..models import visits\n", []),  # same app
    ],
)
def test_new_import_between_apps_is_flagged(repo, imports, expected_targets):
    path = "commcare_connect/opportunity/utils/invoice.py"
    verdict = evaluate(repo({path: imports + BASE_FILES[path]}))

    reasons = reasons_for(verdict, "app_import_graph_diff")
    assert [reason.detail.split("`")[3] for reason in reasons] == expected_targets


def test_core_flow_files_are_protected(repo):
    verdict = evaluate(repo({"commcare_connect/opportunity/utils/invoice.py": "def total():\n    return 2\n"}))

    assert [reason.check for reason in verdict.reasons if reason.trigger == "protected_flows"] == ["Invoicing"]


def test_policy_is_read_from_the_base_commit(repo):
    loosened = yaml.safe_load(POLICY)
    loosened["triggers"] = {}
    verdict = evaluate(
        repo(
            {
                ".review-gate/policy.yml": yaml.safe_dump(loosened),
                "commcare_connect/opportunity/models/visits.py": "# emptied\n",
            }
        )
    )

    triggers = {reason.trigger for reason in verdict.reasons}
    assert {"meta", "persistence"} <= triggers


def test_unknown_check_fails_closed(repo):
    policy = yaml.safe_load(POLICY)
    policy["triggers"]["architecture"]["checks"] = ["no_such_check"]
    gate_repo = repo({"commcare_connect/templates/home.html": "<p>hello</p>\n"})
    base = gate_repo.merge_base("main", "feature")

    verdict = review_gate.evaluate(gate_repo, policy, base, "feature", run_django=False)

    [reason] = verdict.reasons
    assert reason.check == "no_such_check"
    assert "check failed" in reason.detail


@pytest.mark.parametrize("mode, expected_exit", [("shadow", 0), ("enforce", 1)])
def test_only_enforce_mode_fails_the_job(repo, monkeypatch, mode, expected_exit):
    gate_repo = repo({"commcare_connect/opportunity/models/visits.py": "# emptied\n"})
    monkeypatch.setattr(review_gate, "load_policy", lambda *_: {**yaml.safe_load(POLICY), "mode": mode})

    exit_code = review_gate.main(
        ["--base", "main", "--head", "feature", "--repo-dir", str(gate_repo.path), "--skip-django"]
    )

    assert exit_code == expected_exit


def test_shadow_comment_says_it_changes_nothing():
    verdict = review_gate.Verdict(
        head_sha="abcdef123",
        base_sha="0123456",
        mode="shadow",
        reasons=[review_gate.Reason("persistence", "paths", "`a/models.py` matches `**/models.py`")],
    )

    comment = review_gate.render_comment(verdict)

    assert comment.startswith(review_gate.COMMENT_MARKER)
    assert "Human review needed** for `abcdef1`" in comment
    assert "Shadow mode" in comment


def test_flows_are_read_from_the_real_core_flows_doc():
    flows = review_gate.flows_from_core_flows_doc((ROOT / "docs" / "core-flows.md").read_text())

    assert "commcare_connect/opportunity/api/views/mobile.py" in flows["Claim an opportunity"]
    assert "commcare_connect/opportunity/utils/invoice_line_items.py" in flows["Invoicing"]
    for paths in flows.values():
        for path in paths:
            assert (ROOT / path).exists(), f"{path} is listed in docs/core-flows.md but does not exist"


@pytest.mark.parametrize(
    "path, pattern, expected",
    [
        ("commcare_connect/users/models.py", "commcare_connect/**/models.py", True),
        ("commcare_connect/opportunity/models/visits.py", "commcare_connect/**/models/*.py", True),
        ("commcare_connect/opportunity/models/sub/visits.py", "commcare_connect/**/models/*.py", False),
        ("commcare_connect/opportunity/api/views/mobile.py", "commcare_connect/**/api/**", True),
        ("config/settings/base.py", "config/settings/**", True),
        ("commcare_connect/opportunity/models.py.bak", "commcare_connect/**/models.py", False),
    ],
)
def test_matches(path, pattern, expected):
    assert review_gate.matches(path, pattern) is expected


def test_pr_that_adds_the_policy_uses_its_own_and_needs_a_human(tmp_path, capsys):
    init_repo(tmp_path, {"README.md": "hi\n"})({".review-gate/policy.yml": POLICY})

    exit_code = review_gate.main(["--base", "main", "--head", "feature", "--repo-dir", str(tmp_path), "--skip-django"])

    report = capsys.readouterr().out
    assert exit_code == 0
    assert "no `.review-gate/policy.yml` on the base commit" in report
    assert "`.review-gate/policy.yml` matches `.review-gate/**`" in report


def test_missing_core_flows_doc_fails_closed(tmp_path):
    gate_repo = init_repo(tmp_path, {".review-gate/policy.yml": POLICY})({"README.md": "hi\n"})

    [reason] = evaluate(gate_repo).reasons

    assert reason.trigger == "protected_flows"
    assert "missing on the base commit" in reason.detail


def test_comment_lists_a_limited_number_of_reasons_and_keeps_multiline_details_in_their_bullet():
    reasons = [review_gate.Reason("persistence", "paths", f"`m{i}.py`") for i in range(3)]
    reasons.append(review_gate.Reason("persistence", "makemigrations_check", "found:\nopportunity/0099.py"))
    verdict = review_gate.Verdict(head_sha="abcdef1", base_sha="0123456", mode="enforce", reasons=reasons)

    limited = review_gate.render_comment(verdict, limit=2)
    full = review_gate.render_comment(verdict, limit=None)

    assert "- and 2 more; see the job summary" in limited
    assert "found:\n  opportunity/0099.py" in full
