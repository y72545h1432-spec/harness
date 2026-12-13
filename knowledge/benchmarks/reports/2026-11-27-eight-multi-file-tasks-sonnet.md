# 2026-11-27: eight multi-file tasks, baseline against candidate, `sonnet`

Three runs on the same day: a first run, a diagnostic run of one task, and a clean rerun after a runner bug was fixed.
Back to the [index](../README.md).

## Question

On harder tasks (several files, some with a git step), does the candidate harness keep the success rate of the
authors' earlier setup, and does it use fewer tokens?

## Setup

- Agent: Claude Code headless (`claude -p`); version not recorded.
- Model: alias `sonnet`; the version behind it was not recorded.
- Arms: baseline (`v1`) and candidate (`v2`) as described in [the method](../method.md).
- Tasks: 8 multi-file tasks, 4 `dev` and 4 `held_out`. One is in the published bank
  ([HARD-HELD-04](../tasks/HARD-HELD-04.md)); the other 7 come from private projects and are not published.
- Repeats: 1 per `dev` task, 2 per `held_out` task: 12 attempts per arm.

## Method

As in [the method](../method.md), without the transcript scan and the sandbox boundary, which came later. The gate is
the 2026-11 one: held-out pass rate and pass^3 not below the baseline, at least 25 % fewer tokens, false-positive rate
under 5 %.

## Result

**First run** (08:28 UTC):

| measure | baseline | candidate |
|---|---|---|
| `dev` pass rate | 0.75 | 1.00 |
| `held_out` pass rate | 0.75 | 0.75 |
| average tokens per attempt | 359,565 | 190,253 (-47.1 %) |
| cost, all attempts (USD) | 3.16 | 1.71 (-45.9 %) |
| output tokens, all attempts | 38,541 | 34,611 (-10.2 %) |

Both arms failed both attempts of HARD-HELD-04, with the agent's run finishing normally and only the grader failing.

**Diagnostic run** (16:48 UTC), HARD-HELD-04 only, 2 attempts per arm, with the grader moved out of the workspace:
2 of 2 in both arms; tokens -53.9 %, cost 0.641 against 0.268 USD.

**Clean rerun** (17:31 UTC), all 8 tasks, grader outside the workspace:

| measure | baseline | candidate |
|---|---|---|
| `dev` pass rate | 0.75 (3 of 4) | 1.00 (4 of 4) |
| `held_out` pass rate | 1.00 (8 of 8) | 1.00 (8 of 8) |
| average tokens per attempt | 386,332 | 204,381 (-47.1 %) |
| cache reads, share of tokens | 86.2 % | 85.3 % |
| output tokens, all attempts | 37,068 | 36,444 (-1.7 %) |
| cost, all attempts (USD) | 3.19 | 1.87 (-41.4 %) |
| average turns | 6.25 | 7.67 |
| average wall time | 38.8 s | 32.4 s |
| hook calls, all attempts | not instrumented | 77 |
| hook decision p90, worst attempt | not instrumented | 1.566 ms |
| errors | 0 | 0 |

The gate passed in all three runs. The one baseline failure in the clean rerun is a private `dev` task that the
baseline also failed in the first run.

## What did not work

The runner wrote the hidden grader file into the agent's workspace. HARD-HELD-04 asks for a clean git tree, so the
grader file itself made `git status --porcelain` dirty and the task failed for both arms, whatever the agent did. The
fix ran the grader from the attempt's parent folder with the workspace on `PYTHONPATH`, and a test was added that checks the
grader stays outside the workspace. Lesson: a grader that lives where the agent works can change what it measures.

## Limits: what you cannot conclude

- **Not that the candidate solves more tasks.** The only success difference is one private `dev` task, one attempt per
  arm, in two runs.
- **Not which piece saves the tokens.** As in the [2026-11-27 `haiku` run](2026-11-27-ten-small-fixes-haiku.md): the
  arms differ in their whole setup, and output tokens are close, so the cut is in the context loaded per turn.
- **Not pass^3.** The report shows pass^3 = 1.00 for both arms, computed as `(c/n)^3` from 2 repeats per task: an
  extrapolation, not three observed passes.
- **Not the false-positive rate or the full hook cost.** Same reasons as in the `haiku` run.
- **Not a rerun from this repository.** 7 of the 8 tasks are private.
