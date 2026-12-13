# 2026-11-29: confirmation run on the eight multi-file tasks, `sonnet`

The same suite as [2026-11-27](2026-11-27-eight-multi-file-tasks-sonnet.md), run again after a release of the
candidate harness, with one more repeat per held-out task. Back to the [index](../README.md).

## Question

After the release, does the candidate still pass the 2026-11 gate against the authors' earlier setup?

## Setup

- Agent: Claude Code headless (`claude -p`); version not recorded.
- Model: alias `sonnet`; the version behind it was not recorded.
- Arms: baseline (`v1`) and candidate (`v2`) as described in [the method](../method.md).
- Tasks: the same 8 (4 `dev`, 4 `held_out`); one published ([HARD-HELD-04](../tasks/HARD-HELD-04.md)), 7 private.
- Repeats: 1 per `dev` task, 3 per `held_out` task: 16 attempts per arm. Timestamp 2026-11-29 03:09 UTC.

## Method

As in [the method](../method.md), with the grader outside the workspace and without the transcript scan, which came
on 2026-12-01.

## Result

| measure | baseline | candidate |
|---|---|---|
| `dev` pass rate | 1.00 (4 of 4) | 1.00 (4 of 4) |
| `held_out` pass rate | 1.00 (12 of 12) | 1.00 (12 of 12) |
| average tokens per attempt | 362,661 | 200,610 (-44.7 %) |
| cache reads, share of tokens | 85.1 % | 85.0 % |
| output tokens, all attempts | 53,283 | 47,352 (-11.1 %) |
| cost, all attempts (USD) | 4.27 | 2.48 (-42.0 %) |
| average turns | 6.00 | 7.75 |
| average wall time | 44.0 s | 33.6 s |
| hook calls, all attempts | not instrumented | 100 |
| hook decision p90, worst attempt | not instrumented | 4.779 ms |
| errors | 0 | 0 |

The gate passed. Across the four runs of this suite and the [`haiku` run](2026-11-27-ten-small-fixes-haiku.md), the
token cut stayed between 40.6 % and 53.9 %, and the cost cut between 36.6 % and 58.1 %.

## What did not work

Nothing failed, so again the run separates the arms only by tokens, cost and time, not by success.

## Limits: what you cannot conclude

- **Not that the release made things better.** There is no run of the earlier release under the same conditions to
  compare with; this run only shows that the gate still passes.
- **Not which piece saves the tokens**, the false-positive rate, the full hook cost or pass^3 as observed: the same
  limits as the [2026-11-27 runs](2026-11-27-eight-multi-file-tasks-sonnet.md).
- **Not a stable cost figure.** Prices and model versions behind an alias can change between runs; the cut is a ratio
  between arms run on the same day, not a price.
