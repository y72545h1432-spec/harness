# 2026-12-03: deep tasks pilot, `sonnet`

A pre-registered try at tasks hard enough to take `sonnet` off the ceiling. Back to the [index](../README.md).

## Question

The [2026-12-02 calibration](2026-12-02-variance-pilot-calibration-audit.md) found `sonnet` at 60 of 60 on tasks whose
workspace has 1 to 14 files and whose prompt names the file and the function. Does a harder design bring success into
the 20 % to 80 % band, where two setups can be told apart?

## Setup

- Agent: Claude Code headless (`claude -p`); version not recorded. Model: alias `sonnet`; version not recorded.
- Arm: minimal (`min`): no appended instructions, no hooks, no memory, web denied (see [the method](../method.md)).
- Tasks: 4, each built from a real fix in this harness's history:
  1. a race in the hook telemetry;
  2. a `PreToolUse` call with no tool name must fail closed;
  3. an optional feature that must run only when its environment flag is set, with a retention limit;
  4. a resource sampler that must switch to another data source when the first goes silent.
- `k = 3`, 12 attempts, 1800 s cap, seed fixed in the pre-registration.

## Method

The task design changed in three ways from the bank: the workspace is the whole harness package at the commit just
before the real fix (192 to 214 files); the prompt gives only the symptom and the observable contract, never the file
or the function; the hidden grader is the set of tests that the real fix added.

Before running: all 4 passed the four-step validator, and a reviewer without context (`sonnet`) audited each prompt
against its hidden test. One unclear point was fixed in a prompt, and one grader was narrowed to the 4 tests the fix
added or changed, because the other 30 tests of that file needed data the workspace did not have and failed with the
reference too.

Decision rule written before running: at least 2 of 4 tasks in band means the design works and about 20 more get
built; 0 or 1 in band with the rest at the ceiling means "harder": add a second bug per task or chain several steps
before building more.

## Result

12 attempts, 0 CLI errors, 0 timeouts, 0 marks from the transcript scan (no attempt left its sandbox), 4.45 USD.

| task | passed | zone | median turns | median tokens | median time | cost |
|---|---|---|---|---|---|---|
| 1, race in hook telemetry | 3 of 3 | ceiling | 19 | 486 thousand | 96 s | 0.81 USD |
| 2, unnamed `PreToolUse` fails closed | 3 of 3 | ceiling | 5 | 307 thousand | 462 s | 0.96 USD |
| 3, optional feature with retention | 3 of 3 | ceiling | 25 | 820 thousand | 459 s | 0.89 USD |
| 4, sampler that switches source | 3 of 3 | ceiling | 20 | 1.33 million | 445 s | 1.79 USD |
| **total** | **12 of 12** | **0 in band** | | | | **4.45 USD** |

The "harder" rule applies: giving the whole package and hiding the file and the function did not take `sonnet` off the
ceiling. What went up was the cost: median tokens per task ranged from 307 thousand to 1.33 million, against medians of 281
thousand (candidate) and 468 thousand (baseline) on the small tasks of the 2026-12-02 pilot.

## What did not work

The design itself: a bigger workspace and a vaguer prompt made the tasks more expensive, not harder to solve. The 20
more tasks were not built.

## Limits: what you cannot conclude

- **Not a success rate.** 4 tasks x 3 attempts orient the design; with a true success of 0.95, 3 of 3 comes out about
  86 % of the time.
- **Not that `sonnet` cannot fail these tasks.** Only that it did not in 12 attempts.
- **Not that the tasks are unknown to the model.** They come from a repository's history; whether the model saw
  similar code is unknown.
- One model, one arm: nothing here compares two setups.
- The tasks are not published: each needs the full source tree at a given commit.
