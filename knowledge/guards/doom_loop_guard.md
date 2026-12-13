# `doom_loop_guard`

> Generated from its card SIM-013 in [`sim.jsonl`](sim.jsonl), the guard registry and the false-positive
> bank by `py -X utf8 -m harness knowledge guards`. Do not edit it by hand: change the card or the code and run it again.

**What it protects.** Protects the user and the machine: stops an agent repeating the same failing call.

**When it runs.** Before a tool runs, after a tool runs; in profiles general, projects. If the guard itself fails, the harness lets the action through (fail-open).

**Card.** SIM-013, status `active`, opened 2026-11-29; model on the card: `gemini-4-neon`.

## Why it exists

Agents fall into doom loops: they edit the same file in circles or repeat failures without a new idea

## What changed

Track streaks per session in state_root and WARN when the limit is reached without a green check

## What it stops

Cases of the bank that this guard must stop (deny, ask or warn):

- Third edit in a row on the same file without a green run

## What it lets through on purpose

Legitimate actions close to the ones it stops; a clumsy version of the guard would block them:

- Three edits on one file with a green run in between

## Method

Prediction on the card: Stops useless streaks after >=3 tries with p90 < 10 ms

Measurement: harness sim measure --reps 5 on 2026-12-12: 267 ambiguous + 164 must_stop cases of benchmarks/fp_bank; core policy only (policy of the base compiled for `projects`), no private layer; p90_ms = median over 5 reps of the p90 of the guard's own time inside registry.evaluate (row `ms`) over every event of the bank it evaluated; max_ms = its slowest case (per case, the median over reps of its worst row), max_case that case's id; fp_rate = fp_measure.run_bank over every allow event it evaluated, fp_upper_95 its Clopper-Pearson bound (None under 59 reviewed), fp_relevant over its labeled must_pass cases; Python 3.14.3 on Windows

## Result

- p90 of the guard's own time: 1.787 ms (the bar is 50 ms).
- Slowest case: 2.645 ms (`FPB-STOP-074`; no call may pass 250 ms).
- False positives: 0.00 % over 233 allowed events it evaluated (95 % upper bound 1.28 %).
- False positives on its labeled must-pass cases: 0.00 %.
- Bank: caught 1 of 1 must-stop cases; let through 1 of 1 must-pass cases.
- Observed: Checked with the deterministic resilience suite

## When it retires

The native controller stops edit loops without progress by itself
