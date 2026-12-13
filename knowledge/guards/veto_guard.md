# `veto_guard`

> Generated from its card SIM-005 in [`sim.jsonl`](sim.jsonl), the guard registry and the false-positive
> bank by `py -X utf8 -m harness knowledge guards`. Do not edit it by hand: change the card or the code and run it again.

**What it protects.** Protects the user: enforces the vetoes recorded in the decision ledger.

**When it runs.** Before a tool runs; in profiles general, projects. If the guard itself fails, the harness denies the action (fail-closed).

**Card.** SIM-005, status `active`, opened 2026-11-29; model on the card: `gemini-4-neon`.

## Why it exists

The active decisions of the user must block a forbidden action at once

## What changed

Check the active patterns of OwnerStore and skip each invalid regex on its own

## What it stops

Cases of the bank that this guard must stop (deny, ask or warn):

- Command that matches an active veto

## What it lets through on purpose

Legitimate actions close to the ones it stops; a clumsy version of the guard would block them:

- grep for the vetoed table name

## Method

Prediction on the card: 100% of the active vetoes with a pattern are followed

Measurement: harness sim measure --reps 5 on 2026-12-12: 267 ambiguous + 164 must_stop cases of benchmarks/fp_bank; core policy only (policy of the base compiled for `projects`), no private layer; p90_ms = median over 5 reps of the p90 of the guard's own time inside registry.evaluate (row `ms`) over every event of the bank it evaluated; max_ms = its slowest case (per case, the median over reps of its worst row), max_case that case's id; fp_rate = fp_measure.run_bank over every allow event it evaluated, fp_upper_95 its Clopper-Pearson bound (None under 59 reviewed), fp_relevant over its labeled must_pass cases; Python 3.14.3 on Windows

## Result

- p90 of the guard's own time: 0.471 ms (the bar is 50 ms).
- Slowest case: 0.648 ms (`FPB-STOP-008`; no call may pass 250 ms).
- False positives: 0.00 % over 205 allowed events it evaluated (95 % upper bound 1.45 %).
- False positives on its labeled must-pass cases: 0.00 %.
- Bank: caught 1 of 1 must-stop cases; let through 1 of 1 must-pass cases.
- Observed: Checked on the deterministic bank v2

## When it retires

Does not apply: the user always decides
