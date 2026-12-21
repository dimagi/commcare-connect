# Code map and harness evaluation (notes)

Status: rough notes from a discussion, not a decision.

## The idea

A self-improving agent harness: the agent does a task, something scores the run, and the
findings are used to improve the harness (AGENTS.md, a code map, the code itself). Then run again.

## Measuring the run

Claude Code already records what we need:

- Session transcripts (JSONL under `~/.claude/projects/`) have every tool call with its input,
  output and per-turn token usage, including the actual search queries.
- OpenTelemetry export (`CLAUDE_CODE_ENABLE_TELEMETRY=1`) can be scoped to this repo through the
  `env` block of `.claude/settings.json`, tagged with `OTEL_RESOURCE_ATTRIBUTES=repo=commcare-connect`
  so Alloy can route or filter on it.

## Scoring

Three kinds of evaluator, used together:

1. **Hard checks** decide pass or fail: tests pass, it builds, the diff touched the files a real
   fix touched (replay a bug a dev already fixed and compare diffs), and it left a list of files
   it should never touch alone.
2. **LLM as a judge** scores quality against a rubric: did it read the code before editing, did it
   go down dead ends, did it explain its changes. Spot-check the judge against human grades.
3. **Efficiency** breaks ties: tokens, number of tool calls, time to finish.

## The search rubric

For every search the agent made, the judge asks: **could the conventions or the code map have
answered this?** The answer points at a different fix:

| Finding | Fix |
| --- | --- |
| A rule or map entry already answered it, and the agent searched anyway | The agent ignored the rule: fix the prompt / make the rule more prominent |
| A rule says where it lives, but the code doesn't follow it | Legacy code: refactor |
| No rule or map entry covers it | Add a rule, or add a map entry |

Only add a map entry for something searched for more than once, or the map bloats.

Open question: even when the code follows the pattern, does the agent consider the pattern? We
probably need to state the pattern more firmly ("new code of this kind goes here").

## How granular the code map should be

- **Conventions + concept map, when conventions hold.** If the layout rules accurately predict
  where code lives (e.g. `<app>/services.py`), a file-level map is redundant. The map then only
  holds what the rules can't predict: domain words to where they live ("flag" means four things,
  there is no `Worker` model), cross-app flows, and the legacy spots that break the rules. It
  becomes a list of exceptions and should shrink over time.
- **File-level map, until then.** Connect is a mixed bag, so the conventions don't yet predict
  code location. **Until the conventions accurately predict where code lives, we need a
  file-level code map.** It should be generated, not hand-maintained.
- **LSP solves a different problem.** Go-to-definition and find-references are great once the
  agent knows the symbol name; they can't tell it where "worker payouts" lives.
- For reference: most code maps stop at file level (a line per file, maybe its main classes).
  Aider's repo map goes down to function signatures but ranks them and cuts to a token budget.

## Measure how well the conventions predict code location

Once OpenTelemetry export is on, use it to answer, per run and over time:

- **How well do we follow the conventions?** For each file the agent needed, does it live where
  the layout rules say it should?
- **How well does the prediction work?** For each search, would the conventions alone have sent
  the agent to the right file? Track this as a hit rate, overall and per app.
- **When it doesn't work, why?** Sort each miss into the three fixes in the search rubric above:
  the agent ignored a rule, the code is legacy, or there's no rule.
- **Where should we add code map entries?** The misses with no rule, grouped by app or concept,
  are the parts of the code base that need a file-level map (or a refactor). As the hit rate goes
  up for an app, its map entries can be dropped.

This gives a number for the claim above: the file-level map is needed until the conventions
accurately predict where code lives, and the hit rate tells us when, and for which apps, we're there.

## What we have today

- No dedicated code map. The closest are the "Key directories" list in `AGENTS.md` (one line per
  app; `docs/codebase-overview.md` just includes it) and `docs/core-flows.md`.
- The "Key directories" list is accurate but misses `solicitation/` (about 2,300 lines, the 7th
  largest app), `jira_service_desk/` and `contrib/`.
- It's one level deep. `opportunity/` is about 40% of the Python code, and its views and forms
  each live in one `__init__.py` of over 2,000 lines, with `helpers.py` and `tasks.py` around
  1,000 each. That's where an agent will spend its searches, so the first experiment should be
  an opportunity task.
- The "Terminology" section in `AGENTS.md` is the search-feedback loop done by hand.
