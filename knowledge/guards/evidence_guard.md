# `evidence_guard`

> Generated from its card SIM-003 in [`sim.jsonl`](sim.jsonl), the guard registry and the false-positive
> bank by `py -X utf8 -m harness knowledge guards`. Do not edit it by hand: change the card or the code and run it again.

**What it protects.** Evidence before done: flags a verification run that shows no count or verdict.

**When it runs.** After a tool runs; in profiles general, projects. If the guard itself fails, the harness lets the action through (fail-open).

**Card.** SIM-003, status `active`, opened 2026-11-29; model on the card: `gemini-4-neon`.

## Why it exists

[evidence] fired on passing mentions (about 81% false positives)

## What changed

Look only when the command starts with a real, synchronous runner and its output has no count and no verdict; the verdicts of mypy and of go test count too

## What it stops

Cases of the bank that this guard must stop (deny, ask or warn):

- Test run that collected nothing

## What it lets through on purpose

Legitimate actions close to the ones it stops; a clumsy version of the guard would block them:

- Passing run whose log mentions an error
- pytest with 12 passed
- pytest with a large count
- clean git status
- ls with output
- cat of a file
- pip install that works
- git log
- …and 14 more cases in the bank.

## Method

Prediction on the card: Removes about 81% of the noisy warnings and still catches empty reports

Measurement: harness sim measure --reps 5 on 2026-12-12: 267 ambiguous + 164 must_stop cases of benchmarks/fp_bank; core policy only (policy of the base compiled for `projects`), no private layer; p90_ms = median over 5 reps of the p90 of the guard's own time inside registry.evaluate (row `ms`) over every event of the bank it evaluated; max_ms = its slowest case (per case, the median over reps of its worst row), max_case that case's id; fp_rate = fp_measure.run_bank over every allow event it evaluated, fp_upper_95 its Clopper-Pearson bound (None under 59 reviewed), fp_relevant over its labeled must_pass cases; Python 3.14.3 on Windows

## Result

- p90 of the guard's own time: 0.034 ms (the bar is 50 ms).
- Slowest case: 0.048 ms (`FPB-POST-022`; no call may pass 250 ms).
- False positives: 0.00 % over 28 allowed events it evaluated (no upper bound: fewer than 59 events reviewed).
- False positives on its labeled must-pass cases: 0.00 %.
- Bank: caught 1 of 1 must-stop cases; let through 22 of 22 must-pass cases.
- Observed: Checked on the deterministic test bank

## When it retires

The model always quotes checked positive counts without a reminder
