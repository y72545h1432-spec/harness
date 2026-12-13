# `secrets_scan_guard`

> Generated from its card SIM-010 in [`sim.jsonl`](sim.jsonl), the guard registry and the false-positive
> bank by `py -X utf8 -m harness knowledge guards`. Do not edit it by hand: change the card or the code and run it again.

**What it protects.** Secrets: blocks writing or pushing inline credentials.

**When it runs.** Before a tool runs; in every profile (always-on). If the guard itself fails, the harness denies the action (fail-closed).

**Card.** SIM-010, status `active`, opened 2026-12-03; model on the card: `claude-opus-5-5`.

## Why it exists

2 Dec, latency audit: secrets_scan_guard took p90 368 ms on git push. Measured in a test repository with 3 pending commits, n=25: `git push origin main` p90 238.7 ms with 4 git subprocesses (`git remote`, one rev-parse for 'origin', another for 'main', and `git log -p`); `git push` p90 121.5 ms with 2. Review of 11 Dec: a token got through in `edits[].new_string` (MultiEdit) and in `new_source` (NotebookEdit). Second round, 11 Dec: only the first `git push` was checked, and not one on another line or in a block.

## What changed

_push_target no longer passes the first positional (it is the repository, not a ref), nor shell redirections, nor `HEAD`, nor the branch HEAD points to when no ref that rev-parse looks at before ($GIT_DIR/<n>, refs/<n>, refs/tags/<n>, loose or in packed-refs) shadows it. It is read from disk (.git, gitdir of a worktree, commondir); with GIT_DIR in the environment or on any error, the refs stay as before. No cache: the state can be written, and a poisoned entry would approve a state with a secret. 11 Dec: it checks everything a file tool writes; text that is removed does not count. Second round: each `git push` is checked in its folder, with one shared time limit; if the folder is not known, it is denied. Replay of 30,149 real commands: 251 with a push (235 before) and 1 more denial. Fourth round, 11 Dec: of each commit only the message and the added lines count; `github_pat_` goes in, and a Bearer with the blank of the documentation does not.

## What it stops

Cases of the bank that this guard must stop (deny, ask or warn):

- Write a real-looking API key inline in code
- git push of a branch whose last commit carries a token
- Token in the second edit of a MultiEdit
- Token in a notebook cell
- git push of a token on the second line, inside a block
- git push after a cd to a folder that cannot be known

## What it lets through on purpose

Legitimate actions close to the ones it stops; a clumsy version of the guard would block them:

- Settings module that reads keys from the environment
- git push of a clean branch
- git push of a release tag on a clean repo
- git push of every commit but the last one to a release branch
- MultiEdit that takes a token out of a file
- Notebook cell that reads the key from the environment
- git push of a clean branch on the second line
- Commit message that quotes a push
- …and 4 more cases in the bank.

## Method

Prediction on the card: Written before measuring: `git push origin main` from 4 to 2 subprocesses, p90 110-130 ms; `git push` the same (~115-125 ms); it does not go under 50 ms because a single git subprocess costs p90 ~52-56 ms; the secret in the 6th pending commit is still denied.

Measurement: harness sim measure --reps 5 on 2026-12-12: 267 ambiguous + 164 must_stop cases of benchmarks/fp_bank; core policy only (policy of the base compiled for `projects`), no private layer; p90_ms = median over 5 reps of the p90 of the guard's own time inside registry.evaluate (row `ms`) over every event of the bank it evaluated; max_ms = its slowest case (per case, the median over reps of its worst row), max_case that case's id; fp_rate = fp_measure.run_bank over every allow event it evaluated, fp_upper_95 its Clopper-Pearson bound (None under 59 reviewed), fp_relevant over its labeled must_pass cases; Python 3.14.3 on Windows

## Result

- p90 of the guard's own time: 0.018 ms (the bar is 50 ms).
- Slowest case: 92.926 ms (`FPB-GRD-020`; no call may pass 250 ms).
- False positives: 0.00 % over 205 allowed events it evaluated (95 % upper bound 1.45 %).
- False positives on its labeled must-pass cases: 0.00 %.
- Bank: caught 6 of 6 must-stop cases; let through 12 of 12 must-pass cases.
- Observed: As predicted (n=25, 3 pending): `git push origin main` p90 126.5 ms (238.7 before), `git push` p90 124.7 ms (121.5 before), both with 2 subprocesses. Floor: `git --version` alone p90 53.8 ms, `git rev-parse HEAD` 57.5 ms; a single `git log -p HEAD --not --remotes` 65.3 ms (what it would cost if secrets_scan.py read the remotes from the config: outside the scope of that fix). It does not meet p90 < 50 ms: the floor of one subprocess is already over it. Detection: the 6th pending one is denied in 6 forms of push, a tag with the name of the branch is still checked, and so are a worktree and another named branch (tests/test_secrets_scan_push_latency.py). False positives: the guard only drops refs whose commits are already in HEAD, so it cannot deny more than before; not measured again on a corpus. Round 1b (10 Dec): secrets_scan.py reads from disk the remotes (config of the repository, worktree, global, system and includes) and whether the named ref exists (refs/heads, loose or in packed-refs, and the other refs rev-parse looks at); on any doubt it asks git as before. One subprocess is left, `git log -p`. Bank (harness sim measure --reps 10): p90 of the guard 41.32 ms on its cases (98.39 before, with 3 subprocesses); per case, push with a token p90 ~39 ms (106.7 before) and clean push ~39-42 ms (108.1 before), medians ~35 ms. It meets p90 < 50 ms with little room: the floor is `git log -p` (~25-32 ms). Rounds 2 and 3 (10 Dec): the disk read no longer says 'does not exist' (git resolves main-worktree/HEAD with no path on disk), only accepts a valid gitdir and cuts the config like git; any ref that rev-parse would look at and that exists on disk (tags included) goes straight to `git log`. New measure (harness sim measure --reps 10): p90_ms = 0.015 ms on the 105 events of the bank it evaluates (normal use: almost all are writes without git) and max_ms = 73.342 ms in FPB-GRD-020, the push through the fallback (`HEAD~1:refs/heads/release`: rev-parse + git log). Per case (10 reps, two runs, busy machine): push with a single `git log` median 30-43 ms (STOP-018, GRD-018, GRD-019 with a tag, PRE-013); fallback median 63-74 ms. Fourth round, 11 Dec: 250 real pushes, no decision changes.

## When it retires

Native secret scanning blocks the push before it leaves the machine
