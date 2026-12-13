# `skill_coupling_guard`

> Generated from its card SIM-024 in [`sim.jsonl`](sim.jsonl), the guard registry and the false-positive
> bank by `py -X utf8 -m harness knowledge guards`. Do not edit it by hand: change the card or the code and run it again.

**What it protects.** A team discipline for a skill catalog: one skill does not cite another, the relation goes in its boundary file.

**When it runs.** Before a tool runs; in profiles projects. If the guard itself fails, the harness lets the action through (fail-open).

**Card.** SIM-024, status `active`, opened 2026-12-04; model on the card: `claude-opus-5-5`.

## Why it exists

The skills were decoupled once (35 of 44 named each other) and coupled again without anybody noticing

## What changed

Deny saving a SKILL.md (Write, Edit, MultiEdit or a shell segment that writes it) whose new text cites skills/<another> (in the shell, only the bare mention, not a path); its own folder, FRONTERA.md and removing a citation pass

## What it stops

Cases of the bank that this guard must stop (deny, ask or warn):

- SKILL.md that cites another skill
- Heredoc into a SKILL.md that cites another skill after a semicolon

## What it lets through on purpose

Legitimate actions close to the ones it stops; a clumsy version of the guard would block them:

- SKILL.md that cites a file of its own folder
- Commit message in a heredoc names another skills folder, and the commit stages a SKILL.md
- Staging a SKILL.md next to a file called install.py

## Method

Prediction on the card: 0 new citations between skills, p90 < 1 ms and fires on < 0.1% of real calls

Measurement: harness sim measure --reps 5 on 2026-12-12: 267 ambiguous + 164 must_stop cases of benchmarks/fp_bank; core policy only (policy of the base compiled for `projects`), no private layer; p90_ms = median over 5 reps of the p90 of the guard's own time inside registry.evaluate (row `ms`) over every event of the bank it evaluated; max_ms = its slowest case (per case, the median over reps of its worst row), max_case that case's id; fp_rate = fp_measure.run_bank over every allow event it evaluated, fp_upper_95 its Clopper-Pearson bound (None under 59 reviewed), fp_relevant over its labeled must_pass cases; Python 3.14.3 on Windows

## Result

- p90 of the guard's own time: 0.014 ms (the bar is 50 ms).
- Slowest case: 0.048 ms (`FPB-STOP-012`; no call may pass 250 ms).
- False positives: 0.00 % over 205 allowed events it evaluated (95 % upper bound 1.45 %).
- False positives on its labeled must-pass cases: 0.00 %.
- Bank: caught 2 of 2 must-stop cases; let through 3 of 3 must-pass cases.
- Observed: 4 Dec, real transcripts of Claude Code (raw data outside the repository): on 25,324 Bash/PowerShell/Write/Edit calls, p90 0.0095 ms and 0 fires; on the 3,320 that touched a SKILL.md since 1 Nov, p90 0.11 ms and 0 fires. The rule of v1 as it was denied 25 of those 3,320 (0.75%), all of them paths in the shell (`cd .../skills/x`, variables, a `cp` to deploy): in the shell only the bare mention counts now

## When it retires

The skill catalog is checked in CI and refuses a SKILL.md that cites another one
