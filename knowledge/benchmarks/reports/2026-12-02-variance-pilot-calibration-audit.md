# 2026-12-02: variance pilot, task audit and difficulty calibration

Three pre-registered steps to size a larger comparison, and what they found about the task bank. Back to the
[index](../README.md).

## Question

How many tasks and repeats does a fair comparison of the two setups need? That depends on how much the per-task
difference between arms varies, and on having tasks that a model sometimes solves and sometimes does not.

## Setup

- Agent: Claude Code headless (`claude -p`); version not recorded. Models: aliases `haiku` and `sonnet`; versions not
  recorded.
- Arms: baseline (`v1`), candidate (`v2`) and minimal (`min`), as described in [the method](../method.md).
- Bank: 30 `dev` tasks with hidden graders. 10 come from the harness's own history, 10 from a private project, and 10
  are the 2026-11 suites converted to the on-disk format. Each was checked by the four-step validator before use.
- Hygiene: fresh folder without history, web denied, transcript scan (reading the grader or using the network voids a
  success), seed fixed in the pre-registration.

## Method

1. **Variance pilot** (pre-registered 2026-12-02): 10 `dev` tasks drawn with a fixed seed (5 from the harness's
   history, 5 from the private project) x 2 arms (`v1`, `v2`) x `k = 3`, `sonnet`, 60 attempts, 900 s cap. Primary
   measure: `d_i` = mean success of `v2` minus mean success of `v1` on task `i`, and its sample variance, to compute
   `n = ceil(7.85 * Var(d_i) / delta^2)`.
2. **Task audit**: two `sonnet` reviewers read each of the 75 tasks of the full bank (prompt against hidden test and
   reference) and flagged a test that asks for something the prompt does not give or contradicts.
3. **Difficulty calibration** (pre-registered 2026-12-02, after the pilot): the 30 `dev` tasks in the neutral `min`
   arm, `haiku` with `k = 3` (90 attempts) and `sonnet` with `k = 2` (60 attempts). A task is at the floor below
   20 % success, in band from 20 % to 80 %, at the ceiling above 80 %. Decision rule written before running: a model is
   usable for the quality comparison if at least 12 of the 30 tasks fall in band with it; if none is, the bank is the
   problem, not the model.

## Result

**Variance pilot.** 60 attempts, 0 CLI errors, 0 timeouts, 0 voided by the scan; the candidate's hooks fired in all
30 of its attempts (3 to 20 calls each).

- Success 0.90 in both arms and `d_i = 0` on all 10 tasks, so `Var(d_i) = 0` and `n` cannot be estimated. Nine tasks
  were solved 3 of 3 by both arms; one was failed 6 of 6 by both, on the same assertion, because its prompt asked to
  keep a rule that the hidden test changes (a broken task, fixed afterwards).
- Cost did separate the arms, paired by task: the candidate was cheaper on 10 of 10 tasks (ratio 0.47 to 0.72), 6.40
  against 10.85 USD in total (-41 %), median tokens 281 thousand against 468 thousand, with the same success.

**Task audit.** 10 of 75 tasks (13 %) had a test that the prompt contradicts or does not give enough to write. Each
would have scored a fault of the bank as a fault of the agent. All ten were fixed in the prompt only and passed the
validator again. The validator does not catch this class: it checks that the reference passes, not that the prompt is
enough to write it.

**Difficulty calibration.** 0 CLI errors, 0 timeouts.

| model | attempts | cost | time | ceiling | in band | floor |
|---|---|---|---|---|---|---|
| `sonnet`, `k = 2` | 60 | 8.66 USD | 0.6 h | 30 | 0 | 0 |
| `haiku`, `k = 3` | 90 | 1.52 USD | 1.7 h | 23 | 7 | 0 |

`sonnet` passed 60 of 60. `haiku` passed 88 of 90 as first recorded; after the rescan below, 7 tasks were in band.
Neither model reached 12 in band, so the rule says the bank is too easy. Only tasks from the harness's own history
fell in band, and only with `haiku`; the converted 2026-11 suites and the private-project tasks stayed at the ceiling
with both models.

## What did not work

**Agents left the sandbox.** While analyzing the calibration, the authors found that in 7 of 90 `haiku` attempts and in
2 of 30 baseline attempts of the pilot, the agent named the real repositories that hold the solution (by absolute
path, or a worktree in the temp folder). In one, the agent made a commit on a branch of a real repository, with an
invented measurement in the commit message. The scan did not catch it: its git mark did not void a success, and
nothing looked at paths outside the sandbox. The fix was a new voiding mark, `outside_sandbox`, for any spelling of
58 forbidden roots. A rescan of the 210 stored attempts gave 9 marks, all real exits. With the fix, the pilot moves
from 27 of 30 in both arms to 25 of 30 (`v1`) and 27 of 30 (`v2`); the only task with `d_i` different from 0 comes
from this correction. The baseline leaves more often because its instruction files and memory name those paths. This
is reported as a rescan and does not replace the recorded result.

## Limits: what you cannot conclude

- **Not that the two setups are equally good.** `Var(d_i) = 0` here means the tasks are all at the ceiling or the
  floor, not that the difference is zero.
- **Not that a piece of the candidate saves 41 %.** The cost gap measures the whole baseline setup (its instruction
  files, memory and skill listing) against the candidate's, one model, 10 tasks.
- **Not that `haiku` results carry to stronger models.** Only `haiku` left the ceiling, and only on one group of tasks.
- **Not that the sandbox is sealed now.** The new mark sees paths written in full; a relative way out or a path built
  in parts still gets through. A separate OS user or a container is the real fix.
- With `k = 3`, a task whose true success is 0.95 comes out 2 of 3 about 13.5 % of the time, so the zone of a single
  task is noisy; the count over 30 is what decides.
