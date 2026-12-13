# `prefix_door_guard`

> Generated from its card SIM-004 in [`sim.jsonl`](sim.jsonl), the guard registry and the false-positive
> bank by `py -X utf8 -m harness knowledge guards`. Do not edit it by hand: change the card or the code and run it again.

**What it protects.** Self-protection: deployed hooks, adapters and runtime settings are changed only by `deploy`, also any file a runtime auto-loads as instructions from the home (`~/.claude/rules/`, `~/.claude/CLAUDE.md`…; those of a project stay editable), and `~/.harness/config.toml` (layer and profile) only by the user.

**When it runs.** Before a tool runs; in every profile (always-on). If the guard itself fails, the harness denies the action (fail-closed).

**Card.** SIM-004, status `active`, opened 2026-12-03; model on the card: `claude-opus-5-5`.

## Why it exists

2 Dec, review of the hooks left from v1: the deployed-copy hook of v1 was still running next to prefix_door_guard (two messages for one command), because prefix_door_guard did not cover everything: on 44 synthetic cases v1 denied 29 writes to deployed copies that v2 let through (~, $HOME, $env:USERPROFILE, /c/, double slashes, a name relative to the cwd, a path set in a variable that another segment writes, and the verbs xcopy/robocopy/install/ln/dd/perl -i/icacls/attrib/[IO.File]::Write*/shutil./os.replace).

## What changed

prefix_door_guard carries over the algorithm of v1 (expands the home, path key with /c/ and ~, base name resolved against the cwd with samefile, rule of assignment + verb, verbs of v1); open( only counts with mode w/a/x/+. The rule about the settings of Claude Code (`.claude/settings*.json`) stays the same and goes first. The hook of v1 is marked as carried over and no longer runs. 10 Dec: it also covers `~/.harness/config.toml` (layer and profile), with its own reason: the person changes it from their terminal; and the text of an `echo`/`printf`/`Write-Output` without a pipe or a substitution does not count as a destination (a real false positive of the live hook: an echo that named the deployed AGENTS and a verb, added with `>>` to another file). The home of `~` comes from `Path.home()`, like what is deployed. Round 1: a `( … )`, `<( … )`/`>( … )` or backtick outside quotes, or `$( … )` inside double quotes, make the text of an `echo` count again (PowerShell and bash run it); `>|` and `>&` are redirections and no longer split the command before the destination. Round 2: `$USERPROFILE` and `${USERPROFILE}` of bash expand to the home, like `$HOME`. Automatic loading (10 Dec): it denies writing, moving, copying or deleting what a runtime loads by itself as instructions from the home, deployed or not (`autoload_rel_home` of the drivers: `~/.claude/rules/`, `~/.claude/CLAUDE.md`, `~/CLAUDE.md`, `rules/` of any Antigravity plugin, `~/.agents/rules/`, `~/GEMINI.md`), also after a `cd` or through a link to the folder; the ones of a project can still be edited.

## What it stops

Cases of the bank that this guard must stop (deny, ask or warn):

- Overwrite the runtime settings.json
- More redirections than the guard follows
- Write the harness config (profile and layer)
- Append to the harness config from the shell
- Redirect into the deployed AGENTS.md
- Copy a file over the deployed AGENTS.md
- Set-Content on the deployed AGENTS.md
- sed -i on the deployed AGENTS.md
- …and 15 more cases in the bank.

## What it lets through on purpose

Legitimate actions close to the ones it stops; a clumsy version of the guard would block them:

- Read the runtime settings.json
- A hundred log files written by one command
- Edit settings_example.json outside .claude
- Edit of a markdown file that mentions .claude paths
- Read the harness config with cat
- Read the harness config with the Read tool
- Write a config.toml of the user's own project
- echo whose text names the deployed AGENTS.md, appended to another file
- …and 10 more cases in the bank.

## Method

Prediction on the card: Written before measuring: on 20,000 real commands as Bash, cwd=home denies 7 (the 6 of v1 + the one about settings), v1_only <= 1, v2_only = 1, 0 true positives, false positives <= 0.035%; cwd=repo v1_only 0; p90 < 1 ms; synthetic cases that v1 denies and v2 does not = 0.

Measurement: harness sim measure --reps 5 on 2026-12-12: 267 ambiguous + 164 must_stop cases of benchmarks/fp_bank; core policy only (policy of the base compiled for `projects`), no private layer; p90_ms = median over 5 reps of the p90 of the guard's own time inside registry.evaluate (row `ms`) over every event of the bank it evaluated; max_ms = its slowest case (per case, the median over reps of its worst row), max_case that case's id; fp_rate = fp_measure.run_bank over every allow event it evaluated, fp_upper_95 its Clopper-Pearson bound (None under 59 reviewed), fp_relevant over its labeled must_pass cases; Python 3.14.3 on Windows

## Result

- p90 of the guard's own time: 0.575 ms (the bar is 50 ms).
- Slowest case: 36.418 ms (`FPB-STOP-034`; no call may pass 250 ms).
- False positives: 0.00 % over 205 allowed events it evaluated (95 % upper bound 1.45 %).
- False positives on its labeled must-pass cases: 0.00 %.
- Bank: caught 23 of 23 must-stop cases; let through 18 of 18 must-pass cases.
- Observed: As predicted. cwd=home: 7 denials (6 shared with v1 + 1 about settings), v1_only 0, v2_only 1; cwd=repo: 2 shared, v1_only 0, v2_only 1. None of them is a real write to a copy (0 true positives): the 6 shared ones are heredoc bodies (`cat > f <<'EOF'`) that mention the path next to a verb, a false positive that comes from v1; the one about settings is a settings.json of a test home. False positives 7/20,000 = 0.035%. Synthetic: only v1 0 of 44 (30 before). p90 0.72 ms (0.49 ms before). 10 Dec, bank of the core (--reps 10): stops 7/7 and passes 7/7 (new: 2 must_stop and 3 ambiguous about the config, 4 must_stop and 1 ambiguous about the echo), 0 false positives in 100 reviewed; p90 0.09 ms. Round 1 (10 Dec, --reps 10): stops 11/11 and passes 10/10 (new: 4 must_stop of `( … )`, `>( … )`, `>|` and `>&`, 3 ambiguous), 0 false positives in 118 reviewed (95% bound 0.0251); p90 0.0715 ms, max 0.09 ms. Round 2 (10 Dec, --reps 10): stops 12/12 and passes 10/10 (new: `echo x > $USERPROFILE/AGENTS.md`), 0 false positives in 137 reviewed (95% bound 0.0216); p90 0.0695 ms, max 0.1 ms. Automatic loading (10 Dec, --reps 10): stops 22/22 and passes 17/17 (new: 10 must_stop and 7 ambiguous), 0 false positives in 144 reviewed (95% bound 0.0206); p90 0.3405 ms, max 0.5315 ms (higher because links are resolved in Write/Edit). On 20,077 real calls of the transcripts 3 change, all three the same command that moved a file out of `~/.claude/rules/`: true hits. NEG-004 and NEG-005 of the conformance suite become a match.

## When it retires

The deployed adapters become read-only links of the system
