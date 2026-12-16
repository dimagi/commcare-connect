# Review gate

Decides whether a pull request needs a human reviewer. It is the first step towards automated PR review with a human gate on changes that are hard to undo: database changes, changes to data sent to or received from external systems, new dependencies between apps, and the core flows in `docs/core-flows.md`.

- `policy.yml` says what needs a human. The gate always reads it from the PR's base commit.
- `scripts/review_gate.py` runs the checks the policy names and posts the verdict.
- `.github/workflows/review-gate.yml` runs the gate when a PR is opened, reopened or marked ready, on every push, and when its base branch changes.

## Reading a verdict

The gate posts one comment on the PR, headed **Review gate**, and replaces it on every push, so it always shows the latest commit's verdict. It lists every reason a human should look, or says no trigger matched.

While the policy's `mode` is `shadow`, the verdict changes nothing: review every PR as usual. In `enforce` mode the **Review gate** job fails when a human is needed, so the check can be made required.

## Checks

| Check                   | Flags                                                                               |
| ----------------------- | ----------------------------------------------------------------------------------- |
| paths                   | a changed file matching a trigger's `paths`                                         |
| `migration_operations`  | `RunPython`, `RunSQL`, `RemoveField` or `DeleteModel` in a changed migration        |
| `model_ast_diff`        | an edited Django model class in a module that isn't a `models` module               |
| `makemigrations_check`  | model changes with no migration (`manage.py makemigrations --check`)                |
| `openapi_diff`          | a different generated API schema (`manage.py spectacular`) at the base and the head |
| `outbound_calls`        | a new or changed `httpx` or `requests` call                                         |
| `app_import_graph_diff` | an app importing another app it never imported before                               |
| protected flows         | a change to a file `docs/core-flows.md` lists for a core flow                       |

A check that errors adds a reason of its own, so the PR goes to a human.

The static checks read files out of git and never run the PR's code. `makemigrations_check` and `openapi_diff` run `manage.py`, at the head and, for the schema, at the merge base.

## Running it locally

```bash
DJANGO_SETTINGS_MODULE=config.settings.test uv run python scripts/review_gate.py --base origin/main --head HEAD
```

Add `--skip-django` to leave out the two checks that run `manage.py`. Tests: `pytest scripts/test_review_gate.py`.

## Shadow log

Set `shadow.log_issue` in `policy.yml` to an issue number, and every run adds one comment to that issue with a JSON block: the PR, head commit, verdict, reasons, the policy's commit and a timestamp. Comments are only ever added, so two PRs checked at once can't overwrite each other, and a script can read them all at the end of the shadow period.
