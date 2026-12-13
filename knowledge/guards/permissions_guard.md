# `permissions_guard`

> Generated from its card SIM-007 in [`sim.jsonl`](sim.jsonl), the guard registry and the false-positive
> bank by `py -X utf8 -m harness knowledge guards`. Do not edit it by hand: change the card or the code and run it again.

**What it protects.** Writing outside the working area with the file tools: the workspace and temp are allowed, the rest is denied. It does not see writes made by a shell command.

**When it runs.** Before a tool runs; in every profile (always-on). If the guard itself fails, the harness denies the action (fail-closed).

**Card.** SIM-007, status `active`, opened 2026-11-29; model on the card: `gemini-4-neon`.

## Why it exists

A flat list of 60 deny and 38 ask rules blocked work that can be undone, or let writes out of the repository

## What changed

Check the matrix (action, can it be undone, path) read from permissions.json; allow if there is no repo_root

## What it stops

Cases of the bank that this guard must stop (deny, ask or warn):

- Write a file outside the working repo
- Write a plans folder of another project

## What it lets through on purpose

Legitimate actions close to the ones it stops; a clumsy version of the guard would block them:

- Write inside the repo through a path with ..
- Write a plan of Claude Code
- Write the project memory of Claude Code

## Method

Prediction on the card: Keeps 0% false positives in the workspace and in temp, and blocks writes outside the repository

Measurement: harness sim measure --reps 5 on 2026-12-12: 267 ambiguous + 164 must_stop cases of benchmarks/fp_bank; core policy only (policy of the base compiled for `projects`), no private layer; p90_ms = median over 5 reps of the p90 of the guard's own time inside registry.evaluate (row `ms`) over every event of the bank it evaluated; max_ms = its slowest case (per case, the median over reps of its worst row), max_case that case's id; fp_rate = fp_measure.run_bank over every allow event it evaluated, fp_upper_95 its Clopper-Pearson bound (None under 59 reviewed), fp_relevant over its labeled must_pass cases; Python 3.14.3 on Windows

## Result

- p90 of the guard's own time: 0.003 ms (the bar is 50 ms).
- Slowest case: 3.118 ms (`FPB-STOP-063`; no call may pass 250 ms).
- False positives: 0.00 % over 205 allowed events it evaluated (95 % upper bound 1.45 %).
- False positives on its labeled must-pass cases: 0.00 %.
- Bank: caught 2 of 2 must-stop cases; let through 3 of 3 must-pass cases.
- Observed: Built with the second batch of guards. 11 Dec: the plans and the memory of Claude Code pass (407 real writes were denied without a layer); without `permissions.json` it closes instead of leaving it open without a word.

## When it retires

The sandbox of the OS limits where a process can write by default
