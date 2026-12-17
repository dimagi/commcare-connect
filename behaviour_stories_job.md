# Behaviour stories job

Instructions for the scheduled cloud job that adds behaviour stories to `behaviour_stories.md`. It runs every two days, going forward from the newest PR covered and backward, 2 weeks at a time, from the oldest.

## What the job does

Each run covers two windows of PRs merged to `main`:

- **Forward:** every PR merged after the newest "Covered up to" time in the runs table. As the job runs every two days, this is usually the last two days.
- **Backward:** every PR merged in the 2 weeks before the oldest "Covered from" time. The backfill stops at 2026-01-01: never look at PRs merged before then. Once "Covered from" reaches 2026-01-01, the backward window is empty.

For each PR it works out which behaviours the PR says it intends, writes them as stories in `behaviour_stories.md`, and pushes the result to the `behaviour_specs` branch.

## Steps

1. Check out the `behaviour_specs` branch and pull it. Work only on this branch.
2. Read the runs table in `behaviour_stories.md`. Note the newest "Covered up to" time and the oldest "Covered from" time.
3. List the PRs in `dimagi/commcare-connect` whose base is `main` for both windows. Leave out PRs that already have an entry under "Sources". For example:
   - forward: `gh pr list --repo dimagi/commcare-connect --state merged --base main --search "merged:>2026-12-16T13:49:20Z" --json number,title,mergedAt,url --limit 200`
   - backward: `gh pr list --repo dimagi/commcare-connect --state merged --base main --search "merged:2026-12-02T12:29:27Z..2026-12-16T12:29:27Z" --json number,title,mergedAt,url --limit 200`, with the start no earlier than `2026-01-01T00:00:00Z`
4. For each PR, gather its sources:
   - the title, description, commit messages and review comments
   - every Jira ticket it links or names (keys such as `CI-1093` in the description, title or branch name)
   - every spec or design doc it links: Confluence pages, files in `docs/design/` or `docs/adr/`, other GitHub PRs or issues
   - the diff, used only to confirm that a behaviour actually shipped
5. Write the stories. Do the forward PRs first, oldest first, then the backward PRs, newest first. Before writing a story for a backward PR, check whether a story already in the file describes the same behaviour as changed by a later PR. If so, write the older story with a "Superseded by: BS-NNNN" line naming that story.
6. Add one row to the runs table:
   - "Covered from": the start of the backward window (2026-01-01 at the earliest). If the backward window was already empty, the oldest "Covered from" unchanged.
   - "Covered up to": the merge time of the newest forward PR, or the newest "Covered up to" unchanged if there were none.
   - "PRs checked": every PR number checked, or "none".
     "Covered from" is the backward window's start even if it found no PRs, so the backfill keeps moving back. "Covered up to" is a merge time, not the time of the run, so a PR merged while the job runs is not skipped.
7. Commit only `behaviour_stories.md`, with a message such as `docs: add behaviour stories for PRs merged 2026-12-02 to 2026-12-18`, and push to `behaviour_specs`. If the push is rejected, pull with rebase and push once more. If it still fails, stop and leave the commit unpushed.

## Writing stories

A behaviour story is one small, testable statement of what the system does, written as given / when / then. The actor can be a person in the app, an API caller, or the system itself (a scheduled job, a clean-up task).

Record a behaviour only when a source says it is intended. The PR description, the ticket or a linked spec must state it. Do not infer behaviour from what the code happens to do, and do not record behaviour that only the tests show.

Each story covers the smallest intended behaviour. Split anything that holds more than one. Example: the user story "As a carer, I want to see today's visits, so I can plan my route" becomes four stories:

1. Given a carer has visits today, when they open the dashboard, they see them in time order.
2. Given a carer has no visits today, when they open the dashboard, they see a "nothing scheduled" message.
3. Given a visit is cancelled, it drops off the carer's list straight away.
4. A carer only sees their own visits, never another carer's.

For a bug fix, record the behaviour the fix makes correct, not the absence of the bug. Never write a story whose only claim is that a page loads, a request doesn't error or nothing crashes; nobody would expect otherwise. Example: a fix for a 500 error on pages that show a new flag becomes "the flag appears with the label 'Invalid Rule'", not "the visit detail page loads". If the fix makes nothing correct beyond "it no longer breaks", it gets no story.

Describe behaviour from the outside: what a user, caller or other system sees. Leave out how it is built (class names, refactors, internal exceptions), unless that is the behaviour, such as an API's path or status code.

Number stories `BS-NNNN`, continuing from the highest number in the file.

## Format for each PR

Each PR adds two parts to the file, in the same shape as the existing ones.

**A story group, at the end of "Stories"** (just above the `## Sources` heading):

- a heading `### Stories from PR 1943`, so the sources entry can link back to it
- a link to the PR's sources entry: `[Sources](#pr-1943)`
- the list of new stories
- under a story that changes an earlier one, a "Supersedes: BS-NNNN" line naming the earlier story. Never edit or delete the earlier story.
- under a backward PR's story that a story already in the file has since changed, a "Superseded by: BS-NNNN" line
- a horizontal line (`---`) after the group

**A sources entry, at the end of the file under "Sources":**

- a heading `### PR 1943`, so the link above lands on it, then the PR title on the next line
- the PR link and merge date, the ticket links (or "Ticket: none linked"), and links to any specs or docs used
- a "Stories:" line that links back to the story group, such as `Stories: [BS-0001 to BS-0013](#stories-from-pr-1943)`, or says "Stories: none." followed by the reason
- **Not recorded:** behaviour the PR mentions but does not confirm as intended (for example, left for a later product decision), and any place where the code and the sources disagree, with the reason

A PR with no stories gets no story group, only a sources entry whose "Stories:" line gives the reason, such as "Stories: none. The PR only changes tests." or "Stories: none. A refactor with no change in behaviour." A PR whose intent is not written anywhere gets "Stories: none. The PR, ticket and linked docs don't say what behaviour is intended."

## Limits

- Change only `behaviour_stories.md`. Never edit existing stories or runs.
- Never push to `main`, never open a PR, never force-push.
- If a source can't be reached (for example, Jira), write the stories the other sources support, and say which source was missing in the run's "Notes" column.
