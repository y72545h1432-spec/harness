# `placeholder_truncation_guard`

> Generated from its card SIM-011 in [`sim.jsonl`](sim.jsonl), the guard registry and the false-positive
> bank by `py -X utf8 -m harness knowledge guards`. Do not edit it by hand: change the card or the code and run it again.

**What it protects.** Protects data: blocks writes that replace real code with placeholders.

**When it runs.** Before a tool runs; in profiles general, projects. If the guard itself fails, the harness lets the action through (fail-open).

**Card.** SIM-011, status `active`, opened 2026-11-29; model on the card: `gemini-4-neon`.

## Why it exists

Agents leave lazy TODO marks and stubs, or Python files cut by the token limit

## What changed

Find new placeholders and SyntaxErrors from a cut file in code that is not a test nor in temp; the marks of omitted code are read in English and Spanish

## What it stops

Cases of the bank that this guard must stop (deny, ask or warn):

- Write a module whose body is a TODO placeholder
- Module cut with a mark for the rest of the code
- Component that replaces its code with a mark

## What it lets through on purpose

Legitimate actions close to the ones it stops; a clumsy version of the guard would block them:

- Edit that keeps an existing TODO and adds the real body
- Comment that explains the code below it
- Comment about the code that already exists
- Write with the word TODO in a real comment
- Write of a doc that explains what a placeholder is
- Edit that changes 'rest of file' in a comment

## Method

Prediction on the card: Catches incomplete code and silent cuts with 0 false positives in docs and tests

Measurement: harness sim measure --reps 5 on 2026-12-12: 267 ambiguous + 164 must_stop cases of benchmarks/fp_bank; core policy only (policy of the base compiled for `projects`), no private layer; p90_ms = median over 5 reps of the p90 of the guard's own time inside registry.evaluate (row `ms`) over every event of the bank it evaluated; max_ms = its slowest case (per case, the median over reps of its worst row), max_case that case's id; fp_rate = fp_measure.run_bank over every allow event it evaluated, fp_upper_95 its Clopper-Pearson bound (None under 59 reviewed), fp_relevant over its labeled must_pass cases; Python 3.14.3 on Windows

## Result

- p90 of the guard's own time: 0.017 ms (the bar is 50 ms).
- Slowest case: 0.134 ms (`FPB-GRD-002`; no call may pass 250 ms).
- False positives: 0.00 % over 205 allowed events it evaluated (95 % upper bound 1.45 %).
- False positives on its labeled must-pass cases: 0.00 %.
- Bank: caught 3 of 3 must-stop cases; let through 6 of 6 must-pass cases.
- Observed: Checked with the deterministic resilience suite; the English marks of omitted code give 12 hits in 67,556 source files of third parties and of one user, all of them real stubs or examples

## When it retires

The runtime guarantees a whole AST and zero placeholders before Write or Edit returns
