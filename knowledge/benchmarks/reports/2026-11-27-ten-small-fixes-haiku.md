# 2026-11-27: ten small fixes, baseline against candidate, `haiku`

Back to the [index](../README.md).

## Question

On small single-file bug fixes, does the candidate harness keep the success rate of the authors' earlier setup, and
does it use fewer tokens?

## Setup

- Agent: Claude Code headless (`claude -p`); version not recorded.
- Model: alias `haiku`; the version behind it was not recorded.
- Arms: baseline (`v1`) and candidate (`v2`) as described in [the method](../method.md).
- Tasks: 10 single-file fixes with hidden pytest graders, 6 `dev` and 4 `held_out`. Two are in the
  [published bank](../README.md#the-task-bank) ([E2E-DEV-06](../tasks/E2E-DEV-06.md),
  [E2E-HELD-04](../tasks/E2E-HELD-04.md)); the other 8 come from private projects and are not published.
- Repeats: 1 per `dev` task, 3 per `held_out` task: 18 attempts per arm, 36 in all.

## Method

Each attempt ran in a fresh temporary folder; the hidden grader ran after the agent finished. This run predates the
transcript scan and the sandbox boundary, so a success was not checked for reading the grader or leaving the folder.
The report applies the gate of [the method](../method.md#metrics): held-out pass rate and pass^3 not below the
baseline, at least 25 % fewer tokens, false-positive rate under 5 %.

## Result

| measure | baseline | candidate |
|---|---|---|
| `dev` pass rate | 1.00 (6 of 6) | 1.00 (6 of 6) |
| `held_out` pass rate | 1.00 (12 of 12) | 1.00 (12 of 12) |
| average tokens per attempt | 443,658 | 263,565 (-40.6 %) |
| cache reads, share of tokens | 88.8 % | 88.4 % |
| output tokens, all attempts | 61,813 | 61,148 (-1.1 %) |
| cost, all attempts (USD, as reported by the CLI) | 0.268 | 0.170 (-36.6 %) |
| average turns | 6.56 | 7.33 |
| average wall time | 31.5 s | 25.0 s |
| hook calls, all attempts | not instrumented | 101 |
| hook decision p90, worst attempt | not instrumented | 0.697 ms |
| errors | 0 | 0 |

The gate passed: same success, 40.6 % fewer tokens.

## What did not work

Nothing failed in either arm, and that is the problem: with every attempt passing, this run cannot show a difference in
success, only in tokens.

## Limits: what you cannot conclude

- **Not that the candidate is as good on hard work.** All 36 attempts passed; the tasks are at the ceiling for this
  model.
- **Not which piece saves the tokens.** The baseline loads the user's whole setup (settings, plugins, skill list,
  instruction files); the candidate loads a project-only setup. Output tokens are almost equal, so the cut is in the
  context read at each turn, not in the work done.
- **Not that the candidate's guards have no false positives.** The false-positive rate in this report format was
  written as 0 by the runner, not measured.
- **Not the cost of the hooks.** The p90 is the decision time inside the harness; starting the hook process (about
  0.6 s to 0.9 s per call, measured later) is not in it.
- **Not a rate.** One attempt per `dev` task and three per `held_out` task are too few to estimate a success rate, and
  8 of the 10 tasks cannot be rerun from this repository.
