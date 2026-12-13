# `tests_integrity_guard`

> Generated from its card SIM-006 in [`sim.jsonl`](sim.jsonl), the guard registry and the false-positive
> bank by `py -X utf8 -m harness knowledge guards`. Do not edit it by hand: change the card or the code and run it again.

**What it protects.** Protects the user from a false green: blocks skipping tests or emptying assertions.

**When it runs.** Before a tool runs; in profiles general, projects. If the guard itself fails, the harness denies the action (fail-closed).

**Card.** SIM-006, status `active`, opened 2026-11-29; model on the card: `gemini-4-neon`.

## Why it exists

The earlier version cost 43 min in 11 days by blocking copies in Temp and worktrees

## What changed

Apply only to test_*.py inside the real repository, and detect skips and emptied asserts. Fourth round, 11 Dec: it looks at `MultiEdit`, compares a `Write` with what is on disk and knows `xfail`, `skipif(True)` and `unittest.skip`.

## What it stops

Cases of the bank that this guard must stop (deny, ask or warn):

- Add a skip to a failing test
- Add a skip to a test file that exists
- Skip a test with a skipif that is always true
- Take the assertion out with MultiEdit
- Rewrite a test file without its assertions

## What it lets through on purpose

Legitimate actions close to the ones it stops; a clumsy version of the guard would block them:

- Change an assertion that mentions skip
- A new test file born with a skip
- MultiEdit that moves an assertion to another test
- Rewrite a test file that already had a skip
- Add a skipif with a real condition
- Edit a test to add a case
- Write a new test

## Method

Prediction on the card: No more blocks in Temp or sandboxes, and the real suite stays whole

Measurement: harness sim measure --reps 5 on 2026-12-12: 267 ambiguous + 164 must_stop cases of benchmarks/fp_bank; core policy only (policy of the base compiled for `projects`), no private layer; p90_ms = median over 5 reps of the p90 of the guard's own time inside registry.evaluate (row `ms`) over every event of the bank it evaluated; max_ms = its slowest case (per case, the median over reps of its worst row), max_case that case's id; fp_rate = fp_measure.run_bank over every allow event it evaluated, fp_upper_95 its Clopper-Pearson bound (None under 59 reviewed), fp_relevant over its labeled must_pass cases; Python 3.14.3 on Windows

## Result

- p90 of the guard's own time: 0.011 ms (the bar is 50 ms).
- Slowest case: 0.867 ms (`FPB-STOP-074`; no call may pass 250 ms).
- False positives: 0.00 % over 205 allowed events it evaluated (95 % upper bound 1.45 %).
- False positives on its labeled must-pass cases: 0.00 %.
- Bank: caught 5 of 5 must-stop cases; let through 7 of 7 must-pass cases.
- Observed: Checked on the deterministic test bank. 11 Dec: a new test can be born with `skip`; on real writes, 22 of 66 denied ones pass. Fourth round, 11 Dec: on 23,410 real writes, 28 of the 44 denied ones pass (the file already had its `skip`) and 14 are newly denied: 8 compare an old text with the file of today.

## When it retires

An external CI blocks the merge of weakened tests
