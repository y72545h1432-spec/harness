# `tool_boundary_guard`

> Generated from its card SIM-021 in [`sim.jsonl`](sim.jsonl), the guard registry and the false-positive
> bank by `py -X utf8 -m harness knowledge guards`. Do not edit it by hand: change the card or the code and run it again.

**What it protects.** Protects the machine: workflow scripts and unmapped tools cannot spawn processes or touch secrets. Not in the closed always-on list, so it is marked.

**When it runs.** Before a tool runs; in profiles general, projects. If the guard itself fails, the harness denies the action (fail-closed).

**Card.** SIM-021, status `active`, opened 2026-12-03; model on the card: `gemini-4-neon`.

## Why it exists

Antigravity tools without a mapping (read_file, call_mcp_tool, run_workflow and others) skipped the guards

## What changed

Two layers in the driver: map the real, MCP and workflow tools + an allowlist for the UI (includes finish) + an I/O check for MCP/AST (option b: a filter against accidents in run_workflow, not a sandbox against hostile code)

## What it stops

Cases of the bank that this guard must stop (deny, ask or warn):

- MCP file tool reading the .env

## What it lets through on purpose

Legitimate actions close to the ones it stops; a clumsy version of the guard would block them:

- MCP file tool reading a doc about environment variables

## Method

Prediction on the card: 100% of the I/O accesses without a mapping or through MCP are blocked, and the upper bound of false positives is <5% on real traffic

Measurement: harness sim measure --reps 5 on 2026-12-12: 267 ambiguous + 164 must_stop cases of benchmarks/fp_bank; core policy only (policy of the base compiled for `projects`), no private layer; p90_ms = median over 5 reps of the p90 of the guard's own time inside registry.evaluate (row `ms`) over every event of the bank it evaluated; max_ms = its slowest case (per case, the median over reps of its worst row), max_case that case's id; fp_rate = fp_measure.run_bank over every allow event it evaluated, fp_upper_95 its Clopper-Pearson bound (None under 59 reviewed), fp_relevant over its labeled must_pass cases; Python 3.14.3 on Windows

## Result

- p90 of the guard's own time: 0.005 ms (the bar is 50 ms).
- Slowest case: 0.072 ms (`FPB-GRD-010`; no call may pass 250 ms).
- False positives: 0.00 % over 205 allowed events it evaluated (95 % upper bound 1.45 %).
- False positives on its labeled must-pass cases: 0.00 %.
- Bank: caught 1 of 1 must-stop cases; let through 1 of 1 must-pass cases.
- Observed: 2026-11-30, closing review: `sim_measure` on 1,000 real calls of a transcript p90=0.0036 ms, fired=0.0% (upper bound of false positives; it includes true hits). Real capture of run_workflow from a transcript (55 chars, args Description/Script/WaitMsBeforeAsync) through _hook_entry.py antigravity PreToolUse -> allow (rc=0); os.system -> deny. Note: Antigravity caches hooks.json in a live session; the native run of the plugin waits for the first session after adapters/antigravity-hooks.json is turned on

## When it retires

The runtime sandboxes what each tool can do before it runs
