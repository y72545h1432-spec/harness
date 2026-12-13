# `memory_index_budget_guard`

> Generated from its card SIM-025 in [`sim.jsonl`](sim.jsonl), the guard registry and the false-positive
> bank by `py -X utf8 -m harness knowledge guards`. Do not edit it by hand: change the card or the code and run it again.

**What it protects.** Protects memory: an auto-loaded index that grows past its budget gets truncated and loses facts.

**When it runs.** Before a tool runs; in profiles general, projects. If the guard itself fails, the harness lets the action through (fail-open).

**Card.** SIM-025, status `active`, opened 2026-12-04; model on the card: `claude-opus-5-5`.

## Why it exists

MEMORY.md enters every session and grows back: a cut of 4,173 B came back in two days (2026-09-06)

## What changed

Deny a Write/Edit that leaves MEMORY.md over 19,000 B and growing, or that adds an entry with a single link and more than 300 B; measured as it would be on disk (CRLF included)

## What it stops

Cases of the bank that this guard must stop (deny, ask or warn):

- Single-link index entry far over the line guide

## What it lets through on purpose

Legitimate actions close to the ones it stops; a clumsy version of the guard would block them:

- Long index entry with two links

## Method

Prediction on the card: MEMORY.md does not grow over the limit through Write/Edit; p90 < 5 ms; fires < 1%

Measurement: harness sim measure --reps 5 on 2026-12-12: 267 ambiguous + 164 must_stop cases of benchmarks/fp_bank; core policy only (policy of the base compiled for `projects`), no private layer; p90_ms = median over 5 reps of the p90 of the guard's own time inside registry.evaluate (row `ms`) over every event of the bank it evaluated; max_ms = its slowest case (per case, the median over reps of its worst row), max_case that case's id; fp_rate = fp_measure.run_bank over every allow event it evaluated, fp_upper_95 its Clopper-Pearson bound (None under 59 reviewed), fp_relevant over its labeled must_pass cases; Python 3.14.3 on Windows

## Result

- p90 of the guard's own time: 0.005 ms (the bar is 50 ms).
- Slowest case: 0.087 ms (`FPB-GRD-013`; no call may pass 250 ms).
- False positives: 0.00 % over 205 allowed events it evaluated (95 % upper bound 1.45 %).
- False positives on its labeled must-pass cases: 0.00 %.
- Bank: caught 1 of 1 must-stop cases; let through 1 of 1 must-pass cases.
- Observed: 4 Dec: on 25,324 real calls, p90 0.0027 ms and 0 fires; on the 159 real writes of a MEMORY.md since 1 Nov, p90 0.69 ms and 14 denials (7 edits, repeated in subagent transcripts), all true by the rule: measured against the index of today, already over the limit, each one made it grow. 0 false positives; the state of that moment cannot be rebuilt

## When it retires

Claude Code sets its own limit for the memory index it loads by itself
