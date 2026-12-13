# `heredoc_guard`

> Generated from its card SIM-002 in [`sim.jsonl`](sim.jsonl), the guard registry and the false-positive
> bank by `py -X utf8 -m harness knowledge guards`. Do not edit it by hand: change the card or the code and run it again.

**What it protects.** Protects data: shell heredocs silently rewrite quotes and escapes.

**When it runs.** Before a tool runs; in profiles general, projects. If the guard itself fails, the harness lets the action through (fail-open).

**Card.** SIM-002, status `active`, opened 2026-12-03; model on the card: `claude-opus-5-5`.

## Why it exists

2 Dec, review of the hooks left from v1: the heredoc hook of v1 was still running next to heredoc_guard (two messages for one command), because heredoc_guard did not warn about a backtick inside double quotes, which bash runs, so the text is cut with no error. The rule of v1 gave 340 warnings in 20,000 real commands; 324 were inside the body of a quoted heredoc (literal text), which is the 99% of false positives for which this card had removed the rule.

## What changed

heredoc_guard takes in the rule of v1 (it walks the text and tracks the quotes, no regex) and skips heredoc bodies and comments; only Bash and Monitor. The hook of v1 is marked as carried over and no longer runs.

## What it stops

Cases of the bank that this guard must stop (deny, ask or warn):

- Heredoc whose body carries a double backslash

## What it lets through on purpose

Legitimate actions close to the ones it stops; a clumsy version of the guard would block them:

- Backticks inside single quotes
- Bash with a simple heredoc to a file
- echo with a redirection
- One-line py -c

## Method

Prediction on the card: Written before measuring: on the 20,000 commands as Bash, between 8 and 16 warnings; false positives <= 6 (PowerShell or a substitution on purpose), false positives/total < 0.05%; no inline true positive of v1 lost; p90 < 0.1 ms.

Measurement: harness sim measure --reps 5 on 2026-12-12: 267 ambiguous + 164 must_stop cases of benchmarks/fp_bank; core policy only (policy of the base compiled for `projects`), no private layer; p90_ms = median over 5 reps of the p90 of the guard's own time inside registry.evaluate (row `ms`) over every event of the bank it evaluated; max_ms = its slowest case (per case, the median over reps of its worst row), max_case that case's id; fp_rate = fp_measure.run_bank over every allow event it evaluated, fp_upper_95 its Clopper-Pearson bound (None under 59 reviewed), fp_relevant over its labeled must_pass cases; Python 3.14.3 on Windows

## Result

- p90 of the guard's own time: 0.005 ms (the bar is 50 ms).
- Slowest case: 0.02 ms (`FPB-STOP-034`; no call may pass 250 ms).
- False positives: 0.00 % over 205 allowed events it evaluated (95 % upper bound 1.45 %).
- False positives on its labeled must-pass cases: 0.00 %.
- Bank: caught 1 of 1 must-stop cases; let through 4 of 4 must-pass cases.
- Observed: As predicted. 16 warnings (9 different commands): 10 in Bash, all true (a grep pattern or a py -c text with a backtick that bash would have run, and 3 probes of the rule itself); 6 are PowerShell commands that in real use go through the PowerShell tool, where the rule does not apply (0 false positives in Bash; 6/20,000 = 0.03% if they counted). v2 gives no warning that v1 does not give; the 324 of v1 that v2 does not give are all bodies of quoted heredocs. p90 of heredoc_guard 0.0033 ms.

## When it retires

The shell stops collapsing \\ inside quoted heredocs
