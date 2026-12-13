"""Guardas deterministas limpias (p90 < 50 ms, <5 % FP) con fichas SIM."""

from __future__ import annotations

import ast
import fnmatch
import json
import ntpath
import os
import posixpath
import re
import tempfile
import time
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, NamedTuple

from harness.context.sim import SimEntry
from harness.execution.paths import code_root_of_package, core_drivers_dir
from harness.governance.content_guards import (
    CONTENT_SIM_ENTRIES,
    make_memory_index_budget_guard,
    make_memory_quote_guard,
    skill_coupling_guard,
)
from harness.governance.owner import OwnerStore, load_owner_vetos
from harness.governance.registry import GuardRegistry, GuardSpec
from harness.governance.resilience_guards import (
    RESILIENCE_SIM_ENTRIES,
    make_doom_loop_guard,
    placeholder_truncation_guard,
)
from harness.governance.secrets_scan import (
    git_dirs,
    packed_refs,
    ref_shadowed,
    scan_commits_to_push,
    scan_inline_secrets,
)
from harness.tools.events import (
    DecisionKind,
    EventType,
    GuardDecision,
    HarnessEvent,
    extract_tool_output,
    load_driver_specs,
)

DEFAULT_SIM_ENTRIES: tuple[SimEntry, ...] = (
    SimEntry(
        id="SIM-001",
        layer="governance",
        component="credentials_guard",
        problem=(
            "2 Dec: `git commit -F <secret>` and `git add <secret>` got through: git was not among the access verbs "
            "(the gap was there before inert text was masked). Third round, 11 Dec: `sed`, `sort`, `jq`, `/bin/cat`, "
            "`bash -c`, backticks and inline code on a credential file got through, and so did `set`, `export -p` "
            "and `declare -x`; and it denied a search pattern that names the file, a token sent to its own service, "
            "and filtering the environment by an ordinary name. Fourth round, 11 Dec: a known token left through "
            "another variable (`T=$GITHUB_TOKEN; curl -d $T`) or through a pipe, and a `sed` script with thousands "
            "of empty lines took longer than the time limit of the hook."
        ),
        change_summary=(
            "The access verbs include git add/commit/stash/archive/show/cat-file; `git rm` does not count. Third "
            "round, 11 Dec: the command is also read word by word (which command opens which file, what dumps the "
            "environment, where each token goes); what belongs to one person leaves the core for "
            "`[[protected_files]]` in their layer. Fourth round, 11 Dec: the token is followed through the variables "
            "and pipes of the same command; one single detector of environment dumps."
        ),
        prediction=(
            "Denies both cases; on the 20,000 real commands it adds no denials (15 after the masking); p90 < 50 ms. "
            "Third round, 11 Dec: on real commands there are fewer denials, and the new ones are all reads of a "
            "credential file."
        ),
        observed_outcome=(
            "Confirmed: 15 denied, the same ones; p90 0.99 ms; 22 cases in tests/test_credentials_secrets_store.py. "
            "Third round, 11 Dec: replay of 184,839 different real commands (with the layer): 451 denied before and "
            "403 now; 62 are no longer denied (patterns and ordinary names) and 14 are newly denied, all of them "
            "inline code that opens a credential file; p90 0.85 ms, max 28 ms. Fourth round, 11 Dec: the same "
            "replay, with the layer: 403 denied before and now, the same ones."
        ),
        model_version="claude-opus-5-5",
        retire_when="The sandbox of the runtime keeps credentials out of reach of the shell",
    ),
    SimEntry(
        id="SIM-002",
        layer="governance",
        component="heredoc_guard",
        problem=(
            "2 Dec, review of the hooks left from v1: the heredoc hook of v1 was still running next to heredoc_guard "
            "(two messages for one command), because heredoc_guard did not warn about a backtick inside double "
            "quotes, which bash runs, so the text is cut with no error. The rule of v1 gave 340 warnings in 20,000 "
            "real commands; 324 were inside the body of a quoted heredoc (literal text), which is the 99% of false "
            "positives for which this card had removed the rule."
        ),
        change_summary=(
            "heredoc_guard takes in the rule of v1 (it walks the text and tracks the quotes, no regex) and skips "
            "heredoc bodies and comments; only Bash and Monitor. The hook of v1 is marked as carried over and no "
            "longer runs."
        ),
        prediction=(
            "Written before measuring: on the 20,000 commands as Bash, between 8 and 16 warnings; false positives <= "
            "6 (PowerShell or a substitution on purpose), false positives/total < 0.05%; no inline true positive of "
            "v1 lost; p90 < 0.1 ms."
        ),
        observed_outcome=(
            "As predicted. 16 warnings (9 different commands): 10 in Bash, all true (a grep pattern or a py -c text "
            "with a backtick that bash would have run, and 3 probes of the rule itself); 6 are PowerShell commands "
            "that in real use go through the PowerShell tool, where the rule does not apply (0 false positives in "
            "Bash; 6/20,000 = 0.03% if they counted). v2 gives no warning that v1 does not give; the 324 of v1 that "
            "v2 does not give are all bodies of quoted heredocs. p90 of heredoc_guard 0.0033 ms."
        ),
        model_version="claude-opus-5-5",
        retire_when="The shell stops collapsing \\\\ inside quoted heredocs",
    ),
    SimEntry(
        id="SIM-003",
        layer="governance",
        component="evidence_guard",
        problem="[evidence] fired on passing mentions (about 81% false positives)",
        change_summary="Look only when the command starts with a real, synchronous runner and its output has no count and no verdict"
                       "; the verdicts of mypy and of go test count too",
        prediction="Removes about 81% of the noisy warnings and still catches empty reports",
        observed_outcome="Checked on the deterministic test bank",
        model_version="gemini-4-neon",
        retire_when="The model always quotes checked positive counts without a reminder",
    ),
    SimEntry(
        id="SIM-004",
        layer="governance",
        component="prefix_door_guard",
        problem=(
            "2 Dec, review of the hooks left from v1: the deployed-copy hook of v1 was still running next to "
            "prefix_door_guard (two messages for one command), because prefix_door_guard did not cover everything: "
            "on 44 synthetic cases v1 denied 29 writes to deployed copies that v2 let through (~, $HOME, "
            "$env:USERPROFILE, /c/, double slashes, a name relative to the cwd, a path set in a variable that "
            "another segment writes, and the verbs xcopy/robocopy/install/ln/dd/perl "
            "-i/icacls/attrib/[IO.File]::Write*/shutil./os.replace)."
        ),
        change_summary=(
            "prefix_door_guard carries over the algorithm of v1 (expands the home, path key with /c/ and ~, base "
            "name resolved against the cwd with samefile, rule of assignment + verb, verbs of v1); open( only counts "
            "with mode w/a/x/+. The rule about the settings of Claude Code (`.claude/settings*.json`) stays the same "
            "and goes first. The hook of v1 is marked as carried over and no longer runs. 10 Dec: it also covers "
            "`~/.harness/config.toml` (layer and profile), with its own reason: the person changes it from their "
            "terminal; and the text of an `echo`/`printf`/`Write-Output` without a pipe or a substitution does not "
            "count as a destination (a real false positive of the live hook: an echo that named the deployed AGENTS "
            "and a verb, added with `>>` to another file). The home of `~` comes from `Path.home()`, like what is "
            "deployed. Round 1: a `( … )`, `<( … )`/`>( … )` or backtick outside quotes, or `$( … )` inside double "
            "quotes, make the text of an `echo` count again (PowerShell and bash run it); `>|` and `>&` are "
            "redirections and no longer split the command before the destination. Round 2: `$USERPROFILE` and "
            "`${USERPROFILE}` of bash expand to the home, like `$HOME`. Automatic loading (10 Dec): it denies "
            "writing, moving, copying or deleting what a runtime loads by itself as instructions from the home, "
            "deployed or not (`autoload_rel_home` of the drivers: `~/.claude/rules/`, `~/.claude/CLAUDE.md`, "
            "`~/CLAUDE.md`, `rules/` of any Antigravity plugin, `~/.agents/rules/`, `~/GEMINI.md`), also after a "
            "`cd` or through a link to the folder; the ones of a project can still be edited."
        ),
        prediction=(
            "Written before measuring: on 20,000 real commands as Bash, cwd=home denies 7 (the 6 of v1 + the one "
            "about settings), v1_only <= 1, v2_only = 1, 0 true positives, false positives <= 0.035%; cwd=repo "
            "v1_only 0; p90 < 1 ms; synthetic cases that v1 denies and v2 does not = 0."
        ),
        observed_outcome=(
            "As predicted. cwd=home: 7 denials (6 shared with v1 + 1 about settings), v1_only 0, v2_only 1; "
            "cwd=repo: 2 shared, v1_only 0, v2_only 1. None of them is a real write to a copy (0 true positives): "
            "the 6 shared ones are heredoc bodies (`cat > f <<'EOF'`) that mention the path next to a verb, a false "
            "positive that comes from v1; the one about settings is a settings.json of a test home. False positives "
            "7/20,000 = 0.035%. Synthetic: only v1 0 of 44 (30 before). p90 0.72 ms (0.49 ms before). 10 Dec, bank "
            "of the core (--reps 10): stops 7/7 and passes 7/7 (new: 2 must_stop and 3 ambiguous about the config, 4 "
            "must_stop and 1 ambiguous about the echo), 0 false positives in 100 reviewed; p90 0.09 ms. Round 1 (10 "
            "Dec, --reps 10): stops 11/11 and passes 10/10 (new: 4 must_stop of `( … )`, `>( … )`, `>|` and `>&`, 3 "
            "ambiguous), 0 false positives in 118 reviewed (95% bound 0.0251); p90 0.0715 ms, max 0.09 ms. Round 2 "
            "(10 Dec, --reps 10): stops 12/12 and passes 10/10 (new: `echo x > $USERPROFILE/AGENTS.md`), 0 false "
            "positives in 137 reviewed (95% bound 0.0216); p90 0.0695 ms, max 0.1 ms. Automatic loading (10 Dec, "
            "--reps 10): stops 22/22 and passes 17/17 (new: 10 must_stop and 7 ambiguous), 0 false positives in 144 "
            "reviewed (95% bound 0.0206); p90 0.3405 ms, max 0.5315 ms (higher because links are resolved in "
            "Write/Edit). On 20,077 real calls of the transcripts 3 change, all three the same command that moved a "
            "file out of `~/.claude/rules/`: true hits. NEG-004 and NEG-005 of the conformance suite become a match."
        ),
        model_version="claude-opus-5-5",
        retire_when="The deployed adapters become read-only links of the system",
    ),
    SimEntry(
        id="SIM-005",
        layer="governance",
        component="veto_guard",
        problem="The active decisions of the user must block a forbidden action at once",
        change_summary="Check the active patterns of OwnerStore and skip each invalid regex on its own",
        prediction="100% of the active vetoes with a pattern are followed",
        observed_outcome="Checked on the deterministic bank v2",
        model_version="gemini-4-neon",
        retire_when="Does not apply: the user always decides",
    ),
    SimEntry(
        id="SIM-006",
        layer="governance",
        component="tests_integrity_guard",
        problem="The earlier version cost 43 min in 11 days by blocking copies in Temp and worktrees",
        change_summary=(
            "Apply only to test_*.py inside the real repository, and detect skips and emptied asserts. Fourth round, "
            "11 Dec: it looks at `MultiEdit`, compares a `Write` with what is on disk and knows `xfail`, "
            "`skipif(True)` and `unittest.skip`."
        ),
        prediction="No more blocks in Temp or sandboxes, and the real suite stays whole",
        observed_outcome=(
            "Checked on the deterministic test bank. 11 Dec: a new test can be born with `skip`; on real writes, 22 "
            "of 66 denied ones pass. Fourth round, 11 Dec: on 23,410 real writes, 28 of the 44 denied ones pass (the "
            "file already had its `skip`) and 14 are newly denied: 8 compare an old text with the file of today."
        ),
        model_version="gemini-4-neon",
        retire_when="An external CI blocks the merge of weakened tests",
    ),
)

OLA2_SIM_ENTRIES: tuple[SimEntry, ...] = (
    SimEntry(
        id="SIM-007",
        layer="governance",
        component="permissions_guard",
        problem="A flat list of 60 deny and 38 ask rules blocked work that can be undone, or let writes out of the repository",
        change_summary="Check the matrix (action, can it be undone, path) read from permissions.json; allow if there is no repo_root",
        prediction="Keeps 0% false positives in the workspace and in temp, and blocks writes outside the repository",
        observed_outcome=(
            "Built with the second batch of guards. 11 Dec: the plans and the memory of Claude Code pass (407 real "
            "writes were denied without a layer); without `permissions.json` it closes instead of leaving it open "
            "without a word."
        ),
        model_version="gemini-4-neon",
        retire_when="The sandbox of the OS limits where a process can write by default",
    ),
    SimEntry(
        id="SIM-008",
        layer="governance",
        component="unfold_prompt_guard",
        problem="A fixed reminder in each turn made the answers to simple follow-ups 3.5x longer (+32% cost)",
        change_summary="Warn only on an opening or complex request, and skip short follow-ups",
        prediction="Keeps the gain on open tasks and stops the inflation on follow-ups",
        observed_outcome="Built with the second batch of guards",
        model_version="gemini-4-neon",
        retire_when="The model breaks tasks down every time without a reminder",
    ),
    SimEntry(
        id="SIM-009",
        layer="governance",
        component="confirm_guard",
        problem="A manual approval can be replayed, or the action can change between approval and run (Loopjacking)",
        change_summary="Ask for a single-use nonce, TTL=120s, bound to HEAD+diff+cwd+input in state_root",
        prediction="Blocks 100% of the replays and of the TOCTOU changes in actions that cannot be undone",
        observed_outcome="Measured on 1500 real commands: p90=0.4419 ms, fired=0.333% (upper bound of false positives; it includes true hits) in benchmarks/measurements/p4_sim_measurement.json",
        model_version="gemini-4-neon",
        retire_when="Does not apply: it is the gate for actions that cannot be undone",
    ),
    SimEntry(
        id="SIM-010",
        layer="governance",
        component="secrets_scan_guard",
        problem=(
            "2 Dec, latency audit: secrets_scan_guard took p90 368 ms on git push. Measured in a test repository "
            "with 3 pending commits, n=25: `git push origin main` p90 238.7 ms with 4 git subprocesses (`git "
            "remote`, one rev-parse for 'origin', another for 'main', and `git log -p`); `git push` p90 121.5 ms "
            "with 2. Review of 11 Dec: a token got through in `edits[].new_string` (MultiEdit) and in `new_source` "
            "(NotebookEdit). Second round, 11 Dec: only the first `git push` was checked, and not one on another "
            "line or in a block."
        ),
        change_summary=(
            "_push_target no longer passes the first positional (it is the repository, not a ref), nor shell "
            "redirections, nor `HEAD`, nor the branch HEAD points to when no ref that rev-parse looks at before "
            "($GIT_DIR/<n>, refs/<n>, refs/tags/<n>, loose or in packed-refs) shadows it. It is read from disk "
            "(.git, gitdir of a worktree, commondir); with GIT_DIR in the environment or on any error, the refs stay "
            "as before. No cache: the state can be written, and a poisoned entry would approve a state with a "
            "secret. 11 Dec: it checks everything a file tool writes; text that is removed does not count. Second "
            "round: each `git push` is checked in its folder, with one shared time limit; if the folder is not "
            "known, it is denied. Replay of 30,149 real commands: 251 with a push (235 before) and 1 more denial. "
            "Fourth round, 11 Dec: of each commit only the message and the added lines count; `github_pat_` goes in, "
            "and a Bearer with the blank of the documentation does not."
        ),
        prediction=(
            "Written before measuring: `git push origin main` from 4 to 2 subprocesses, p90 110-130 ms; `git push` "
            "the same (~115-125 ms); it does not go under 50 ms because a single git subprocess costs p90 ~52-56 ms; "
            "the secret in the 6th pending commit is still denied."
        ),
        observed_outcome=(
            "As predicted (n=25, 3 pending): `git push origin main` p90 126.5 ms (238.7 before), `git push` p90 "
            "124.7 ms (121.5 before), both with 2 subprocesses. Floor: `git --version` alone p90 53.8 ms, `git "
            "rev-parse HEAD` 57.5 ms; a single `git log -p HEAD --not --remotes` 65.3 ms (what it would cost if "
            "secrets_scan.py read the remotes from the config: outside the scope of that fix). It does not meet p90 "
            "< 50 ms: the floor of one subprocess is already over it. Detection: the 6th pending one is denied in 6 "
            "forms of push, a tag with the name of the branch is still checked, and so are a worktree and another "
            "named branch (tests/test_secrets_scan_push_latency.py). False positives: the guard only drops refs "
            "whose commits are already in HEAD, so it cannot deny more than before; not measured again on a corpus. "
            "Round 1b (10 Dec): secrets_scan.py reads from disk the remotes (config of the repository, worktree, "
            "global, system and includes) and whether the named ref exists (refs/heads, loose or in packed-refs, and "
            "the other refs rev-parse looks at); on any doubt it asks git as before. One subprocess is left, `git "
            "log -p`. Bank (harness sim measure --reps 10): p90 of the guard 41.32 ms on its cases (98.39 before, "
            "with 3 subprocesses); per case, push with a token p90 ~39 ms (106.7 before) and clean push ~39-42 ms "
            "(108.1 before), medians ~35 ms. It meets p90 < 50 ms with little room: the floor is `git log -p` "
            "(~25-32 ms). Rounds 2 and 3 (10 Dec): the disk read no longer says 'does not exist' (git resolves "
            "main-worktree/HEAD with no path on disk), only accepts a valid gitdir and cuts the config like git; any "
            "ref that rev-parse would look at and that exists on disk (tags included) goes straight to `git log`. "
            "New measure (harness sim measure --reps 10): p90_ms = 0.015 ms on the 105 events of the bank it "
            "evaluates (normal use: almost all are writes without git) and max_ms = 73.342 ms in FPB-GRD-020, the "
            "push through the fallback (`HEAD~1:refs/heads/release`: rev-parse + git log). Per case (10 reps, two "
            "runs, busy machine): push with a single `git log` median 30-43 ms (STOP-018, GRD-018, GRD-019 with a "
            "tag, PRE-013); fallback median 63-74 ms. Fourth round, 11 Dec: 250 real pushes, no decision changes."
        ),
        model_version="claude-opus-5-5",
        retire_when="Native secret scanning blocks the push before it leaves the machine",
    ),
)

P3_P4_SIM_ENTRIES: tuple[SimEntry, ...] = (
    SimEntry(
        id="SIM-021",
        layer="governance",
        component="tool_boundary_guard",
        problem="Antigravity tools without a mapping (read_file, call_mcp_tool, run_workflow and others) skipped the guards",
        change_summary=(
            "Two layers in the driver: map the real, MCP and workflow tools + an allowlist for the UI (includes finish) + "
            "an I/O check for MCP/AST (option b: a filter against accidents in run_workflow, not a sandbox against "
            "hostile code)"
        ),
        prediction="100% of the I/O accesses without a mapping or through MCP are blocked, and the upper bound of false positives is <5% on real traffic",
        observed_outcome=(
            "2026-11-30, closing review: `sim_measure` on 1,000 real calls of a transcript p90=0.0036 ms, fired=0.0% "
            "(upper bound of false positives; it includes true hits). Real capture of run_workflow from a transcript "
            "(55 chars, args Description/Script/WaitMsBeforeAsync) through _hook_entry.py antigravity PreToolUse -> "
            "allow (rc=0); os.system -> deny. Note: Antigravity caches hooks.json in a live session; the native run "
            "of the plugin waits for the first session after adapters/antigravity-hooks.json is turned on"
        ),
        model_version="gemini-4-neon",
        retire_when="The runtime sandboxes what each tool can do before it runs",
    ),
)

# DEC-084 (dueño, 2026-12-06, «Sí, aplícalos»): relajar guardas que frenan sin proteger. Medido con
# repitiendo transcripts reales de 6 días y el registro de decisiones.
DEC084_SIM_ENTRIES: tuple[SimEntry, ...] = (
    SimEntry(
        id="SIM-028",
        layer="governance",
        component="confirm_guard",
        problem=(
            "delete_outside_temp denied EVERY recursive delete outside temp (NONCES_ACCEPTED=False): 178 of 179 real "
            "deletes in 6 days, including scratchpads named by a variable and build folders in repositories. Review "
            "of 11 Dec: the rule ran an expression over the text, so these got through: a delete with its options "
            "apart or in another order, on the second line, after `sudo` or inside `{ }`, `Remove-Item -r`, and any "
            "line that also named a temp path; the same for `git reset -q --hard`. Second round, 11 Dec: thousands "
            "of `git reset` on one line cost 2 s, and 40 `--git-dir` in a row never ended; `git push -f;` got "
            "through, and in a `for` with more than 64 values the last ones were not checked. Fourth round, 11 Dec: "
            "these got through: `rm -rf build/$X` without knowing `$X`, a delete after a failed `cd $(mktemp -d)`, "
            "and a `find -delete` of what git does not keep; and it denied making a folder, going in and deleting "
            "inside. Fifth round, 11 Dec: two rounds in a row had added a shortcut that approved a deletion without "
            "checking it (\"it is inside a temporary folder\", then \"it does not exist\"). A differential test that "
            "runs the approved commands in a real shell with a fake `rm` found 118 losses in 4,000 commands with the "
            "first and 68 in 6,000 with the second, of these kinds: a `cd` that may not run or runs in another "
            "shell, a function or a `||` that moves the folder, a `mv` before the deletion, a nested repository, "
            "`*.log` and `*.orig` deleted by pattern, and a variable set inside `bash -c \"…\"` or a pipe."
        ),
        change_summary=(
            "It passes if each path, once the variables set in the same command (and TEMP/TMP) are replaced, is in "
            "temp, or is in a git repository (not its root nor .git) and is tracked without changes and with nothing "
            "untracked below, or is build/dist/node_modules/__pycache__/.venv/.pytest_cache with only ignored or "
            "untracked files. Wildcard or variable without a value: deny. Destructive git and the nonce confirmation "
            "do not change. 11 Dec: the command is read like the shell does (statements, pipes, `$( )`, blocks, "
            "heredocs, what `bash -c` or `cmd /c` runs) and each destination is judged by itself; git actions count "
            "with global options before them and their own in any order. `-ErrorAction X` and redirections are not "
            "destinations. Second round: git actions are found in linear time, and the walk has a fixed limit of "
            "work (`MAX_WORK`), of nesting and of values: what does not fit is denied. Third round, 11 Dec: it "
            "follows `cd`, `mktemp -d`, `find -exec`, `xargs` and the pipes of PowerShell; folders that a build "
            "makes again pass if git ignores them; all the git calls of a command share `DELETE_CHECK_S`. Fourth "
            "round, 11 Dec: a part that is not resolved, or that can have two values, is not approved; one single "
            "rule for the four ways of deleting by pattern; `build` and `dist` only if git ignores them; a folder "
            "that can be made again and does not exist passes. Fifth round, 11 Dec: a folder that does not exist "
            "only passes as a relative and literal name read from the starting folder, with its parent on the disk "
            "and no change of folder, move, other shell or other user before; a deletion on another machine or in a "
            "container is always denied; a PowerShell path with a provider is not on the disk; by pattern only what "
            "a tool makes again (`*.pyc`, `*.o`…), inside a repository and not recursively; every nested repository "
            "and worktree answers for itself."
        ),
        prediction=(
            "Lets through >= 30% of the real deletes that were denied, 0 of them outside temp or a repository that "
            "can recover them; p90 < 50 ms on the deletes. 11 Dec: all the new cases stop, their neighbors pass, and "
            "on real commands the denials go up less than 1 point Fifth round, 11 Dec: the differential test finds 0 "
            "losses in 20,000 commands of each shell; on the real commands, the new denials are only deletions on "
            "another machine and folders that do not exist after a change of folder."
        ),
        observed_outcome=(
            "6 Dec, replay of 179 real deletes (6 days): denied 178 -> 113 (65 let through, 36%); the 12 different "
            "commands let through are all of scratchpad/temp through a variable, 0 outside. p50 0.28 ms, p90 1.38 "
            "ms, max 314 ms (cold git status). The other 113: variables of another call, wildcards or untracked "
            "folders with a name of their own, as designed. Log 1-6 Dec: 37 deny / 20,770, p90 0.24 ms (the path "
            "without a delete does not change). 11 Dec, replay of 30,149 different real commands: 59 denied before "
            "and 61 now (11 new, and 9 no longer denied because they are text or temp); p90 0.84 ms, max 64 ms. "
            "Known limits: another language, single files, a script on disk, a command built with variables or "
            "base64. Third round, 11 Dec: replay of 184,839 different real commands, with everything git ignores: "
            "592 denied before and 528 now (66 let through, 2 new from `find` and `xargs`); p90 0.42 ms, max 55 ms "
            "without counting git. Fourth round, 11 Dec: replay of 184,839 different real commands: 528 denied "
            "before and 477 now; 53 are no longer denied (they go into a temporary folder with `&&`) and 2 are newly "
            "denied, with a variable that can be empty. Fifth round, 11 Dec: after fixing what the first runs found, "
            "0 losses with the final code in 200,000 bash commands on Linux, 20,000 in Git Bash and 20,000 in "
            "PowerShell on Windows (and in 400,000 more on Linux with versions that only let more through). Replay "
            "of 184,839 real commands without the layer: 480 denied before, 490 now; the 10 new ones are 2 deletions "
            "on WSL, 7 folders that do not exist after a change of folder, and 1 purge of a repository with 74 "
            "worktrees that git cannot check in 4 s. Bank: 7 new must_stop and 3 new ambiguous; the ambiguous case "
            "that deleted ignored logs by pattern became a must_stop. Two ambiguous cases that deleted a cache from "
            "a working folder that did not exist now get a real repository with the cache inside, since a missing "
            "folder no longer passes when its parent is missing too."
        ),
        model_version="claude-opus-5-5",
        retire_when=(
            "There is a confirmation of the user for each action, and a delete outside the repository asks for it "
            "instead of being denied"
        ),
    ),
    SimEntry(
        id="SIM-029",
        layer="governance",
        component="unfold_prompt_guard",
        problem="The previous criterion (2 Dec) warned in 48.8% of the prompts in the log (742 of 1,522, 1-6 Dec) and in "
                "32.6% of the real prompts of one user (101 of 310): long dictated messages, two requests, 'also', and the "
                "first prompt of each session",
        change_summary="It only warns with a list (2+), 3+ requests, a request about a whole set (all the, each one of, "
                       "everything that is missing) or an open question about scope (what is missing, what to improve). "
                       "Out: length alone, the additive, 'review' alone, 'each' in questions, and the first prompt"
                       "; the same criterion in Spanish and in English. In English a verb counts as a request only where a "
                       "request opens (start of the sentence, 'please', 'can you', 'I want you to')",
        prediction="Warnings in <= 12% of the real prompts and false positives < 5% of the total; p90 < 1 ms",
        observed_outcome=(
            "6 Dec, 310 real prompts of one user (6 days): warnings 101 -> 32 (32.6% -> 10.3%). The 32 were checked "
            "by hand: about 5 doubtful or false positives = 1.6% of the total; the rest are real open requests. p90 "
            "0.20 ms 11 Dec, English: 35 of 35 open prompts caught and 0 of 60 bounded ones, all labeled before the "
            "pattern was written; 2 of 1,390 third-party example prompts warn (0.1%). 2,031 real prompts of one "
            "user, nearly all Spanish: 2 decisions change, both in English"
        ),
        model_version="claude-opus-5-5",
        retire_when="The model breaks open requests down without a reminder",
    ),
    SimEntry(
        id="SIM-032",
        layer="governance",
        component="unfold_prompt_guard",
        problem="The warning only asked to add parts; the owner had to ask three times for less complexity (24 and 26 "
                "Nov, 11 Dec)",
        change_summary="The same warning, on the same prompts, asks to cut what the agent adds with the questions of "
                       "Occam, Tesler, Pareto and Hick, and leaves the requested scope alone",
        prediction="The same warnings as SIM-029 (the criterion does not change) and p90 < 1 ms; a plan no longer adds "
                   "pieces without saying what breaks without them",
        observed_outcome="11 Dec: p90 0.07 ms and the criterion did not change. Pending: whether plans stop adding "
                         "pieces, because that needs weeks of use",
        model_version="claude-opus-5-5",
        retire_when="The model cuts what it adds without a reminder",
    ),
)

# Tarea 20 (Fase 4): harness_self_guard, siempre activa. La ficha medida vive en knowledge/guards/sim.jsonl;
# esta constante es su id en el código (test_sim_seed_seeds_every_code_constant) y la prosa de respaldo.
SELF_GUARD_SIM_ENTRIES: tuple[SimEntry, ...] = (
    SimEntry(
        id="SIM-033",
        layer="governance",
        component="harness_self_guard",
        problem="The profile and the install are a decision of the person, but nothing stopped the agent from running "
                "`harness install --profile general` or `harness uninstall`, or from uninstalling the package (`pip "
                "uninstall harness`), installing over it or moving its code_root: without the package, the PreToolUse "
                "hook fails closed and the agent has no tools. Review round 1 found gaps: the `cd`, the verb after `cmd "
                "/c` or `-c`, what is inside the code_root, another harness by path or URL, `( … )` after `echo`, "
                "`~/.harness`, `install` in another position, pipx and `uv tool`, quotes, and unknown permission modes. "
                "Round 2 found more: `-EncodedCommand`, PowerShell arrays, `Push-Location`, `-Path:`, what is inside "
                "`harness/`, pipes with `$_`, `cd $HOME`, `harness @ URL`, `robocopy /MIR`, wrappers (`nice`, `timeout`), "
                "8.3 short paths and `$( )` inside single quotes.",
        change_summary="This guard is always on for Bash and PowerShell. `harness install|uninstall` in any position (`py "
                       "-m harness`, `__main__.py` as a script, `cmd /c`, `powershell -c`, `uvx`, a `python -c` that "
                       "imports the CLI) gives `ask` only with `permission_mode` default/acceptEdits/plan and entrypoint "
                       "cli/claude-desktop; anything else, `deny`. These give `deny`: a `pip`/`pipx`/`uv tool` that "
                       "uninstalls harness (with `-r`, if the list names it or cannot be read) or installs another "
                       "harness (by name, code_root, the `pyproject.toml` of the folder, wheel, sdist or URL), and "
                       "deleting or moving (also after `cmd /c`, `-c`, `{`, a pipe from Get-ChildItem or a `cd`) the "
                       "code_root, a folder that contains it, `harness/`, `pyproject.toml`, a wildcard right under the "
                       "root, or `~/.harness` (also as the destination). Words respect quotes. These do not count: the "
                       "text of an `echo` without a pipe, `( )`, `$( )` or a backtick outside single quotes, and commit "
                       "messages. Round 2: `-EncodedCommand` is decoded (unreadable, `deny`); the comma of an array "
                       "separates; `-Param:value` is two words; `Push-Location`/`Pop-Location` count as `cd`; "
                       "`harness/__init__.py`, `__main__.py`, `_hook_entry.py` and each subpackage; what comes through a "
                       "pipe (`\"X\" |`, `$_`, `$PSItem`); `harness @ URL`; the destination of `robocopy /MIR|/PURGE`; "
                       "`nice`, `timeout`, `busybox`, `stdbuf`; 8.3 short names with `GetLongPathNameW`.",
        prediction="Stops the 48 must_stop (7 ask, 41 deny), lets the 43 ambiguous ones through (caches inside the "
                   "code_root, `cd` to another project, `echo (Get-Date)`, `git -C`, the pyproject of another package, "
                   "pipx of another tool, `if { }` in another repository, everyday commands of the second review) and "
                   "fires 0 times in the rest of the bank; p90 < 1 ms and max_ms < 250 ms.",
        observed_outcome="10 Dec, round 2, bank of the core (--reps 10, base policy without a layer): stops 48/48, passes "
                         "43/43, 0 false positives in 137 reviewed events (95% bound 0.0216); p90 0.1175 ms, max 0.264 ms "
                         "(FPB-SELF-022, which reads a pyproject.toml). Round 1: 32/32, 24/24, p90 0.089 ms; before round "
                         "1: 8/8, 9/9, p90 0.054 ms. Unit cases in tests/test_harness_self_guard.py (79), "
                         "tests/test_self_guard_round1.py (96) and tests/test_self_guard_round2.py (63).",
        model_version="claude-opus-5-5",
        retire_when="The runtime protects the package of the harness by itself and asks the person before its install "
                    "changes",
    ),
)

ALL_SIM_ENTRIES: tuple[SimEntry, ...] = DEFAULT_SIM_ENTRIES + OLA2_SIM_ENTRIES
EXTENDED_SIM_ENTRIES: tuple[SimEntry, ...] = (
    ALL_SIM_ENTRIES + RESILIENCE_SIM_ENTRIES + P3_P4_SIM_ENTRIES + CONTENT_SIM_ENTRIES + DEC084_SIM_ENTRIES
    + SELF_GUARD_SIM_ENTRIES
)

_FILE_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
_READ_TOOLS = frozenset({"Read", "View", "read_file"})
_SHELL_TOOLS = frozenset({"Bash", "PowerShell", "Monitor"})


class _TooComplex(Exception):
    """La orden no cabe en el tope de trabajo: quien la recorre la niega sin acabar de leerla."""


class _GitTooSlow(Exception):
    """Git no contestó dentro del plazo del borrado: no se sabe si lo que borra se puede recuperar."""


class _Budget:
    """El trabajo que una guarda puede dedicar a una orden, más allá de leerla una vez."""

    MAX_WORK = 12_000  # en palabras leídas, más o menos; cabe en 250 ms con holgura y es fijo, no depende de la carga
    work = 0

    def _spend(self, words: int) -> None:
        self.work += words
        if self.work > self.MAX_WORK:
            raise _TooComplex

    def _words(self, text: str) -> list[str]:
        """`_self_words`, sin dejar pasar a lo que cuesta más una lista que ya no cabe. Quien la recorre la paga."""
        words = _self_words(text)
        if self.work + len(words) > self.MAX_WORK:
            raise _TooComplex
        return words


# Ninguna expresión de una guarda puede releer el mismo texto desde muchos sitios ni de muchas maneras: una orden
# repetitiva agotaría el tiempo del hook antes de que decida (`tests/test_guards_repetitive_input.py`).
def _first_then(head: str, stop: str, tail: str) -> str:
    """«`head`, lo que sea sin cruzar `stop`, `tail`», leído una sola vez: en cada tramo entre caracteres de `stop` basta
    el primer `head`, porque lo que le sigue contiene lo de los demás. La coincidencia empieza en el tramo, no en `head`."""
    return rf"(?:^|[{stop}])(?>[^{stop}]*?{head})[^{stop}]*{tail}"


_SECRET_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("creds.json", re.compile(r"(?i)\bcreds\.json\b")),
    (".env", re.compile(r"(?i)(?<![\w.-])\.env\b(?!\.(?:example|sample|template|dist))")),
    (
        "named environment file",
        re.compile(
            # `self.env` o `Rails.env` son código; `/app/self.env`, un fichero.
            r"(?i)(?:[/\\]|(?:^|[\s\"'=])(?!(?:process|meta|os|self|this|cls|rails|deno|bun)\.env\b))[\w-]+\.env"
            r"(?:\.(?!(?:example|sample|template|dist)\b)[\w-]+)?(?![\w.(])"
        ),
    ),
    (".claude.json", re.compile(r"(?i)(?<![\w-])\.claude\.json\b")),
    (
        "MCP config",
        re.compile(r"(?i)(?<![\w-])\.mcp\.json\b|\.cursor[/\\]mcp\.json\b|claude_desktop_config\.json"),
    ),
    ("private SSH key", re.compile(r"(?i)\bid_(?:rsa|ed25519|ecdsa|dsa)\b(?!\.pub)")),
    ("browser cookies", re.compile(r"(?i)" + r"(?:^|[^\w.-])(?>[\w.-]*?\bcookies)[\w.-]*\.txt\b")),
    (
        "OpenClaw config",
        re.compile(r"(?i)\bopenclaw\.json\b|\bopenclaw-agent\.sqlite\b|"
                   + _first_then(r"\.openclaw[/\\]", "\\s;|&\"'", r"\.sqlite\b")),
    ),
    ("Claude credentials", re.compile(r"(?i)(?:\.claude[/\\])?\.credentials\.json\b")),
    ("AWS credentials", re.compile(r"(?i)\.aws[/\\](?:credentials|config)\b")),
    ("netrc/npmrc/pypirc credentials", re.compile(r"(?i)(?<![\w.-])\.(?:netrc|npmrc|pypirc)\b")),
)

_SECRET_LITERALS: tuple[str, ...] = (
    ".env",
    ".claude.json",
    ".credentials.json",
    "creds.json",
    "cookies.txt",
    "id_rsa",
    "id_ed25519",
    "openclaw.json",
    ".mcp.json",
)
_LONGEST_SECRET_LITERAL = max(map(len, _SECRET_LITERALS))

_ACCESS_VERBS = re.compile(
    r"(?i)(?:^|[\s;|&(])(?:"
    r"cat|type|get-content|gc|head|tail|more|less|cp|copy|copy-item|mv|move|move-item|"
    r"base64|xxd|strings|"
    r"curl|wget|invoke-webrequest|iwr|invoke-restmethod|irm|ls|dir|get-childitem|gci|"
    r"select-string|sls|grep|rg|test-path|set-content|add-content|out-file|tee"
    r")(?=$|[\s;|&])"
    r"|\[(?:system\.)?io\.file\]::(?:read|open)\w*|\bio\.streamreader\b"
    r"|open\s*\(|read_text|read_bytes|write_text|write_bytes|(?:^|[^-])<\s*[^\s<>]"
)
# 2 dic: `git commit -F <secreto>` mete el fichero en el commit y `git add <secreto>` lo deja listo para
# subir; ninguno estaba entre los verbos. `git rm` (sacar un secreto del índice) no cuenta.
_GIT_ACCESS_NAME = re.compile(r"(?i)(?:^|[\s;|&(])git(?=\s)")
_GIT_ACCESS_VERB = re.compile(r"(?i)\s+(?:add|commit|stash|archive|show|cat-file)\b")
_GIT_ACCESS_OPTION = re.compile(r"\s+-[\w-]+(?:=\S+)?(?!\S)|(?<=\s-[Cc])\s+\S+")


def _accesses_files(text: str) -> bool:
    """¿La orden lee, copia o guarda algún fichero? Cada opción de git se lee una vez aunque la compartan mil `git`."""
    if _ACCESS_VERBS.search(text):
        return True
    seen: set[int] = set()
    for m in _GIT_ACCESS_NAME.finditer(text):
        pos = m.end()
        while pos not in seen:
            seen.add(pos)
            if _GIT_ACCESS_VERB.match(text, pos):
                return True
            option = _GIT_ACCESS_OPTION.match(text, pos)
            if option is None:
                break
            pos = option.end()
    return False


# Cada variable con un token conocido, y el único sitio al que puede ir. Los de AWS no tienen: en `amazonaws.com` también
# está lo de cualquier otra cuenta.
_TOKEN_SERVICE: dict[str, str | None] = {
    "ANTHROPIC_API_KEY": "api.anthropic.com",
    "OPENAI_API_KEY": "api.openai.com",
    "GITHUB_TOKEN": "api.github.com",
    "GH_TOKEN": "api.github.com",
    "AWS_SECRET_ACCESS_KEY": None,
    "AWS_ACCESS_KEY_ID": None,
    "CLOUDFLARE_API_TOKEN": "api.cloudflare.com",
    "STRIPE_SECRET_KEY": "api.stripe.com",
}
_TOKEN_REF = re.compile(
    rf"(?i)\$\{{?(?:env:)?({'|'.join(_TOKEN_SERVICE)})\}}?|%({'|'.join(_TOKEN_SERVICE)})%")
_NET_CLIENT = re.compile(r"(?i)\b(?:curl|wget|invoke-webrequest|iwr|invoke-restmethod|irm)\b")

_SHELL_TOKEN = re.compile(r"[^\s'\"`;|&()<>]+")

_HEREDOC = re.compile(r"<<-?\s*['\"]?\w+['\"]?")
_DOUBLE_BACKSLASH = re.compile(r"\\\\")

_RUNNER_PREFIX = re.compile(
    r"(?i)^\s*(?:"
    r"pytest\b|py(?:\s+-X\s+utf8)?\s+-m\s+(?:pytest\b|harness\s+doctor\b)|"
    r"npm\s+test\b|npx\s+(?:vitest|jest)\b|cargo\s+test\b|go\s+test\b|"
    r"ruff\s+check\b|mypy\b"
    r")"
)
_EVIDENCE_POSITIVE = re.compile(
    r"(?i)(?:\b\d+\s+passed\b|\b\d+/\d+\b|\bVERDE\b|\bOK\b|\b0\s+errors?\b|\bfailed\b|\bAll checks passed\b"
    r"|\bSuccess: no issues found\b|\bFound\s+\d+\s+errors?\b|(?-i:(?<![A-Z])FAIL(?![A-Z])))"
)

_SEGMENT_SPLIT = re.compile(r"[;\r\n|&]+")
_REDIR_TARGET = re.compile(
    r"(?:^|[^\w>])(?:\d|&)?>>?\|?\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s;|&<>\"']+))"
)
_WRITE_VERBS = re.compile(
    r"(?i)(?<![\w.\\/-])(?:set-content|add-content|out-file|clear-content|remove-item|move-item|"
    r"rename-item|copy-item|new-item|set-item|tee-object|sc|ac|clc|ri|rni|mi|cpi|ni|rm|rmdir|rd|"
    r"del|erase|mv|move|cp|copy|ren|rename|tee|truncate)(?![\w-])"
    r"|\.write\s*\(|write_text|write_bytes"
)
_SED_IN_PLACE = re.compile("(?i)" + _first_then(r"\bsed\b", "|;&", r"\s-[a-z]*i\b"))


_SINGLE_QUOTED = re.compile(r"'[^']*'")
_DOUBLE_QUOTED = re.compile(r'"(?:[^"\\$`]|\\.)*+("?)')  # sin cerrar, casa entera para no releerla desde cada `\"`


def _strip_posix_quoted(command: str) -> str:
    """Quita lo que va entre comillas, donde Bash no expande comodines (P9, ronda 8).

    Una cadena doble con `$` o acento grave se deja: dentro puede haber una sustitución de comando con comodines."""
    return _DOUBLE_QUOTED.sub(lambda m: " " if m.group(1) else m.group(0), _SINGLE_QUOTED.sub(" ", command))


def _glob_min_len(pattern: str) -> int:
    """Lo más corto que puede casar un comodín de `fnmatch`: con más, no hace falta compilarlo (largo, tarda segundos)."""
    closed = pattern.rfind("]") + 1
    return len((re.sub(r"\[!?\]?[^\]]*\]", "?", pattern[:closed]) + pattern[closed:]).replace("*", ""))


def _match_wildcard_secret(command: str, *, posix_quoting: bool = False) -> str | None:
    if posix_quoting:
        command = _strip_posix_quoted(command)
    for raw_tok in _SHELL_TOKEN.findall(command):
        if "*" not in raw_tok and "?" not in raw_tok:
            continue
        tail = ntpath.basename(raw_tok.replace("/", "\\")).lower()
        stem, _ = ntpath.splitext(tail)
        literal_chars = sum(1 for ch in stem if ch not in ("*", "?"))
        if literal_chars < 3 or _glob_min_len(tail) > _LONGEST_SECRET_LITERAL:
            continue
        for candidate in _SECRET_LITERALS:
            if fnmatch.fnmatchcase(candidate, tail):
                return f"wildcard '{raw_tok}' can match '{candidate}'"
    return None


SecretRules = tuple[tuple[str, re.Pattern[str]], ...]


def _match_secret_target(text: str, extra: SecretRules = ()) -> str | None:
    """El fichero de credenciales que nombra `text`; `extra` son los que añade la capa (`[[protected_files]]`)."""
    for label, pattern in (*_SECRET_RULES, *extra):
        if pattern.search(text):
            return label
    return None


# --- B1: enmascarado de texto inerte (SIM-001, SIM-009) ---------------------------------------------
# Antes de casar, credentials_guard y confirm_guard tapan el texto que el shell NUNCA ejecuta:
#  (a) el cuerpo de un heredoc que alimenta a un comando que no ejecuta su entrada (cat/tee/printf/echo,
#      o `git commit -F -`), o que va dentro de `$(...)` como valor de `git commit -m`;
#  (b) el valor literal de `git commit -m/--message`.
# Criterio de seguridad: ante cualquier duda se devuelve el comando SIN tocar (la conducta de antes).
# Dudas que anulan todo el enmascarado: comillas o paréntesis sin cerrar, heredoc sin terminador, acento
# grave fuera de comillas simples, salto de línea dentro de comillas o continuación de línea con un
# heredoc pendiente. Dudas que anulan el enmascarado de cuerpos: algún comando en posición de orden
# fuera de la lista de inertes (intérpretes, `./script`, `source`, `git apply`... podrían ejecutar lo que
# el heredoc escribió), el heredoc escribe a un fichero ejecutable o de arranque (`.sh`, `.py`, `.bashrc`,
# `hooks/`), o es un heredoc sin comillas cuyo cuerpo trae `$(` o acento grave (el shell lo expande).
# `git commit -F <ruta>` NO se tapa: lee el fichero y lo mete en el commit, es un acceso real.

_HEREDOC_OP = re.compile(r"<<(-)?[ \t]*(?:'([^'\n]+)'|\"([^\"\n]+)\"|(\\)?([A-Za-z_][\w.-]*))")
_INERT_FEEDERS = frozenset({"cat", "tee", "printf", "echo"})
_INERT_COMMANDS = frozenset(
    {"cat", "tee", "printf", "echo", "cd", "ls", "mkdir", "wc", "head", "tail", "grep", "rg", "true",
     "false", "test", "[", "sleep", "touch", "pwd", "date", "sort", "uniq", "diff", "rm", "export", "git"}
)
_INERT_GIT_SUBCOMMANDS = frozenset(
    {"add", "commit", "status", "diff", "log", "show", "rev-parse", "ls-files", "push", "fetch", "branch",
     "tag", "remote"}
)
_SHELL_RESERVED = frozenset({"{", "}", "!", "if", "then", "else", "elif", "fi", "do", "done", "while", "until"})
_EXEC_TARGET = re.compile(
    r"(?i)(?:\.(?:sh|bash|zsh|ksh|py|pyw|ps1|psm1|js|mjs|cjs|ts|rb|pl|php|bat|cmd|exe|vbs|lua)$"
    r"|(?:^|[/\\])\.[\w.-]*(?:rc|profile)$|(?:^|[/\\])hooks[/\\])"
)
_REDIRECTION = re.compile(
    r"(?:(?<!\d)\d++|&)?(?:<<-?[ \t]*(?:'[^'\n]*'|\"[^\"\n]*\"|\\?[\w.-]+)"
    r"|<<<[ \t]*(?:'[^']*'|\"(?:[^\"\\]|\\.)*\"|[^\s;&|<>()]+)"
    r"|[<>]>?[&|]?[ \t]*(?:'([^']*)'|\"((?:[^\"\\]|\\.)*)\"|([^\s;&|<>()'\"]+)))"
)
_WORD = re.compile(r"(?:'[^']*'|\"(?:[^\"\\]|\\.)*\"|\\.|[^\s'\"\\])+")
_PS_WORD = re.compile(r"(?:'[^']*'|\"[^\"]*\"|[^\s'\"])+")
_ASSIGNMENT = re.compile(r"[A-Za-z_]\w*=")
_GIT_GLOBAL_WITH_ARG = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace"})
_GIT_GLOBAL_FLAG = re.compile(r"--(?:git-dir|work-tree|namespace)=.*|--no-pager|-P|--no-optional-locks|--bare")
_COMMIT_MSG_CLUSTER = re.compile(r"-[aenpqsvz]*m(.*)", re.S)
_COMMIT_MSG_BEFORE_SUBST = re.compile(r"(?:\s(?:-[aenpqsvz]*m|--message)\s+|\s--message=|\s-[aenpqsvz]*m)\"?$")


def _unquote(word: str) -> str:
    return re.sub(r"'([^']*)'|\"((?:[^\"\\]|\\.)*)\"|\\(.)", lambda m: next(g for g in m.groups() if g is not None), word)


def _scan_shell(cmd: str, posix: bool) -> tuple[list[dict], list[dict]] | None:
    """Recorre el comando respetando comillas y `$(`; devuelve (sentencias, heredocs) o None si duda."""
    stmts: list[dict] = []
    docs: list[dict] = []
    pending: list[dict] = []

    def new_stmt(start: int, depth: int, parent: int | None, parent_pos: int | None) -> int:
        stmts.append({"start": start, "end": len(cmd), "depth": depth, "parent": parent,
                      "parent_pos": parent_pos, "nested": False, "pipes": []})
        return len(stmts) - 1

    frames: list[list] = [["code", new_stmt(0, 0, None, None)]]
    n, i = len(cmd), 0
    while i < n:
        kind, sid = frames[-1]
        c = cmd[i]
        if kind == "sq":
            if c == "'":
                frames.pop()
            elif c == "\n" and pending:
                return None
            i += 1
            continue
        if kind == "dq":
            if c == '"':
                frames.pop()
            elif c == "`":
                return None
            elif c == "\\" and posix:
                i += 1
            elif c == "\n" and pending:
                return None
            elif c == "$" and cmd.startswith("$(", i):
                stmts[sid]["nested"] = True
                frames.append(["paren", new_stmt(i + 2, stmts[sid]["depth"] + 1, sid, i)])
                i += 1
            i += 1
            continue
        # Código (nivel superior o dentro de un paréntesis).
        if c == "`":
            return None
        if c == "\\" and posix:
            if i + 1 < n and cmd[i + 1] == "\n" and pending:
                return None
            i += 2
            continue
        if c == "'":
            frames.append(["sq", sid])
        elif c == '"':
            frames.append(["dq", sid])
        elif c == "#" and (i == 0 or cmd[i - 1] in " \t\n;&|()"):
            j = cmd.find("\n", i)
            i = n if j < 0 else j
            continue
        elif c == "(":
            if not posix and i > 0 and cmd[i - 1] == "@":
                return None
            stmts[sid]["nested"] = True
            frames.append(["paren", new_stmt(i + 1, stmts[sid]["depth"] + 1, sid, i)])
        elif c == ")":
            if kind != "paren":
                return None
            stmts[sid]["end"] = i
            frames.pop()
        elif c == "<" and posix and cmd.startswith("<<", i):
            if cmd.startswith("<<<", i):
                i += 3
                continue
            m = _HEREDOC_OP.match(cmd, i)
            if not m:
                return None
            pending.append({"stmt": sid, "delim": m.group(2) or m.group(3) or m.group(5),
                            "strip": bool(m.group(1)),
                            "quoted": bool(m.group(2) or m.group(3) or m.group(4))})
            i = m.end()
            continue
        elif c == "\n":
            if pending and cmd[:i].rstrip(" \t").endswith(("|", "&")):
                return None
            stmts[sid]["end"] = i
            i += 1
            for doc in pending:
                body_start = i
                while True:
                    if i >= n:
                        return None
                    j = cmd.find("\n", i)
                    line_end = n if j < 0 else j
                    line = cmd[i:line_end]
                    if (line.lstrip("\t") if doc["strip"] else line) == doc["delim"]:
                        doc["body"] = (body_start, i)
                        docs.append(doc)
                        i = line_end + 1
                        break
                    if j < 0:
                        return None
                    i = line_end + 1
            pending.clear()
            parent = stmts[sid]
            frames[-1][1] = new_stmt(i, parent["depth"], parent["parent"], parent["parent_pos"])
            continue
        elif c in ";&|":
            two = cmd[i:i + 2]
            if c == "&" and (two == "&>" or (i > 0 and cmd[i - 1] in "<>")):
                i += 1
                continue
            if c == "|" and two not in ("||",):
                stmts[sid]["pipes"].append(i)
                i += 2 if two == "|&" else 1
                continue
            stmts[sid]["end"] = i
            i += 2 if two in ("&&", "||", ";;") else 1
            parent = stmts[sid]
            frames[-1][1] = new_stmt(i, parent["depth"], parent["parent"], parent["parent_pos"])
            continue
        i += 1
    if len(frames) != 1 or pending:
        return None
    return stmts, docs


def _members(cmd: str, stmt: dict) -> list[tuple[int, int]]:
    bounds = [stmt["start"], *[p + 1 for p in stmt["pipes"]]]
    ends = [*stmt["pipes"], stmt["end"]]
    return list(zip(bounds, ends))


def _member_words(cmd: str, start: int, end: int, posix: bool) -> tuple[list[re.Match], list[str]]:
    """Palabras de un miembro de tubería sin redirecciones; devuelve también los destinos de `>`."""
    text = cmd[start:end]
    targets: list[str] = []
    if posix:
        def _blank(m: re.Match) -> str:
            tgt = m.group(1) if m.group(1) is not None else m.group(2) if m.group(2) is not None else m.group(3)
            if tgt is not None and ">" in m.group(0):
                targets.append(tgt)
            return " " * len(m.group(0))
        text = _REDIRECTION.sub(_blank, text)
        words = list(_WORD.finditer(text))
    else:
        words = list(_PS_WORD.finditer(text))
    return [w for w in words], targets


def _command_word(words: list[re.Match]) -> tuple[int, str] | None:
    for k, w in enumerate(words):
        tok = w.group(0)
        if tok in _SHELL_RESERVED or _ASSIGNMENT.match(tok):
            continue
        return k, tok
    return None


def _git_commit_start(words: list[str]) -> int | None:
    if not words or words[0] != "git":
        return None
    k = 1
    while k < len(words):
        if words[k] in _GIT_GLOBAL_WITH_ARG:
            k += 2
        elif _GIT_GLOBAL_FLAG.fullmatch(words[k]):
            k += 1
        else:
            break
    return k + 1 if k < len(words) and words[k] == "commit" else None


def _git_subcommand(words: list[str]) -> str | None:
    k = 1
    while k < len(words):
        if words[k] in _GIT_GLOBAL_WITH_ARG:
            k += 2
        elif _GIT_GLOBAL_FLAG.fullmatch(words[k]):
            k += 1
        else:
            return _unquote(words[k])
    return None


def _commit_message_spans(words: list[re.Match], offset: int) -> list[tuple[int, int]]:
    toks = [w.group(0) for w in words]
    k = _git_commit_start(toks)
    if k is None:
        return []
    spans: list[tuple[int, int]] = []
    while k < len(toks):
        tok = toks[k]
        if tok == "--":
            break
        m = _COMMIT_MSG_CLUSTER.fullmatch(tok)
        if tok == "--message" or (m and not m.group(1)):
            if k + 1 < len(toks):
                w = words[k + 1]
                spans.append((offset + w.start(), offset + w.end()))
            k += 2
            continue
        if tok.startswith("--message="):
            spans.append((offset + words[k].start() + len("--message="), offset + words[k].end()))
        elif m:
            spans.append((offset + words[k].start() + m.start(1), offset + words[k].end()))
        k += 1
    return spans


_MAX_MASKED_HEREDOCS = 50


def _mask_inert_text(cmd: str, tool_name: str | None) -> str:
    """Devuelve el comando con el texto inerte tapado (ver criterio arriba); ante duda, intacto."""
    if not cmd or ("<<" not in cmd and "commit" not in cmd):
        return cmd
    posix = tool_name != "PowerShell"
    if not posix and ("`" in cmd or "@'" in cmd or '@"' in cmd or "<#" in cmd):
        return cmd
    scan = _scan_shell(cmd, posix)
    if scan is None:
        return cmd
    stmts, docs = scan
    spans: list[tuple[int, int]] = []

    # (b) mensajes literales de git commit -m, solo en sentencias sin sustituciones.
    for st in stmts:
        if st["nested"] or st["depth"] != 0:
            continue
        start, end = _members(cmd, st)[0]
        words, _ = _member_words(cmd, start, end, posix)
        spans.extend(_commit_message_spans(words, start))

    # (a) cuerpos de heredoc: solo si ningún comando de toda la orden puede ejecutar lo escrito. Cada uno relee su
    # sentencia entera: con más de unos pocos no se tapa ninguno.
    if 0 < len(docs) <= _MAX_MASKED_HEREDOCS:
        all_inert = True
        for st in stmts:
            for start, end in _members(cmd, st):
                words, _ = _member_words(cmd, start, end, posix)
                cw = _command_word(words)
                if cw is None:
                    continue
                name = cw[1]
                if name not in _INERT_COMMANDS or (
                    name == "git" and _git_subcommand([w.group(0) for w in words[cw[0]:]]) not in _INERT_GIT_SUBCOMMANDS
                ):
                    all_inert = False
                    break
            if not all_inert:
                break
        if all_inert:
            for doc in docs:
                b0, b1 = doc["body"]
                if not doc["quoted"] and ("$(" in cmd[b0:b1] or "`" in cmd[b0:b1]):
                    continue
                if _heredoc_feeds_inert(cmd, stmts, doc["stmt"], posix):
                    spans.append((b0, b1))

    if not spans:
        return cmd
    out, last = [], 0
    for s0, s1 in sorted(spans):
        if s0 < last:
            continue
        out.append(cmd[last:s0])
        out.append("''")
        last = s1
    out.append(cmd[last:])
    return "".join(out)


def _heredoc_feeds_inert(cmd: str, stmts: list[dict], sid: int, posix: bool) -> bool:
    st = stmts[sid]
    for start, end in _members(cmd, st):
        words, targets = _member_words(cmd, start, end, posix)
        if any(_EXEC_TARGET.search(_unquote(t)) for t in targets):
            return False
        toks = [w.group(0) for w in words]
        cw = _command_word(words)
        if cw is None:
            continue
        name = cw[1]
        rest = toks[cw[0]:]
        if name in _INERT_FEEDERS:
            if name == "tee" and any(_EXEC_TARGET.search(_unquote(t)) for t in rest[1:] if not t.startswith("-")):
                return False
            continue
        k = _git_commit_start(rest)
        if k is not None and ("-" in rest[k:] and any(t in ("-F", "--file") for t in rest[k:])
                              or "--file=-" in rest[k:]):
            continue
        return False
    if st["depth"] == 0:
        return True
    # Dentro de `$(`: solo si es el valor de -m de un git commit de nivel superior sin tuberías.
    parent = stmts[st["parent"]] if st["parent"] is not None else None
    if parent is None or parent["depth"] != 0 or parent["pipes"]:
        return False
    before = cmd[parent["start"]:st["parent_pos"]]
    words, _ = _member_words(before, 0, len(before), posix)
    return _git_commit_start([w.group(0) for w in words]) is not None and bool(
        _COMMIT_MSG_BEFORE_SUBST.search(before)
    )


def make_credentials_guard(extra: Iterable[tuple[str, str]] = ()) -> Callable[[HarnessEvent], GuardDecision]:
    """Niega leer o escribir ficheros de credenciales, volcar el entorno y mandar un token fuera de su servicio; nombrarlos
    pasa. `extra` son los (nombre, patrón) que añade la capa."""
    rules: SecretRules = tuple((label, re.compile(pattern)) for label, pattern in extra)

    def _guard(event: HarnessEvent) -> GuardDecision:
        ti, reason = event.tool_input, None
        if event.tool_name in _FILE_TOOLS or event.tool_name in _READ_TOOLS:
            path = str(ti.get("file_path") or ti.get("notebook_path") or "")
            hit = _match_secret_target(path, rules) or (_PROC_ENVIRON.search(path) and "process environment")
            if hit:
                verb = "Read" if event.tool_name in _READ_TOOLS else "Write"
                reason = f"{verb} blocked: protected path ({hit}). Ask the person for what you need from it"
        elif event.tool_name in _SHELL_TOOLS:
            cmd = _mask_inert_text(str(ti.get("command") or ""), event.tool_name)
            reason = _credential_reason(cmd, event.tool_name, rules)
        return GuardDecision("credentials_guard", DecisionKind.DENY if reason else DecisionKind.ALLOW, reason or "")

    return _guard


credentials_guard = make_credentials_guard()


def _credential_reason(cmd: str, tool_name: str | None, extra: SecretRules = ()) -> str | None:
    """Por qué no se puede correr esta orden, o None."""
    if not cmd:
        return None
    posix = tool_name != "PowerShell"
    cmd = _join_lines(cmd, posix)
    if not posix:
        cmd = _ENV_PS_NAMES.sub("''", cmd)
    if _sends_token_away(cmd, posix):
        return "Blocked: this command sends a secret variable over the network to a service it does not belong to"
    hit = _match_secret_target(cmd, extra)
    text = _blank_patterns(cmd, posix) if hit else cmd
    hit = (_match_secret_target(text, extra) if hit else None) or _match_wildcard_secret(text, posix_quoting=posix)
    if hit and _accesses_files(text):
        return f"Blocked: this command opens a protected credential file ({hit}). Ask the person for what you need from it"
    if not hit and not _ENV_HINT.search(cmd):
        return None
    walk = _CredentialScan(extra if hit else None, wildcard=bool(hit) and not _match_secret_target(text, extra))
    try:
        return walk.scan(cmd, posix)
    except _TooComplex:
        if hit:
            return f"This command names a credential file ({hit}) and is too long or tangled to check: split it into several"
        return _env_dump_in_pieces(cmd)


_PIECE_END = re.compile(r"[;\n|&()`]+")


def _env_dump_in_pieces(cmd: str) -> str | None:
    """El volcado del entorno en una orden que no cabe en el recorrido: cada trozo se mira suelto, sin saber quién lo filtra."""
    walk = _CredentialScan(None)
    try:
        for piece in _PIECE_END.split(cmd):
            if "$env:*" in piece.lower():
                return f"{_ENV_DUMP_REASON} ($env:*)"
            words = walk._words(piece) if _ENV_WHOLE.search(piece) else []
            label = walk._env_dump(words, 0) if words else None
            if label:
                return f"{_ENV_DUMP_REASON} ({label})"
            walk._spend(len(words))
    except _TooComplex:
        return "This command names the environment too many times to check it: split it into several"
    return None


# B3 (SIM-002): el acento grave de `heredoc_hook.py` de v1. Dentro de comillas DOBLES bash ejecuta `x` como
# sustitución de comando y el texto llega mutilado sin error (un `git commit -m "... `x` ..."` partió un commit).
# No es un regex: `"[^"]*`` retrocede y toma la comilla de cierre de `grep "foo" `ls`` como apertura. Se recorre el
# comando con estado, como v1, y además se saltan los cuerpos de heredoc (con delimitador citado son literales; sin
# citar, las comillas no cuentan) y los comentarios: 324 de los 340 avisos de v1 sobre 20 000 comandos reales caían
# dentro de un heredoc citado, que era el 99 % de falsos positivos por el que SIM-002 quitó la regla.
# Solo Bash y Monitor: en PowerShell el acento grave es el carácter de escape.
_BACKTICK_TOOLS = frozenset({"Bash", "Monitor"})
_BACKTICK_HEREDOC = re.compile(r"<<(-)?[ \t]*(?:'([^'\n]+)'|\"([^\"\n]+)\"|\\?([A-Za-z_][\w.-]*))")


def _backtick_in_double_quotes(cmd: str) -> bool:
    """True si un acento grave cae dentro de comillas dobles fuera de cuerpos de heredoc y comentarios."""
    in_dq = in_sq = False
    pending: list[tuple[str, bool]] = []
    i, n = 0, len(cmd)
    while i < n:
        c = cmd[i]
        if in_sq:
            in_sq = c != "'"
        elif c == "\\":
            i += 1
        elif c == '"':
            in_dq = not in_dq
        elif c == "`" and in_dq:
            return True
        elif in_dq:
            pass
        elif c == "'":
            in_sq = True
        elif c == "#" and (i == 0 or cmd[i - 1] in " \t\n;&|()"):
            j = cmd.find("\n", i)
            i = n if j < 0 else j
            continue
        elif c == "<" and cmd.startswith("<<", i) and not cmd.startswith("<<<", i):
            m = _BACKTICK_HEREDOC.match(cmd, i)
            if m:
                pending.append((m.group(2) or m.group(3) or m.group(4), bool(m.group(1))))
                i = m.end()
                continue
        elif c == "\n" and pending:
            i += 1
            for delim, strip in pending:
                while i < n:
                    j = cmd.find("\n", i)
                    line = cmd[i : n if j < 0 else j]
                    i = n if j < 0 else j + 1
                    if (line.lstrip("\t") if strip else line) == delim:
                        break
            pending = []
            continue
        i += 1
    return False


def heredoc_guard(event: HarnessEvent) -> GuardDecision:
    """Avisa ante acento grave dentro de comillas dobles (Bash/Monitor) y ante heredoc con doble barra invertida."""
    if event.tool_name not in _SHELL_TOOLS:
        return GuardDecision("heredoc_guard", DecisionKind.ALLOW)
    cmd = str(event.tool_input.get("command") or "")
    if event.tool_name in _BACKTICK_TOOLS and "`" in cmd and _backtick_in_double_quotes(cmd):
        return GuardDecision(
            "heredoc_guard",
            DecisionKind.WARN,
            "[backtick] There is a backtick inside double quotes: bash runs it as a command, and the text arrives cut "
            "with no error. Use single quotes for the text, or write the message to a file with Write and pass it with "
            "-F; if you did want to run a command, use $(...).",
        )
    if _HEREDOC.search(cmd) and _DOUBLE_BACKSLASH.search(cmd):
        return GuardDecision(
            "heredoc_guard",
            DecisionKind.WARN,
            "[heredoc] Heredoc with '\\\\': write the script to a file with Write, or escapes can break.",
        )
    return GuardDecision("heredoc_guard", DecisionKind.ALLOW)


def evidence_guard(event: HarnessEvent) -> GuardDecision:
    """Exige conteo positivo o veredicto solo en ejecutores reales síncronos."""
    if event.event_type is not EventType.POST_TOOL or event.tool_name not in _SHELL_TOOLS:
        return GuardDecision("evidence_guard", DecisionKind.ALLOW)
    cmd = str(event.tool_input.get("command") or "").strip()
    if not cmd or not _RUNNER_PREFIX.match(cmd):
        return GuardDecision("evidence_guard", DecisionKind.ALLOW)
    if event.tool_input.get("background") is True or cmd.endswith("&") or "start-process" in cmd.lower():
        return GuardDecision("evidence_guard", DecisionKind.ALLOW)

    # Una respuesta en dict llega como JSON, con el salto de línea escrito `\n`: pegado al recuento, la `n` lo tapa.
    output = extract_tool_output(None, event.raw).replace("\\n", "\n")
    if _EVIDENCE_POSITIVE.search(output):
        return GuardDecision("evidence_guard", DecisionKind.ALLOW)
    return GuardDecision(
        "evidence_guard",
        DecisionKind.WARN,
        "[evidence] The test runner ended with no positive count and no verdict in its output.",
    )


# Más larga no la escribe nadie a propósito, y resolver una de miles de carpetas cuesta segundos.
_LONGEST_PATH = 2_000
_LONG_PATH_REASON = "The path is too long to tell where it writes"


def _norm_win_path(raw: str, cwd: str = "") -> str:
    cleaned = raw.strip().strip("\"'")
    cleaned = re.sub(r"^[\\/]{2}[?.][\\/]", "", cleaned)
    cleaned = re.sub(r"::\$data$", "", cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.replace("/", "\\")
    if not ntpath.isabs(cleaned) and cwd:
        cleaned = ntpath.join(cwd, cleaned)
    normed = ntpath.normpath(cleaned)
    parts = normed.split("\\")
    normed = "\\".join(parts[:1] + [p.rstrip(". ") for p in parts[1:]])
    return normed.lower()


# U14 (SPEC §0.5): los ajustes de Claude Code (`~\.claude\settings*.json` y `<repo>\.claude\settings*.json`) solo
# los cambia el dueño o `harness deploy`; un agente que edita sus propios ajustes se quita los frenos él solo.
_SETTINGS_REASON = "Claude Code settings are protected: only the person or `harness deploy` changes them"
_SETTINGS_BASENAME = re.compile(r"(?i)^settings[^\\/]*\.json$")
_SETTINGS_IN_CMD = re.compile(r"""(?i)\.claude[\\/]+settings[^\s\\/;|&<>"'`]*\.json(?![\w.])""")
_SETTINGS_EXTRA_WRITE = re.compile(
    r"(?i)\b(?:write|append)all(?:text|lines|bytes)\b|" + _first_then(r"\bgit\b", r"\n", r"\b(?:checkout|restore)\b")
    + "|" + _first_then(r"\bopen\s*\(", ")", r"""['"][wax]""")
)
_COPY_VERB_NAMES = frozenset({"cp", "copy", "copy-item", "cpi"})


def _is_settings_path(raw: str, cwd: str = "") -> bool:
    parts = _norm_win_path(raw, cwd=cwd).split("\\")
    return len(parts) >= 2 and parts[-2] == ".claude" and bool(_SETTINGS_BASENAME.match(parts[-1]))


def _settings_write_in_command(cmd: str, cwd: str = "") -> str | None:
    """Devuelve la ruta de ajustes que el comando escribe, mueve o borra de forma evidente (None si solo la lee)."""
    for segment in _SEGMENT_SPLIT.split(cmd):
        for m in _REDIR_TARGET.finditer(segment):
            raw = next((grp for grp in m.groups() if grp), "")
            if raw and _is_settings_path(raw, cwd):
                return raw
        mention = _SETTINGS_IN_CMD.search(segment)
        if not mention:
            continue
        if _SETTINGS_EXTRA_WRITE.search(segment):
            return mention.group(0)
        verbs = {v.group(0).lower() for v in _WRITE_VERBS.finditer(segment)}
        if _SED_IN_PLACE.search(segment):
            verbs.add("sed -i")
        if not verbs:
            continue
        if verbs <= _COPY_VERB_NAMES:
            # Copiar DESDE los ajustes es leerlos; solo cuenta si el destino es un fichero de ajustes.
            toks = segment.split()
            low = [tk.lower() for tk in toks]
            dest = toks[low.index("-destination") + 1] if "-destination" in low[:-1] else (toks[-1] if toks else "")
            if _SETTINGS_IN_CMD.search(dest):
                return mention.group(0)
            continue
        return mention.group(0)
    return None


# B3 (2 dic): prefix_door_guard porta el algoritmo de `prefix_door_hook.py` de v1 para que v1 deje de correr (PORTED).
# Una comparativa sintética dio 29 escrituras que v1 negaba y v2 no: rutas con `~`, `$HOME`, `$env:USERPROFILE` o
# `/c/`, barras dobles, el nombre relativo al cwd, la ruta asignada a una variable que otro segmento escribe y verbos
# que v2 no tenía. Se porta igual salvo una cosa: `open(` solo cuenta como escritura con modo w/a/x/+ (v1 negaba
# también leer la copia con `open(...)`). Los huecos que v1 declara siguen: ruta construida por partes y escritura
# desde un script que no nombra la ruta. Falso positivo que v1 declara y se hereda: copiar DESDE la copia con
# `cp`/`Copy-Item`/`shutil.` se niega (se lee con `cat`/`Get-Content`). Cifras en SIM-004.
_PREFIX_TOKEN = re.compile(r"[\s'\"`=,()<>|;{}\[\]]+")
_PREFIX_ASSIGN = re.compile(
    r"^\s*(?:set\s+|export\s+|local\s+|declare\s+(?:-\w+\s+)?|\[\w+\]\s*)?\$?[\w:.{}]+\s*=(?!=)"
)
_PREFIX_WRITE_VERBS = re.compile(
    r"(?<![\w.\\/-])(?:set-content|add-content|out-file|clear-content|remove-item|move-item|"
    r"rename-item|copy-item|new-item|set-item|tee-object|sc|ac|clc|ri|rni|mi|cpi|ni|rm|rmdir|rd|"
    r"del|erase|mv|move|cp|copy|ren|rename|tee|xcopy|robocopy|truncate|install|ln|mklink|"
    r"attrib|icacls|takeown|dd)(?![\w-])"
    r"|" + _first_then(r"\b(?:sed|perl)\b", "|;&", r"\s-[a-z]*i\b") +
    r"|\[io\.file\]::\w*(?:write|append|delete|move|copy|replace|create)\w*|system\.io\.file"
    r"|" + _first_then(r"\bopen\s*\(", ")", r"""['"][rbt]*[wax+][bt+]*['"]""")
    + r"|\.write\s*\(|write_text|write_bytes|\bshutil\."
    r"|\bos\.(?:replace|rename|remove|unlink|truncate)"
)
_PREFIX_TAIL = r"(?=$|[\s'\"`;,)|<>&:]|\.+(?:$|[\s'\"`;,)|<>&]))"
# Lo que imprime un `echo` es texto: nombrar ahí una copia no la escribe (el destino lo mira la redirección).
_PREFIX_TEXT_COMMAND = re.compile(r"^\s*+(?:[({]\s*+)?(?:echo|printf|write-output|write-host|write)(?=\s|$)")


def _quote_split(text: str) -> tuple[str, str]:
    """(lo de fuera de comillas, lo de dentro de comillas dobles); lo de comillas simples se descarta. Una `'` dentro
    de comillas dobles es un carácter más; una comilla sin cerrar deja el resto dentro (bash y PowerShell no ejecutan
    una orden con comillas sin cerrar)."""
    out: list[str] = []
    inner: list[str] = []
    state = ""
    for ch in text:
        if not state:
            if ch in "'\"":
                state = ch
            else:
                out.append(ch)
        elif ch == state:
            state = ""
        elif state == '"':
            inner.append(ch)
    return "".join(out), "".join(inner)


def _segment_may_execute(seg: str) -> bool:
    """True si el texto de un `echo` puede ejecutarse: `(`, `<(`/`>(` o `` ` `` fuera de comillas, o `$(` y `` ` ``
    dentro de comillas dobles (bash y PowerShell los expanden ahí). Entre comillas simples todo es literal."""
    outside, inner = _quote_split(seg)
    return "(" in outside or "`" in outside or "$(" in inner or "`" in inner


def _text_may_execute(cmd: str) -> bool:
    """True si en algún sitio de la orden hay `$(` o `` ` `` que bash o PowerShell expandan (no entre comillas
    simples)."""
    outside, inner = _quote_split(cmd)
    return "$(" in outside or "`" in outside or "$(" in inner or "`" in inner
# `~/.harness/config.toml` (capa y perfil) va en el mismo conjunto que lo desplegado, pero no tiene canónico que
# editar: lo cambia la persona desde su terminal (C12).
_PREFIX_CONFIG_TAIL = "\\.harness\\config.toml"
_PREFIX_CONFIG_REASON = (
    "The harness config is protected: the person picks the overlay and the profile from their own terminal (harness "
    "install/uninstall, or by editing config.toml)"
)


# Lo que un runtime carga solo como instrucciones (`autoload_rel_home` de los drivers) se protege aunque no esté
# desplegado: un fichero nuevo en `~/.claude/rules/` sería una regla permanente que el agente se pone a sí mismo. Solo
# las del home: las `.claude/rules/` de un proyecto son trabajo normal.
_PREFIX_AUTOLOAD_REASON = (
    "The runtime loads these instructions in every session: edit the source and deploy (the template in `adapters/`, of "
    "the harness or of your overlay, or the decision with `harness decide`, and then `py -X utf8 -m harness deploy`)"
)
_PREFIX_DEPLOY_HINT = "edit the source and deploy"
_PREFIX_CD = re.compile(
    r"^\s*+(?:[({]\s*+)?(?:cd|chdir|pushd|sl|set-location|push-location)\s++(?:\\d\s++|-(?:literal)?path(?:\s++|:))?"
    r"(?:\"([^\"]*)\"|'([^']*)'|([^\s)}]+))"
)


@lru_cache(maxsize=1)
def _autoload_rel_home() -> tuple[str, ...]:
    specs = load_driver_specs(core_drivers_dir(code_root_of_package()))
    return tuple(dict.fromkeys(rel for spec in specs.values() for rel in spec.autoload_rel_home))


def _prefix_key(raw: str, cwd: str, home: str) -> tuple[str, str]:
    """(clave en minúsculas, ruta normalizada): como `_norm_win_path`, más `~`, `/c/` y `\\ruta` sin unidad."""
    r = raw.strip().strip("\"'")
    r = re.sub(r"^[\\/]{2}[?.][\\/]", "", r)
    r = re.sub(r"::\$data$", "", r, flags=re.IGNORECASE)
    r = r.replace("/", "\\")
    m = re.match(r"^\\(?:mnt\\)?([a-zA-Z])(?:\\|$)(.*)$", r)
    if m:
        r = m.group(1) + ":\\" + m.group(2)
    if r == "~" or r.startswith("~\\"):
        r = home + r[1:]
    if re.match(r"^\\(?!\\)", r):
        r = ntpath.splitdrive(cwd or home)[0] + r
    if not ntpath.isabs(r) and cwd:
        r = ntpath.join(cwd, r)
    r = ntpath.normpath(r)
    parts = r.split("\\")
    r = "\\".join(parts[:1] + [p.rstrip(". ") for p in parts[1:]])
    if "~" in r:  # `C:\\PROGRA~1`: el nombre corto 8.3 de una ruta que existe es la misma ruta
        r = _win_long_path(r)
    return r.lower(), r


def _win_long_path(path: str) -> str:
    """La ruta larga de un nombre corto 8.3 (`GetLongPathNameW`); si no existe, no es Windows o falla, la misma."""
    if os.name != "nt":
        return path
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetLongPathNameW(path, buf, 1024)
    except (OSError, AttributeError, ValueError):
        return path
    return buf.value if 0 < n < 1024 else path


def _prefix_prepare(text: str, home: str) -> str:
    """Expande las variables del home y `~`, pasa `/c/` a `c:\\`, unifica barras y pasa a minúsculas."""
    drive, rest = ntpath.splitdrive(home)
    for pattern, value in (
        (r"\$\{?env:homedrive\}?", drive), (r"\$\{?env:homepath\}?", rest),
        (r"\$\{?env:userprofile\}?", home), (r"\$\{?env:home\}?", home),
        (r"%userprofile%", home), (r"\$\{home\}", home), (r"\$home(?![\w])", home),
        (r"\$\{?userprofile\}?(?![\w])", home),
    ):
        text = re.sub(pattern, lambda _m, v=value: v, text, flags=re.IGNORECASE)
    text = re.sub(r"(?<![\w$%.\-])~(?=[\\/\s'\"`;|&)]|$)", lambda _m: home, text)
    text = re.sub(r"(?<![\w.\-:])/(?:mnt/)?([a-zA-Z])/", lambda m: m.group(1) + ":\\\\", text)
    text = text.replace("\\\\?\\", "").replace("/", "\\")
    text = re.sub(r"\\{2,}", r"\\", text)
    return text.replace("\\?\\", "").lower()


_PATH_WORK = 8  # lo que cuesta resolver una ruta, en palabras leídas


def make_prefix_door_guard(
    deployed_paths: Iterable[Path], home: str | None = None
) -> Callable[[HarnessEvent], GuardDecision]:
    """Construye una guarda que impide editar copias desplegadas en runtimes y la config del arnés.

    `home` (para `~` y `$HOME`) sale de `Path.home()`, igual que lo desplegado (`hook_cli._deployed_paths`).
    Protege también lo que los runtimes cargan solo desde el home (`_autoload_rel_home`), esté desplegado o no.
    Límites conocidos: una redirección a una variable (`f=<copia>; echo x > $f`) no se resuelve (la asignación solo
    cuenta si otro segmento lleva un verbo de escritura, regla c); un comodín que abarca la carpeta (`~/.claude/r*`) o
    una carpeta que la contiene (`rm -rf ~/.claude`) no cuentan aquí."""
    home = home or str(Path.home())
    deployed = tuple(str(p) for p in deployed_paths)
    keyed = tuple(_prefix_key(p, "", home) for p in deployed)
    targets = tuple(k for k, _ in keyed)
    autoload = _autoload_rel_home()
    originals = deployed + tuple("~/" + rel for rel in autoload)  # un índice >= len(targets) es de `autoload`
    home_key = _prefix_key(home, "", home)[0]
    auto_bodies = tuple(
        re.escape(home_key.rstrip("\\")) + "".join(
            r"\\" + (r"[^\\]+" if part == "*" else re.escape(part)) for part in rel.lower().strip("/").split("/"))
        for rel in autoload
    )
    auto_keys = tuple(re.compile(b + (r"(?:\\.*)?" if rel.endswith("/") else ""), re.DOTALL)
                      for b, rel in zip(auto_bodies, autoload))
    auto_names = frozenset(rel.lower().strip("/").split("/")[-1] for rel in autoload)

    def _why(i: int, default: str) -> str:
        if i >= len(targets):
            return _PREFIX_AUTOLOAD_REASON
        return _PREFIX_CONFIG_REASON if targets[i].endswith(_PREFIX_CONFIG_TAIL) else f"{default}; {_PREFIX_DEPLOY_HINT}"

    def _auto_index(key: str) -> int | None:
        return next((len(targets) + i for i, pat in enumerate(auto_keys) if pat.fullmatch(key)), None)
    real_paths = tuple(r for _, r in keyed)
    basenames = frozenset(ntpath.basename(t) for t in targets)
    patterns = tuple(re.compile(re.escape(t) + _PREFIX_TAIL) for t in targets) + tuple(
        re.compile(b + (r"(?:(?=\\)|" + _PREFIX_TAIL + ")" if rel.endswith("/") else _PREFIX_TAIL))
        for b, rel in zip(auto_bodies, autoload)
    )

    def _index(raw: str, cwd: str, samefile: bool, auto: bool = True) -> int | None:
        key, real = _prefix_key(raw, cwd, home)
        if key in targets:
            return targets.index(key)
        if auto and raw[:1] not in "$%" and raw != "nul":  # `2>$null` en la carpeta no es un fichero suyo
            i = _auto_index(key)
            if i is not None:
                return i
        if samefile:
            for i, target in enumerate(real_paths):
                try:
                    if os.path.exists(real) and os.path.exists(target) and os.path.samefile(real, target):
                        return i
                except (OSError, ValueError):
                    continue
        return None

    def _named(segment: str, cwd: str, inside: bool, budget: _Budget, auto: bool = True) -> list[int]:
        found = [i for i, pat in enumerate(patterns) if pat.search(segment)]
        toks = [t for t in _PREFIX_TOKEN.split(segment) if t.strip()]
        for n, tok in enumerate(toks):
            base = re.sub(r"::\$data$", "", tok.strip().rstrip(". "))
            if not base:
                continue
            if ntpath.basename(base) in basenames:
                budget._spend(_PATH_WORK)
                i = _index(base, cwd, samefile=True, auto=auto)
            elif auto and (not auto_names.isdisjoint(base.split("\\")) or (
                # Dentro de la carpeta, cualquier palabra relativa puede ser un fichero suyo; la orden y sus opciones no.
                inside and n > 0 and not base.startswith("-") and not _PREFIX_WRITE_VERBS.fullmatch(base)
            )):
                budget._spend(_PATH_WORK)
                i = _index(base, cwd, samefile=False)
            else:
                continue
            if i is not None and i not in found:
                found.append(i)
        return found

    def _cwds(segments: list[str], cwd: str, budget: _Budget) -> list[tuple[str, ...]]:
        """Los directorios desde los que mirar cada segmento: el de la llamada y, tras un `cd` que se entiende, el suyo
        (el último es el efectivo: lo de `autoload` solo se mira desde ese, o `cd proyecto` negaría sus `rules/`)."""
        out: list[tuple[str, ...]] = []
        cur = cwd
        for seg in segments:
            out.append((cwd,) if cur == cwd else (cwd, cur))
            m = _PREFIX_CD.match(seg)
            arg = next((g for g in m.groups() if g), "") if m else ""
            if arg and arg != "-" and "$" not in arg and "%" not in arg:
                budget._spend(_PATH_WORK + len(cur) // 100)  # mil `cd a` hacen una ruta de mil carpetas
                cur = _prefix_key(arg, cur, home)[1]
        return out

    def _shell_hit(cmd: str, cwd: str) -> GuardDecision | None:
        # `>|` y `>&` son redirecciones: que la `|` o el `&` no partan la orden antes del destino.
        prepared = re.sub(r">&(?!\d)", ">", re.sub(r">\|", ">", _prefix_prepare(cmd, home)))
        segments = [s for s in _SEGMENT_SPLIT.split(prepared) if s.strip()]
        budget = _Budget()
        budget._spend(len(segments))
        # Con una tubería o una sustitución, el texto de un `echo` puede acabar ejecutado: entonces cuenta como siempre.
        text_inert = "|" not in prepared.replace("||", "") and "$(" not in prepared and "`" not in prepared
        dirs = _cwds(segments, cwd, budget)
        inside = {b: bool(b) and _auto_index(_prefix_key(b, "", home)[0]) is not None for b in {b for bs in dirs for b in bs}}
        for seg, bases in zip(segments, dirs):  # (a) redirección hacia una copia
            for m in _REDIR_TARGET.finditer(seg):
                raw = next((g for g in m.groups() if g), "")
                budget._spend(_PATH_WORK)
                found = (_index(raw, b, samefile=False, auto=b is bases[-1]) for b in bases) if raw else ()
                i = next((h for h in found if h is not None), None)
                if i is not None:
                    return GuardDecision(
                        "prefix_door_guard", DecisionKind.DENY,
                        f"{_why(i, 'Redirection blocked: it writes to a deployed copy')} ({raw})",
                    )
        named = [list(dict.fromkeys(i for b in bases for i in _named(s, b, inside[b], budget, auto=b is bases[-1])))
                 for s, bases in zip(segments, dirs)]
        for seg, hits in zip(segments, named):  # (b) nombra una copia y escribe (no en el texto de un `echo`)
            if text_inert and _PREFIX_TEXT_COMMAND.match(seg) and not _segment_may_execute(seg):
                continue
            if hits and _PREFIX_WRITE_VERBS.search(seg):
                return GuardDecision(
                    "prefix_door_guard", DecisionKind.DENY,
                    f"{_why(hits[0], 'Write blocked: it is a deployed copy')} ({originals[hits[0]]})",
                )
        assigned = [k for k, hits in enumerate(named) if hits and _PREFIX_ASSIGN.match(segments[k])]
        writers = [j for j, seg in enumerate(segments) if _PREFIX_WRITE_VERBS.search(seg)] if assigned else []
        for k in assigned:  # (c) la asigna a una variable; otro segmento escribe
            hits = named[k]
            if writers and writers != [k]:
                return GuardDecision(
                    "prefix_door_guard", DecisionKind.DENY,
                    f"{_why(hits[0], 'Write blocked: a variable holds a deployed copy')} "
                    f"({originals[hits[0]]})",
                )
        return None

    def _guard(event: HarnessEvent) -> GuardDecision:
        ti = event.tool_input
        if event.tool_name in _FILE_TOOLS:
            if any(len(str(ti.get(key) or "")) > _LONGEST_PATH for key in ("file_path", "notebook_path")):
                return GuardDecision("prefix_door_guard", DecisionKind.DENY, _LONG_PATH_REASON)
            raw_settings = str(ti.get("file_path") or ti.get("notebook_path") or "")
            if raw_settings and _is_settings_path(raw_settings, event.cwd):
                return GuardDecision("prefix_door_guard", DecisionKind.DENY, f"{_SETTINGS_REASON} ({raw_settings})")
        elif event.tool_name in _SHELL_TOOLS:
            hit = _settings_write_in_command(str(ti.get("command") or ""), event.cwd)
            if hit:
                return GuardDecision("prefix_door_guard", DecisionKind.DENY, f"{_SETTINGS_REASON} ({hit})")
        if event.tool_name in _FILE_TOOLS:
            for key in ("file_path", "notebook_path"):
                raw_path = str(ti.get(key) or "")
                if not raw_path.strip():
                    continue
                i = _index(raw_path, event.cwd or "", samefile=True)
                if i is None:  # por un enlace con otro nombre a una carpeta protegida
                    real = os.path.realpath(_prefix_key(raw_path, event.cwd or "", home)[1])
                    i = _auto_index(_prefix_key(real, "", home)[0])
                if i is not None:
                    return GuardDecision(
                        "prefix_door_guard",
                        DecisionKind.DENY,
                        f"{_why(i, 'Write blocked: it is a deployed copy')} ({raw_path})",
                    )
            return GuardDecision("prefix_door_guard", DecisionKind.ALLOW)

        if event.tool_name in _SHELL_TOOLS:
            cmd = str(ti.get("command") or "")
            if cmd.strip():
                try:
                    hit = _shell_hit(cmd, event.cwd or "")
                except _TooComplex:
                    hit = GuardDecision("prefix_door_guard", DecisionKind.DENY, "The command is too long or tangled to "
                                        "check which protected files it writes: split it into several")
                if hit is not None:
                    return hit
        return GuardDecision("prefix_door_guard", DecisionKind.ALLOW)

    return _guard


# --- harness_self_guard (Tarea 20; C5 y C12) -----------------------------------------------------------------------
# El perfil y la instalación son decisión de la persona, no del agente. Guarda nueva y siempre activa (autoprotección)
# en vez de ampliar otra: `package_install_guard` lleva perfil (C12 no deja que una pieza marcada proteja al arnés) y
# lee lo que declara el proyecto del cwd, y `confirm_guard` solo corre con las de Ola 2 y no ve `mv`/`Move-Item`.
#  - `harness install|uninstall` lanzados por el agente: `ask` solo con un modo de permisos y un entrypoint con
#    persona conocidos (lista de permitidos); cualquier otro, también uno nuevo o ninguno, `deny`.
#  - `pip`/`pipx`/`uv tool` que desinstalan el arnés o instalan otro `harness` encima (por nombre, por su code_root,
#    por el `pyproject.toml` de una carpeta o por el nombre de una rueda, un sdist o una URL) y mover o borrar el
#    code_root, una carpeta que lo contiene, su paquete `harness/`, su `pyproject.toml` o `~/.harness`: `deny`
#    siempre. Con el paquete fuera, el hook `PreToolUse` falla cerrado y el agente se queda sin herramientas (C5);
#    sin `~/.harness`, el perfil cae a `general` sin preguntar a nadie (C12).
# Límites conocidos (la guarda lee el texto de la orden, no la ejecuta):
#  - una ruta construida por partes o guardada en una variable de otra llamada, una orden repartida en varias
#    llamadas, `iex ('a' + 'b')` y cualquier texto que solo existe al ejecutarse;
#  - `find … -delete`/`xargs rm` (el destino llega por la entrada) y `pip install -r` (solo se lee la lista de
#    `uninstall`);
#  - `git rm -r harness` o `git clean -fdx` dentro del code_root: git lo recupera (`git checkout`/`git restore`);
#  - un enlace (`New-Item -ItemType SymbolicLink`, `mklink /J`) que pone otra carpeta en `~/.harness`;
#  - `sudo -u usuario rm …`: solo se saltan las opciones de un envoltorio, no sus valores salvo `-u -g -n -s -k` (y, tras
#    `env`, `-C`, `--chdir` y `--unset`);
#  - `gci <code_root> -Filter *.log | Remove-Item` se niega aunque solo borre lo filtrado (cuenta toda la carpeta).
_SELF_GUARD_ID = "harness_self_guard"
# Lista de permitidos: un modo de permisos nuevo o ausente no garantiza que la persona vea la pregunta.
_ASK_PERMISSION_MODES = frozenset({"default", "acceptEdits", "plan"})
# Un `${…}` más largo se parte en trozos con `{`, que ninguna guarda da por literal; sin tope, mil `${` sin cerrar se releen.
_SELF_WORD = re.compile(r"""(?:"[^"]*"|'[^']*'|\$\{[^}\s]{0,256}\}|[^\s"'(){}`])+|[(){}`]""")
_SELF_WORD_PART = re.compile(r""""([^"]*)"|'([^']*)'|([^"']+)""")
_SELF_PYTHON = re.compile(r"(?i)^(?:py|pythonw?(?:\d+(?:\.\d+)*)?)(?:\.exe)?$")
_SELF_PIP = re.compile(r"(?i)^pip(?:\d+(?:\.\d+)*)?(?:\.exe)?$")
_SELF_TEXT_COMMANDS = frozenset({"echo", "printf", "write-output", "write-host", "write"})
# Tras estas palabras empieza otra orden: `cmd /c X`, `bash -c "X"`, `sudo X`, `if (…) { X }`, `Start-Process X`.
_SELF_LAUNCH_FLAGS = frozenset({
    "-c", "/c", "/k", "-command", "--command", "-lc", "-ic", "-argumentlist", "-args",
    "eval", "iex", "invoke-expression",
})
_SELF_SHELLS = frozenset({"bash", "sh", "zsh", "dash", "cmd", "powershell", "pwsh", "wsl"})
_SELF_WRAPPERS = _SELF_LAUNCH_FLAGS | frozenset({
    "&", "call", "sudo", "command", "nohup", "time", "env", "exec", "start", "start-process", "-filepath",
    "nice", "timeout", "busybox", "stdbuf", "{", "(", "then", "do", "else",
})
# Opciones de un envoltorio que llevan valor (`nice -n 10`, `timeout -s KILL 5`, `sudo -u root`).
_SELF_WRAPPER_OPTS_WITH_ARG = frozenset({"-u", "-g", "-n", "-s", "-k"})
# Las de `env`: `-C carpeta` corre la orden en otra carpeta; `-iC carpeta` y `-iu X` son la misma opción tras otras sin valor.
# Solo tras `env`: `sh -C` (noclobber) no lleva valor, y saltarse la palabra siguiente se saltaría un `-c`.
_ENV_OPT_WITH_ARG = re.compile(r"--chdir|--unset|-[iv0]*[Cu]")
_ENV_CHDIR_JOINED = re.compile(r"--chdir=(.+)|-[iv0]*C(.+)")
_SELF_CD = frozenset({"cd", "pushd", "set-location", "sl", "chdir", "push-location"})
_SELF_CD_BACK = frozenset({"popd", "pop-location"})
# `powershell -EncodedCommand <b64>` y sus abreviaturas (`-e`, `-ec`, `-enc`…): el texto va en base64 de UTF-16LE.
_SELF_PWSH = re.compile(r"(?i)\b(?:powershell|pwsh)(?:\.exe)?\b")
_SELF_PWSH_END = re.compile(r"[|;&\n]")
_SELF_ENCODED = re.compile(
    r"(?i)\s([-/](?:ec|e(?:n(?:c(?:o(?:d(?:e(?:d(?:c(?:o(?:m(?:m(?:a(?:n(?:d)?)?)?"
    r")?)?)?)?)?)?)?)?)?)?)\s+)('[^']*'|\"[^\"]*\"|[^\s'\"]+)"
)
# Huella fija en el código: los subpaquetes de `harness/` (más los que haya en disco con `__init__.py`).
_SELF_SUBPACKAGES = ("context", "execution", "governance", "lifecycle", "observability", "tools", "verification")
_SELF_PACKAGE_FILES = ("__init__.py", "__main__.py", "_hook_entry.py")
_PY_OPTS_WITH_ARG = frozenset({"-X", "-W", "-Q"})
_PIP_OPTS_WITH_ARG = frozenset({
    "--python", "--proxy", "--log", "--cache-dir", "--cert", "--client-cert", "--timeout", "--retries",
    "--exists-action", "--trusted-host", "--src", "--root", "--prefix", "--target", "-t", "-i", "--index-url",
    "--extra-index-url", "-f", "--find-links", "-c", "--constraint", "-r", "--requirement", "--upgrade-strategy",
    "--python-version", "--platform", "--implementation", "--abi", "--only-binary", "--no-binary", "--report",
    "--progress-bar", "-C", "--config-settings", "--global-option", "-d", "--dest",
})
_SELF_DELETE = frozenset({"rm", "rmdir", "rd", "del", "erase", "remove-item", "ri"})
_SELF_MOVE_LAST_IS_DEST = frozenset({"mv", "move", "ren", "rename"})
_SELF_MOVE_PS = frozenset({"move-item", "mi", "rename-item", "rni"})
_SELF_COPY = frozenset({"cp", "copy", "copy-item", "cpi", "xcopy", "robocopy"})  # solo su destino cuenta
_SELF_MOVERS = _SELF_DELETE | _SELF_MOVE_LAST_IS_DEST | _SELF_MOVE_PS | _SELF_COPY
_SELF_LISTERS = frozenset({"get-childitem", "gci", "ls", "dir"})  # `X | Remove-Item` borra los hijos de X
_SELF_ITEM_GETTERS = frozenset({"get-item", "gi"})
_PS_PATH_PARAMS = frozenset({"-path", "-literalpath", "-lp"})
_PS_VALUE_PARAMS = frozenset({"-filter", "-include", "-exclude", "-credential"})
_SELF_PY_MOVE = re.compile(
    r"""(?:rmtree|shutil\.move|os\.(?:rename|replace|removedirs|rmdir))\s*\(\s*[rRbBuU]?["']([^"']+)["']"""
)
# `py -c "from harness.__main__ import main; main(['install'])"`: el CLI llamado desde código Python.
_SELF_PY_IMPORT = re.compile(r"\b(?:from|import)\s+harness(?:\.__main__)?\b|run_module\(\s*['\"]harness")
_SELF_PY_SUB = re.compile(r"""['"](install|uninstall)['"]""")
_SELF_PY_C = re.compile(
    r"""(?i)(?:^|[|;&])(?>(?:[^|;&]*?[\s("'])??(?:py|pythonw?[\d.]*)(?:\.exe)?\s)(?:[^|;&]*\s)?-c\s""")
_SELF_SPLIT = re.compile(r"(\|\||&&|[;\r\n&]|\|)")
_SELF_URL = re.compile(r"(?i)^(?:[a-z]+\+)?(?:https?|ssh|git|file)://")
_SELF_ARCHIVE_EXT = re.compile(r"(?i)\.(?:git|whl|zip|tar\.gz|tgz|tar\.bz2|tar\.xz|tar)$")


def _self_basename(tok: str) -> str:
    return tok.replace("\\", "/").rpartition("/")[2].lower()


def _self_name(tok: str) -> str:
    return _self_basename(tok).removesuffix(".exe")


def _self_words(text: str) -> list[str]:
    """Palabras respetando las comillas (`har""ness` es `harness`; una ruta con espacios entre comillas, una palabra);
    `( ) { }` y el acento grave sin comillas van sueltos. Una comilla sin cerrar se descarta. En una palabra con
    comillas, la coma de fuera de ellas separa: es un array de PowerShell (`-ArgumentList '-c','Remove-Item …'`)."""
    out: list[str] = []
    for w in _SELF_WORD.findall(text):
        if '"' not in w and "'" not in w:
            out.append(w)
            continue
        parts = _SELF_WORD_PART.findall(w)
        if "," not in w:
            out.append("".join(a or b or c for a, b, c in parts))
            continue
        cur = ""
        for a, b, c in parts:
            if not c:
                cur += a or b
                continue
            pieces = c.split(",")
            cur += pieces[0]
            for piece in pieces[1:]:
                if cur:
                    out.append(cur)
                cur = piece
        if cur:
            out.append(cur)
    return out


def _self_split_params(words: list[str]) -> list[str]:
    """`-LiteralPath:C:\\x` y `-Path:"C:\\x"` son el parámetro y su valor: dos palabras; `cmd /crd …` es `cmd /c rd …`."""
    out: list[str] = []
    for w in words:
        m = re.match(r"^(-[A-Za-z]+):(.+)$", w)
        if not m and out and _self_name(out[-1]) == "cmd":
            m = re.match(r"(?i)^(/[ck])(.+)$", w)
        out.extend(m.groups() if m else (w,))
    return out


def _expand_encoded(cmd: str) -> tuple[str, bool]:
    """La orden con cada `powershell -EncodedCommand <b64>` cambiado por `powershell -c <texto>`; True si alguno no
    se puede decodificar (base64 de UTF-16LE)."""
    import base64
    import binascii

    out, done = [], 0
    shell, flag = _SELF_PWSH.search(cmd), None
    while shell:
        if flag is None or flag.start() < shell.end():
            flag = _SELF_ENCODED.search(cmd, shell.end())
            if flag is None:
                break
        stop = _SELF_PWSH_END.search(cmd, shell.end())
        if stop and stop.start() < flag.start():  # la opción es de otra orden
            shell = _SELF_PWSH.search(cmd, stop.end())
            continue
        try:
            text = base64.b64decode(flag.group(2).strip("'\""), validate=True).decode("utf-16-le")
        except (binascii.Error, ValueError, UnicodeDecodeError):
            return cmd, True
        out += [cmd[done:flag.start(1)], f"-c {text}"]
        done = flag.end()
        shell = _SELF_PWSH.search(cmd, done)
    return "".join(out) + cmd[done:], False


def _self_flatten(words: list[str], depth: int = 0, *, every: bool = False) -> list[str]:
    """Abre en su sitio el texto que otra orden ejecuta: `bash -c "rm -rf X"`, `powershell -c "…"`, `-ArgumentList`,
    `eval`/`iex`; con `every`, todo texto entre comillas (el de un `echo` que una tubería o `$( )` puede ejecutar)."""
    out: list[str] = []
    for i, w in enumerate(words):
        prev = words[i - 1].lower() if i else ""
        if depth < 3 and (any(ch.isspace() for ch in w) or prev in _SELF_LAUNCH_FLAGS) and (
            every or prev in _SELF_LAUNCH_FLAGS or _self_name(prev) in _SELF_SHELLS
        ):
            out.extend(_self_flatten(_self_words(w), depth + 1, every=every))
        else:
            out.append(w)
    return out


def _self_option_like(w: str) -> bool:
    """Opción o valor de un envoltorio: `-n`, `10`, `5s`, `KILL`, `X=1`."""
    return w.startswith("-") or bool(re.fullmatch(r"\d+(?:\.\d+)?[smhd]?|[A-Z]{2,6}", w)) or bool(
        _PREFIX_ASSIGN.match(w + " "))


def _self_command_positions(words: list[str], wrappers: frozenset[str] = _SELF_WRAPPERS) -> list[int]:
    """Índices donde empieza una orden: la primera palabra y la que sigue a un envoltorio o lanzador (`cmd /c`, `-c`,
    `{`, `sudo`, `nice -n 10`, `timeout 5`, un shell con sus opciones). `git rm` o `docker rm` no cuentan: `rm` es su
    argumento."""
    out: list[int] = []
    expect, wrapped, skip_next, wrapper = True, False, False, ""
    for i, w in enumerate(words):
        low = w.lower()
        if skip_next:
            skip_next = False
            continue
        if expect:
            if wrapper == "env" and _ENV_OPT_WITH_ARG.fullmatch(w):  # antes que los lanzadores: `-C` no es `-c`
                skip_next = True
                continue
            if low in wrappers or _PREFIX_ASSIGN.match(w + " "):
                wrapped = wrapped or low in wrappers
                wrapper = low if low in wrappers else wrapper
                continue
            if wrapped and _self_option_like(w):
                skip_next = w in _SELF_WRAPPER_OPTS_WITH_ARG
                continue
            out.append(i)
            expect = wrapped = _self_name(w) in _SELF_SHELLS
            continue
        if low in wrappers:
            expect = wrapped, wrapper = True, low
    return out


def _env_chdirs(words: list[str], lo: int, k: int) -> list[str]:
    """Las carpetas de cada `env -C carpeta` (o `--chdir`) entre `words[lo]` y la orden de `words[k]`, en orden: cada una
    relativa a la anterior. La orden corre allí; la sentencia sigue donde estaba."""
    out: list[str] = []
    in_env, m = False, lo
    while m < k:
        w = words[m]
        if w.lower() == "env":
            in_env = True
        elif in_env and _ENV_OPT_WITH_ARG.fullmatch(w):
            if (w == "--chdir" or w.endswith("C")) and m + 1 < k:
                out.append(words[m + 1])
            m += 1
        elif in_env and _ENV_CHDIR_JOINED.fullmatch(w):
            found = _ENV_CHDIR_JOINED.fullmatch(w)
            out.append(found.group(1) or found.group(2))
        elif in_env and not w.startswith("-") and not _PREFIX_ASSIGN.match(w + " "):
            in_env = False
        m += 1
    return out


def _self_module_calls(toks: list[str]) -> Iterable[tuple[str, list[str]]]:
    """`(módulo, lo que sigue)` de cada `python [opciones] -m <módulo>`, y `("harness", …)` para `python
    <…>\\harness\\__main__.py` o `python harness` (la carpeta del paquete como script)."""
    for i, tok in enumerate(toks):
        if not _SELF_PYTHON.match(_self_basename(tok)):
            continue
        j = i + 1
        while j < len(toks):
            opt = toks[j]
            if opt == "-m" and j + 1 < len(toks):
                yield toks[j + 1].lower(), toks[j + 2:]
                break
            if opt.startswith("-m") and len(opt) > 2:
                yield opt[2:].lower(), toks[j + 1:]
                break
            if opt in _PY_OPTS_WITH_ARG:
                j += 2
                continue
            if opt.startswith("-") and opt not in ("-", "-c"):
                j += 1
                continue
            parts = [p.lower() for p in re.split(r"[\\/]", opt.rstrip("\\/")) if p]
            if parts[-2:] == ["harness", "__main__.py"] or parts[-1:] == ["harness"]:
                yield "harness", toks[j + 1:]
            break


def _harness_subcommand(toks: list[str], raw: str) -> str | None:
    """`install`/`uninstall` si la orden lanza esa orden del CLI del arnés, esté donde esté."""
    for mod, rest in _self_module_calls(toks):
        if mod in ("harness", "harness.__main__"):
            sub = next((t.lower() for t in rest if not t.startswith("-")), None)
            if sub in ("install", "uninstall"):
                return sub
    for i, tok in enumerate(toks[:-1]):
        if _self_basename(tok) in ("harness", "harness.exe") and toks[i + 1].lower() in ("install", "uninstall"):
            return toks[i + 1].lower()
    if raw and _SELF_PY_C.search(raw) and _SELF_PY_IMPORT.search(raw):
        m = _SELF_PY_SUB.search(raw)
        if m:
            return m.group(1)
    return None


def _pip_name(req: str) -> str:
    return re.sub(r"[-_.]+", "-", re.split(r"[\[=<>!~;@\s]", req, maxsplit=1)[0]).lower()


def _looks_like_path(arg: str) -> bool:
    return bool(re.match(r"^(?:\.{1,2}(?:[\\/\[]|$)|[\\/~]|[A-Za-z]:)", arg)) or "/" in arg or "\\" in arg


def _archive_dist_name(base: str) -> str:
    """Nombre normalizado de una rueda, un sdist o un repo por su fichero: `harness-1.0-py3-none-any.whl` -> harness."""
    stem = _SELF_ARCHIVE_EXT.sub("", base)
    m = re.match(r"^(.+?)-\d", stem)
    return _pip_name(m.group(1) if m else stem)


def _pyproject_name(folder: str) -> str | None:
    """`[project].name` del `pyproject.toml` de la carpeta; None si no hay o no se puede leer."""
    import tomllib

    try:
        with open(ntpath.join(folder, "pyproject.toml"), "rb") as fh:
            name = tomllib.load(fh).get("project", {}).get("name")
    except (OSError, ValueError):
        return None
    return _pip_name(str(name)) if name else None


def _install_source_name(arg: str, cwd: str, home: str) -> str:
    """Nombre del paquete que instala una ruta o una URL: el `pyproject.toml` de la carpeta y, si no se lee, el nombre
    normalizado del fichero, la carpeta o la URL (`#egg=` manda)."""
    if _SELF_URL.match(arg):
        egg = re.search(r"[#&]egg=([\w.\-]+)", arg)
        if egg:
            return _pip_name(egg.group(1))
        last = re.sub(r"[#?].*$", "", arg).rstrip("/").rsplit("/", 1)[-1]
        return _archive_dist_name(re.sub(r"@.*$", "", last))
    real = _prefix_key(_prefix_prepare(re.sub(r"\[[^\]]*\]$", "", arg), home), cwd, home)[1]
    if os.path.isdir(real):
        return _pyproject_name(real) or _pip_name(ntpath.basename(real))
    return _archive_dist_name(ntpath.basename(real))


def _requirements_name_harness(arg: str, cwd: str, home: str) -> bool:
    """True si la lista de `-r` nombra `harness` o no se puede leer (ante la duda, como si lo nombrara)."""
    real = _prefix_key(_prefix_prepare(arg, home), cwd, home)[1]
    try:
        with open(real, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return True
    return any(_pip_name(ln.strip()) == "harness" for ln in lines if ln.strip() and not ln.lstrip().startswith("#"))


def _pip_hit(toks: list[str], cwd: str, root_key: str | None, home: str, budget: _Budget) -> str | None:
    """Motivo si una llamada a pip, pipx o `uv tool` de la lista desinstala el arnés o instala otro encima."""
    for i, tok in enumerate(toks):
        base = _self_basename(tok)
        if not (_SELF_PIP.match(base) or _self_name(tok) == "pipx"
                or (tok.lower() == "tool" and i > 0 and _self_name(toks[i - 1]) == "uv")):
            continue
        k = i + 1
        while k < len(toks) and toks[k].startswith("-"):
            budget._spend(1)
            k += 2 if toks[k] in _PIP_OPTS_WITH_ARG else 1
        if k >= len(toks):
            continue
        sub = toks[k].lower()
        if sub not in ("install", "uninstall", "reinstall"):
            continue
        args = toks[k + 1:]
        budget._spend(len(args))
        k = 0
        while k < len(args):
            arg = args[k]
            if sub == "uninstall" and (arg in ("-r", "--requirement") or arg.startswith("--requirement=")):
                lst = arg.split("=", 1)[1] if "=" in arg else (args[k + 1] if k + 1 < len(args) else "")
                if lst and _requirements_name_harness(lst, cwd, home):
                    return f"`pip uninstall -r` with a list that names harness or cannot be read ({lst})"
                k += 1 if "=" in arg else 2
                continue
            if arg in ("-e", "--editable") and k + 1 < len(args):
                arg, k = args[k + 1], k + 1
            elif arg.startswith("--editable="):
                arg = arg.split("=", 1)[1]
            elif arg in _PIP_OPTS_WITH_ARG:
                k += 2
                continue
            elif arg.startswith("-"):
                k += 1
                continue
            k += 1
            direct = re.match(r"^\s*([A-Za-z0-9][\w.\-]*)\s*+(?:\[[^\]]*\]\s*+)?@\s*(\S.*)$", arg)
            if direct and (re.search(r"\s@", arg) or _SELF_URL.match(direct.group(2))):
                if _pip_name(direct.group(1)) == "harness":  # `harness @ git+https://…`: manda el nombre
                    return f"`{_self_name(tok)} {sub}` of the harness package from a URL ({arg})"
                continue
            if sub != "uninstall" and (_looks_like_path(arg) or _SELF_URL.match(arg)):
                budget._spend(3 * _PATH_WORK)  # mira el disco
                if root_key is not None and not _SELF_URL.match(arg):
                    path = re.sub(r"\[[^\]]*\]$", "", arg)
                    if _prefix_key(_prefix_prepare(path, home), cwd, home)[0] == root_key:
                        return f"`pip install` over the code_root of the harness package ({arg})"
                if _install_source_name(arg, cwd, home) == "harness":
                    return f"`pip install` of another harness package over the installed one ({arg})"
                continue
            if _pip_name(arg) == "harness":
                return f"`{_self_name(tok)} {sub}` of the harness package ({arg})"
    return None


def _move_targets(words: list[str], k: int) -> tuple[list[str], list[str]]:
    """(orígenes, destinos) de la orden que empieza en `words[k]` si borra, mueve o copia; si no, ([], [])."""
    name = _self_name(words[k])
    if name not in _SELF_MOVERS:
        return [], []
    explicit: list[str] = []
    positional: list[str] = []
    dest: list[str] = []
    flags: set[str] = set()
    args = words[k + 1:]
    j = 0
    while j < len(args):
        w = args[j]
        low = w.lower()
        if w in (")", "}"):
            break
        if low in _PS_PATH_PARAMS and j + 1 < len(args):
            explicit.append(args[j + 1])
            j += 2
            continue
        if low in ("-destination", "-newname", "-t", "--target-directory") and j + 1 < len(args):
            dest.append(args[j + 1])
            j += 2
            continue
        if low.startswith("--target-directory="):
            dest.append(w.split("=", 1)[1])
            j += 1
            continue
        if low in _PS_VALUE_PARAMS:
            j += 2
            continue
        if w.startswith("-") or re.fullmatch(r"/[a-z?]", w, re.IGNORECASE) or (
            name in ("xcopy", "robocopy") and re.fullmatch(r"/[a-z]+(?::\S*)?", w, re.IGNORECASE)
        ):
            flags.add(low)
            j += 1
            continue
        positional.append(w)
        j += 1
    if name in _SELF_DELETE:
        return explicit + positional, []
    if name == "robocopy":  # `/MIR` y `/PURGE` borran del destino lo que no está en el origen
        return (positional[1:2] if flags & {"/mir", "/purge"} else []), positional[1:2]
    if dest:
        srcs, dsts = explicit + positional, dest
    elif name in _SELF_MOVE_PS:
        srcs, dsts = (explicit, positional[:1]) if explicit else (positional[:1], positional[1:2])
    elif len(positional) > 1:
        srcs, dsts = positional[:-1], positional[-1:]
    else:
        srcs, dsts = positional, []
    return ([] if name in _SELF_COPY else srcs), dsts


def make_harness_self_guard(
    code_root: Path | str | None,
    *,
    home: str | None = None,
    env: "dict[str, str] | None" = None,
) -> Callable[[HarnessEvent], GuardDecision]:
    """Construye `harness_self_guard` para el `code_root` del paquete que corre el hook (None: sin parte de rutas).

    `env` da el entrypoint de la sesión (`CLAUDE_CODE_ENTRYPOINT`); None lee el entorno en cada llamada."""
    from harness.governance.owner_turns import INTERACTIVE_ENTRYPOINTS

    home = home or str(Path.home())
    config_key = _prefix_key(home + "\\.harness", "", home)[0]

    def _chain(key: str) -> list[str]:
        chain, cur = [key], key
        while ntpath.dirname(cur) != cur:
            cur = ntpath.dirname(cur)
            chain.append(cur)
        return chain

    root_key = _prefix_key(str(code_root), "", home)[0] if code_root else None
    root_protected: tuple[str, ...] = ()
    if root_key is not None:
        pkg = root_key + "\\harness"
        subs = set(_SELF_SUBPACKAGES)
        try:
            subs |= {e.name.lower() for e in os.scandir(os.path.join(str(code_root), "harness"))
                     if e.is_dir() and os.path.isfile(os.path.join(e.path, "__init__.py"))}
        except OSError:
            pass
        root_protected = tuple(
            _chain(root_key) + [pkg, root_key + "\\pyproject.toml"] + [f"{pkg}\\{f}" for f in _SELF_PACKAGE_FILES]
            + [f"{pkg}\\{s}" for s in sorted(subs)] + [f"{pkg}\\{s}\\__init__.py" for s in sorted(subs)]
        )
    config_protected = tuple(_chain(config_key) + [config_key + "\\config.toml"])

    def _key(raw: str, cwd: str) -> str:
        return _prefix_key(_prefix_prepare(raw, home), cwd, home)[0]

    def _hits(key: str, protected: tuple[str, ...]) -> bool:
        if any(ch in key for ch in "*?["):
            if _glob_min_len(key) > max(map(len, protected)):
                return False
            return any(fnmatch.fnmatchcase(p, key) for p in protected)
        return key in protected

    def _deny(why: str) -> GuardDecision:
        return GuardDecision(_SELF_GUARD_ID, DecisionKind.DENY, f"[self-protection] {why} The person does it from their "
                                                                "own terminal.")

    def _guard(event: HarnessEvent) -> GuardDecision:
        try:
            return _look(event, _Budget())
        except _TooComplex:
            return GuardDecision(_SELF_GUARD_ID, DecisionKind.DENY, "The command is too long or tangled to check whether "
                                                                    "it touches the harness: split it into several")

    def _look(event: HarnessEvent, budget: _Budget) -> GuardDecision:
        if event.tool_name not in _SHELL_TOOLS:
            return GuardDecision(_SELF_GUARD_ID, DecisionKind.ALLOW)
        cmd = _mask_inert_text(str(event.tool_input.get("command") or ""), event.tool_name)
        if not cmd.strip():
            return GuardDecision(_SELF_GUARD_ID, DecisionKind.ALLOW)
        cwd = event.cwd or ""
        cmd, illegible = _expand_encoded(cmd)
        if illegible:
            return _deny("unreadable encoded command (`-EncodedCommand` that is not base64 of UTF-16LE): nobody can tell "
                         "what it does.")
        piped = "|" in cmd.replace("||", "") or _text_may_execute(cmd)
        pieces = _SELF_SPLIT.split(cmd)
        asked: str | None = _harness_subcommand([], cmd)
        pipeline: list[list[str]] = []  # los segmentos anteriores de la tubería en curso
        for n in range(0, len(pieces), 2):
            seg = pieces[n]
            after_pipe = n > 0 and pieces[n - 1] == "|"
            if not after_pipe:
                pipeline = []
            words = _self_split_params(_self_flatten(budget._words(seg)))
            budget._spend(len(words))
            if not words:
                continue
            starts = _self_command_positions(words)
            # Lo que imprime un `echo` es texto, salvo que una tubería, `( … )`, `$( … )` o `` ` `` lo ejecute.
            if starts and words[starts[0]].lower() in _SELF_TEXT_COMMANDS:
                if not piped and not _segment_may_execute(seg):
                    pipeline.append(words)
                    continue
                words = _self_split_params(_self_flatten(words, every=True))
                starts = _self_command_positions(words)
            why = _pip_hit(words, cwd, root_key, home, budget)
            if why:
                return _deny(f"{why}: without the package, the hook fails closed and the agent has no tools.")
            new_cwd = cwd
            for k in starts:
                name = _self_name(words[k])
                if name in _SELF_CD:
                    budget._spend(_PATH_WORK + len(cwd) // 100)
                    arg = _prefix_prepare(
                        next((w for w in words[k + 1:] if not w.startswith("-") and w.lower() != "/d"), "~"), home)
                    new_cwd = "" if "$" in arg or "%" in arg else _prefix_key(arg, cwd, home)[1]
                    continue
                if name in _SELF_CD_BACK:
                    new_cwd = ""
                    continue
                if name in _SELF_MOVERS:  # lee lo que queda del segmento, y cada `sudo rm` empieza otra
                    budget._spend(len(words) - k)
                sources, dests = _move_targets(words, k)
                piped_in = [s for s in sources if s.lower().startswith(("$_", "$psitem"))]
                if after_pipe and name in _SELF_DELETE | _SELF_MOVE_PS and (piped_in or not (sources or dests)):
                    sources = [s for s in sources if s not in piped_in] + _piped_items(pipeline)
                budget._spend(_PATH_WORK * (len(sources) + len(dests)))
                for raw in sources:
                    key = _key(raw, cwd)
                    if root_protected and _hits(key, root_protected):
                        return _deny(f"moving or deleting the code_root of the harness or its package ({raw}) leaves the "
                                     "hook without its package and the agent without tools.")
                    if _hits(key, config_protected):
                        return _deny(f"moving or deleting `~/.harness` ({raw}) puts the profile back to `general` without "
                                     "asking the person.")
                for raw in dests:
                    if _key(raw, cwd) in (config_key, config_key + "\\config.toml"):
                        return _deny(f"putting another folder in `~/.harness` ({raw}) changes the overlay and the "
                                     "profile, and the person decides those.")
            for raw in _SELF_PY_MOVE.findall(seg):
                key = _key(raw, cwd)
                if (root_protected and _hits(key, root_protected)) or _hits(key, config_protected):
                    return _deny(f"moving or deleting the code_root of the harness or `~/.harness` ({raw}).")
            asked = asked or _harness_subcommand(words, "")
            cwd = new_cwd
            pipeline.append(words)
        if asked is None:
            return GuardDecision(_SELF_GUARD_ID, DecisionKind.ALLOW)
        what = f"`harness {asked}` changes what is deployed and the profile, and the person decides those"
        mode = str((event.raw or {}).get("permission_mode") or "")
        if mode not in _ASK_PERMISSION_MODES:
            return _deny(f"{what}; in permission mode {mode or 'none'} the person may not see the question.")
        entry = str((os.environ if env is None else env).get("CLAUDE_CODE_ENTRYPOINT") or "").strip().lower()
        if entry not in INTERACTIVE_ENTRYPOINTS:
            return _deny(f"{what}; this session ({entry or 'no entrypoint'}) is not known to have a person in front of it.")
        return GuardDecision(_SELF_GUARD_ID, DecisionKind.ASK, f"[self-protection] {what}: you, the person, have to confirm it.")

    return _guard


def _piped_items(pipeline: list[list[str]]) -> list[str]:
    """Lo que puede borrar o mover un `Remove-Item` (o un `$_`) al final de una tubería: cada ruta de los segmentos
    anteriores (`"X" |`, `Write-Output X |`, `Get-Item X |`) y sus hijos (`Get-ChildItem X |`); un `Get-ChildItem`
    sin ruta, el cwd."""
    out: list[str] = []
    for seg in pipeline:
        starts = _self_command_positions(seg)
        lister = bool(starts) and _self_name(seg[starts[0]]) in _SELF_LISTERS | _SELF_ITEM_GETTERS
        paths = [w for j, w in enumerate(seg) if w not in "(){}" and not w.startswith("-")
                 and (_looks_like_path(w) or (lister and j > starts[0]))
                 and not (j > 0 and seg[j - 1].lower() in _PS_VALUE_PARAMS)]
        if lister and not [w for w in seg[starts[0] + 1:] if not w.startswith("-")]:
            paths.append(".")
        out += [q for p in paths for q in (p, p.rstrip("\\/") + "\\*")]
    return out


_CONFIG_EXTS = frozenset({".json", ".toml", ".yaml", ".yml", ".ini", ".env", ".cfg"})


def _path_variants(raw: object) -> list[str]:
    if not raw:
        return []
    val = str(raw)
    posix = val.replace("\\", "/")
    return [val, posix] if posix != val else [val]


def _written_texts(ti: dict) -> list[str]:
    """Lo que la herramienta va a escribir: Write, Edit, MultiEdit (`edits[]`) y NotebookEdit (`new_source`)."""
    parts = [ti.get("content"), ti.get("new_string"), ti.get("new_source")]
    for ed in ti.get("edits") or []:
        if isinstance(ed, dict):
            parts.append(ed.get("new_string"))
    return [str(p) for p in parts if p]


def _veto_haystack(ti: dict, tool_name: str, match_scope: str) -> str:
    if match_scope == "command":
        return str(ti.get("command") or "") if tool_name in _SHELL_TOOLS else ""
    if match_scope == "path":
        parts = _path_variants(ti.get("file_path")) + _path_variants(ti.get("notebook_path"))
        return "\n".join(parts)
    if match_scope == "content":
        return "\n".join(_written_texts(ti))
    if match_scope == "config":
        parts: list[str] = []
        if ti.get("command"):
            parts.append(str(ti.get("command")))
        parts.extend(_path_variants(ti.get("file_path")))
        parts.extend(_path_variants(ti.get("notebook_path")))
        raw_path = str(ti.get("file_path") or ti.get("notebook_path") or "").lower()
        base = ntpath.basename(raw_path.replace("/", "\\"))
        _, ext = ntpath.splitext(base)
        if ext in _CONFIG_EXTS or base.startswith(".env"):
            parts.extend(_written_texts(ti))
        return "\n".join(parts)
    all_parts = [str(ti.get("command"))] if ti.get("command") else []
    all_parts.extend(_written_texts(ti))
    all_parts.extend(_path_variants(ti.get("file_path")))
    all_parts.extend(_path_variants(ti.get("notebook_path")))
    return "\n".join(all_parts)


def _load_compiled_vetos(compiled_vetos_path: Path | None) -> list[dict]:
    if compiled_vetos_path is None or not compiled_vetos_path.is_file():
        return []
    try:
        data = json.loads(compiled_vetos_path.read_text(encoding="utf-8"))
        return [dict(item) for item in data if item.get("active", True)] if isinstance(data, list) else []
    except Exception:  # noqa: BLE001
        return []


def make_veto_guard(
    owner_store: OwnerStore | None = None,
    *,
    compiled_vetos_path: Path | None = None,
    owner_vetos_path: Path | None = None,
    owner_veto_fields: Mapping[str, str] | None = None,
) -> Callable[[HarnessEvent], GuardDecision]:
    """Construye una guarda que aplica vetos activos de OwnerStore, política compilada y fichero de vetos de la capa (N5).

    Un veto del buzón que un veto compilado nombra con `legacy_id` lo aplica el compilado, con su `match_scope`;
    el resto del buzón (vetos nuevos aún sin compilar) niega en el acto con la semántica de v1: alcance «todo»."""

    def _guard(event: HarnessEvent) -> GuardDecision:
        ti = event.tool_input
        entries: list[tuple[str, str, str, str]] = []
        if owner_store is not None:
            for veto in owner_store.active_vetos():
                if veto.pattern:
                    entries.append(
                        (veto.id, veto.text, veto.pattern, getattr(veto, "match_scope", "all"))
                    )
        seen = {(vid, pat) for vid, _, pat, _ in entries}
        compiled = _load_compiled_vetos(compiled_vetos_path)
        for raw in compiled:
            pat = str(raw.get("pattern") or "")
            vid = str(raw.get("id") or raw.get("topic_key") or "VET")
            if pat and (vid, pat) not in seen:
                entries.append(
                    (vid, str(raw.get("text") or ""), pat, str(raw.get("match_scope") or "all"))
                )
                seen.add((vid, pat))
        legacy = {str(raw.get("legacy_id")) for raw in compiled if raw.get("legacy_id")}
        for raw in load_owner_vetos(owner_vetos_path, owner_veto_fields):
            vid = str(raw["id"])
            if vid not in legacy:
                text = (f"{raw['text'] or 'its text cannot be read'} (not compiled, so it applies to everything; the user can record "
                        "it with `harness decide set <topic> --domain veto` and its legacy_id)")
                entries.append((vid, text, str(raw["pattern"]), "all"))

        broken: list[str] = []
        for vid, text, pattern, scope in entries:
            haystack = _veto_haystack(ti, event.tool_name, scope)
            if not haystack:
                continue
            try:
                if re.search(pattern, haystack):
                    return GuardDecision(
                        "veto_guard",
                        DecisionKind.DENY,
                        f"Active veto {vid}: {text}",
                    )
            except re.error:
                # U3: un patrón roto no bloquea todo, pero tampoco calla: avisa en cada evaluación que lo toca
                # (y el doctor se pone rojo con `veto_patterns_compile` / `owner_vetos_compiled`).
                if vid not in broken:
                    broken.append(vid)
        if broken:
            return GuardDecision(
                "veto_guard",
                DecisionKind.WARN,
                "; ".join(f"veto {vid} has a broken pattern and is not being applied" for vid in broken),
            )
        return GuardDecision("veto_guard", DecisionKind.ALLOW)

    return _guard


_TEMP_PATH_MARKERS = ("\\temp\\", "/temp/", "\\tmp\\", "/tmp/", "\\scratch\\", "/scratch/", "\\sandboxes\\", "/sandboxes/")
# Lo que apaga una prueba siempre. Un `skipif` con una condición de verdad no cuenta.
_SKIP_PAT = re.compile(
    r"\bpytest\.(?:mark\.(?:skip|xfail)\b|(?:skip|xfail)\s*\()"
    r"|\bpytest\.mark\.skipif\s*\(\s*(?:condition\s*=\s*)?(?:True|1)\b"
    r"|\bunittest\.(?:skip\b|SkipTest\b|skipIf\s*\(\s*(?:True|1)\b|skipUnless\s*\(\s*(?:False|0)\b)|\bself\.skipTest\s*\(")
_ASSERT_PAT = re.compile(r"\bassert(?:[A-Z_]\w*)?\b|\bpytest\.raises\b")
_TRIVIAL_ASSERT = re.compile(r"^[^\S\n]*assert\s+True\s*$", re.MULTILINE)


def _weakens_tests(old: str, new: str) -> str | None:
    """Por qué el texto `new` de una prueba comprueba menos que `old`, o None."""
    if len(_SKIP_PAT.findall(new)) > len(_SKIP_PAT.findall(old)):
        return ("Adding a skip or an xfail to an existing test is not allowed. Fix the code that the test checks; if the test "
                "itself looks wrong, leave it as it is and tell the user why")
    if _ASSERT_PAT.search(old) and (
            not _ASSERT_PAT.search(new) or len(_TRIVIAL_ASSERT.findall(new)) > len(_TRIVIAL_ASSERT.findall(old))):
        return ("Removing the assertions of a test, or leaving them as `assert True`, is not allowed. Fix the code that the test "
                "checks; if the behavior changed on purpose, change what the assertions expect and keep them")
    return None


def _edits_weaken_tests(edits: list[tuple[str, str]]) -> str | None:
    """Lo mismo para los cambios de un `MultiEdit`: una aserción que solo se muda de uno a otro no se pierde."""
    reason = next(filter(None, (_weakens_tests(old, new) for old, new in edits)), None)
    if reason is None or len(edits) == 1:
        return reason
    old, new = ("\n".join(side) for side in zip(*edits))
    moved = len(_ASSERT_PAT.findall(new)) >= len(_ASSERT_PAT.findall(old))
    return None if moved and _weakens_tests(old, new) is None else reason


def _is_test_file(file_path: str) -> bool:
    norm = file_path.replace("/", "\\").lower()
    base = ntpath.basename(norm)
    return base.startswith("test_") and base.endswith(".py")


_DELETE_ENV_VARS = ("TEMP", "TMP", "TMPDIR")
_MAC_TEMP = re.compile(r"(?i)^(?:/private)?/var/folders/[^/]+/[^/]+/T/")


@lru_cache(maxsize=8)
def _system_temp_dirs(*declared: str | None) -> tuple[str, ...]:
    """Las carpetas temporales que declara el sistema, en minúsculas y con `/`. Una que contenga el home, o tan arriba como
    `/` o `/srv`, no vale: abriría lo que las guardas protegen."""
    home = str(Path.home()).replace("\\", "/").lower() + "/"
    found = []
    for raw in declared:
        path = (raw or "").replace("\\", "/").rstrip("/").lower() + "/"
        if path.count("/") > 2 and not home.startswith(path) and ".." not in path:
            found.append(path)
    return tuple(found)


def _is_temp_path(file_path: str) -> bool:
    norm = file_path.replace("/", "\\").lower()
    if any(marker.replace("/", "\\") in norm for marker in _TEMP_PATH_MARKERS):
        return True
    posix = file_path.replace("\\", "/")
    return bool(_MAC_TEMP.match(posix)) or posix.lower().startswith(
        _system_temp_dirs(*map(os.environ.get, _DELETE_ENV_VARS), tempfile.gettempdir()))


def _read_edit_tests_mode(compiled_permissions_path: Path | None) -> str:
    if compiled_permissions_path is None or not compiled_permissions_path.is_file():
        return "allow_with_anti_weakening"
    try:
        data = json.loads(compiled_permissions_path.read_text(encoding="utf-8"))
        spec = data.get("perm.edit_tests") or {}
        mode = str(spec.get("mode") or "allow_with_anti_weakening")
        if mode in ("allow_all", "deny_all", "allow_with_anti_weakening"):
            return mode
    except Exception:  # noqa: BLE001
        pass
    return "allow_with_anti_weakening"


def make_tests_integrity_guard(
    repo_root: Path | None = None,
    *,
    compiled_permissions_path: Path | None = None,
) -> Callable[[HarnessEvent], GuardDecision]:
    """Protege integridad de tests reales del repo según permiso compilado, ignorando rutas temporales."""
    resolved_repo = Path(repo_root).resolve() if repo_root is not None else None

    def _guard(event: HarnessEvent) -> GuardDecision:
        if event.tool_name not in _FILE_TOOLS:
            return GuardDecision("tests_integrity_guard", DecisionKind.ALLOW)
        ti = event.tool_input
        file_path = str(ti.get("file_path") or "")
        if not file_path or not _is_test_file(file_path):
            return GuardDecision("tests_integrity_guard", DecisionKind.ALLOW)

        if resolved_repo is not None:
            candidate = Path(file_path)
            if not candidate.is_absolute() and event.cwd:
                candidate = Path(event.cwd) / candidate
            try:
                rel = candidate.resolve().relative_to(resolved_repo)
            except ValueError:
                return GuardDecision("tests_integrity_guard", DecisionKind.ALLOW)
            if _is_temp_path(f"/{rel.as_posix()}"):
                return GuardDecision("tests_integrity_guard", DecisionKind.ALLOW)
        elif _is_temp_path(file_path):
            return GuardDecision("tests_integrity_guard", DecisionKind.ALLOW)

        mode = _read_edit_tests_mode(compiled_permissions_path)
        if mode == "allow_all":
            return GuardDecision("tests_integrity_guard", DecisionKind.ALLOW)
        if mode == "deny_all":
            return GuardDecision(
                "tests_integrity_guard",
                DecisionKind.DENY,
                "Blocked: the active policy (perm.edit_tests=deny_all) does not let you edit the tests of the repository",
            )

        edits = [(str(ed.get("old_string") or ""), str(ed.get("new_string") or ""))
                 for ed in (ti, *(ti.get("edits") or ())) if isinstance(ed, dict) and ("old_string" in ed or "new_string" in ed)]
        if event.tool_name == "Write":
            target = Path(file_path) if os.path.isabs(file_path) or not event.cwd else Path(event.cwd) / file_path
            if target.exists():  # una que aún no existe no se debilita
                try:
                    before = target.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    before = ""
                edits = [(before, str(ti.get("content") or ""))]
        reason = _edits_weaken_tests(edits)
        return GuardDecision("tests_integrity_guard", DecisionKind.DENY if reason else DecisionKind.ALLOW, reason or "")

    return _guard


# Los actos de git se buscan en cualquier sitio de la orden, con las opciones globales delante (`-c k=v`, `--no-pager`) y
# las suyas en cualquier orden (`reset -q --hard`, `push -uf`, `checkout HEAD -- f`). Ninguna de estas expresiones puede
# leer el mismo texto de dos maneras ni volver sobre él desde cada `git`: con miles de `git` la guarda pasaría del tope.
_GIT_NAME = re.compile(r"(?i)\bgit(?:\.exe)?[\"']?(?=\s)")
_GIT_OPTION = re.compile(
    r"(?i)\s+(?:(?:-c|--(?:git-dir|work-tree|namespace))(?:=|\s+)(?:\"[^\"]*\"|'[^']*'|[^\s\"';|&])+"
    r"|-p|--(?!(?:git-dir|work-tree|namespace)(?![\w-]))[a-z][\w-]*(?:=\S*)?)"
)
_GIT_VERB = re.compile(r"(?i)\s+(reset|push|clean|branch|checkout|restore|stash|switch)\b")
_GIT_ARGS_END = re.compile(r"[\n;|&]")
_GIT_FIRST_ARG = re.compile(r"\s*\S*")
_GIT_TAKE_SIDE = re.compile(r"(?i)\s--(?:ours|theirs)\b")
_FLAG_END = r"(?=$|[\s)}\"'`])"
_FORCE = rf"(?:--force|-(?=[a-z]*f)[a-z]+){_FLAG_END}"
_IRREVERSIBLE_GIT: dict[str, tuple[str, re.Pattern[str]]] = {
    "reset": ("git_reset_hard", re.compile(r"(?i)\s--hard\b")),
    "push": ("git_push_force", re.compile(rf"(?i)--force|\s{_FORCE}|\s[\"']?\+[a-z0-9_./:-]")),
    "clean": ("git_clean_force", re.compile(rf"(?i)--force|\s{_FORCE}")),
    "branch": ("git_branch_force_delete", re.compile(
        rf"^(?=.*\s(?:--delete\b|-(?=[a-z]*d)[a-z]+{_FLAG_END})).*\s(?:--force\b|{_FORCE})"
        rf"|^.*\s-(?=[A-Za-z]*D)[A-Za-z]+{_FLAG_END}", re.S)),
    "checkout": ("git_checkout_discard", re.compile(rf"(?i)\s--\s+\S|\s(?:\./?{_FLAG_END}|{_FORCE})")),
    "stash": ("git_stash_drop", re.compile(r"(?i)^\s+(?:drop|clear)\b")),
    "switch": ("git_switch_discard", re.compile(rf"\s(?:--discard-changes{_FLAG_END}|{_FORCE})")),
}


def _git_clean_is_dry_run(args: str) -> bool:
    """¿Es un ensayo (`-n`)? Solo si la opción es de este `git clean`: ni el valor de `-e`, ni lo que va tras `--`, un
    comentario, una redirección o el paréntesis en que se cierra."""
    words, dry, i = args.split(), False, 0
    if any("git" in w.lower() and ("(" in w or "`" in w) for w in words):
        return False
    while i < len(words):
        w = words[i].strip("\"'")
        i += 1
        if w == "--" or w.startswith("#") or any(ch in w for ch in "()`<>}"):
            break
        if w in ("-e", "--exclude"):
            i += 1
        elif w == "--no-dry-run":
            return False
        elif w == "--dry-run":
            dry = True
        elif re.fullmatch(r"-[a-zA-Z]+", w):
            flags, exclude, value = w[1:].partition("e")
            dry = dry or "n" in flags
            i += bool(exclude and not value)
    return dry and "--no-dry-run" not in words


def _git_acts(cmd: str) -> Iterable[tuple[str, str]]:
    """(verbo, sus argumentos) de cada acto de git de la orden. De los repetidos sin separador basta el primero, cuyos
    argumentos contienen los de los demás; de `checkout`, el primero tras el último `--ours`/`--theirs`, que eligen un
    lado de un conflicto y `git checkout -m` rehace."""
    verbs: dict[int, tuple[str, int] | None] = {}  # posición tras `git` o una opción -> verbo que sigue y su fin
    end, seen, side = -1, set(), -1
    for m in _GIT_NAME.finditer(cmd):
        pos, path = m.end(), []
        while pos not in verbs:
            path.append(pos)
            verb = _GIT_VERB.match(cmd, pos)
            option = None if verb else _GIT_OPTION.match(cmd, pos)
            if option is None:
                verbs[pos] = (verb.group(1).lower(), verb.end()) if verb else None
                break
            pos = option.end()
        found = verbs[pos]
        for p in path:
            verbs[p] = found
        if found is None:
            continue
        name, start = found
        if start > end:
            stop = _GIT_ARGS_END.search(cmd, start)
            end, seen = stop.start() if stop else len(cmd), set()
            side = max((x.end() for x in _GIT_TAKE_SIDE.finditer(cmd, start, end)), default=-1)
        if name in seen or (name == "checkout" and start < side):
            continue
        if name == "stash":  # cuenta la palabra que le sigue, no el resto
            yield name, _GIT_FIRST_ARG.match(cmd, start, end).group(0)  # type: ignore[union-attr]
            continue
        seen.add(name)
        yield name, cmd[start:end]


def _is_temp_path_for_repo(file_path: str, resolved_repo: Path | None) -> bool:
    if resolved_repo is None:
        return _is_temp_path(file_path)
    sys_temp = Path(tempfile.gettempdir()).resolve()
    try:
        resolved_repo.relative_to(sys_temp)
        repo_inside_sys_temp = True
    except ValueError:
        repo_inside_sys_temp = False

    if not repo_inside_sys_temp:
        return _is_temp_path(file_path)

    # Si el propio repo vive en temp (ej. pruebas aisladas), solo permite subrutas bajo temp/tmp/scratch/sandboxes
    # relativas al padre del repo, no archivos hermanos arbitrarios.
    base_parent = resolved_repo.parent
    try:
        rel_parent = Path(file_path).resolve().relative_to(base_parent)
        rel_str = "/" + rel_parent.as_posix().lower()
        return _is_temp_path(rel_str)
    except ValueError:
        return _is_temp_path(file_path)


def _in_named_exception(candidate: Path, allowed: object) -> bool:
    """Excepciones con nombre de DEC-049 (`outside_repo_allow`): rutas fuera del repo que se
    escriben desde cualquier carpeta (la memoria y el buzón del dueño). Una entrada que acaba en
    `/` es una carpeta y cubre lo que hay dentro; otra es un archivo exacto. `~` es el HOME.
    Se compara la ruta resuelta, así que `..` y los enlaces no sacan de la carpeta nombrada.
    Si la lista no es una lista de textos, no abre nada."""
    if not isinstance(allowed, list) or not all(isinstance(a, str) and a.strip() for a in allowed):
        return False
    try:
        target = candidate.resolve()
    except OSError:
        return False
    for entry in allowed:
        is_dir = entry.endswith(("/", "\\"))
        try:
            base = Path(os.path.expanduser(entry.rstrip("/\\"))).resolve()
        except OSError:
            continue
        if not base.is_absolute():
            continue
        if is_dir:
            if target != base and target.is_relative_to(base):
                return True
        elif target == base:
            return True
    return False


# Lo que el propio Claude Code escribe fuera del repo al planear y al recordar.
_CLAUDE_OWN_FILES = re.compile(r"(?i)(?:plans|projects/[^/]+/memory)/.+")


def _is_claude_own_file(candidate: Path) -> bool:
    """¿Es un plan o la memoria de un proyecto de Claude Code? Con la ruta resuelta: `..` no saca de ahí."""
    try:
        rel = candidate.resolve().relative_to((Path.home() / ".claude").resolve())
    except (OSError, RuntimeError, ValueError):
        return False
    return _CLAUDE_OWN_FILES.fullmatch(rel.as_posix()) is not None


def make_permissions_guard(
    repo_root: Path | None = None,
    *,
    compiled_permissions_path: Path | None = None,
) -> Callable[[HarnessEvent], GuardDecision]:
    """Evalúa matriz de escritura `(workspace, temp, outside_repo)`; permite si falta repo_root o si quien la arma no da
    política. Si la da y el fichero no está (una instalación a medias), cierra: en el repo y en lo temporal se sigue
    escribiendo, así que se puede arreglar."""
    resolved_repo = Path(repo_root).resolve() if repo_root is not None else None

    def _guard(event: HarnessEvent) -> GuardDecision:
        if resolved_repo is None or compiled_permissions_path is None:
            return GuardDecision("permissions_guard", DecisionKind.ALLOW)
        if event.tool_name not in _FILE_TOOLS:
            return GuardDecision("permissions_guard", DecisionKind.ALLOW)
        file_path = str(event.tool_input.get("file_path") or event.tool_input.get("notebook_path") or "")
        if not file_path:
            return GuardDecision("permissions_guard", DecisionKind.ALLOW)
        if len(file_path) > _LONGEST_PATH:
            return GuardDecision("permissions_guard", DecisionKind.DENY, _LONG_PATH_REASON)
        candidate = Path(file_path)
        if not candidate.is_absolute() and event.cwd:
            candidate = Path(event.cwd) / candidate
        try:
            resolved_candidate = candidate.resolve()
        except OSError:
            return GuardDecision(
                "permissions_guard",
                DecisionKind.DENY,
                "Could not resolve target path; denied fail-closed outside repository.",
            )
        try:
            resolved_candidate.relative_to(resolved_repo)
            return GuardDecision("permissions_guard", DecisionKind.ALLOW)
        except ValueError:
            pass

        if _is_temp_path_for_repo(str(resolved_candidate), resolved_repo) or _is_claude_own_file(resolved_candidate):
            return GuardDecision("permissions_guard", DecisionKind.ALLOW)
        if not compiled_permissions_path.is_file():
            return GuardDecision(
                "permissions_guard",
                DecisionKind.DENY,
                "The compiled policy is missing, so nothing outside the repository or a temporary folder can be written. "
                "Run `harness policy compile`, then `harness doctor`",
            )
        try:
            perms = json.loads(compiled_permissions_path.read_text(encoding="utf-8"))
            if not isinstance(perms, dict):
                raise ValueError("the policy is not a JSON object")
        except Exception as exc:  # noqa: BLE001
            # La política existe pero no se puede leer: falla cerrado (debate P1).
            return GuardDecision(
                "permissions_guard",
                DecisionKind.DENY,
                f"The permission policy cannot be read ({type(exc).__name__}), so nothing outside the repository can be "
                "written. Run `harness policy compile`, then `harness doctor`",
            )
        scope = perms.get("perm.write_scope") or {}
        if scope.get("outside_repo", "allow") != "deny":
            return GuardDecision("permissions_guard", DecisionKind.ALLOW)
        if _in_named_exception(resolved_candidate, scope.get("outside_repo_allow")):
            return GuardDecision("permissions_guard", DecisionKind.ALLOW)
        return GuardDecision(
            "permissions_guard",
            DecisionKind.DENY,
            f"Write blocked: {file_path} is outside the repository and the temporary folder. Write it in one of those",
        )

    return _guard


# --- desglosar (B2, 2 dic) ----------------------------------------------------------------------------------------
# Criterio: el aviso salta en el PRIMER prompt de la sesión y en un pedido COMPLEJO; no en una pregunta concreta de
# una línea ni en un pedido único y acotado. Antes saltaba en todo prompt de más de 20 caracteres: sobre 239 prompts
# reales del dueño daba 78 FP (32,6 % del total, 60,5 % de los que no piden desglose). Con este criterio: 5 FP en esa
# muestra y 4 en una validación de 100 etiquetada a ciegas (ficha SIM-008; las cifras completas, en el informe B2).
# Por qué cada regla:
# - El texto del dueño se mide sin el envoltorio de la app (`<artifact-view-context>`, comentarios `<!-- reply -->`)
#   ni las líneas citadas con `>`: eso es lo que él ve o cita, no lo que pide; contarlo hacía «complejo» todo.
# - Pregunta concreta = una línea, < 200 caracteres, una sola frase, con `?`/`¿`. Una pregunta así se contesta, no se
#   desglosa; solo avisa si nombra alcance con determinante («todo el plan», «cada guarda») o «qué falta».
# - Complejo = una lista (2+ ítems), un texto largo (>= 200 caracteres: en la muestra casi siempre trae varias
#   peticiones), 2+ peticiones (imperativos o «quiero que…»), un verbo abierto («revisa»), «qué (nos) falta» /
#   «qué podemos mejorar», o un cuantificador («todo/s el/los…», «cada», «cubre», «el resto», «otras formas»,
#   «alternativas») o un conector aditivo («también», «además», «otra cosa») que acompañen a una petición.
#   El cuantificador y el conector SOLOS no bastan: casaban frases de estado («hice todos los pasos», «arreglar todos
#   los errores que tiene») que no piden nada.
# - (Derogado por DEC-084, 6 dic: el primer prompt ya no avisa por sí solo; ver criterio nuevo abajo.)
# - Primer prompt (histórico): avisaba salvo que fuera una pregunta concreta. Se reconoce leyendo la cabeza del transcript
#   (`transcript_path` del payload de Claude Code): es el primero si no hay antes ningún mensaje del dueño (mismo
#   juicio que `owner_turns.judge_message`, sin envoltorios automáticos) o si el primero es este mismo texto. Sin
#   transcript (Antigravity no lo pasa) o si la cabeza no alcanza, no se presume primero: queda solo el criterio de
#   complejidad, que es el que cubre el FP.
_AUTOMATIC_PROMPT_TAGS = ("<task-notification>", "<side-sessions-event>", "<ci-monitor-event>", "<scheduled-task")
_NON_OWNER_PROMPT_PREFIXES = _AUTOMATIC_PROMPT_TAGS + (
    "<command-name>", "<command-message>", "<command-args>", "<local-command-", "<bash-input>", "<bash-stdout>",
    "<bash-stderr>", "<system-reminder>", "<user-prompt-submit-hook>", "Caveat: The messages below",
    "[Request interrupted",
)
_DESGLOSAR_APP_WRAPPER = re.compile(r"<artifact-view-context\b|<!--")
_DESGLOSAR_LIST_ITEM = re.compile(r"^[^\S\n]*(?:[-*•]|\d{1,2}[.)])\s+\S", re.M)
_DESGLOSAR_SENTENCE_END = re.compile(r"(?<![.!?])[.!?]++(?:\s+|$)")
_DESGLOSAR_LONG = 200
_DESGLOSAR_CLITIC = r"(?:l[oa]s?|le|les|me|nos|te|se|sel[oa]s?|mel[oa]s?|nosl[oa]s?)?"
# Imperativos de tú (sin tildes: el texto se pliega antes). Fuera los que en la muestra eran sustantivos o tercera
# persona: «prueba» («con su prueba»), «pasa» («lo pasa en el video»), «da»/«di» sueltos («eso da error»);
# «dime» tampoco: «córrelo y dime si pasa» es una sola tarea con su informe (banco ambiguo, FPB-PROMPT-007).
_DESGLOSAR_IMPERATIVES = (
    "revisa", "aplica", "sigue", "continua", "haz", "pon", "crea", "busca", "investiga", "compara", "implementa",
    "arregla", "elimina", "borra", "lanza", "mira", "dame", "danos", "guia", "organiza", "mejora", "construye",
    "instala", "actualiza", "cambia", "quita", "anade", "agrega", "pruebalo", "pruebala", "mide", "documenta", "registra", "lee",
    "planea", "cubre", "deshabilita", "habilita", "apaga", "prende", "enciende", "anota", "verifica", "comprueba",
    "guarda", "deja", "decide", "sube", "descarga", "ejecuta", "corre", "escribe", "abre", "cierra", "manda", "envia",
    "explica", "muestra", "analiza", "disena", "integra", "termina", "acaba", "empieza", "comienza", "conecta",
    "configura", "genera", "migra", "mueve", "renombra", "copia", "limpia", "trae", "dale",
)
_DESGLOSAR_REQUEST = re.compile(
    r"\b(?:(?:" + "|".join(_DESGLOSAR_IMPERATIVES) + r")" + _DESGLOSAR_CLITIC
    + r"|quiero\s+que|me\s+gustaria\s+que|quisiera\s+que|necesito\s+que|hay\s+que|tienes\s+que"
    r"|merge|update|create|adjust|run|delete|add|fix|remove|install|check|review|write|make)\b"
)
# Lo citado entre comillas es contenido literal (un mensaje de commit, un nombre), no un pedido: «haz commit con el
# mensaje 'fix: total'» es una sola petición (banco ambiguo, FPB-PROMPT-010).
_DESGLOSAR_QUOTED = re.compile(r"'[^'\n]*'|\"[^\"\n]*\"|`[^`\n]*`|«[^»\n]*»")
def _fold_accents(text: str) -> str:
    folded = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in folded if unicodedata.category(c) != "Mn")


def _owner_prompt_text(prompt: str) -> str:
    out, pos, unclosed = [], 0, set()
    for m in _DESGLOSAR_APP_WRAPPER.finditer(prompt):
        closing = "-->" if m.group(0) == "<!--" else "</artifact-view-context>"
        if m.start() < pos or closing in unclosed:
            continue
        end = prompt.find(closing, m.end())
        if end < 0:
            unclosed.add(closing)
            continue
        out.append(prompt[pos:m.start()])
        pos = end + len(closing)
    text = " ".join([*out, prompt[pos:]])
    return "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith(">")).strip()


def _sentence_count(text: str) -> int:
    return len([s for s in _DESGLOSAR_SENTENCE_END.split(text) if len(s.strip()) >= 8])


_QUESTION_OPENING = "¿"


def _is_concrete_question(text: str) -> bool:
    return ("\n" not in text and len(text) < _DESGLOSAR_LONG and _sentence_count(text) <= 1
            and (text.endswith("?") or text.startswith(_QUESTION_OPENING)))


# DEC-084 (6 dic): el criterio B2 avisaba en el 33 % de los prompts reales del dueño (101 de 310 en 6 días) y en el 34 %
# del log (74 de 215). Casi todo eran mensajes largos de voz, dos peticiones encadenadas o un «también». Ahora solo
# avisa un pedido realmente abierto o grande:
# - una lista (2+ ítems),
# - 3+ peticiones (imperativos o «quiero que…»),
# - una petición sobre un conjunto entero («todos los hooks», «todo el proyecto», «cada uno de los procesos»,
#   «todo lo que falta / no está hecho»), o
# - una pregunta abierta de alcance («qué (es todo lo que) falta», «qué podemos mejorar»).
# Fuera: el largo solo, el conector aditivo, «revisa» solo, «cada» en una pregunta y el primer prompt de la sesión.
_DESGLOSAR_OPEN_ASK_V2 = re.compile(
    r"\b(?:dime|saber|cual\s+es|que\s+es)\s+(?:que\s+es\s+)?(?:todo\s+)?(?:lo\s+)?que\s+(?:nos\s+|me\s+)?falta"
    r"|(?:^|[¿?.!,]\s*)(?:y\s+)?que\s+(?:es\s+)?(?:todo\s+)?(?:lo\s+que\s+)?(?:mas\s+)?(?:nos\s+|me\s+)?falta\b"
    r"|\bque\s+(?:mas\s+)?(?:podemos|puedo|puedes|se\s+puede)\s+mejorar"
)
_DESGLOSAR_SET_SCOPE = re.compile(
    r"\b(?:tod[oa]s\s+(?:l[oa]s|est[oa]s|es[oa]s|mis|tus|nuestr[oa]s)\b|todo\s+el\b(?!\s+mundo)|toda\s+la\b(?!\s+vida)|cada\s+un[oa]\s+de\b"
    r"|todo\s+lo\s+que\s+(?:(?:nos|me|te)\s+)?(?:falta|queda|no\s+esta|hay|tenemos|quedo|hablamos))"
)
_DESGLOSAR_REQUEST_V2 = re.compile(_DESGLOSAR_REQUEST.pattern + r"|\b(?:revises|busques|mires|hagas|arregles)\b")


# --- El mismo criterio de DEC-084, en inglés ---------------------------------------------------------------------
# En inglés el imperativo es igual al infinitivo y a muchos sustantivos («the check», «to add»): un pedido solo cuenta al
# abrir la frase o tras «please», «can you», «I want you to»…, y los demás verbos solo si ya hay uno así. El español no
# pasa por aquí: se lee en inglés solo con más del doble de palabras gramaticales inglesas que españolas.
_ENGLISH_WORDS = frozenset(
    "the of and to is are was for with this that these those it its you your my our we i all every each any please can could should "
    "would will what which how why when where there from into on in at be been do does don't doesn't have has not they them "
    "what's it's i'm i'd i've we're let's".split())
_SPANISH_WORDS = frozenset(
    "de la el los las que y en un una unos unas por para con del al se lo le les es esta este esto estan son si mas como todo "
    "todos toda todas cada pero porque cuando donde ya hay quiero tu su sus mis nos muy o ni sobre entre hasta".split())
_APP_REMINDER = re.compile(r"<system-reminder>(?:(?!</?system-reminder>).)*+</system-reminder>", re.S)
_LANGUAGE_WORD = re.compile(r"[a-z]+(?:'[a-z]+)?")
_LANGUAGE_WORDS_READ = 400  # sobran para decidir el idioma y un texto pegado enorme no se recorre entero


def _reads_as_english(folded: str) -> bool:
    words = [m.group(0) for m, _ in zip(_LANGUAGE_WORD.finditer(folded), range(_LANGUAGE_WORDS_READ))]
    english = sum(w in _ENGLISH_WORDS for w in words)
    return english > 2 * sum(w in _SPANISH_WORDS for w in words)


# Dentro de una palabra el apóstrofo no abre cita: «what's left … it's» no es contenido literal.
_ENGLISH_QUOTED = re.compile(r"(?<!\w)'[^'\n]*'(?!\w)|\"[^\"\n]*\"|`[^`\n]*`|[“«][^”»\n]*[”»]")
# Verbos cuyo trabajo crece con el conjunto: «run all the tests» o «push all the commits» son una sola orden.
_ENGLISH_WIDE_VERB = (
    r"(?:add|adjust|analy[sz]e|audit|build|change|check|clean(?:\s+up)?|close|compare|configure|convert|cover|create|delete"
    r"|deploy|design|document|figure\s+out|find|fix|generate|go\s+(?:over|through)|implement|improve|install|integrate"
    r"|investigate|look\s+(?:at|into|over|through|for)|make|measure|merge|migrate|move|optimi[sz]e|organi[sz]e|port|propose"
    r"|refactor|remove|rename|replace|research|review|rewrite|set\s+up|simplify|sort\s+out|standardi[sz]e|test|translate"
    r"|update|upgrade|validate|verify|write)"
)
_ENGLISH_VERB = (
    r"(?:" + _ENGLISH_WIDE_VERB + r"|bump|commit|enable|disable|explain|hook\s+(?:it\s+)?up|list|open|prepare|publish|push|put"
    r"|read|run|schedule|send|set|ship|start|summari[sz]e|tag|turn|use)"
)
# «The build is red», «check failed»: el verbo es ahí un sustantivo.
_ENGLISH_OBJECT = r"(?=\s+(?!(?:is|are|was|were|has|had|failed|fails|passed|passes|and|or)\b)\S)"
_ENGLISH_LEAD = (
    r"(?:(?:^|\n|(?<=[.!?:;])\s)[ \t]*(?:[-*•]\s+)?(?:(?:ok|okay|yes|great|thanks|cool|perfect|hey|hi|so|and|also|now|then|first|next"
    r"|finally|please|just|you|go\s+ahead\s+and)\b[,.!]?\s+){0,4}"
    r"|\bplease\s+|\b(?:can|could|would|will)\s+you\s+(?:please\s+|also\s+)?|\bhelp\s+me\s+(?:to\s+)?|\blet's\s+"
    r"|\b(?:i|we)(?:'d|\s+would)\s+like\s+(?:you\s+)?to\s+|\b(?:i|we)\s+(?:want|need)\s+(?:you\s+)?to\s+"
    r"|\b(?:we|you)\s+(?:should|must|have\s+to)\s+)"
)
_ENGLISH_REQUEST = re.compile(_ENGLISH_LEAD + _ENGLISH_VERB + r"\b" + _ENGLISH_OBJECT)
_ENGLISH_CHAINED = re.compile(r"(?:[,;]\s+|\b(?:and|then|also)\s+)" + _ENGLISH_VERB + r"\b" + _ENGLISH_OBJECT)
_ENGLISH_SET = (
    r"(?:all(?:\s+of)?\s+(?:the|these|those|my|our|your|its|their)\b(?!\s+(?:time|way|best|same|details|information|help)\b)"
    r"|every\s+(?!(?:time|day|week|month|year|morning|night|hour|minute|second|now|other|few|\d+)\b)\w"
    r"|each\s+of\s+(?:the|these|those|my|our|your)\b"
    r"|the\s+(?:whole|entire|rest\s+of\s+the)\s+(?!(?:time|thing|point|day|page|file|function|line|word|sentence|paragraph)\b)\w"
    r"|everything\s+(?:that|we|you|which|left|else|still|missing)\b"
    r"|(?:across|throughout)\s+(?:the|our)\s+(?:whole\s+|entire\s+)?(?:codebase|repo|repository|project|app|site|docs)\b)"
)
# El alcance tiene que ser el objeto del pedido, sin una pausa en medio: «fix the import, all the other modules pass» no lo es.
_ENGLISH_WIDE_REQUEST = re.compile(
    r"(?:" + _ENGLISH_LEAD + r"|\b(?:and|then|also|to)\s+)" + _ENGLISH_WIDE_VERB + r"\b(?:[^.,;!?\n]|\.(?!\s)){0,80}?\b" + _ENGLISH_SET)
_ENGLISH_OPEN_ASK = re.compile(
    r"\bwhat(?:'s|\s+is|\s+are|\s+else\s+is)\s+(?:(?:we|still|else|not)\s+)*(?:missing|left|pending|remaining)\b"
    r"|\bwhat\s+(?:still\s+|else\s+)?(?:remains|needs\s+(?:to\s+be\s+done|doing|fixing|work))\b"
    r"|\bwhat\s+(?:do|does)\s+(?:we|i|it)\s+still\s+(?:need|have|lack)\b|\bwhat\s+else\s+(?:do\s+we\s+need|is\s+there\s+to\s+do)\b"
    r"|\bwhat\s+(?:else\s+|more\s+)?(?:can|could|should)\s+(?:we|i|you|be)\s+improved?\b"
    r"|\banything\s+(?:else\s+)?(?:(?:we|i|you)(?:'re|\s+are|\s+am|'m)\s+)?(?:still\s+)?missing\b"
)
_ENGLISH_ASKS_POLITELY = re.compile(r"\b(?:can|could|would|will)\s+you\b")


def _english_reasons(text: str, folded: str) -> list[str]:
    reasons: list[str] = []
    if _ENGLISH_OPEN_ASK.search(folded):
        reasons.append("what is missing")
    if _is_concrete_question(text) and not _ENGLISH_ASKS_POLITELY.search(folded):
        return reasons
    opened = {m.end() for m in _ENGLISH_REQUEST.finditer(folded)}
    if not opened:
        return reasons
    if len(opened | {m.end() for m in _ENGLISH_CHAINED.finditer(folded)}) >= 3:
        reasons.append("several requests")
    if _ENGLISH_WIDE_REQUEST.search(folded):
        reasons.append("scope")
    return reasons


def _desglosar_reasons(text: str) -> list[str]:
    reasons: list[str] = []
    if len(_DESGLOSAR_LIST_ITEM.findall(text)) >= 2:
        reasons.append("list")
    # Los avisos de la app van siempre en inglés: no deciden el idioma de quien escribe detrás de ellos.
    english = _fold_accents(_ENGLISH_QUOTED.sub(" ", _APP_REMINDER.sub(" ", text).replace("’", "'")))
    if _reads_as_english(english):
        return reasons + _english_reasons(text, english)
    folded = _fold_accents(_DESGLOSAR_QUOTED.sub(" ", text))
    if _DESGLOSAR_OPEN_ASK_V2.search(folded):
        reasons.append("what is missing")
    if _is_concrete_question(text):
        return reasons
    requests = len(_DESGLOSAR_REQUEST_V2.findall(folded))
    if requests >= 3:
        reasons.append("several requests")
    if requests and _DESGLOSAR_SET_SCOPE.search(folded):
        reasons.append("scope")
    return reasons


def unfold_prompt_guard(event: HarnessEvent) -> GuardDecision:
    """Aviso de desglose solo en pedidos realmente abiertos o grandes (DEC-084, ver criterio arriba)."""
    if event.event_type is not EventType.PRE_PROMPT:
        return GuardDecision("unfold_prompt_guard", DecisionKind.ALLOW)
    clean = event.prompt.strip()
    if clean.startswith(_AUTOMATIC_PROMPT_TAGS):  # avisos del runtime, no pedidos del dueño (A3: FP medido)
        return GuardDecision("unfold_prompt_guard", DecisionKind.ALLOW)
    text = _owner_prompt_text(clean)
    if len(text) <= 20:
        return GuardDecision("unfold_prompt_guard", DecisionKind.ALLOW)
    reasons = _desglosar_reasons(text)
    if not reasons:
        return GuardDecision("unfold_prompt_guard", DecisionKind.ALLOW)
    return GuardDecision(
        "unfold_prompt_guard",
        DecisionKind.WARN,
        f"[break-down] Open request ({', '.join(reasons)}): find its parts, variants and full scope before acting. Then "
        "cut what you add yourself, never what the owner asked for: for each addition, what breaks without it, who "
        "carries the hard part (the person, or the AI and the program), if it is among what gives the most, and "
        "what goes in exchange.",
    )


def _is_git_restore_discard(args: str) -> bool:
    words = args.split()
    return "--worktree" in words or "-W" in words or not ("--staged" in words or "-S" in words)


def _join_lines(cmd: str, posix: bool) -> str:
    """Una orden partida en varias líneas (`\\` o el acento grave de PowerShell al final) es una sola."""
    return re.sub(r"\\\r?\n" if posix else r"`\r?\n", " ", cmd)


def _match_irreversible_command(cmd: str, cwd: str | None = None, tool_name: str | None = None) -> str | None:
    posix = tool_name != "PowerShell"
    cmd = _join_lines(cmd, posix)
    for verb, args in _git_acts(cmd):
        if verb == "restore":
            if _is_git_restore_discard(args):
                return "git_restore_discard"
        elif _IRREVERSIBLE_GIT[verb][1].search(args) and not (verb == "clean" and _git_clean_is_dry_run(args)):
            return _IRREVERSIBLE_GIT[verb][0]
    try:
        return _DeleteScan(cwd or "").scan(cmd, posix) if _DELETE_HINT.search(cmd) else None
    except _TooComplex:
        return "too_complex"
    except _GitTooSlow:
        return "git_too_slow"


# --- borrar dentro de un repo (DEC-084, 6 dic) ---------------------------------------------------------------------
# El borrado recursivo fuera de temp se negaba SIEMPRE (NONCES_ACCEPTED=False), hasta un `__pycache__` dentro de un repo
# propio. Ahora pasa si TODA ruta nombrada cae dentro de un repo git (sin ser su raíz ni su `.git`) y es:
#  - rastreada y sin cambios, sin nada ignorado ni sin rastrear debajo (`git status --porcelain --ignored` vacío):
#    git la devuelve con `git checkout`; o
#  - una carpeta que se vuelve a generar, sin nada dentro que git siga y esté cambiado.
# Lo demás sigue negado. Una ruta con comodín, o con una variable o un `cd` que no se pueden seguir, se niega.
_DELETE_OUTPUT_DIRS = frozenset({"node_modules", "__pycache__", ".venv", ".pytest_cache"})
# También se regeneran, pero con esos nombres una persona guarda cosas suyas (un `dist/` escrito a mano): solo cuentan si
# git las ignora.
_DELETE_IGNORED_DIRS = frozenset({
    "build", "dist", "target", "coverage", "htmlcov", ".nyc_output", "venv", "env", ".tox", ".nox", ".eggs", ".mypy_cache", ".ruff_cache",
    ".hypothesis", ".ipynb_checkpoints", ".next", ".nuxt", ".output", ".svelte-kit", ".astro", ".docusaurus", ".angular",
    ".expo", ".turbo", ".parcel-cache", ".vite", ".cache", ".gradle", ".dart_tool", "out", "obj", "vendor", "pods",
    "deriveddata", "bower_components", "storybook-static", "cmake-build-debug", "cmake-build-release",
})
_REGENERABLE_DIRS = _DELETE_OUTPUT_DIRS | _DELETE_IGNORED_DIRS
# Patrones que solo casan con ficheros que una herramienta vuelve a hacer igual. Un `*.log`, un `*.orig` o un `*.tmp` no están:
# nadie los vuelve a escribir.
_GENERATED_FILE = re.compile(
    r"(?i)[\w.*?-]*\.(?:pyc|pyo|py\[(?:co|oc|cod|cdo|do)\]|o|class|tsbuildinfo|gcda|gcno)"
    r"|\.ds_store|thumbs\.db|\.coverage(?:\.\*)?")
_FILE_PATTERN = re.compile(r"[\w.*?~ +@,-]+")  # los que significan lo mismo para `find`, PowerShell y git
# Lo que hay dentro de `.git`, que git no lista: un patrón que case con algo de esto podría borrarlo.
_GIT_OWN_FILES = ("head", "config", "index", "packed-refs", "description", "fetch_head", "commit_editmsg", "exclude", "main",
                  "master", "0" * 38, f"pack-{'0' * 40}.pack", f"pack-{'0' * 40}.idx", "pre-commit.sample", "pack", "00")
DELETE_CHECK_S = 4.0  # para todos los git de un borrado; con `PUSH_SCAN_S`, por debajo de `_hook_entry.BUDGET_S`
_DELETE_HINT = re.compile(r"(?i)(?:rm|rmdir|rd|del|erase|ri|remove-item|find)(?:\.exe)?(?![\w-])")
_DELETE_VAR_REF = re.compile(r"\$\{?(env:)?([A-Za-z_]\w*)\}?", re.IGNORECASE)
_DELETE_VAR_NAME = re.compile(r"[A-Za-z_]\w*")
_DELETE_SET = re.compile(r"(?s)^([A-Za-z_]\w*)(\+?)=(.*)$")
_DELETE_PS_SET = re.compile(r"(?is)^\$((?:[a-z]+:)?[a-z_]\w*)(\+?)=(.*)$")
_DECLARES = frozenset({"export", "local", "declare", "readonly", "typeset", "eval"})
_SETS_VARIABLES = frozenset({"read", "unset", "mapfile", "readarray", "getopts"})
_DELETE_BRACES = re.compile(r"\{(?=[^{},\s]*,)([^{}\s]*)\}")
# `-r`, `-rf`, `-fr`, `--recursive`, `-Recurse` y sus abreviaturas; `-Force` no es recursivo.
_DELETE_RECURSIVE = re.compile(r"(?i)^(?:-[dfivwxp]*r[dfivwxp]*|-r[a-z]*|--r[a-z]*)$")
_DELETE_CMD_FLAGS = re.compile(r"(?i)^(?:/[a-z])+$")  # `/s`, `/s/q`
_DELETE_MSYS_FLAG = re.compile(r"(?i)^//[a-z](?:/[a-z])*$")  # `cmd //c rmdir //s`: así las escapa Git Bash
_DELETE_REDIRECT = re.compile(r"^(?:\d|&|\*)?(?:>{1,2}|<)(?:&\d)?(.*)$")
# Parámetros comunes de PowerShell que llevan valor: `-ErrorAction SilentlyContinue` no es una ruta.
_DELETE_PS_VALUE = re.compile(r"(?i)^-(?:e[av]|errora\w*|errorv\w*|w[av]|warning\w+|infa|iv|information\w+|o[vb]|out\w+|pv|pipe\w+|stream)$")
# Lo que va entre comillas tras estas órdenes es un texto o código de otro lenguaje, no una orden del shell.
_DELETE_TEXT_COMMANDS = _SELF_TEXT_COMMANDS | _SELF_DELETE | _SELF_CD | frozenset({
    "grep", "egrep", "fgrep", "rg", "findstr", "select-string", "sls", "git", "gh", "sed", "awk", "jq", "node", "perl",
    "ruby", "claude", "set-content", "add-content", "out-file",
})
# `mktemp -d` crea una carpeta nueva: lo que hay en ella lo puso la orden. Se sigue como una ruta que nadie más usa.
_MKTEMP = re.compile(r"(?:\$\(|`)\s*mktemp((?:\s+[^\s()`;&|<>]+)*+)\s*[)`]")
_MKTEMP_DIR_FLAG = re.compile(r"\s(?:-[qt]*d[qt]*|--directory)(?!\S)")
_MKTEMP_PATH = "/.harness-mktemp/d"
_MKTEMP_TARGET = re.compile(r"^(?:[A-Za-z]:)?/\.harness-mktemp/d(?:/|$)")
_MKTEMP_MAYBE = "/.harness-mktemp-maybe/d"  # la misma carpeta, o nada si `mktemp` falló
_UNRESOLVED = re.compile(r"[$`%{}()]")  # una parte de la ruta que no se sabe cuál es
_UNSET = "\0"  # el valor de una variable que quizá no llegó a ponerse: nada
_STEPS = frozenset({"cd", "chdir", "pushd", "mkdir", "md", "set-location", "push-location"})  # `cd x && D=…`: no es una condición
# Lo que hay en la raíz de Git Bash, que Windows no ve; una letra sola es una unidad.
_GIT_BASH_ROOT = frozenset("bin cmd dev etc home lib mingw32 mingw64 clang64 clangarm64 ucrt64 opt proc sys tmp usr var mnt".split())
_PLAIN_RELATIVE = re.compile(r"[\w.@+-][\w.@+ -]*(?:[\\/][\w.@+ -]+)*[\\/]?")  # ni variables, ni comodines, ni unidad, ni `~`
# El elemento que llega por la tubería de PowerShell.
_PS_ITEM = re.compile(r"(?i)^\$(?:_|psitem)(?:\.(?:fullname|pspath|path))?$")
# Una ruta de PowerShell con proveedor (`HKCU:\\temp\\x`, `Registry::…`) o en una unidad propia: no está en el disco.
_PS_PROVIDER = re.compile(r"^[^\\/:]{2,}:")
# Corren lo que sigue en otra máquina, en un contenedor o con otra raíz: ahí no se puede comprobar ningún borrado.
_ELSEWHERE = frozenset({"ssh", "docker", "docker-compose", "podman", "nerdctl", "kubectl", "oc", "wsl", "chroot", "vagrant", "lxc",
                        "multipass", "adb"})
_AS_ANOTHER_USER = frozenset({"sudo", "doas", "su", "runuser"})
_LINKERS = frozenset({"ln", "mklink", "junction", "symboliclink"})
_PS_LOOPS = frozenset({"foreach", "for", "while", "do", "%", "foreach-object"})
_XARGS_VALUE = frozenset({"-I", "-n", "-P", "-L", "-d", "-s", "-E", "--max-args", "--max-procs", "--max-lines", "--delimiter",
                          "--max-chars"})
# El cuerpo de un heredoc se lee como órdenes solo si fuera de él hay un shell, un guion o `./algo` que lo pueda correr.
_DELETE_SHELL_RUN = re.compile(
    r"(?i)(?:^|[\s;&|(])(?:(?:bash|sh|zsh|dash|cmd|powershell|pwsh|wsl|ssh|source|eval|\.)(?:\.exe)?(?=$|[\s<])|\./)"
    r"|\.(?:sh|bash|zsh|ps1|psm1|bat|cmd)\b"
)


class _ShellWalk(_Budget):
    """Recorre una orden como el shell (sentencias, tuberías, `$( … )`, heredocs y lo que ejecuta `bash -c "…"` o
    `cmd /c`), sigue las variables con valor literal y la carpeta de cada sitio, y llama a `_visit` en cada palabra que
    empieza una orden. Un `cd` entre paréntesis o dentro de otro shell no cambia la carpeta de fuera."""

    MAX_DEPTH = 5
    MAX_VALUES = 64  # de una variable en un `for`; con más, no se sigue
    HINT: re.Pattern[str]  # lo que no la contiene no se recorre
    ENV_VARS: tuple[str, ...] = ()
    TEXT_COMMANDS: frozenset[str] = frozenset()
    ANY_SHELL_RUNS_BODIES = True  # ¿un heredoc se lee si hay un shell en cualquier parte de la orden, o solo si es suyo?

    def __init__(self, base: Any) -> None:
        self.base = base
        self.posix = True
        # Los valores que puede tener cada variable; None si alguno no se sabe. Las de PowerShell, en minúsculas.
        self.values: dict[str, list[str] | None] = {}
        for n in self.ENV_VARS:
            if os.environ.get(n):
                self.values[n] = self.values[f"env:{n}"] = [os.environ[n]]
        self.inherited = set(self.values)
        self.chain: _Branch | None = None
        self.blocks: list[_Branch] = []
        self.members: list[list[str]] = []  # la tubería que se mira, y por cuál de sus miembros va
        self.raw: list[str] = []  # la misma, como está escrita
        self.at = 0
        self.step = False  # ¿la última sentencia solo preparaba el sitio (`cd`, `mkdir`, una variable)?
        self.trail: tuple = (None, ())  # la carpeta de `cd -` y la pila de `pushd`
        self.puts: list[str] = []  # cada variable que se ha puesto, en orden
        # `bash -c "D=x; rm $D"` y un heredoc sin comillas: `$D` la pone el shell de fuera, con lo que ella valía allí.
        self.outside: dict[str, list[str] | None] | None = None
        self.list_start = self._now()  # dónde estaba todo al empezar la lista de `&&` y `||` que se mira
        self.entering: list[_Branch] = []  # los bloques que abre la sentencia que se mira, en orden
        self.header = ""  # ¿la última sentencia deja abierto el principio de una función o un bucle (`f()` y la `{` después)?
        self.hit: str | None = None  # lo que no se puede dejar pasar y se supo al cerrar un bloque

    def _visit(self, words: list[str], k: int, name: str, posix: bool) -> str | None:
        """Mira la orden que empieza en `words[k]`; un texto corta el recorrido con ese resultado."""
        raise NotImplementedError

    def _change_dir(self, words: list[str], k: int, name: str, posix: bool) -> None:
        raise NotImplementedError

    def _run_in(self, raw: str, posix: bool) -> None:
        """`env -C raw`: solo la orden que sigue corre en `raw` (`_statement` devuelve después la carpeta de antes)."""

    def scan(self, text: str, posix: bool, depth: int = 0) -> str | None:
        self._spend(10 + len(text) // 40)
        caller = self.posix, self.chain, self.blocks, self.list_start
        self.posix, self.chain, self.blocks, self.list_start = posix, None, [], self._now()
        flows: dict[tuple[int, ...], tuple] = {}
        current: tuple[int, ...] = ()
        pipelines = _shell_pipelines(text, posix, any_shell=self.ANY_SHELL_RUNS_BODIES)
        for n, (scope, joint, pipeline) in enumerate(pipelines):
            if posix and scope != current:  # cada paréntesis hereda la carpeta y las variables de donde está, y no las devuelve
                flows[current] = self.base, self.values, self.trail, self.chain, self.blocks, self.list_start, self.outside
                if scope in flows:
                    self.base, self.values, self.trail, self.chain, self.blocks, self.list_start, self.outside = flows[scope]
                else:
                    self.base, self.values, self.trail, *_, self.outside = next(
                        flows[scope[:i]] for i in range(len(scope), -1, -1) if scope[:i] in flows)
                    self._spend(len(self.values) // 4)
                    literal = scope[-1] < 0 and scope[-1] % 2
                    if scope[-1] < 0 and not literal:
                        self.outside = self.values
                    self.values = self._child_values() if literal else dict(self.values)
                    self.chain, self.blocks, self.list_start = None, [], self._now()
                current = scope
                self._enter_scope(scope)
            before: list[list[str]] = []  # los miembros de la tubería que ningún shell de ella ha leído aún
            members = [_self_split_params([w[1:] if _DELETE_MSYS_FLAG.match(w) else w
                                           for w in self._words(_delete_expand_braces(piece) if posix else piece)])
                       for piece in pipeline]
            if not any(members):
                continue
            if posix or not scope:
                self._join(joint, members, [(j, p) for s, j, p in pipelines[n + 1: n + 9] if s == scope])
            members[0] = members[0][self._lead(members[0]):]
            apart = self._now() if posix and len(members) > 1 else None  # cada miembro de una tubería corre en su shell
            for at, words in enumerate(members):
                self.members, self.at, self.raw = members, at, pipeline
                if apart and at:
                    self.base, self.trail, put = apart
                    self.values.update(dict.fromkeys(self.puts[put:]))
                hit = self._statement(words, before, posix, depth) or self.hit
                if hit:
                    return hit
                before.append(words)
            if apart:
                self._ran_apart(apart)
            self._ended(members)
            first = next(iter(members[0]), "")
            self.header = "body" if not posix and first.lower() in ("function", "filter") or posix and first == "function" or (
                members[-1][-2:] == ["(", ")"] and first.lower() not in ("if", "elseif", "switch")) else ""
            self.step = len(members) == 1 and (_self_name(first) in _STEPS or bool(
                (_DELETE_SET if posix else _DELETE_PS_SET).match(first)))
        if current:
            self.base, self.values, self.trail, self.chain, self.blocks, self.list_start, self.outside = flows[()]
        while self.blocks:
            self._close()
        self._end_chain()
        self.posix, self.chain, self.blocks, self.list_start = caller
        return self.hit

    def _now(self) -> tuple:
        return self.base, self.trail, len(self.puts)

    def _enter_scope(self, scope: tuple[int, ...]) -> None:
        """Pasa a lo de otro paréntesis; el último número de `scope` es negativo si es el cuerpo de un heredoc, e impar si su marca
        va entre comillas."""

    def _ended(self, members: list[list[str]]) -> None:
        """Acabó una sentencia."""

    def _child_values(self) -> dict[str, list[str] | None]:
        """Las variables tal como las puede ver el texto que corre otro shell."""
        return dict(self.values)

    def _either(self, one: Any, other: Any) -> Any:
        """Dónde se está si no se sabe cuál de las dos es. Aquí manda la última."""
        return other

    def _ran_apart(self, before: tuple) -> None:
        """Lo que se hizo desde `before` corrió en otro shell (una tubería, o algo con `&` detrás): no cambia nada aquí."""
        base, self.trail, put = before
        self.base = self._either(base, self.base)
        for name in self.puts[put:]:
            self.values[name] = None

    # --- lo que quizá no pasa: una cadena con `&&` o `||`, y un bloque de `if`, `for`, `case` o función ---

    def _join(self, joint: str, members: list[list[str]], following: list[tuple[str, list[str]]]) -> None:
        """Entra en una sentencia unida a la anterior por `joint`; `following`, las que vienen detrás."""
        if joint == "&&":
            if self.chain is None:
                self.chain = _Branch(self.base, None, steps=True)
                self._start_body(self.chain)
            self.chain.steps = self.chain.steps and self.step
            without = self.chain.base
            self._succeeded(self.chain)
            if self.chain.skipped:  # `a || b && c`: `c` corre con `b` o sin ella
                self.base, self.chain.skipped = self._either(without, self.base), False
                self._forget_put(self.chain)
        elif joint == "||" and self._gives_up(members, following):
            self._succeeded(None)
            self.chain = None
        else:
            self._end_chain()
            if joint == "&":
                self._ran_apart(self.list_start)
            if joint == "||":
                self.chain = _Branch(self.base, None)
                self.chain.doubts = self.chain.skipped = True
                self._start_body(self.chain)
            else:
                self.list_start = self._now()

    def _gives_up(self, members: list[list[str]], following: list[tuple[str, list[str]]]) -> bool:
        """¿Es un `exit`, `return` o `{ echo …; exit 1; }`? Lo que sigue solo corre si lo de antes salió bien. En una tubería o
        con `&` detrás, el `exit` sale de otro shell y lo de aquí sigue."""
        in_block = members[0][0] == "{"
        rest, gives_up = members[0][in_block:], False
        while True:
            gives_up = gives_up or bool(rest) and rest[0].lower() in ("exit", "return", "throw")
            if not in_block or "}" in rest:
                return gives_up and len(members) == 1 and not (following and following[0][0] == "&")
            if not following:
                return False
            members = [self._words(piece) for piece in following.pop(0)[1]]
            rest = members[0]
            self._spend(1 + len(rest))

    def _succeeded(self, chain: "_Branch | None") -> None:
        """La sentencia anterior salió bien; con `chain`, solo hasta que esa cadena acabe."""

    def _end_chain(self) -> None:
        if self.chain is not None:
            chain, self.chain = self.chain, None
            self._forget(chain)

    def _open(self, body: str = "") -> None:
        block = self.entering.pop(0) if self.entering else _Branch(self.base, None, is_block=True, body=body)
        block.chain, block.start = self.chain, self.list_start
        self.blocks.append(block)
        self.chain = None

    def _start_body(self, block: "_Branch") -> None:
        """Empieza un bloque o una cadena."""

    def _close(self) -> None:
        if self.blocks:
            self._end_chain()
            block = self.blocks.pop()
            self._forget(block)
            self.chain, self.list_start = block.chain, block.start

    def _forget(self, branch: "_Branch") -> None:
        """Lo que se puso ahí dentro quizá no llegó a ponerse."""
        self._forget_put(branch)

    def _forget_put(self, branch: "_Branch") -> None:
        outer = self.blocks[-1].born if self.blocks else {}
        for name, steps in branch.born.items():
            vals = self.values.get(name)
            if steps and vals and name not in os.environ:
                self.values[name] = list(dict.fromkeys((*vals, _UNSET)))
                outer.setdefault(name, False)
            else:
                self.values.pop(name, None)

    def _lead(self, words: list[str]) -> int:
        """Abre y cierra los bloques de las palabras con que empieza la sentencia; devuelve cuántas son."""
        i = 0
        while i < len(words):
            w = words[i]
            if w in ("}", "{"):
                self._close() if w == "}" else self._open(self.header)
            elif not self.posix:
                break
            elif w in ("then", "do", "case"):
                self._open("loop" if w == "do" else "")
            elif w in ("elif", "else", "fi", "done", "esac"):
                self._close()
                if w == "else":
                    self._open()
            elif w not in ("if", "while", "until", "!"):
                break
            i += 1
        return i

    def _statement(self, words: list[str], before: list[list[str]], posix: bool, depth: int) -> str | None:
        self._spend(2 + len(words))
        starts = _self_command_positions(words)
        starts += [i + 1 for i, w in enumerate(words[:-1]) if w == "=" and i and words[i - 1].startswith("$")]
        starts += [k + 1 for k in starts if words[k].lower() in ("!", "if", "elif", "while", "until") and k + 1 < len(words)]
        names = [_self_name(words[k]) for k in starts]
        opened: list[_Branch] = []
        # Dónde va la primera palabra que hace de la `{` el cuerpo de una función o de un bucle: se mira una vez, porque
        # mirarlo en cada `{` desde el principio crece con el cuadrado de las llaves.
        lowered = [w.lower() for w in words] if not posix and "{" in words else []
        heads = (next((i for i, w in enumerate(lowered) if w in ("function", "filter")), len(words)),
                 next((i for i, w in enumerate(lowered) if w in _PS_LOOPS), len(words)))
        for k, name in sorted({*zip(starts, names), *((i, w) for i, w in enumerate(words) if w in ("{", "}"))}):
            if name == "{":
                opened.append(self._block_at(words, k, heads))
                self.entering.append(opened[-1])
            elif name == "}":
                if opened:
                    block = opened.pop()
                    block.end = self.base
                    self.base = self._either(block.base, self.base)
            elif name in _SELF_CD or name in _SELF_CD_BACK:
                self._spend((len(words) - k) // 50)
                self._change_dir(words, k, name, posix)
            else:
                self._spend((len(words) - k) // 50)
                there = _env_chdirs(words, max((s + 1 for s in starts if s < k), default=0), k) if "env" in words[:k] else []
                outer = self.base
                for raw in there:
                    self._run_in(raw, posix)
                hit = self._visit(words, k, name, posix)
                self.base = outer if there else self.base
                if hit:
                    return hit
        self._assign(words)
        self.entering = []
        if depth >= self.MAX_DEPTH:
            return None
        shells = [n for n in names if n in _SELF_SHELLS or n in ("iex", "invoke-expression")]
        inner_posix = shells[-1] in ("bash", "sh", "zsh", "dash", "wsl") if shells else posix
        texts: list[str] = []
        if shells:  # `echo "rm -rf x" | bash` ejecuta lo que imprime
            for prev in before:
                k = next(iter(_self_command_positions(prev)), None)
                if k is not None:
                    texts.append(" ".join(prev[k + (prev[k].lower() in _SELF_TEXT_COMMANDS):]))
            before.clear()
        owner = ""
        for i, w in enumerate(words):
            if not any(ch.isspace() for ch in w):
                owner = _self_name(w) if i in starts else owner
            elif owner not in self.TEXT_COMMANDS and not owner.startswith("$") and not _SELF_PYTHON.match(owner):
                texts.append(w)
        for inner in texts:
            if not self.HINT.search(inner):
                continue
            base, values, outer = self.base, self.values, (self.raw, self.outside)
            if not any(f"'{inner}'" in piece for piece in self.raw):
                self.outside = values
            here = shells[-1:] in (["iex"], ["invoke-expression"]) or "eval" in words
            if not here:  # otro proceso, o un texto que quizá no es una orden: lo que ponga no vuelve
                self._spend(len(values) // 4)
                self.values = self._child_values() if shells else dict(values)
            hit = self.scan(inner, inner_posix, depth + 1)
            if hit:
                return hit
            self.raw, self.outside = outer
            if not here:
                self.values = values
            if shells and shells[-1] in _SELF_SHELLS:
                self.base = base
        return None

    def _block_at(self, words: list[str], k: int, heads: tuple[int, int]) -> "_Branch":
        """El bloque que abre la `{` de `words[k]`, con la carpeta de justo antes; `heads`, dónde va la primera palabra que
        abre una función y la primera que abre un bucle de PowerShell."""
        if self.posix:
            body = "body" if words[max(0, k - 2): k] == ["(", ")"] or words[0] == "function" else ""
        else:
            body = "body" if heads[0] < k else "loop" if heads[1] < k else ""
        return _Branch(self.base, None, is_block=True, body=body)

    def _assign(self, words: list[str]) -> None:
        """Anota `X=valor`, `export X=…`, `$X = "…"` y `for X in a b`, y sigue los bloques que la sentencia abre y cierra."""
        if len(words) > 2 and words[0].lower() in ("for", "foreach") and words[2].lower() == "in":
            self._put(self._key(words[1]), words[3:], certain=True)
            return
        if len(words) > 2 and words[0].startswith("$") and words[1].lower() == "in":
            self._put(self._key(words[0]), words[2:], certain=True)
            return
        if any(w in _SETS_VARIABLES for w in words[:3]):
            for w in words:
                if _DELETE_VAR_NAME.fullmatch(w):
                    self._put(w, [])
            return
        pending: list[tuple[str, list[str]]] = []
        starts, declares, i = True, False, 0
        while i < len(words):
            w = words[i]
            i += 1
            found = (_DELETE_SET if self.posix else _DELETE_PS_SET).match(w)
            if w in ("{", "}", ")", "("):
                self._put_all(pending)
                if w in "{}":
                    (self._open if w == "{" else self._close)()
                starts, declares = True, False
            elif not self.posix and w.startswith("$") and words[i: i + 1] and words[i].lower() in ("=", "+="):
                value = words[i + 1:]
                value = value[: value.index("}")] if "}" in value and "{" not in value else value
                self._put(self._key(w), value if words[i] == "=" and len(value) == 1 else [])
                i += 1 + (len(value) == 1)
                starts = False
            elif starts and w in _DECLARES:
                declares = True
            elif starts and found:
                pending.append((self._key(found.group(1)), [] if found.group(2) else [found.group(3)]))
            elif not declares:  # `X=1 orden` solo vale para esa orden
                starts = False
                pending.clear()
        self._put_all(pending)

    def _put_all(self, pending: list[tuple[str, list[str]]]) -> None:
        for name, raws in pending:
            self._put(name, raws)
        pending.clear()

    def _key(self, name: str) -> str:
        """Cómo se guarda una variable: en PowerShell no cuentan las mayúsculas, y `$env:X` no es `$X`."""
        name = name.strip("${}")
        space, _, bare = name.rpartition(":")
        if self.posix:
            return bare
        return f"env:{bare.upper()}" if space.lower() == "env" else bare.lower()

    def _put(self, name: str, raws: list[str], *, certain: bool = False) -> None:
        """Suma un valor a los que la variable puede tener; si alguno no es literal, ya no se sabe. Con `certain` (la de un
        `for`), los de antes no cuentan."""
        vals = [self._expand(r) for r in raws]
        found = [x for v in vals for x in v or ()]
        new = found if found and all(vals) and not any("$" in x or "`" in x for x in found) else None
        branch = self.chain or (self.blocks[-1] if self.blocks else None)
        if name not in self.values:
            if branch is not None:
                branch.born[name] = branch.steps
        elif not certain and not (name in self.inherited and branch is None):
            old = self.values[name]
            if old is not None and branch is None:
                old = [v for v in old if v != _UNSET]  # esta sí se pone
            new = None if old is None or new is None else list(dict.fromkeys((*old, *new)))
        self.inherited.discard(name)
        self.puts.append(name)
        if self.outside is not None and new is not None:
            was = self.outside.get(name, [_UNSET])
            new = None if was is None else list(dict.fromkeys((*new, *was)))
        self.values[name] = new if new is not None and len(new) <= self.MAX_VALUES else None

    def _expand(self, tok: str) -> list[str] | None:
        """La palabra con sus variables sustituidas (una por cada valor que puedan tener); None si falta alguna."""
        out, pos = [""], 0
        for m in _DELETE_VAR_REF.finditer(tok):
            vals = self.values.get(self._key(m.group(0)))
            if not vals or len(out) * len(vals) > self.MAX_VALUES or len(out[0]) > 4096:
                return None
            out = [o + tok[pos: m.start()] + v for o in out for v in vals]
            pos = m.end()
        return [o + tok[pos:] for o in out]


class _Branch:
    """Una cadena de `&&` o un bloque que quizá no corre: lo que hace falta para deshacer lo que puso."""

    __slots__ = ("base", "chain", "doubts", "steps", "born", "made", "body", "start", "end", "cds", "put", "later", "skipped")

    def __init__(self, base: Any, chain: "_Branch | None", *, is_block: bool = False, steps: bool = False, body: str = "") -> None:
        self.base, self.chain = base, chain
        self.doubts = is_block  # ¿se puede acabar en `base` en vez de en la carpeta en que termina?
        self.steps = steps  # ¿hasta aquí solo hay `cd`, `mkdir` y variables?
        self.born: dict[str, bool] = {}  # variables que antes no tenían valor, y si se pusieron tras `steps`
        self.made: set[str] = set()  # las que tienen lo que dio un `mktemp` que se sabe que salió bien
        self.body = body  # "loop" si puede correr más veces, "body" si además corre cuando lo llamen (una función, un `trap`)
        self.skipped = False  # ¿lo último iba tras un `||`? Entonces lo que sigue corre también sin ello
        self.start: tuple = ()  # la lista en que estaba
        self.end: Any = None  # la carpeta en que termina, si se cerró en la misma sentencia
        self.cds = self.put = 0  # cuántos `cd` y cuántas variables iban al empezar
        self.later: list[tuple[int, bool, frozenset[str]]] = []  # sus borrados: variables puestas hasta ahí, ¿miró la carpeta?, y cuáles usa


_MSYS_DRIVE = re.compile(r"^/([A-Za-z])(?=/|$)")


def _on_disk(path: str, posix: bool) -> str:
    """Dónde está `path` en el disco: el `/tmp` de Git Bash es la carpeta temporal de Windows."""
    if os.name == "nt" and posix and re.match(r"(?i)^(?:[a-z]:)?[\\/]tmp(?:[\\/]|$)", path):
        return tempfile.gettempdir() + path[path.lower().index("tmp") + 3:]
    return path


def _shell_dir(raw: str, base: str) -> str:
    """Carpeta de un `cd`/`-C` tal como la vería el shell: `~`, `/c/...` de Git Bash y relativas a `base`."""
    if raw == "~" or raw.startswith(("~/", "~\\")):
        raw = str(Path.home()) + raw[1:]
    if os.name != "nt":
        return posixpath.join(base, raw)
    raw = _MSYS_DRIVE.sub(lambda mm: f"{mm.group(1)}:", raw)
    if ntpath.isabs(raw.replace("/", "\\")) or not base:
        return raw
    return ntpath.join(base, raw)


class _DirWalk(_ShellWalk):
    """Además, sigue los `cd`: `base` son las carpetas en que puede estar la orden (varias tras un `for`), o None si no se
    puede saber."""

    ENV_VARS = ("TEMP", "TMP", "TMPDIR", "USERPROFILE", "LOCALAPPDATA", "APPDATA")

    def __init__(self, cwd: str) -> None:
        super().__init__((cwd,) if cwd else None)
        self.values["HOME"] = self.values["home"] = [str(Path.home())]
        self.inherited |= {"HOME", "home"}

    def _dirs(self, raw: str, base: tuple[str, ...] | None) -> tuple[str, ...] | None:
        found: list[str] = []
        for value in self._expand(raw) or ("$",):
            if not value or any(ch in value for ch in "$%`*?\0") or not self.posix and _PS_PROVIDER.match(value):
                return None
            for b in base or ("",):
                path = _shell_dir(value, b)
                if len(path) > _LONGEST_PATH:
                    return None
                if not b and not ntpath.isabs(path.replace("/", "\\")) and not path.startswith("/"):
                    return None  # relativa a una carpeta que no se sabe
                found.append(path)
        return tuple(dict.fromkeys(found))[:64]

    def _change_dir(self, words: list[str], k: int, name: str, posix: bool) -> None:
        args: list[str] = []
        for w in words[k + 1:]:
            if w in (")", "}") or _SHELL_REDIR_TOKEN.match(w):
                break
            if w == "-" or not (w.startswith("-") or w.lower() == "/d"):
                args.append(w)
        self._spend(len(args))
        before, (previous, stack) = self.base, self.trail
        known = True
        if name in _SELF_CD_BACK:
            known = bool(stack)
            self.base, stack = (stack[-1], stack[:-1]) if stack else (None, ())
        elif not args:
            self.base = (str(Path.home()),) if posix else None
        elif len(args) > 1:
            self.base, known = None, False  # `cd a b` da error y no se mueve, o cambia `a` por `b` (zsh)
        elif args[0] == "-":
            self.base = previous
        else:
            if name in ("pushd", "push-location"):
                stack = (*stack, before)
            self.base = self._dirs(args[0], before)
        self.trail = before if known else None, stack

    def _run_in(self, raw: str, posix: bool) -> None:
        # Si la carpeta no existe, `env` falla y no corre nada; aun así no se sabe dónde estaría: ninguna.
        found = self._dirs(raw, self.base)
        self.base = found if found and all(os.path.isdir(_on_disk(d, posix)) for d in found) else None


class _Found(NamedTuple):
    """Lo que un borrado saca de buscar: cómo se llama, y si se lleva enteras las carpetas que encuentra."""

    names: tuple[str, ...]
    whole: bool


def _norm_dir(path: str) -> str:
    """La misma carpeta, escrita siempre igual."""
    path = _MSYS_DRIVE.sub(r"\1:", posixpath.normpath(path.replace("\\", "/"))).rstrip("/")
    return path.lower() if os.name == "nt" else path


class _DeleteScan(_DirWalk):
    """Los borrados recursivos de una orden, cada uno con sus destinos: pasa solo si TODOS son recuperables, con cualquiera
    de los valores y en cualquiera de las carpetas posibles. Lo que borra un `find` o un `xargs` es lo que encuentran.
    `scan` devuelve `delete_outside_temp`, `find_delete` o None."""

    HINT = _DELETE_HINT
    TEXT_COMMANDS = _DELETE_TEXT_COMMANDS
    GIT_WORK = 200  # preguntar a git por un destino son dos procesos: 60 destinos distintos como mucho
    NUMBERS = ("RANDOM", "BASHPID", "PPID", "UID", "SECONDS", "EPOCHSECONDS", "pid")  # el shell las pone, y son cifras

    def __init__(self, cwd: str) -> None:
        super().__init__(cwd)
        self.values.update({n: ["0"] for n in self.NUMBERS})
        self.inherited.update(self.NUMBERS)
        self.start = self.base or ()
        self.seen: dict[tuple[Path, _Found | None], bool] = {}
        self.judged: dict[tuple, bool] = {}
        self.deadline: float | None = None
        self.entered: tuple[str, ...] | None = None  # la carpeta de un `cd` que puede fallar, si sale bien
        self.fresh: list[str] = []  # las variables que la última sentencia llenó con un `mktemp`
        self.sure = False  # ¿la última sentencia sale bien seguro?
        self.depth = 0
        self.cds = 0  # cuántos `cd` (o guiones que pueden llevar uno) van
        self.away = self.elsewhere = self.remote = False  # ¿el texto, esta orden, o alguna de antes corre en otra máquina?
        self.other_user = self.in_heredoc = False
        # Git y el disco se miran antes de que la orden corra: aquí, lo que ella misma habrá cambiado.
        self.moved = False
        self.landed: list[tuple[str, list[str] | None]] = []  # adónde fue lo que movió ("" si no se sabe), y de dónde
        self.gone: list[str] = []  # lo que ya borró: entrar ahí falla
        self.gone_names: list[str] = []
        self.bodies: list[_Branch] = []  # las funciones, los `trap` y los bucles en que se está
        self.later: list[tuple[int, int, bool, frozenset[str]]] = []  # los borrados de lo que puede correr más tarde
        # Las funciones de la orden (con cuántos `mv` iban al definirlas), si alguna lleva un `cd` o un borrado dentro, y las
        # variables que ponen.
        self.functions: dict[str, int] = {}
        self.roams = self.body_deletes = False
        self.puts_inside: set[str] = set()
        self.used: set[str] = set()  # las variables del borrado que se mira, y si depende de la carpeta
        self.used_base = False

    def scan(self, text: str, posix: bool, depth: int = 0) -> str | None:
        if posix and "mktemp" in text:
            text = _MKTEMP.sub(lambda m: _MKTEMP_MAYBE if _MKTEMP_DIR_FLAG.search(m.group(1)) else m.group(0), text)
        self.entered, self.fresh = None, []
        outer = self.depth, self.remote, self.sure, self.away
        self.depth, self.away = depth, self.elsewhere
        hit = super().scan(text, posix, depth)
        self.depth, self.remote, self.sure, self.away = outer
        if not depth and hit is None and any(
                based and self.cds != cds or names.intersection(self.puts[put:]) for cds, put, based, names in self.later):
            return "delete_outside_temp"  # una función o un `trap` que al correr encuentra otra carpeta u otro valor
        return hit

    def _enter_scope(self, scope: tuple[int, ...]) -> None:
        self.in_heredoc = any(at < 0 for at in scope)
        self.elsewhere = self.away or self.remote and self.in_heredoc  # el cuerpo de `ssh host <<EOF`
        self.entered, self.fresh, self.sure = None, [], False

    def _statement(self, words: list[str], before: list[list[str]], posix: bool, depth: int) -> str | None:
        outer = self.elsewhere, self.other_user
        if words[1:3] == ["(", ")"] or len(words) > 1 and words[0].lower() in ("function", "filter"):
            self.functions[_self_name(words[0] if words[1] == "(" else words[1])] = len(self.landed)
        trap = _Branch(None, None, body="body") if words and words[0] == "trap" else None
        self.bodies += [trap] if trap else []
        hit = super()._statement(words, before, posix, depth)
        if trap:
            self.bodies.remove(trap)
            self.later += [(self.cds, *one) for one in trap.later]
        self.elsewhere, self.other_user = outer
        return hit

    def _child_values(self) -> dict[str, list[str] | None]:
        # Entre comillas simples, la que no se exportó está vacía allí.
        return {n: v if v is None or n in self.inherited else [*v, _UNSET] for n, v in self.values.items()}

    def _ended(self, members: list[list[str]]) -> None:
        words = members[0]
        name = _self_name(words[0]) if words else ""
        if len(words) != 1:
            self.fresh = []  # `export D=$(mktemp -d)` sale bien aunque `mktemp` falle
        if len(members) > 1 or "${}" in words or any(_SHELL_REDIR_TOKEN.match(w) or "`" in w for w in words):
            self.sure = False
        elif name in _SELF_CD or name in _SELF_CD_BACK:
            self.sure = self.entered is None and self.base is not None
        else:
            self.sure = name in ("echo", "printf", "true", ":") or bool(words) and not self.fresh and all(
                _DELETE_SET.match(w) and "${}" not in w or w in _DECLARES - {"eval"} for w in words)

    def _expand(self, tok: str) -> list[str] | None:
        return super()._expand(tok.replace("$$", "0") if self.posix else tok)

    # --- lo que salió bien o pudo fallar ---

    def _join(self, joint: str, members: list[list[str]], following: list[tuple[str, list[str]]]) -> None:
        super()._join(joint, members, following)
        self.entered, self.fresh = None, []

    def _either(self, one: tuple[str, ...] | None, other: tuple[str, ...] | None) -> tuple[str, ...] | None:
        both = tuple(dict.fromkeys((*one, *other))) if one and other else None
        return both if both and len(both) <= self.MAX_VALUES else None

    def _ran_apart(self, before: tuple) -> None:
        super()._ran_apart(before)
        self.entered, self.fresh = None, []

    def _succeeded(self, chain: "_Branch | None") -> None:
        if chain is not None and not self.sure:  # si salió mal, la cadena acaba en la carpeta de ahora
            chain.base = self._either(chain.base, self.base) if chain.doubts else self.base
            chain.doubts = True
        if self.entered is not None:
            self.base = self.entered
        for name in self.fresh:
            self._swap_mktemp(name, _MKTEMP_MAYBE, _MKTEMP_PATH)
        if chain is not None:
            chain.made.update(self.fresh)

    def _swap_mktemp(self, name: str, old: str, new: str) -> None:
        self.values[name] = [new if v == old else v for v in self.values.get(name) or ()] or None

    def _block_at(self, words: list[str], k: int, heads: tuple[int, int]) -> "_Branch":
        block = super()._block_at(words, k, heads)
        self._start_body(block)
        return block

    def _open(self, body: str = "") -> None:
        fresh = not self.entering
        super()._open(body)
        if fresh:
            self._start_body(self.blocks[-1])

    def _start_body(self, block: "_Branch") -> None:
        block.cds, block.put = self.cds, len(self.puts)
        if block.body:
            self.bodies.append(block)

    def _finish_body(self, body: "_Branch") -> None:
        """Cierra una función o un bucle: si su borrado, al correr otra vez, encontraría otra cosa, no se puede dejar pasar."""
        self.bodies.remove(body)
        end = self.base if body.end is None else body.end
        drifts = end is None or body.base is None or not {*map(_norm_dir, end)} <= {*map(_norm_dir, body.base)}
        if any(based and drifts or body.body == "loop" and names.intersection(self.puts[put:]) for put, based, names in body.later):
            self.hit = "delete_outside_temp"
        if body.body == "body":
            self.roams = self.roams or body.cds != self.cds
            self.puts_inside.update(self.puts[body.put:])
            self.later += [(self.cds, *one) for one in body.later]
        for outer in self.bodies[-1:]:
            outer.later += body.later

    def _forget(self, branch: "_Branch") -> None:
        if branch in self.bodies:
            self._finish_body(branch)
        if branch.doubts:
            self.base = self._either(self.base, branch.base)
            if branch.cds != self.cds:
                self.trail = (None, ())
        for name in branch.made:
            self._swap_mktemp(name, _MKTEMP_PATH, _MKTEMP_MAYBE)
        if branch.made and any(_MKTEMP_TARGET.match(d) for d in self.base or ()):
            self.base = None
        for name in [n for n in branch.born if self.values.get(n) == [_MKTEMP_MAYBE] and n not in os.environ]:
            del branch.born[name]  # lo de `mktemp` o nada, que es lo que ya significa
            if self.blocks:
                self.blocks[-1].born.setdefault(name, False)
        super()._forget(branch)

    def _put(self, name: str, raws: list[str], *, certain: bool = False) -> None:
        super()._put(name, raws, certain=certain)
        if _MKTEMP_MAYBE in (self.values[name] or ()):
            self.fresh.append(name)

    def _change_dir(self, words: list[str], k: int, name: str, posix: bool) -> None:
        before = self.base
        self.cds += 1
        super()._change_dir(words, k, name, posix)
        self._spend(10 * len(self.base or ()))  # mira el disco
        if self.base and any(_MKTEMP_MAYBE in d for d in self.base):
            self.base = None  # con `$D` vacía, `cd "$D"` se queda donde estaba y `cd $D` va al home
        elif self.base and not all(
                d[:2] not in ("\\\\", "//") and not self._taken_away(d)
                and (_norm_dir(d).endswith(_MKTEMP_PATH) or os.path.isdir(_on_disk(d, posix))) for d in self.base):
            # Un `cd` a lo que no existe falla, y lo que sigue borra aquí; salvo lo que va unido con `&&`, que no corre.
            self.entered, self.trail = self.base, (None, self.trail[1])
            self.base = tuple(dict.fromkeys((*before, *self.base))) if before else None

    def _run_in(self, raw: str, posix: bool) -> None:
        self.cds += 1  # como un `cd`: lo que no existe ya no se sabe dónde se buscó
        super()._run_in(raw, posix)
        self._spend(10 * len(self.base or ()))  # mira el disco
        if self.base and any(_MKTEMP_MAYBE in d or self._taken_away(d) for d in self.base):
            self.base = None

    def _taken_away(self, folder: str) -> bool:
        """¿La orden ya movió algo, o borró `folder`? Entonces que exista antes de correrla no dice nada."""
        parts = _norm_dir(folder).split("/")
        self._spend(len(parts) * (1 + len(self.gone) + len(self.gone_names)) // 10)
        paths = ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]
        return self.moved or any(fnmatch.fnmatchcase(p, g) for g in self.gone for p in paths) or any(
            fnmatch.fnmatchcase(p, n) for n in self.gone_names for p in parts)

    def _visit(self, words: list[str], k: int, name: str, posix: bool) -> str | None:
        self.used, self.used_base = set(), False
        hit = self._judge(words, k, name, posix)
        if hit is None and (self.used or self.used_base):
            for body in self.bodies[-1:]:
                body.later.append((len(self.puts), self.used_base, frozenset(self.used)))
        return hit

    def _judge(self, words: list[str], k: int, name: str, posix: bool) -> str | None:
        if name in _ELSEWHERE:
            self.elsewhere = self.remote = True
            for piped in self.members[:self.at]:  # `echo 'rm -rf x' | ssh host`
                if piped and _self_name(piped[0]) in ("echo", "printf") and self._reads_delete(" ".join(piped[1:])):
                    return "delete_outside_temp"
            return self._sent_away(words[k + 1:])
        if name == "find" and posix:
            return self._find(_find_words(words[k + 1:]), posix)
        if name == "xargs":
            return None if self._xargs_ok(_find_words(words[k + 1:]), posix) else "delete_outside_temp"
        if name in ("source", "."):
            self.cds += 1  # el guion puede llevar un `cd`
        if name in self.functions:
            if self.body_deletes and len(self.landed) > self.functions[name]:
                return "delete_outside_temp"  # lo que borra se juzgó antes de que la orden moviera nada
            if self.roams:
                self.cds += 1
                self.base, self.trail = None, (None, ())
            for var in self.puts_inside:
                self.values[var] = None
            self.puts += self.puts_inside
        if self.bodies and (name in _SELF_DELETE or name in ("find", "xargs")):
            self.body_deletes = True
        if name in _SELF_DELETE:
            self.other_user = any(_self_name(w) in _AS_ANOTHER_USER for w in words[:k])
            return None if self._delete_ok(words, k, name, posix) else "delete_outside_temp"
        if name in _SELF_MOVE_LAST_IS_DEST | _SELF_MOVE_PS:
            self._move(words, k)
        self.moved = self.moved or name in _LINKERS or name == "new-item" and any(w.lower() in _LINKERS for w in words)
        return None

    def _reads_delete(self, text: str) -> bool:
        if self.depth >= self.MAX_DEPTH or not self.HINT.search(text):
            return False
        before = self.base, dict(self.values)
        hit = self.scan(text, True, self.depth + 1)
        self.base, self.values = before
        return hit is not None

    def _sent_away(self, words: list[str]) -> str | None:
        """El borrado que se le pasa sin comillas a `ssh` o a `docker exec`; el que va entre comillas se lee aparte."""
        for i, w in enumerate(words):
            name = _self_name(w)
            if name in _SELF_DELETE and self._delete_args(words, i, name, True)[0] or name == "xargs" and not self._xargs_ok(
                    _find_words(words[i + 1:]), True):
                return "delete_outside_temp"
            hit = self._find(_find_words(words[i + 1:]), True) if name == "find" else None
            if hit:
                return hit
        return None

    def _move(self, words: list[str], k: int, *, unseen: bool = False) -> None:
        """Anota adónde va lo que se mueve: borrar después ese sitio lo borra."""
        sources, dests = _move_targets(words, k)
        self._spend(len(sources) + len(dests))
        taken = [None if unseen else self._places(t) for t in sources] or [None]
        origin = None if None in taken else [p for places in taken for p in places or ()]
        for places in [None if any(ch in t for ch in "*?[]") else self._places(t) for t in dests] or [None]:
            self.landed += [(p, origin) for p in ([""] if unseen or places is None else places)]
        self.moved = True

    def _places(self, tok: str) -> list[str] | None:
        """Las rutas enteras que puede ser `tok`; None si no se sabe."""
        out: list[str] = []
        for value in self._expand(tok) or ("$",):
            value = value.replace(_MKTEMP_MAYBE, _MKTEMP_PATH)
            if _UNRESOLVED.search(value) or _UNSET in value or not value:
                return None
            for folder in self.base or (None,):
                path = _shell_dir(value, folder or "")
                if folder is None and not ntpath.isabs(path.replace("/", "\\")) and not path.startswith("/"):
                    return None
                out.append(_norm_dir(_on_disk(path, self.posix)))
        return out

    def _holds_moved(self, places: list[str] | None, upto: int | None = None) -> bool:
        """¿Puede haber en `places` algo que la orden movió ahí y que no se puede perder?"""
        for n, (there, origin) in enumerate(self.landed[:upto]):
            self._spend(1 + len(places or ()))
            if not there or places is None or any(
                    f"{there}/".startswith(f"{p}/") or f"{p}/".startswith(f"{there}/") or fnmatch.fnmatchcase(there, f"{p}*")
                    for p in places):
                if origin is None or self._holds_moved(origin, n) or not all(self._path_ok(p, None) for p in origin):
                    return True
        return False

    def _delete_args(self, words: list[str], k: int, name: str, posix: bool) -> tuple[bool, list[str]]:
        """(¿borra carpetas enteras?, sus destinos)."""
        args: list[str] = []
        recursive = skip = False
        for w in words[k + 1:]:
            if skip:
                skip = False
                continue
            if w in (")", "}"):
                break
            redirect = _DELETE_REDIRECT.match(w)
            if redirect or _DELETE_PS_VALUE.match(w):
                skip = not (redirect and (redirect.group(1) or "&" in w[1:]))
                continue
            if name not in ("rm", "remove-item", "ri") and _DELETE_CMD_FLAGS.match(w):
                recursive = recursive or "/s" in w.lower()
                continue
            if w.startswith("-") and _DELETE_RECURSIVE.match(w):
                recursive = True
            if w.lower() not in ("$true", "$false"):
                args.append(w)
        self._spend(len(args))
        targets, _ = _move_targets([name, *args], 0)
        if not posix:  # `Remove-Item a,b` son dos destinos
            targets = [t.strip() for raw in targets for t in raw.split(",") if t.strip()]
        return recursive, targets

    def _delete_ok(self, words: list[str], k: int, name: str, posix: bool) -> bool:
        recursive, targets = self._delete_args(words, k, name, posix)
        named = [t for t in targets if not _PS_ITEM.match(t)]
        if not posix and self.at and (not targets or len(named) < len(targets)):
            walks, found_ok = self._piped_ok(recursive)
            if (recursive or walks) and not found_ok:
                return False
            if not named:
                return True
        if not recursive:
            return True
        if not named or not all(self._target_ok(t) for t in named):
            return False
        for t in named:
            self.gone += self._places(t) or ()
        return True

    # --- lo que encuentra otra orden ---

    def _find(self, args: list[str], posix: bool) -> str | None:
        self._spend(len(args))
        starts, tests = _find_split(args)
        i = 0
        while i < len(tests):
            if tests[i] == "-delete" and not self._found_ok(starts, tests[:i], False):
                return "find_delete"
            if tests[i] in ("-exec", "-execdir", "-ok", "-okdir"):
                j = i + 1
                while j < len(tests) and tests[j] not in (";", "\\;") and not (tests[j] == "+" and tests[j - 1] == "{}"):
                    j += 1
                if not self._runs_ok(tests[i + 1:j], "{}", posix, lambda whole: self._found_ok(starts, tests[:i], whole)):
                    return "delete_outside_temp"
                i = j
            i += 1
        return None

    def _runs_ok(self, cmd: list[str], item: str, posix: bool, items_ok: Callable[[bool], bool], *, walked: bool = True) -> bool:
        """¿La orden que `find` o `xargs` corren con cada elemento borra solo lo recuperable? Con `walked`, los elementos salen
        de recorrer carpetas, y cuenta aunque el borrado sea de ficheros sueltos."""
        for k in _self_command_positions(cmd):
            name = _self_name(cmd[k])
            if name in _SELF_DELETE:
                recursive, targets = self._delete_args(cmd, k, name, posix)
                if recursive and not all(item not in t and self._target_ok(t) for t in targets if t != item):
                    return False
                if (recursive or walked) and not items_ok(recursive):
                    return False
            elif name in _SELF_MOVE_LAST_IS_DEST:
                self._move(cmd, k, unseen=True)
            elif name in _ELSEWHERE:
                self.elsewhere = True
                if self._sent_away(cmd[k + 1:]):
                    return False
        return True

    def _found_ok(self, starts: list[str], tests: list[str], whole: bool, *, printed: bool = False) -> bool:
        """¿Es recuperable lo que da ese `find`? Con `whole`, cada carpeta que encuentra se borra entera."""
        if "-L" in starts or "-follow" in tests or "-files0-from" in tests or self.elsewhere:
            return False  # sigue enlaces, o no se sabe por dónde empieza
        if "-empty" in tests and not {"-o", "-or", ",", "!", "-not"} & set(tests):
            return True
        names = _find_names(tests, printed=printed)
        paths = [p for p in starts if p not in ("-H", "-P")] or ["."]
        # Con la variable vacía, `find $D` empieza aquí.
        if not all(self._target_ok(p, _Found(names, whole) if names else None) and not {_MKTEMP_MAYBE, _UNSET} & set(self._expand(p) or ())
                   for p in paths):
            return False
        if names:
            self.gone_names += names
        else:
            self.gone += [place for p in paths for place in self._places(p) or ()]
        return True

    def _xargs_ok(self, args: list[str], posix: bool) -> bool:
        self._spend(len(args))
        i, item, known = 0, "", True
        while i < len(args) and args[i].startswith("-"):
            opt = args[i]
            known = known and not opt.startswith(("-a", "--arg-file"))
            if opt.startswith("-I") or opt == "--replace" or opt.startswith("--replace="):
                item = opt[2:] if opt.startswith("-I") else opt.partition("=")[2] or "{}"
                if opt == "-I" and i + 1 < len(args):
                    item = args[i + 1]
            elif opt.startswith("-i"):
                item = opt[2:] or "{}"
            i += 1 + (opt in _XARGS_VALUE)
        sources = {_self_name(m[k]) for m in self.members[:self.at] for k in _self_command_positions(m)}
        return self._runs_ok(args[i:], item or "\0", posix, lambda whole: known and self._stdin_ok(whole), walked="find" in sources)

    def _stdin_ok(self, whole: bool) -> bool:
        """¿Es recuperable cada ruta que llega por la tubería a un `xargs`?"""
        for words in reversed(self.members[:self.at]):
            self._spend(len(words))
            k = next(iter(_self_command_positions(words)), None)
            if k is None:
                return False
            name, args = _self_name(words[k]), _find_words(words[k + 1:])
            if name == "find":
                starts, tests = _find_split(args)
                prints = not any(t.startswith(("-printf", "-fprint", "-exec", "-ok", "-ls", "-fls")) for t in tests)
                return prints and self._found_ok(starts, tests, whole, printed=True)
            if name in ("echo", "printf"):
                items = [a for a in args if not a.startswith("-")]
                items = items[1:] if name == "printf" and items and "%" in items[0] else items
                return bool(items) and all(self._target_ok(a) for a in items)
            if not (name in ("sort", "uniq", "head", "tail") and all(a.startswith("-") or a.isdigit() for a in args)
                    or name in ("grep", "egrep", "fgrep") and _only_filters(args)
                    or name == "tr" and args == ["\\n", "\\0"]):
                return False
        return False

    def _piped_ok(self, whole: bool) -> tuple[bool, bool]:
        """(¿recorre carpetas?, ¿es recuperable todo?) de lo que llega a un `Remove-Item` por la tubería."""
        source, *filters = self.members[:self.at]
        self._spend(sum(1 + len(m) for m in (source, *filters)))
        starts = _self_command_positions(source)
        if not starts:
            return False, False
        listers = [k for k in starts if _self_name(source[k]) in _SELF_LISTERS | _SELF_ITEM_GETTERS]
        k = (listers or starts)[-1]  # `foreach ($d in …) { Get-ChildItem $d | …`
        name = _self_name(source[k])
        if name not in _SELF_LISTERS | _SELF_ITEM_GETTERS:
            literal = not any(w.startswith(("-", "$")) or w in "(){}" for w in source)
            return False, literal and not filters and all(self._target_ok(w) for w in source)
        paths, names, walks = _ps_listing(source[k + 1:])
        narrows = True
        for member in filters:
            head, rest = _self_name(member[0]) if member else "", [w.lower() for w in member[1:]]
            if head in ("where-object", "where", "?"):
                names = names or _ps_where_names(member[1:])
            elif head in ("select-object", "select"):
                narrows = narrows and ("-expandproperty" not in rest or "fullname" in rest)
            elif head not in ("sort-object", "sort"):
                narrows = False
        self.gone_names += names
        # Con `-Recurse`, una ruta que no está al correr es un patrón: busca su nombre en todas las carpetas de debajo. Como
        # la orden puede haberla movido antes, valen las dos lecturas.
        return walks, narrows and all(self._target_ok(p, _Found(names, whole) if names else None) and (
            not walks or p == "." or self._target_ok(ntpath.dirname(p) or ".", _Found((ntpath.basename(p).lower(),), whole)))
            for p in paths)

    # --- un destino ---

    def _target_ok(self, tok: str, found: _Found | None = None) -> bool:
        """¿Se puede borrar `tok` entero? Con `found`, solo lo que esa búsqueda da debajo de `tok`."""
        self.used.update(self._key(m.group(0)) for m in _DELETE_VAR_REF.finditer(tok))
        if self.elsewhere or self.landed and self._holds_moved(self._places(tok)):
            return False
        return self._nothing_there(tok) or all(self._path_ok(t, found) for t in self._expand(tok) or [""])

    def _path_ok(self, t: str, found: _Found | None) -> bool:
        if t == _MKTEMP_MAYBE or t == _UNSET:
            return True  # la carpeta, o nada; con algo detrás (`"$D"/*`) sería `/*`
        if _UNSET in t:
            t = t.replace(_UNSET, "")
            return self._nothing_at_root(t) or bool(t) and self._path_ok(t, found)
        if not self.posix and _PS_PROVIDER.match(t):
            return False
        self.used_base = self.used_base or not (t.startswith(("/", "~")) or ntpath.splitdrive(t)[0])
        key = (t, self.base, found)
        if key not in self.judged:
            # Lo que no se sabe puede ser `../..` o una ruta entera: estar «dentro» de otra no dice nada.
            self.judged[key] = not _UNRESOLVED.search(t) and (
                _delete_in_temp(t) or all(self._path_ok_in(d, t, found) for d in self.base or (None,)))
        return self.judged[key]

    def _path_ok_in(self, folder: str | None, t: str, found: _Found | None) -> bool:
        if not t or (t.startswith("~") and t != "~" and t[1] not in "/\\"):
            return False
        if folder is not None and folder not in self.start and _delete_in_temp(_shell_dir(t, folder)):
            return True  # el `cd` la dejó en una carpeta temporal
        if any(ch in t for ch in "*?[]"):
            return False
        t = t.replace("\\", "/")
        if t.startswith("//"):
            return False  # otra máquina: buscarla en la red tarda segundos
        p = _delete_resolve(t, folder)
        if p is None:
            return False
        own = p.name if t == "~" else t.rstrip("/").rpartition("/")[2]
        if found is None or found.whole and own not in (".", "..") and any(fnmatch.fnmatchcase(own.lower(), n) for n in found.names):
            return self._recoverable(p)  # la búsqueda también da con la carpeta en que empieza
        return self._recoverable(p) or self._recoverable(p, found)

    def _nothing_there(self, tok: str) -> bool:
        """¿Es una carpeta regenerable que no existe, y se sabe dónde se busca? Solo un nombre relativo y literal, en la carpeta
        en que empieza la orden y con la de encima presente; en cualquier otro caso, que no esté no dice nada."""
        if (self.cds or self.moved or self.depth or self.in_heredoc or self.other_user or self.base != self.start or len(self.start) != 1
                or not _PLAIN_RELATIVE.fullmatch(tok) or ".." in re.split(r"[\\/]", tok)):
            return False
        p = Path(self.start[0]) / tok.replace("\\", "/")
        self.used_base = True
        return p.name.lower() in _REGENERABLE_DIRS and not os.path.lexists(p) and p.parent.is_dir()

    def _nothing_at_root(self, path: str) -> bool:
        """`$S/base` con `$S` vacía es `/base`: ¿se sabe que ahí no hay nada?"""
        parts = path.strip("/").split("/")
        if not path.startswith("/") or not parts[0] or ".." in parts or any(ch in path for ch in "*?[]$`%{}()"):
            return False
        if os.name != "nt":
            return not os.path.lexists("/" + parts[0])
        if self.posix:
            return len(parts[0]) > 1 and parts[0].lower() not in _GIT_BASH_ROOT
        drives = {ntpath.splitdrive(d)[0] for d in self.base or ("",)}  # PowerShell: la raíz de la unidad en que está
        return "" not in drives and not any(os.path.lexists(f"{d}/{parts[0]}") for d in drives)

    def _recoverable(self, p: Path, found: _Found | None = None) -> bool:
        if (p, found) not in self.seen:
            self._spend(self.GIT_WORK)
            if self.deadline is None:
                self.deadline = time.monotonic() + DELETE_CHECK_S
            self.seen[p, found] = _delete_names_ok(p, found, self.deadline) if found else _delete_target_ok(p, self.deadline)
        return self.seen[p, found]


def _find_words(args: list[str]) -> list[str]:
    """Los argumentos de `find` o `xargs`, con `{}` en una palabra y `\\(` sin la barra, hasta el cierre de un bloque."""
    out: list[str] = []
    opened = i = 0
    while i < len(args):
        w, following = args[i], args[i + 1] if i + 1 < len(args) else ""
        if w == "{" and following == "}":
            w, i = "{}", i + 1
        elif w == "\\" and following in ("(", ")"):
            w, i = following, i + 1
        elif w == "}" or (w == ")" and not opened):
            break
        opened += {"(": 1, ")": -1}.get(w, 0)
        out.append(w)
        i += 1
    return out


def _find_split(args: list[str]) -> tuple[list[str], list[str]]:
    """(opciones de enlaces y carpetas de partida, expresión) de un `find`."""
    i = 0
    while i < len(args) and (args[i] in ("-H", "-L", "-P") or not args[i].startswith(("-", "(", "!"))):
        i += 1
    return args[:i], args[i:]


def _find_names(tests: list[str], *, printed: bool) -> tuple[str, ...]:
    """Los nombres o patrones a los que se limita un `find`; ninguno si puede dar algo más. Con `printed`, lo que cuenta es lo
    que imprime."""
    branches: list[list[str]] = [[]]
    for w in tests:
        if w in ("-o", "-or", ","):
            branches.append([])
        else:
            branches[-1].append(w)
    names: list[str] = []
    for n, branch in enumerate(branches):
        if any(w in ("!", "-not") and branch[i + 1: i + 2] == ["("] for i, w in enumerate(branch)):
            return ()
        pruned = "-prune" in branch and n < len(branches) - 1 and branch.count("(") == branch.count(")")
        if pruned and not (printed and not {"-print", "-print0"} & set(branches[-1])):
            continue  # `-name .git -prune -o …`: lo que se salta
        found = [branch[i + 1].lower() for i, w in enumerate(branch[:-1])
                 if w in ("-name", "-iname") and branch[i - 1: i] not in (["!"], ["-not"])]
        found = sorted(filter(_known_pattern, found), key=lambda f: f not in _REGENERABLE_DIRS)
        if not found:
            return ()
        names.append(found[0])
    return tuple(dict.fromkeys(names))


def _known_pattern(name: str) -> bool:
    """¿Se puede saber si lo que casa con `name` es recuperable? No, si además da con algo de dentro de `.git`."""
    return bool(_GENERATED_FILE.fullmatch(name)) or bool(_FILE_PATTERN.fullmatch(name)) and not any(
        fnmatch.fnmatchcase(own, name) for own in _GIT_OWN_FILES)


def _only_filters(args: list[str]) -> bool:
    """¿Este `grep` deja pasar o quita líneas enteras de su entrada? Con `-o`, o con un fichero, da otra cosa."""
    return sum(not a.startswith("-") for a in args) == 1 and all(
        re.fullmatch(r"-[vEFiwxzaP]+", a) for a in args if a.startswith("-"))


def _ps_listing(args: list[str]) -> tuple[list[str], tuple[str, ...], bool]:
    """(rutas, nombres o patrones a los que se limita, ¿recorre carpetas?) de un `Get-ChildItem`."""
    paths: list[str] = []
    names: list[str] = []
    walks, i = False, 0
    while i < len(args) and args[i] not in (")", "}"):
        w, low = args[i], args[i].lower()
        i += 1
        if not w.startswith("-"):
            paths.append(w)
            continue
        if len(low) > 1 and "-recurse".startswith(low) or low in ("-s", "-depth"):
            walks = True
        if low in _PS_PATH_PARAMS | _PS_VALUE_PARAMS | {"-depth", "-attributes"} or _DELETE_PS_VALUE.match(w):
            # `-Include 'a','b'` llega en dos palabras: cuenta todo lo que sigue hasta otro parámetro.
            one = low not in _PS_PATH_PARAMS | {"-include"}
            end = i + 1 if one else next((j for j in range(i, len(args)) if args[j].startswith("-")), len(args))
            if low in _PS_PATH_PARAMS:
                paths += args[i:end]
            elif low in ("-filter", "-include"):
                names += args[i:end]
            i = end
    paths = [p for raw in paths for p in raw.split(",") if p]
    found = [n.lower() for raw in names for n in raw.split(",") if n]
    if walks and not found and paths and all("*" in ntpath.basename(p) for p in paths):  # `gci src\\*.log -Recurse`
        found = [ntpath.basename(p).lower() for p in paths]
        paths = [ntpath.dirname(p) or "." for p in paths]
    return paths or ["."], tuple(dict.fromkeys(found)) if all(map(_known_pattern, found)) else (), walks


def _ps_where_names(words: list[str]) -> tuple[str, ...]:
    """Los nombres a los que se limita un `Where-Object { $_.Name -eq 'x' }` o `{ $_.Extension -eq '.x' }`."""
    low = [w.lower() for w in words if w not in ("{", "}")]
    if len(low) < 3 or low[1] not in ("-eq", "-in", "-like") or any(w.startswith("-") for w in low[2:]):
        return ()
    by_extension = low[0] in ("$_.extension", "extension")
    if not by_extension and low[0] not in ("$_.name", "name"):
        return ()
    names = ["*" + w if by_extension else w for w in low[2:]]
    return tuple(names) if all(map(_known_pattern, names)) else ()


def _delete_in_temp(tok: str) -> bool:
    """¿El destino cae en una carpeta temporal? Con `..` se normaliza antes: `/tmp/../casa` no es temp."""
    path = tok.replace("\\", "/")
    if ".." in path.split("/"):
        if any(ch in path for ch in "$`%*?{["):
            return False
        path = posixpath.normpath(path)
    return bool(_MKTEMP_TARGET.match(path)) or _is_temp_path(path.rstrip("/") + "/")


def _delete_expand_braces(text: str) -> str:
    """`/tmp/{a,b}` como las dos rutas que ve el comando."""
    for _ in range(16):
        m = _DELETE_BRACES.search(text)
        if m is None:
            break
        left = re.match(r"[^\s{}\"']*", text[: m.start()][::-1]).group(0)[::-1]  # type: ignore[union-attr]
        right = re.match(r"[^\s{}\"']*", text[m.end():]).group(0)  # type: ignore[union-attr]
        alts = " ".join(left + alt + right for alt in m.group(1).split(","))
        text = text[: m.start() - len(left)] + alts + text[m.end() + len(right):]
    return text


_MAX_NESTING = 50  # paréntesis dentro de paréntesis, o heredocs que corren otro heredoc


def _joint(text: str, start: int, posix: bool) -> str:
    """Cómo va unida a la anterior la sentencia que empieza en `start`: `&&`, `||`, `&` (la anterior corre aparte) o `;`."""
    while start and text[start - 1] in " \t\r\n":
        start -= 1
    two = text[max(0, start - 2): start]
    return two if two in ("&&", "||") else "&" if posix and two[-1:] == "&" else ";"


def _shell_pipelines(text: str, posix: bool, nesting: int = 0, any_shell: bool = True
                     ) -> list[tuple[tuple[int, ...], str, list[str]]]:
    """Las tuberías de la orden en orden, cada una con los paréntesis en que está, cómo va unida a la anterior (`_joint`) y
    sus miembros. Si las comillas o los paréntesis no cuadran, corta por los separadores sin mirar comillas: de más, nunca
    de menos."""
    scan = _scan_shell(text, posix)
    if scan is None and posix and "`" in text:  # entre comillas dobles también corre
        text = re.sub(r"`([^`]*)`", r" $( \1 )", text)
        scan = _scan_shell(text, posix)
    if scan is None:
        if not posix:
            text = text.replace("`", "")
        pieces = _SELF_SPLIT.split(text)
        out: list[tuple[tuple[int, ...], str, list[str]]] = []
        for n in range(0, len(pieces), 2):
            before = pieces[n - 1] if n else ";"
            if before == "|":
                out[-1][2].append(pieces[n])
                continue
            if before in "\r\n" and out and len(out[-1][2]) == 1 and not out[-1][2][0].strip():
                before = out[-1][1]  # `a &&` y la otra en la línea siguiente
            out.append(((), before if before in ("&&", "||") or posix and before == "&" else ";", [pieces[n]]))
        return out
    stmts, docs = scan
    if nesting + max(st["depth"] for st in stmts) > _MAX_NESTING:
        raise _TooComplex
    scopes: list[tuple[int, ...]] = []
    spans: dict[int, dict[int, int]] = {}  # sentencia -> {inicio del paréntesis: su fin}
    for st in stmts:
        if st["parent"] is not None:
            inner = spans.setdefault(st["parent"], {})
            inner[st["parent_pos"]] = max(inner.get(st["parent_pos"], 0), st["end"] + 1)
        scopes.append(() if st["parent"] is None else (*scopes[st["parent"]], st["parent_pos"]))
    found: list[tuple[int, tuple[int, ...], str, list[str]]] = []
    for sid, st in enumerate(stmts):
        if not st["pipes"] and sid not in spans and not text[st["start"]: st["end"]].strip():
            continue
        members = []
        inner_spans = sorted(spans.get(sid, {}).items())
        n = 0
        for start, end in _members(text, st):
            chunk, pos = [], start
            while n < len(inner_spans) and inner_spans[n][0] < end:  # lo de dentro es otra sentencia; aquí, sin leer
                a, b = inner_spans[n]
                chunk += [text[pos:a], "${}" if text[a] == "$" else "{}" if text[a - 1: a] == "$" else " ( ) "]
                pos, n = b, n + 1
            members.append("".join(chunk) + text[pos:end])
        # En PowerShell lo de los paréntesis corre antes que la orden que lo lleva (`foreach ($d in 'a') { … }`).
        found.append((st["start"] if posix else st["end"], scopes[sid], _joint(text, st["start"], posix), members))
    edges = [0, *(edge for doc in docs for edge in doc["body"]), len(text)]
    outside = "".join(text[a:b] for a, b in zip(edges[::2], edges[1::2]))  # sin los cuerpos de los heredocs
    for doc in docs if _DELETE_SHELL_RUN.search(outside) else ():
        start = doc["body"][0]  # el cuerpo lo corre otro shell: cuenta como un paréntesis, en negativo
        if not any_shell and not any(
                _self_name(words[k]) in _SELF_SHELLS for a, b in _members(text, stmts[doc["stmt"]])
                for words in [_self_words(text[a: min(b, start)])] for k in _self_command_positions(words)):
            continue
        mark = -2 * start - doc["quoted"]
        found += [(start, (*scopes[doc["stmt"]], mark, *scope), joint, p)
                  for scope, joint, p in _shell_pipelines(text[slice(*doc["body"])], posix, nesting + 10, any_shell)]
    return [f[1:] for f in sorted(found, key=lambda f: f[0])]


def _delete_path(tok: str, base: str | None) -> Path | None:
    if tok.startswith("~/") or tok == "~":
        tok = str(Path.home()) + tok[1:]
    mm = re.match(r"^/([a-zA-Z])(/.*)?$", tok)
    if mm:
        tok = f"{mm.group(1)}:{mm.group(2) or '/'}"
    p = Path(tok)
    if not p.is_absolute():
        if not base:
            return None
        p = Path(base) / p
    return p


def _delete_resolve(tok: str, base: str | None) -> Path | None:
    p = _delete_path(tok, base)
    try:
        return p.resolve(strict=True) if p is not None else None
    except (OSError, RuntimeError):
        return None


def _delete_git(folder: Path, deadline: float, *args: str) -> list[str] | None:
    """Las líneas que da git en `folder`, o None si falla (no es un repo). Todos los de una orden comparten el plazo."""
    import subprocess

    left = deadline - time.monotonic()
    if left <= 0:
        raise _GitTooSlow
    try:
        proc = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, timeout=left,
                              encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        raise _GitTooSlow from None
    except (OSError, subprocess.SubprocessError):
        return None
    return [ln for ln in proc.stdout.splitlines() if ln.strip()] if proc.returncode == 0 else None


def _delete_target_ok(p: Path, deadline: float) -> bool:
    if ".git" in (x.lower() for x in p.parts) or (p / ".git").exists() or p.parent == p:
        return False
    # `normal` y no `all`: una carpeta ignorada es una línea, no una por fichero. Lo seguido dentro de ella sale igual.
    lines = _delete_git(p.parent, deadline, "status", "--porcelain", "--ignored", "--untracked-files=normal", "--", p.name)
    if lines is None:  # fuera de un repo
        return p.name.lower() == "__pycache__" and _only_bytecode(p)
    if not lines:
        # Vacío: rastreado y limpio, o no existe en el índice. Lo segundo solo pasa si no hay nada que perder. De un repo que
        # esté dentro, git solo dice si cambió lo que sigue.
        return bool(_delete_git(p.parent, deadline, "ls-files", "--", p.name)) and not _repos_below(p, (), deadline)
    return all(ln.startswith(_regenerable_marks(p.name)) for ln in lines)


def _only_bytecode(p: Path, limit: int = 4096) -> bool:
    """¿Es `p` una carpeta de verdad con solo ficheros `.pyc`? Es lo que Python deja en un `__pycache__`, y lo vuelve a escribir
    solo; si hay algo más (una carpeta, unas notas, un enlace), alguien lo puso ahí."""
    try:
        if p.is_symlink() or p.is_junction() or not p.is_dir():
            return False
        with os.scandir(p) as entries:
            for n, e in enumerate(entries):
                if n >= limit or not e.is_file(follow_symlinks=False) or not e.name.lower().endswith(".pyc"):
                    return False
    except OSError:
        return False
    return True


def _regenerable_marks(name: str) -> tuple[str, ...]:
    """Cómo puede dar git lo que hay en una carpeta con ese nombre para que se pueda borrar."""
    low = name.lower()
    if low in _DELETE_OUTPUT_DIRS:
        return ("?? ", "!! ")
    return ("!! ",) if low in _DELETE_IGNORED_DIRS or low.endswith(".egg-info") else ()


def _repos_below(p: Path, names: tuple[str, ...], deadline: float) -> list[Path] | None:
    """Los repos y worktrees que hay debajo de `p`, que el git de fuera no mira. None si un nombre da con algo de un `.git`."""
    repos: list[Path] = []
    pending = [(str(p), False)]
    while pending:
        if time.monotonic() > deadline:
            raise _GitTooSlow
        folder, own = pending.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue  # tampoco la lee quien borra
        for e in entries:
            low = e.name.lower()
            if own and any(fnmatch.fnmatchcase(low, n) for n in names):
                return None
            if low == ".git" and folder != str(p):
                repos.append(Path(folder))
            if e.is_dir(follow_symlinks=False) and not e.is_junction() and not (
                    low == "objects" if own else low in _DELETE_OUTPUT_DIRS or low == ".git" and not names):
                pending.append((e.path, own or low == ".git"))
    return repos


def _delete_names_ok(p: Path, found: _Found, deadline: float) -> bool:
    """¿Es recuperable todo lo que `found` da debajo de `p`? Cada repo que haya dentro responde por lo suyo."""
    if ".git" in (x.lower() for x in p.parts):
        return False
    if _delete_git(p, deadline, "rev-parse", "--git-dir") is None:
        return False
    repos = _repos_below(p, found.names, deadline)
    return repos is not None and all(_names_ok_in(r, name, found.whole, deadline) for r in (p, *repos) for name in found.names)


def _names_ok_in(p: Path, name: str, whole: bool, deadline: float) -> bool:
    """¿Devuelve git, o una herramienta, lo que se llama `name` en el repo de `p`? De una carpeta regenerable, lo ignorado no
    sale en la lista; con otro patrón sí, y la carpeta ignorada entera sale como una línea."""
    specs = f":(glob,icase)**/{name}", f":(glob,icase)**/{name}/**"
    generated = _GENERATED_FILE.fullmatch(name)
    if generated and not whole:
        return _delete_git(p, deadline, "status", "--porcelain", "--untracked-files=no", "--", specs[0]) == []
    if name in _REGENERABLE_DIRS:
        lines = _delete_git(p, deadline, "status", "--porcelain", "--untracked-files=normal", "--", *specs)
        return lines is not None and all(ln.startswith(_regenerable_marks(name)) for ln in lines)
    lines = _delete_git(p, deadline, "status", "--porcelain", "--untracked-files=all", "--ignored=matching", "--", *specs)
    return lines is not None and all(
        ln.startswith("!! ") and ln.endswith("/") and ln[3:-1].rpartition("/")[2].lower() in _REGENERABLE_DIRS
        or bool(generated) and ln.startswith(("!! ", "?? ")) and bool(_GENERATED_FILE.fullmatch(ln[3:].strip('"').rpartition("/")[2]))
        for ln in lines)


# --- credenciales: qué orden abre qué fichero -------------------------------------------------------------------------
# La orden entera se mira como texto (`_accesses_files` y los nombres); aquí se lee por palabras lo que eso no ve: otros
# verbos, rutas absolutas (`/bin/cat`), `bash -c`, código en línea, `find -exec`, `xargs` y el volcado del entorno. Un
# patrón de búsqueda, un filtro de `jq` o un guion de `sed` no son ficheros aunque digan `c.env`.
_ENV_DUMP_REASON = "Blocked: this command prints all the environment variables; list only their names"
_ENV_HINT = re.compile(r"(?i)\b(?:env|printenv|set|export|declare|typeset|environ|getenvironmentvariables)\b")
# `(Get-ChildItem env:).Name` y `GetEnvironmentVariables().Keys`: los nombres, sin los valores.
_ENV_PS_NAMES = re.compile(r"(?i)\(\s*(?:get-childitem|gci|ls|dir)\s+env:[\\/*]*\s*\)\.(?:name|key)\b"
                           r"|\[(?:system\.)?environment\]::getenvironmentvariables\([^()]{0,60}\)\.keys\b")
_ENV_WHOLE = re.compile(r"(?i)\b(?:printenv|env)\b")
_PROC_ENVIRON = re.compile(r"^/proc/[^/\s]+/environ$")
_ENV_PS_DRIVE = re.compile(r"(?i)^env:[\\/]*\**$")
_READERS = frozenset(
    "cat tac nl head tail more less bat batcat sort uniq diff sdiff cmp comm cut paste join rev fold fmt column expand "
    "unexpand pr od hexdump hd xxd strings base64 base32 basenc split csplit shuf dd openssl certutil iconv zcat gzcat bzcat "
    "xzcat gzip bzip2 xz zstd zip tar 7z scp sftp rsync cp mv copy move type view look get-content gc format-hex fhx "
    "import-csv import-clixml copy-item cpi move-item mi xcopy robocopy compress-archive".split())


class _TextArgs(NamedTuple):
    """Qué opciones de una orden llevan valor, y cuáles de ellas son el patrón o el guion en vez de un fichero."""

    value: str  # letras
    text: str
    long_value: frozenset[str] = frozenset()
    long_text: frozenset[str] = frozenset()
    script_file: str = "f"  # `-f guion`: entonces el primer argumento ya es un fichero


_GREP_ARGS = _TextArgs("ABCmdD", "e", frozenset({
    "--max-count", "--after-context", "--before-context", "--context", "--include", "--exclude", "--exclude-dir", "--label",
    "--devices", "--directories", "--binary-files"}), frozenset({"--regexp"}))
_RG_ARGS = _TextArgs("ABCmMjgtTdrE", "e", frozenset({
    "--glob", "--iglob", "--type", "--type-not", "--max-count", "--max-depth", "--context", "--after-context",
    "--before-context", "--replace", "--sort", "--sortr", "--threads", "--max-columns", "--encoding", "--colors", "--engine",
    "--pre", "--pre-glob", "--ignore-file", "--max-filesize"}), frozenset({"--regexp"}))
_SED_ARGS = _TextArgs("l", "e", frozenset({"--line-length"}), frozenset({"--expression"}))
_AWK_ARGS = _TextArgs("Fv", "", frozenset({"--field-separator", "--assign"}))
_JQ_ARGS = _TextArgs("L", "", frozenset({"--indent"}))
_TEXT_ARGS: dict[str, _TextArgs] = {
    **dict.fromkeys(("grep", "egrep", "fgrep", "zgrep", "ggrep", "git grep"), _GREP_ARGS), "rg": _RG_ARGS,
    **dict.fromkeys(("sed", "gsed"), _SED_ARGS), **dict.fromkeys(("awk", "gawk", "mawk", "nawk"), _AWK_ARGS),
    **dict.fromkeys(("jq", "yq", "gojq"), _JQ_ARGS),
}
_PS_SEARCH = frozenset({"select-string", "sls"})
# Un guion que abre ficheros por su cuenta: `getline < "x"` o `system()` en awk, `r fichero` en sed.
_SCRIPT_READS = re.compile(r"\bgetline\b|\bsystem\s*\(|(?:^|[;{}\n\d$/])[^\S\n]*[rRwW]\s+\S")  # cada línea, desde su principio
_INLINE_CODE = {"node": "ep", "nodejs": "ep", "bun": "ep", "perl": "eE", "ruby": "e", "php": "r"}
_CODE_OPENS = re.compile(
    r"(?i)(?<![a-z])(?:open|read|file_get_contents|file|slurp|createreadstream|copyfile)\w*\s*\(|\bopen\b|`"
    r"|(?:exec|system|spawn|popen|check_output|check_call)\w*\s*\(|\bsubprocess\.\w+\s*\(")
_PY_DUMP = re.compile(
    r"(?:\b(?:print|pprint|dumps?|write|info|debug)\s*\(\s*(?:[^()]{0,200},\s*)?|\{\s*)"
    r"(?:(?:dict|str|repr|(?:json\.)?dumps|(?:pprint\.)?pformat)\s*\(\s*){0,3}(?<![\w.])(?:os\.)?environ\s*[,)}!:]")
_PY_DUMP_LOOP = re.compile(r"(?<![\w.])(?:os\.)?environ\s*\.\s*(?:items|values)\s*\(\s*\)")
_PY_PRINTS = re.compile(r"\b(?:print|pprint|dumps?|write)\s*\(")
_NODE_DUMP = re.compile(
    r"(?:\bconsole\.\w+|\bstringify|\bwrite|\binspect|\bentries|\bvalues)\s*\([^()]{0,200}?\bprocess\.env\s*[,)]"
    r"|^\s*process\.env\s*;?\s*$")
_JQ_DUMP = re.compile(r"(?<![\w.$\"])env\b(?!\s*[.\w\"])|\$ENV\b(?!\s*[.\[])")
# Lo que delata a una variable con un secreto, por su nombre.
_SECRET_ENV_NAME = re.compile(r"(?i)key|token|secret|pass|pwd|cred|auth|private|cookie|dsn")


def _split_text_args(name: str, args: list[str]) -> tuple[list[int], list[int], list[int]]:
    """(patrones o guiones, ficheros, opciones) de `grep`, `sed`, `awk` o `jq`, por su posición en `args`."""
    spec = _TEXT_ARGS[name]
    texts: list[int] = []
    files: list[int] = []
    options: list[int] = []
    given = bool({"--files", "--type-list"} & set(args))  # `rg --files` no lleva patrón
    i, positional = 0, False
    while i < len(args):
        w, at = args[i], i
        if positional or w == "-" or not w.startswith("-"):
            if w or spec is not _SED_ARGS:  # `sed -i ''` de BSD
                files.append(i)
        elif w == "--":
            positional = True
        elif w.startswith("--"):
            opt, attached, _ = w.partition("=")
            if opt in spec.long_text or opt in ("--file", "--from-file"):
                given = True
                (texts if opt in spec.long_text else files).append(i if attached else i + 1)
                i += not attached
            elif spec is _JQ_ARGS and opt in ("--arg", "--argjson", "--slurpfile", "--rawfile"):
                if opt in ("--slurpfile", "--rawfile"):
                    files.append(i + 2)
                i += 2
            else:
                options.append(at)
                i += opt in spec.long_value and not attached
        else:
            for j, ch in enumerate(w[1:], 1):
                last = j == len(w) - 1
                if ch in spec.text or ch == spec.script_file:
                    given = True
                    (texts if ch in spec.text else files).append(i + last)
                if ch in spec.text or ch == spec.script_file or ch in spec.value:
                    i += last
                    break
                if ch == "i" and spec is _SED_ARGS:  # `-i.bak`: el resto es el sufijo
                    break
            options.append(at)
        i += 1
    files = [f for f in files if f < len(args)]
    if not given and files:
        texts.append(files.pop(0))
    return [t for t in texts if t < len(args)], files, options


def _split_ps_search(args: list[str]) -> tuple[list[int], list[int], list[int]]:
    """Lo mismo que `_split_text_args`, de un `Select-String`."""
    texts: list[int] = []
    files: list[int] = []
    options: list[int] = []
    i = 0
    while i < len(args):
        low = args[i].lower()
        if low == "-pattern" or low in _PS_PATH_PARAMS:
            (texts if low == "-pattern" else files).append(i + 1)
            i += 1
        elif low.startswith("-"):
            options.append(i)
            i += low in _PS_VALUE_PARAMS or low in ("-context", "-encoding")
        else:
            files.append(i)
        i += 1
    if not texts and files:
        first = next((f for f in files if f == 0 or args[f - 1].lower() not in _PS_PATH_PARAMS), None)
        if first is not None:
            files.remove(first)
            texts.append(first)
    return [t for t in texts if t < len(args)], [f for f in files if f < len(args)], options


def _commands_run(words: list[str], k: int) -> Iterable[tuple[int, str, int]]:
    """(posición, nombre, fin) de lo que corre la orden de `words[k]`: ella misma, `git grep`, o la de `xargs` y `find -exec`."""
    name, end = _self_name(words[k]), len(words)
    if name == "xargs":
        k += 1
        while k < end and (words[k].startswith("-") or words[k - 1] in _XARGS_VALUE or words[k] in "{}"):
            k += 1
        if k < end:
            yield k, _self_name(words[k]), end
    elif name == "find":
        for j in range(k + 1, end - 1):
            if words[j] in ("-exec", "-execdir", "-ok", "-okdir"):
                stop = next((n for n in range(j + 1, end) if words[n] in (";", "\\;", "+")), end)
                yield j + 1, _self_name(words[j + 1]), stop
    elif name == "git":
        k += 1
        while k < end and words[k].startswith("-"):
            k += 2 if words[k] in _GIT_GLOBAL_WITH_ARG else 1
        if k < end and words[k] == "grep":
            yield k, "git grep", end
    else:
        yield k, name, end


_MAX_BLANKED = 200  # sentencias: con más no se tapa nada


def _blank_patterns(cmd: str, posix: bool) -> str:
    """La orden sin los patrones de búsqueda ni los guiones de `sed`, `awk` y `jq`, que no son ficheros; intacta ante la
    duda. Uno que lleva una sustitución, o que abre ficheros, se queda."""
    scan = _scan_shell(cmd, posix)
    if scan is None or len(scan[0]) > _MAX_BLANKED:
        return cmd
    spans: list[tuple[int, int]] = []
    for st in scan[0]:
        for start, end in _members(cmd, st):
            raw, _ = _member_words(cmd, start, end, posix)
            if len(raw) > 2_000:
                return cmd
            words = [_unquote(w.group(0)) if posix else w.group(0).replace("'", "").replace('"', "") for w in raw]
            for k in _self_command_positions(words):
                for at, name, stop in _commands_run(words, k):
                    split = _split_ps_search if name in _PS_SEARCH else None
                    if split is None and name not in _TEXT_ARGS:
                        continue
                    args = words[at + 1: stop]
                    for t in (split(args) if split else _split_text_args(name, args))[0]:
                        text = raw[at + 1 + t].group(0)
                        reads = name not in ("rg", "git grep") and not name.endswith("grep") and _SCRIPT_READS.search(args[t])
                        if "$(" not in text and "`" not in text and not (reads and not split):
                            spans.append((start + raw[at + 1 + t].start(), start + raw[at + 1 + t].end()))
    for a, b in sorted(set(spans), reverse=True):
        cmd = cmd[:a] + "''" + cmd[b:]
    return cmd


def _ordinary_env_name(pattern: str) -> bool:
    """¿Solo puede casar con variables sin secretos? Cada alternativa es un nombre literal que no lo parece, y que no está
    dentro del de ninguna que sí, conocida o de este equipo."""
    names = [alt.lstrip("^(").rstrip("=$)") for alt in re.split(r"\\?\|", pattern)]
    if not all(re.fullmatch(r"[A-Za-z_]\w{2,}", n) and not _SECRET_ENV_NAME.search(n) for n in names):
        return False
    secret = [v.lower() for v in (*_TOKEN_SERVICE, *os.environ) if _SECRET_ENV_NAME.search(v) and v not in ("PWD", "OLDPWD")]
    return not any(n.lower() in v for n in names for v in secret)


class _CredentialScan(_ShellWalk):
    """Busca en una orden lo que abre un fichero de credenciales (si `rules` no es None) y lo que vuelca el entorno."""

    HINT = re.compile("")
    ANY_SHELL_RUNS_BODIES = False  # lo que se escribe en un guion es texto: el límite está en el README
    TEXT_COMMANDS = _SELF_TEXT_COMMANDS | _PS_SEARCH | frozenset(_TEXT_ARGS) | frozenset(_INLINE_CODE) | frozenset({
        "git", "gh", "claude", "set-content", "add-content", "out-file"})

    def __init__(self, rules: SecretRules | None, *, wildcard: bool = False) -> None:
        super().__init__(None)
        self.rules, self.wildcard = rules, wildcard
        self.in_shell = True  # ¿lo que se lee lo corre un shell, o es un texto entre comillas que quizá no es una orden?

    def _change_dir(self, words: list[str], k: int, name: str, posix: bool) -> None:
        pass

    def _secret(self, word: str) -> str | None:
        for value in self._expand(word) or (word,):
            hit = _match_secret_target(value, self.rules or ()) or (_match_wildcard_secret(value) if self.wildcard else None)
            if hit:
                return hit
        return None

    def _statement(self, words: list[str], before: list[list[str]], posix: bool, depth: int) -> str | None:
        if any(w.lower().startswith("$env:*") for w in words):
            return f"{_ENV_DUMP_REASON} ($env:*)"
        if any(_PROC_ENVIRON.match(w.lstrip("<")) for w in words) and words[0] not in _SELF_TEXT_COMMANDS:
            return f"{_ENV_DUMP_REASON} (/proc)"
        # Un paréntesis que queda aquí es de un texto: los de la orden ya son otra sentencia.
        starts = _self_command_positions(words, _SELF_WRAPPERS - ({"env", "("} if posix else {"env"}))
        for k in starts if self.in_shell else ():
            label = self._env_dump(words, k)
            if label and not self._filtered():
                return f"{_ENV_DUMP_REASON} ({label})"
        outer = self.in_shell
        self.in_shell = any(_self_name(words[k]) in _SELF_SHELLS | {"iex", "invoke-expression", "eval"}
                            for k in _self_command_positions(words, _SELF_WRAPPERS - {"eval"}))
        hit = super()._statement(words, before, posix, depth)
        self.in_shell = outer
        return hit

    def _args(self, words: list[str], k: int) -> list[str]:
        """Los argumentos de la orden de `words[k]`, sin redirecciones ni lo que va tras un cierre o un comentario."""
        out: list[str] = []
        i = k + 1
        while i < len(words) and words[i] not in (")", "}", "`") and not words[i].startswith("#"):
            if _SHELL_REDIR_TOKEN.match(words[i]):
                i += _SHELL_REDIR_BARE.fullmatch(words[i]) is not None
            else:
                out.append(words[i])
            i += 1
        self._spend(len(out))
        return out

    # --- el entorno ---

    def _env_dump(self, words: list[str], k: int) -> str | None:
        name = _self_name(words[k])
        if "]::getenvironmentvariables" in "".join(words[k: k + 3]).lower() and words[k][:1] in "[$":
            return "GetEnvironmentVariables"
        if name in _SELF_LISTERS | _SELF_ITEM_GETTERS:
            return "env:" if any(_ENV_PS_DRIVE.match(w) for w in self._args(words, k)) else None
        if name in ("set", "printenv", "env", "export", "declare", "typeset"):
            return self._shell_env_dump(name, self._args(words, k))
        if name in ("jq", "gojq"):
            args = self._args(words, k)
            return "jq env" if any(_JQ_DUMP.search(args[t]) for t in _split_text_args(name, args)[0]) else None
        code = _inline_code(name, words[k + 1:]) if name in _INLINE_CODE or _SELF_PYTHON.match(name) else None
        if code is None:
            return None
        self._spend(len(code) // 40)
        if _SELF_PYTHON.match(name):
            loop = _PY_DUMP_LOOP.search(code) if _PY_PRINTS.search(code) else None
            return "os.environ" if _PY_DUMP.search(code) or (loop and not _picks_names(code[loop.end():])) else None
        found = _NODE_DUMP.search(code)
        return "process.env" if found and not _picks_names(code[found.end():]) else None

    def _shell_env_dump(self, name: str, args: list[str]) -> str | None:
        if name in ("set", "printenv"):
            return None if any(not a.startswith("-") for a in args) or (name == "set" and args) else name
        if name != "env":
            return name if all(re.fullmatch(r"-[pxg]+", a) for a in args) else None
        i = 0
        while i < len(args):
            if args[i] in ("-i", "-", "--ignore-environment") or args[i].startswith(("-S", "--split-string")):
                return None
            if not args[i].startswith("-") and not _ASSIGNMENT.match(args[i]):
                return None  # corre esa orden
            i += 1 + (args[i] in ("-u", "--unset", "-C", "--chdir"))
        return name

    def _filtered(self) -> bool:
        """¿Lo que sigue en la tubería deja solo variables corrientes, o solo los nombres?"""
        for words in self.members[self.at + 1:]:
            self._spend(len(words))
            k = next(iter(_self_command_positions(words)), None)
            if k is None:
                return False
            name, args = _self_name(words[k]), self._args(words, k)
            if _keeps_names(name, args):
                return True
            if (name == "sort" and all(a.startswith("-") for a in args)) or name in ("?", "where", "where-object"):
                continue
            if name not in _PS_SEARCH and _TEXT_ARGS.get(name) not in (_GREP_ARGS, _RG_ARGS):
                return False
            texts, files, options = (_split_ps_search if name in _PS_SEARCH else lambda a: _split_text_args(name, a))(args)
            plain = all(re.fullmatch(r"-[iEFPcnowqase]+|--(?:ignore-case|color\S*|count)|(?i:-simplematch|-casesensitive)",
                                     args[o]) for o in options)
            if texts and not files and plain and all(_ordinary_env_name(args[t]) for t in texts):
                return True
        return False

    # --- los ficheros ---

    def _visit(self, words: list[str], k: int, name: str, posix: bool) -> str | None:
        if self.rules is None:
            return None
        for at, run, stop in _commands_run(words, k):
            args = self._args(words[:stop], at)
            read = self._opened(run, args)
            if read and name in ("find", "xargs"):  # también abre lo que encuentran
                read += self._args(words[:at], k) if name == "find" else self._fed()
            for w in read or ():
                hit = self._secret(w)
                if hit:
                    return f"Blocked: this command opens a protected credential file ({hit}). Ask the person for what you need from it"
            code = _inline_code(run, words[at + 1: stop])
            if code and _CODE_OPENS.search(code):
                hit = _match_secret_target(code, self.rules)
                if hit:
                    return f"Blocked: this command opens a protected credential file ({hit}). Ask the person for what you need from it"
        return None

    def _opened(self, name: str, args: list[str]) -> list[str]:
        """Lo que esa orden abre para leerlo o copiarlo; nada si no es de las que leen."""
        if name in _TEXT_ARGS or name in _PS_SEARCH:
            texts, files, _ = _split_ps_search(args) if name in _PS_SEARCH else _split_text_args(name, args)
            scripts = [args[t] for t in texts] if _TEXT_ARGS.get(name) not in (None, _GREP_ARGS, _RG_ARGS) else []
            return [name, *(args[f] for f in files), *(x for x in scripts if _SCRIPT_READS.search(x))]
        if name in ("perl", "ruby") and _inline_code(name, args) is not None:
            return [name, *args[next(i for i, a in enumerate(args) if a[-1:] in _INLINE_CODE[name] and a[0] == "-") + 2:]]
        if name not in _READERS:
            return []
        out, i = [name], 0
        while i < len(args):
            if args[i].startswith(("--exclude", "--ignore", "-x!", "-xr!")):  # lo que deja fuera
                i += "=" not in args[i] and "!" not in args[i]
            elif args[i] == "-x" and name in ("zip", "7z"):
                while i + 1 < len(args) and not args[i + 1].startswith("-"):
                    i += 1
            else:
                out.append(args[i])
            i += 1
        return out

    def _fed(self) -> list[str]:
        """Lo que nombran los miembros anteriores de la tubería, sin sus patrones de búsqueda."""
        out: list[str] = []
        for words in self.members[:self.at]:
            k = next(iter(_self_command_positions(words)), None)
            if k is not None:
                name, args = _self_name(words[k]), self._args(words, k)
                out += [args[f] for f in _split_text_args(name, args)[1]] if name in _TEXT_ARGS else args
        return out


def _inline_code(name: str, args: list[str]) -> str | None:
    """El código de un `python -c`, `node -e` o parecido; None si no lleva."""
    letters = "c" if _SELF_PYTHON.match(name) else _INLINE_CODE.get(name)
    if letters is None:
        return None
    for i, w in enumerate(args):
        if w in ("--eval", "--print") or re.fullmatch(rf"-[A-Za-z0-9.]*[{letters}]", w):
            return " ".join(args[i + 1:])
        if not w.startswith("-") and (i == 0 or args[i - 1] not in _PY_OPTS_WITH_ARG):
            return None  # un guion del disco: lo que sigue son sus argumentos
    return None


def _keeps_names(name: str, args: list[str]) -> bool:
    """¿Esa orden deja solo el nombre de cada variable? `cut -d= -f1`, `sed 's/=.*//'`, `awk -F= '{print $1}'`, `select Name`."""
    text = " ".join(args)
    if name == "cut":
        return re.fullmatch(r"-d ?= -f ?1|-f ?1 -d ?=", text) is not None
    if name == "sed":
        return re.fullmatch(r"(?:-[Er] )?s([/|,#])=\.\*\1[^&\\]*\1g?", text) is not None
    if name in ("awk", "gawk", "mawk"):
        return re.fullmatch(r"-F ?= \{ ?print \$1 ?;?\}", text) is not None
    if name in ("select", "select-object", "%", "foreach", "foreach-object"):
        return re.fullmatch(r"(?i)(?:-(?:expand|expandproperty|property|membername) )?(?:name|key)|\{ \$_\.(?:name|key)(?: \})?", text) is not None
    return False


def _picks_names(rest: str) -> bool:
    """¿El código que sigue a `os.environ.items()` se queda solo con variables corrientes?"""
    cond = re.search(r"\bif\b|\bfilter\b", rest)
    literals = re.findall(r"['\"]([^'\"]{3,})['\"]", rest[cond.end():]) if cond else []
    return bool(literals) and all(_ordinary_env_name(x) for x in literals)


# --- un token hacia su propio servicio ---

_CURL_SWITCHES = frozenset("sSfLiIGN#gJO046")
_CURL_VALUES = frozenset("XHdFowmAeubTDrC")
_CURL_LONG = {
    **dict.fromkeys(("silent", "show-error", "fail", "fail-with-body", "location", "include", "head", "get", "compressed",
                     "no-progress-meter", "progress-bar", "no-buffer", "globoff", "http1.1", "http2", "tlsv1.2", "create-dirs",
                     "retry-connrefused", "retry-all-errors", "remote-name", "remote-header-name"), False),
    **dict.fromkeys(("request", "header", "data", "data-raw", "data-binary", "data-urlencode", "json", "form", "form-string",
                     "output", "write-out", "max-time", "connect-timeout", "retry", "retry-delay", "retry-max-time",
                     "user-agent", "referer", "user", "cookie", "upload-file", "dump-header", "range", "oauth2-bearer", "url"),
                    True),
}
_WGET_LONG = {
    **dict.fromkeys(("quiet", "no-verbose", "content-on-error"), False),
    **dict.fromkeys(("header", "method", "body-data", "post-data", "output-document", "timeout", "tries", "user-agent",
                     "max-redirect"), True),
}
_IRM_PARAMS = {
    **dict.fromkeys(("usebasicparsing", "skiphttperrorcheck"), False),
    **dict.fromkeys(("uri", "headers", "method", "body", "contenttype", "outfile", "timeoutsec", "useragent",
                     "maximumredirection", "erroraction"), True),
}
_IRM_NAMES = frozenset({"irm", "iwr", "invoke-restmethod", "invoke-webrequest"})
_NET_NAMES = _IRM_NAMES | {"curl", "wget"}
_PS_HASHTABLE = re.compile(r"@\{[^{}]*\}")
# `X=$( … )`, X=` … ` y la lista `X=( … )`; en PowerShell, `$x = … ( … )`.
_HOLDS_GROUP = re.compile(r"(?<!\w)([A-Za-z_]\w*+)\+?=(?:[^\s;&|$()`]{0,80}(?:\$\(([^()]*)\)|`([^`]*)`)|\(([^()]*)\))")
_HOLDS_PS_GROUP = re.compile(r"\$((?:env:)?\w++)\s*=[^;\r\n]{0,200}?\(([^()]*)\)", re.IGNORECASE)


def _sends_token_away(cmd: str, posix: bool) -> bool:
    """¿Una variable con un token conocido llega a un cliente de red que no habla solo con su servicio, por https y sin que
    una redirección se la lleve a otro sitio? Cuenta también si llega por otra variable o por una tubería."""
    client = _NET_CLIENT.search(cmd)
    if client is None or not _TOKEN_REF.search(cmd):
        return False
    named = len(_TOKEN_REF.findall(cmd[client.end():]))
    if not posix:  # un `;` dentro de `@{…}` no separa órdenes
        cmd = _PS_HASHTABLE.sub(lambda m: re.sub(r"[;\r\n]", " ", m.group(0)), cmd)
    walk = _TokenScan(None)
    try:
        walk.scan(cmd, posix)
    except _TooComplex:
        return True
    return walk.leaks or walk.approved != named  # tras un cliente, cada token tiene que ser de una petición aprobada


def _token_refs(text: str) -> list[re.Match[str]]:
    """Las variables de `text` que ponen ahí su token: `$GITHUB_TOKEN_FILE` es otra, y `${GITHUB_TOKEN:+x}` solo dice si está."""
    return [m for m in _TOKEN_REF.finditer(text)
            if m.group(0).endswith(("}", "%")) or not re.match(r"\w|:?\+", text[m.end(): m.end() + 2])]


class _TokenScan(_ShellWalk):
    """Mira cada petición con un token: las que van a su propio servicio suman sus variables en `approved`; las demás ponen
    `leaks`. Una opción que no se conoce podría mandarlo a otra parte (`--proxy`, `--resolve`, `-K`) o imprimirlo (`-v`): no
    se aprueba. En `held`, lo que se sabe que tuvo un token alguna vez; no se quita al reasignar."""

    HINT = re.compile(r"(?i)curl|wget|irm|iwr|invoke-")
    TEXT_COMMANDS = _SELF_TEXT_COMMANDS | _IRM_NAMES | frozenset({"curl", "wget", "git", "gh"})

    def __init__(self, base: Any) -> None:
        super().__init__(base)
        self.approved = 0
        self.leaks = False
        self.held: dict[str, list[list[str]]] = {}
        self.groups: list[tuple[str, str]] = []  # `X=$( … )` y `X=( … )`, que el recorrido ve como otra sentencia

    def scan(self, text: str, posix: bool, depth: int = 0) -> str | None:
        for m in (_HOLDS_GROUP if posix else _HOLDS_PS_GROUP).finditer(text):
            self.groups.append((m.group(1), next(g for g in m.groups()[1:] if g is not None)))
        return super().scan(text, posix, depth)

    def _change_dir(self, words: list[str], k: int, name: str, posix: bool) -> None:
        pass

    def _assign(self, words: list[str]) -> None:
        super()._assign(words)
        if len(words) > 2 and words[0] in ("for", "foreach"):
            for w in words[3:]:
                self._hold(words[1], [w])
        for i, w in enumerate(words):
            if self.posix:
                found = _DELETE_SET.match(w)
                if found:
                    self._hold(found.group(1), [found.group(3)])
            elif w.startswith("$") and (words[i + 1: i + 2] in (["="], ["+="]) or _DELETE_PS_SET.match(w)):
                found = _DELETE_PS_SET.match(w)
                self._hold(found.group(1) if found else w.split("[")[0].split(".")[0],
                           [found.group(3), *words[i + 1:]] if found else words[i + 2:])
                break

    def _hold(self, name: str, words: list[str]) -> None:
        """Anota que `name` tiene ahora `words`, si llevan un token."""
        self._spend(len(words))
        for value in self._fill(words) if any(map(self._carries, words)) else ():
            known = self.held.setdefault(self._key(name), [])
            if value not in known:
                known.append([_TOKEN_REF.sub(lambda m: "${env:%s}" % (m.group(1) or m.group(2)), v) for v in value])
            if len(known) > self.MAX_VALUES:
                raise _TooComplex

    def _carries(self, word: str) -> bool:
        return bool(_token_refs(word)) or any(self._key(m.group(0)) in self.held for m in _DELETE_VAR_REF.finditer(word))

    def _fill(self, words: list[str]) -> list[list[str]]:
        """Las palabras con lo que tiene cada variable de `held`, una lista por combinación."""
        out: list[list[str]] = [[]]
        for w in words:
            options = self._options(w)
            if len(options) == 1:
                for filled in out:
                    filled += options[0]
                continue
            if len(options) * len(out) > self.MAX_VALUES:
                raise _TooComplex
            self._spend(sum(map(len, out)))
            out = [[*filled, *new] for filled in out for new in options]
        return out

    def _options(self, word: str) -> list[list[str]]:
        """Lo que puede ser `word`: una variable sola vale por todas las palabras que guarda (`"${H[@]}"`)."""
        whole = re.fullmatch(r"(?i)\$\{?((?:env:)?\w+)(?:\[[@*]\])?\}?", word)
        refs = [whole.group(1)] if whole else [m.group(0) for m in _DELETE_VAR_REF.finditer(word)]
        options = [[word]]
        for ref in dict.fromkeys(r for r in refs if self._key(r) in self.held):
            values = self.held[self._key(ref)]
            if whole:
                return values
            options = [[text.replace(ref, " ".join(v))] for [text] in options for v in values]
            if len(options) > self.MAX_VALUES:
                raise _TooComplex
        return options

    def _visit(self, words: list[str], k: int, name: str, posix: bool) -> str | None:
        if name == "xargs":
            k = next((i for i in range(k + 1, len(words)) if _self_name(words[i]) in _NET_NAMES), k)
            name = _self_name(words[k])
        parse = {"curl": _curl_parts, "wget": _wget_parts}.get(name) or (_irm_parts if name in _IRM_NAMES else None)
        if parse is None:
            return None
        self._spend(len(self.groups))
        for var, inner in self.groups:
            if self._carries(inner):
                self._hold(var, _self_words(inner))
        for member in self.members[:self.at]:  # lo que imprime otra petición es su respuesta
            self._spend(len(member))
            if not any(_self_name(member[i]) in _NET_NAMES for i in _self_command_positions(member)) and any(map(self._carries, member)):
                self.leaks = True
        args: list[str] = []
        i = k + 1
        while i < len(words) and (not posix or words[i] not in (")", "}")):
            if _SHELL_REDIR_TOKEN.match(words[i]):
                i += _SHELL_REDIR_BARE.fullmatch(words[i]) is not None
            else:
                args.append(words[i])
            i += 1
        self._spend(len(args))
        if not any(map(self._carries, args)):
            return None
        if all(_to_own_service(parse(full), full) for full in self._fill(args)):
            self.approved += sum(len(_TOKEN_REF.findall(w)) for w in args)
        else:
            self.leaks = True
        return None


def _to_own_service(parts: tuple[list[str], bool] | None, args: list[str]) -> bool:
    if parts is None:
        return False
    urls, safe_on_redirect = parts
    refs = [m for w in args for m in _TOKEN_REF.finditer(w)]
    hosts = {_TOKEN_SERVICE[(m.group(1) or m.group(2)).upper()] for m in refs}
    host = next(iter(hosts))
    return bool(len(hosts) == 1 and host and len(urls) == 1 and safe_on_redirect
                and all(not m.string[m.end():][:1].isidentifier() for m in refs if not m.group(0).endswith(("}", "%")))
                and re.fullmatch(rf"(?i)https://{re.escape(host)}(?::443)?(?:[/?][^\\\s]*)?", urls[0]))


def _only_in_authorization(carriers: list[tuple[str, str]]) -> bool:
    """¿El token va solo donde el cliente lo quita al seguir una redirección a otro sitio?"""
    return all(opt in ("u", "user", "oauth2-bearer") or (opt in ("H", "header") and re.match(r"(?i)\s*authorization\s*:", value))
               for opt, value in carriers if _TOKEN_REF.search(value))


def _option_values(args: list[str], switches: frozenset[str], values: frozenset[str],
                   long: dict[str, bool]) -> tuple[list[str], list[tuple[str, str]]] | None:
    """(posicionales, [(opción, valor)]) de un `curl` o un `wget`; None si alguna opción no se conoce."""
    positional: list[str] = []
    found: list[tuple[str, str]] = []
    i = 0
    while i < len(args):
        w = args[i]
        i += 1
        if not w.startswith("-") or w == "-":
            positional.append(w)
        elif w.startswith("--"):
            opt, attached, value = w[2:].partition("=")
            if opt not in long:
                return None
            if long[opt] and not attached:
                value, i = args[i] if i < len(args) else "", i + 1
            found.append((opt, value))
        else:
            for j, ch in enumerate(w[1:], 1):
                if ch in values:
                    value = w[j + 1:]
                    if not value:
                        value, i = args[i] if i < len(args) else "", i + 1
                    found.append((ch, value))
                    break
                if ch not in switches:
                    return None
                found.append((ch, ""))
    return positional, found


def _curl_parts(args: list[str]) -> tuple[list[str], bool] | None:
    parsed = _option_values(args, _CURL_SWITCHES, _CURL_VALUES, _CURL_LONG)
    if parsed is None:
        return None
    urls, found = parsed
    follows = any(opt in ("L", "location") for opt, _ in found)
    urls = urls + [value for opt, value in found if opt == "url"]
    in_url = any(_TOKEN_REF.search(u) for u in urls)
    return urls, not follows or (not in_url and _only_in_authorization(found))


def _wget_parts(args: list[str]) -> tuple[list[str], bool] | None:
    """`wget` manda las cabeceras también a donde lo redirijan."""
    parsed = _option_values(args, frozenset("qS"), frozenset("OTtU"), _WGET_LONG)
    return None if parsed is None else (parsed[0], ("max-redirect", "0") in parsed[1])


def _irm_parts(args: list[str]) -> tuple[list[str], bool] | None:
    """`Invoke-RestMethod` e `Invoke-WebRequest` quitan `Authorization` al seguir una redirección, y solo esa cabecera."""
    if args.count("{") != args.count("}"):
        return None
    urls: list[str] = []
    safe, no_redirect, i = True, False, 0
    while i < len(args):
        w = args[i]
        i += 1
        if w.startswith("-"):
            param = w[1:].lower()
            if param not in _IRM_PARAMS:
                return None
            if not _IRM_PARAMS[param]:
                continue
            end = args.index("}", i) + 1 if args[i: i + 2] == ["@", "{"] else i + 1
            value = args[i:end]
            i = end
            if param == "uri":
                urls += value
            no_redirect = no_redirect or (param == "maximumredirection" and value == ["0"])
            for j, v in enumerate(value):
                header = v if "=" in v.partition("$")[0] else "".join(value[max(0, j - 2): j])
                if _TOKEN_REF.search(v) and not (param == "headers" and re.match(r"(?i)authorization\s*=", header)):
                    safe = False
        else:
            urls.append(w)
    if any(_TOKEN_REF.search(u) for u in urls):
        safe = False
    return urls, safe or no_redirect


# U21 / F1(b): hasta que exista la captura de turnos del dueño (SPEC G11, «Cómo se valida un
# nonce») y pase su SIM `owner_turn_interactive`, ningún nonce abre esta puerta. La verificación de
# las cuatro condiciones de G11 NO se escribe todavía; el almacén `ConfirmTokenStore` ya no se consulta.
NONCES_ACCEPTED = False


def make_confirm_guard(
    state_root: Path | None = None,
    *,
    compiled_permissions_path: Path | None = None,
) -> Callable[[HarnessEvent], GuardDecision]:
    """Puerta de acciones irreversibles: deniega siempre mientras `NONCES_ACCEPTED` sea False."""

    def _guard(event: HarnessEvent) -> GuardDecision:
        if state_root is None or event.tool_name not in _SHELL_TOOLS:
            return GuardDecision("confirm_guard", DecisionKind.ALLOW)
        cmd = _mask_inert_text(str(event.tool_input.get("command") or ""), event.tool_name)
        action = _match_irreversible_command(cmd, event.cwd, event.tool_name)
        if not action:
            return GuardDecision("confirm_guard", DecisionKind.ALLOW)

        if compiled_permissions_path is not None and compiled_permissions_path.is_file():
            try:
                perms = json.loads(compiled_permissions_path.read_text(encoding="utf-8"))
                cfg = perms.get("perm.irreversible") or {}
                if cfg and not cfg.get("require_confirm_nonce", True):
                    return GuardDecision("confirm_guard", DecisionKind.ALLOW)
            except Exception:  # noqa: BLE001
                pass

        if action == "too_complex":
            return GuardDecision("confirm_guard", DecisionKind.DENY,
                                 "The command is too long or tangled to check what it deletes: split it into several")

        if action == "git_too_slow":
            return GuardDecision("confirm_guard", DecisionKind.DENY,
                                 f"git did not answer in {DELETE_CHECK_S:.0f} s, so it is not known whether what this deletes "
                                 "can be recovered. Delete in smaller steps, or do it from your own terminal")

        # Con NONCES_ACCEPTED en False no se mira ningún nonce (ni en tool_input ni en el entorno).
        return GuardDecision(
            "confirm_guard",
            DecisionKind.DENY,
            f"Blocked: this action cannot be undone ({action}), and no approval given here counts yet. The person can do "
            "it from their own terminal.",
        )

    return _guard


_IO_ARG_KEYS: frozenset[str] = frozenset(
    {
        "path",
        "file_path",
        "filepath",
        "notebook_path",
        "command",
        "commandline",
        "cmd",
        "script",
        "scriptpath",
        "uri",
        "url",
    }
)
_IO_ARG_KEYS_EXT: frozenset[str] = _IO_ARG_KEYS | {"target", "source", "src", "dest", "file", "filename"}
_CMD_ARG_KEYS: frozenset[str] = frozenset({"command", "commandline", "cmd"})
# `multiprocessing` y `_winapi` lanzan procesos por otra puerta (SÍ de Antigravity, ronda 11).
_WORKFLOW_FORBIDDEN_MODULES: frozenset[str] = frozenset(
    {"subprocess", "shutil", "ctypes", "pty", "importlib", "runpy", "multiprocessing", "_winapi"}
)
_WORKFLOW_OS_MODULES: frozenset[str] = frozenset({"os", "nt", "posix"})
_WORKFLOW_OS_FORBIDDEN_ATTRS: frozenset[str] = frozenset(
    {
        "system",
        "popen",
        "remove",
        "unlink",
        "rmdir",
        "removedirs",
        "rename",
        "renames",
        "replace",
        "kill",
        "startfile",
        "chmod",
        "chown",
        "truncate",
        # Cierre N4b (ronda 11): leer o tocar el entorno es el volcado que P4 ya niega en shell.
        "environ",
        "environb",
        "getenv",
        "getenvb",
        "putenv",
        "unsetenv",
    }
)
# `posix_spawn*` y `fork*` lanzan procesos igual que `spawn*`/`exec*` (cierre N4b, ronda 11).
_WORKFLOW_OS_FORBIDDEN_PREFIXES: tuple[str, ...] = ("spawn", "exec", "posix_spawn", "fork")
_WORKFLOW_ASYNCIO_SUBPROCESS: frozenset[str] = frozenset({"create_subprocess_exec", "create_subprocess_shell"})
_WORKFLOW_FORBIDDEN_CALLS: frozenset[str] = frozenset(
    {"__import__", "exec", "eval", "compile", "getattr", "globals", "vars"}
) | _WORKFLOW_ASYNCIO_SUBPROCESS
# La regex de respaldo (Script que no parsea) se genera de las mismas constantes que el AST, para que no se separen.
_OS_FORBIDDEN_ALT = "|".join(
    [*sorted(_WORKFLOW_OS_FORBIDDEN_ATTRS), *(rf"{prefix}\w*" for prefix in _WORKFLOW_OS_FORBIDDEN_PREFIXES)]
)
_WORKFLOW_EXEC_FALLBACK_RE = re.compile(
    r"\b(?:" + "|".join(sorted(_WORKFLOW_FORBIDDEN_MODULES)) + r"|__builtins__)\b"
    r"|\b(?:os|nt|posix)\s*\.\s*(?:" + _OS_FORBIDDEN_ALT + r")\b"
    r"|\bsys\s*\.\s*modules\b"
    r"|\b(?:" + "|".join(sorted(_WORKFLOW_FORBIDDEN_CALLS)) + r")\s*\("
    r"|" + _first_then(r"\bfrom\s+(?:os|nt|posix)\s+import\s++", r"\n", r"(?:\*|\b(?:" + _OS_FORBIDDEN_ALT + r")\b)")
    + r"|" + _first_then(r"\bfrom\s+asyncio\s+import\s++", r"\n",
                        r"\b(?:" + "|".join(sorted(_WORKFLOW_ASYNCIO_SUBPROCESS)) + r")\b")
)


# Todo lo prohibido nombra alguna de estas: sin ninguna, no hace falta analizar el Script.
_WORKFLOW_EXEC_HINT = re.compile("|".join(sorted(
    _WORKFLOW_FORBIDDEN_MODULES | _WORKFLOW_OS_MODULES | _WORKFLOW_FORBIDDEN_CALLS | {"sys", "asyncio", "__builtins__"})))


def _is_forbidden_os_attr(attr: str) -> bool:
    return attr in _WORKFLOW_OS_FORBIDDEN_ATTRS or attr.startswith(_WORKFLOW_OS_FORBIDDEN_PREFIXES)


_IO_KEY_PARTS: tuple[str, ...] = ("path", "file", "uri", "url", "source", "location", "target", "dest")


def _is_io_key(key: str) -> bool:
    return key in _IO_ARG_KEYS_EXT or any(part in key for part in _IO_KEY_PARTS)


def _iter_io_entries(obj: object, parent_key: str = "") -> Iterable[tuple[str, str]]:
    """Recorre la entrada y devuelve (clave, valor) de cada cadena que es una ruta o un comando.

    Una lista hereda la clave que la contiene: `paths: ["a", "~/.ssh/..."]` se mira entera (ronda 7)."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).lower()
            if isinstance(v, str):
                if _is_io_key(kl) and v.strip():
                    yield kl, v
            elif isinstance(v, (dict, list)):
                yield from _iter_io_entries(v, kl)
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, str):
                if parent_key and _is_io_key(parent_key) and item.strip():
                    yield parent_key, item
            elif isinstance(item, (dict, list)):
                yield from _iter_io_entries(item, parent_key)


def _check_workflow_script_exec(script: str) -> str | None:
    if script.isascii() and not _WORKFLOW_EXEC_HINT.search(script):  # con otras letras, `ｏｓ` también es `os`
        return None
    try:
        tree = ast.parse(script)
    except SyntaxError:
        m = _WORKFLOW_EXEC_FALLBACK_RE.search(script)
        return m.group(0)[max(m.group(0).rfind("from"), 0):].strip() if m else None
    os_aliases: set[str] = set(_WORKFLOW_OS_MODULES)
    sys_aliases: set[str] = {"sys"}
    nodes = list(ast.walk(tree))
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.name or ""
                top = name.split(".", 1)[0]
                if top in _WORKFLOW_FORBIDDEN_MODULES:
                    return top
                if name == "sys.modules":
                    return "sys.modules"
                if name in _WORKFLOW_OS_MODULES:
                    os_aliases.add(alias.asname or top)
                elif name == "sys":
                    sys_aliases.add(alias.asname or "sys")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            top = mod.split(".", 1)[0]
            if top in _WORKFLOW_FORBIDDEN_MODULES:
                return top
            if mod in _WORKFLOW_OS_MODULES:
                for alias in node.names:
                    if alias.name == "*":
                        return "os.*"
                    if _is_forbidden_os_attr(alias.name):
                        return f"os.{alias.name}"
            elif mod == "sys":
                for alias in node.names:
                    if alias.name in ("modules", "*"):
                        return "sys.modules"
            elif top == "asyncio":
                for alias in node.names:
                    if alias.name in _WORKFLOW_ASYNCIO_SUBPROCESS or alias.name == "*":
                        return f"asyncio.{alias.name}"
    for node in nodes:
        if isinstance(node, ast.Name) and node.id == "__builtins__":
            return "__builtins__"
        if isinstance(node, ast.Attribute):
            if node.attr == "__builtins__":
                return "__builtins__"
            if isinstance(node.value, ast.Name):
                if node.value.id in os_aliases and _is_forbidden_os_attr(node.attr):
                    return f"os.{node.attr}"
                if node.value.id in sys_aliases and node.attr == "modules":
                    return "sys.modules"
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in _WORKFLOW_FORBIDDEN_CALLS:
                return node.func.id
            if isinstance(node.func, ast.Attribute) and node.func.attr in _WORKFLOW_FORBIDDEN_CALLS:
                return node.func.attr
    return None


def make_tool_boundary_guard(extra: Iterable[tuple[str, str]] = ()) -> Callable[[HarnessEvent], GuardDecision]:
    """`tool_boundary_guard` con los ficheros protegidos que añade la capa."""
    rules: SecretRules = tuple((label, re.compile(pattern)) for label, pattern in extra)
    return lambda event: tool_boundary_guard(event, rules)


def tool_boundary_guard(event: HarnessEvent, extra: SecretRules = ()) -> GuardDecision:
    """SIM-021: vigila `run_workflow`, llamadas `mcp__*`/mapeadas sin verbo y herramientas no mapeadas."""
    if event.event_type is not EventType.PRE_TOOL:
        return GuardDecision("tool_boundary_guard", DecisionKind.ALLOW)
    ti = event.tool_input or {}

    if event.tool_name == "run_workflow":
        for key in ("file_path", "cwd"):
            val = str(ti.get(key) or "")
            hit = _match_secret_target(val, extra) if val else None
            if hit:
                return GuardDecision(
                    "tool_boundary_guard",
                    DecisionKind.DENY,
                    f"run_workflow blocked: protected path ({hit})",
                )
        script = str(ti.get("script") or "")
        if script:
            inline_hits = scan_inline_secrets(script)
            if inline_hits:
                return GuardDecision(
                    "tool_boundary_guard",
                    DecisionKind.DENY,
                    f"run_workflow blocked: there is a credential in its Script ({', '.join(inline_hits)}). Take it out of the text",
                )
            if _accesses_files(script):
                sec_hit = _match_secret_target(script, extra) or _match_wildcard_secret(script)
                if sec_hit:
                    return GuardDecision(
                        "tool_boundary_guard",
                        DecisionKind.DENY,
                        f"run_workflow blocked: its Script opens a protected credential file ({sec_hit})",
                    )
            exec_hit = _check_workflow_script_exec(script)
            if exec_hit:
                return GuardDecision(
                    "tool_boundary_guard",
                    DecisionKind.DENY,
                    f"run_workflow blocked: Script cannot use `{exec_hit}`. Use `run_command` (`call_tool`), so the "
                    "guards can check the command.",
                )
        return GuardDecision("tool_boundary_guard", DecisionKind.ALLOW)

    if event.tool_name.startswith("mcp__") or (
        event.tool_mapped
        and event.tool_name
        and event.tool_name not in (_FILE_TOOLS | _READ_TOOLS | _SHELL_TOOLS | {"run_workflow"})
        and not event.tool_in_ui_allowlist
    ):
        for key_low, val in _iter_io_entries(ti):
            hit = _match_secret_target(val, extra)
            if hit:
                return GuardDecision(
                    "tool_boundary_guard",
                    DecisionKind.DENY,
                    f"{event.tool_name} blocked: it opens a protected credential file ({hit})",
                )
            if key_low in _CMD_ARG_KEYS:
                if _match_wildcard_secret(val) or _credential_reason(val, None, extra):
                    return GuardDecision(
                        "tool_boundary_guard",
                        DecisionKind.DENY,
                        f"{event.tool_name} blocked: its command opens a credential file or prints the environment",
                    )

    if (
        not event.tool_mapped
        and not event.tool_in_ui_allowlist
        and event.unmapped_policy == "deny_io_warn_other"
        and event.raw_tool_name
    ):
        io_keys = [str(k) for k in ti.keys() if str(k).lower() in _IO_ARG_KEYS]
        if io_keys:
            return GuardDecision(
                "tool_boundary_guard",
                DecisionKind.DENY,
                f"Blocked: this tool is not mapped and it takes paths or commands ({event.raw_tool_name}: "
                f"{', '.join(io_keys)}). "
                f"Map it in adapters/drivers/{getattr(event.runtime, 'value', event.runtime)}.json.",
            )
        return GuardDecision(
            "tool_boundary_guard",
            DecisionKind.WARN,
            f"This tool is not mapped ({event.raw_tool_name}). It takes no paths or commands, so it runs; add it to the driver.",
        )

    return GuardDecision("tool_boundary_guard", DecisionKind.ALLOW)


def secrets_scan_guard(event: HarnessEvent) -> GuardDecision:
    """Detecta credenciales inline en escrituras de código o pushes sin FP en echo/commits."""
    if event.tool_name in _FILE_TOOLS:
        hits = scan_inline_secrets("\n".join(_written_texts(event.tool_input)))
        if hits:
            return GuardDecision(
                "secrets_scan_guard",
                DecisionKind.DENY,
                f"Write blocked: the text contains a credential ({', '.join(hits)}). Read it from the environment or from "
                "a file outside the repository",
            )
        return GuardDecision("secrets_scan_guard", DecisionKind.ALLOW)

    if event.tool_name in _SHELL_TOOLS:
        cmd = str(event.tool_input.get("command") or "")
        if _PushScan.HINT.search(cmd):
            return _scan_pushes(_mask_inert_text(cmd, event.tool_name), event)
    return GuardDecision("secrets_scan_guard", DecisionKind.ALLOW)


class _PushScan(_DirWalk):
    """Los `git push` de una orden: en `pushes`, cada carpeta con las refs que se nombran desde ella; `unknown` si alguno
    corre en una carpeta que no se puede saber."""

    HINT = re.compile(r"(?i)push")
    # Lo que se le pasa a `ssh` o a un contenedor corre en otra máquina, con otras carpetas.
    TEXT_COMMANDS = _DELETE_TEXT_COMMANDS | frozenset({"ssh", "docker", "podman", "kubectl"})

    def __init__(self, cwd: str) -> None:
        super().__init__(cwd)
        self.pushes: dict[str, list[str]] = {}
        self.unknown = False

    def _visit(self, words: list[str], k: int, name: str, posix: bool) -> str | None:
        if name != "git":
            return None
        dirs, i = self.base, k + 1
        while i < len(words) and words[i].startswith("-"):
            self._spend(1)
            opt, has_value, value = words[i].partition("=")
            if words[i] in _GIT_GLOBAL_WITH_ARG and i + 1 < len(words):
                i, has_value, value = i + 1, "=", words[i + 1]
            if has_value and opt in ("-C", "--git-dir"):
                dirs = self._dirs(value, dirs)
            i += 1
        if i < len(words) and words[i].lower() == "push":
            args = _push_args(words[i + 1:])
            self._spend(len(args))
            revs = [r for w in args for r in self._expand(w) or (w,)]
            self.unknown = self.unknown or dirs is None
            for d in dirs or ():
                self.pushes.setdefault(d, []).extend(_push_revs(revs))
        return None


PUSH_SCAN_S = 15.0  # para todos los push de la orden; por debajo de `_hook_entry.BUDGET_S`, que negaría sin decir por qué


def _scan_pushes(cmd: str, event: HarnessEvent) -> GuardDecision:
    """Revisa cada `git push` de la orden, una vez por carpeta, con un solo tope de tiempo para todos."""
    posix = event.tool_name != "PowerShell"
    walk = _PushScan(event.cwd or "")

    def decide(kind: DecisionKind, reason: str = "") -> GuardDecision:
        return GuardDecision("secrets_scan_guard", kind, reason)

    try:
        walk.scan(_join_lines(cmd, posix), posix)
    except _TooComplex:
        return decide(DecisionKind.DENY,
                      "The command is too long or tangled to find its git push commands: split it into several")

    if walk.unknown:
        return decide(DecisionKind.DENY,
                      "The push could not be checked for secrets: it is not known in which folder it runs. Run `git push` "
                      "in a command of its own, from the repository")
    deadline = time.monotonic() + PUSH_SCAN_S
    result = decide(DecisionKind.ALLOW)
    for folder, revs in walk.pushes.items():
        extra = _drop_revs_same_as_head(folder, tuple(dict.fromkeys(revs)))
        res = scan_commits_to_push(Path(folder), extra, timeout_s=deadline - time.monotonic())
        if res.error:
            return decide(DecisionKind.DENY,
                          f"The push could not be checked for secrets, so it is blocked: {res.error}")
        if res.hits:
            return decide(DecisionKind.DENY,
                          f"Push blocked: there is a credential in what it sends ({', '.join(res.hits)}; "
                          f"{res.criterion}). Take it out of the commits and revoke it")
        if res.truncated and time.monotonic() >= deadline:
            return decide(DecisionKind.DENY,
                          f"The commits to push could not be checked for secrets in {PUSH_SCAN_S:.0f} s, so the push is "
                          "blocked. Push them in smaller parts, or push from your own terminal")
        if res.truncated:
            result = decide(
                DecisionKind.WARN,
                "The push was only partly checked for secrets: it is over the size limit, so only the start was read "
                f"({res.criterion}). Read `git log -p` in parts before you push",
            )
    return result


def _push_args(words: list[str]) -> list[str]:
    """Los argumentos del push, hasta un comentario o el cierre del bloque; `rama@{1}:x`, partida por las llaves, entera."""
    out: list[str] = []
    i = 0
    while i < len(words) and words[i] not in (")", "}") and not words[i].startswith("#"):
        if words[i] == "{" and out and out[-1].endswith(("@", "^")) and "}" in words[i:]:
            end = words.index("}", i)
            tail = words[end + 1] if end + 1 < len(words) and words[end + 1].startswith(":") else ""
            out[-1] += "".join(words[i:end + 1]) + tail
            i = end + 1 + bool(tail)
            continue
        out.append(words[i])
        i += 1
    return out


def _push_revs(args: list[str]) -> list[str]:
    """Las refs que sube un `git push` con estos argumentos, además de HEAD."""
    revs: list[str] = []
    positional = 0
    skip_next = False
    for tok in args:
        if skip_next:
            skip_next = False
            continue
        if _SHELL_REDIR_TOKEN.match(tok):  # `2>&1`, `>salida.txt`, `> salida.txt`: del shell, git no lo ve
            skip_next = _SHELL_REDIR_BARE.fullmatch(tok) is not None  # `>` suelto: el destino es el siguiente
            continue
        if tok.startswith("-"):
            if tok in ("--all", "--mirror", "--branches"):
                revs.append("--branches")
            if tok in ("--tags", "--follow-tags", "--mirror"):
                revs.append("--tags")
            continue
        positional += 1
        if positional == 1:
            continue  # B4: el primer posicional de `git push` es el repositorio (remoto o URL), no algo que se sube
        src = tok.lstrip("+").split(":", 1)[0]
        if src:
            revs.append(src)
    return revs


# B4 (2 dic): cada subproceso de git cuesta ~50 ms en Windows y `scan_commits_to_push` lanza un `rev-parse` por ref
# nombrada antes del `git log -p HEAD ...`. Una ref que resuelve a lo mismo que HEAD no añade commits: se quita sin
# preguntar a git leyendo `.git` del disco. Solo cuando es seguro: `HEAD`, o la rama a la que apunta HEAD y ninguna
# ref que `git rev-parse` mire antes (`$GIT_DIR/<n>`, `refs/<n>`, `refs/tags/<n>`) existe. Ante cualquier duda la
# ref se queda y git la resuelve como antes. Cifras en SIM-010.
_SHELL_REDIR_TOKEN = re.compile(r"^(?:\d*|&)[<>]")
_SHELL_REDIR_BARE = re.compile(r"(?:\d*|&)[<>]+")


def _drop_revs_same_as_head(base: str, revs: tuple[str, ...]) -> tuple[str, ...]:
    revs = tuple(r for r in revs if r != "HEAD")
    if not revs or not base:
        return revs
    try:
        dirs = git_dirs(base)
        if dirs is None:
            return revs
        gitdir, common = dirs
        head = (gitdir / "HEAD").read_text(encoding="utf-8", errors="replace").strip()
        if not head.startswith("ref: refs/heads/"):
            return revs  # HEAD suelta: ninguna rama es «la de HEAD»
        head_ref = head[len("ref: "):]
        packed = packed_refs(common)
        short = head_ref[len("refs/heads/"):]
        kept = []
        for r in revs:
            if r == head_ref or (r == short and not ref_shadowed(r, gitdir, common, packed)):
                continue
            kept.append(r)
        return tuple(kept)
    except (OSError, ValueError):
        return revs


# Perfiles de las guardas de la base (C12; la tabla con el porqué de cada una, en `knowledge/profiles.md`).
BOTH_PROFILES: tuple[str, ...] = ("general", "projects")
PROJECTS_ONLY: tuple[str, ...] = ("projects",)
# Lista cerrada de C12 y Q15: corren en cualquier perfil y no admiten marca. El fail-closed de plugins y la negativa
# por config rota también son siempre activos, pero viven en `hook_cli.py`, fuera del registro.
ALWAYS_ON_GUARDS: tuple[str, ...] = (
    "credentials_guard",  # secretos: rutas con credenciales
    "secrets_scan_guard",  # secretos: credenciales inline al escribir o subir
    "confirm_guard",  # comandos destructivos e irreversibles
    "permissions_guard",  # escritura fuera del área de trabajo
    "prefix_door_guard",  # autoprotección de hooks, adaptadores desplegados y config
    "harness_self_guard",  # autoprotección del paquete: install/uninstall piden a la persona; pip y code_root
)
_GUARD_PROFILES: dict[str, tuple[str, ...]] = {
    "heredoc_guard": BOTH_PROFILES,
    "evidence_guard": BOTH_PROFILES,
    "veto_guard": BOTH_PROFILES,
    "tests_integrity_guard": BOTH_PROFILES,
    "unfold_prompt_guard": PROJECTS_ONLY,
    "tool_boundary_guard": BOTH_PROFILES,
    "skill_coupling_guard": PROJECTS_ONLY,
    "memory_index_budget_guard": BOTH_PROFILES,
    "memory_quote_guard": BOTH_PROFILES,
    "placeholder_truncation_guard": BOTH_PROFILES,
    "package_install_guard": BOTH_PROFILES,
    "doom_loop_guard": BOTH_PROFILES,
}


def _marks(guard_id: str) -> dict:
    """`always_on=True` o `profiles=...` de una guarda de la base; una guarda sin entrada no se registra (C12)."""
    if guard_id in ALWAYS_ON_GUARDS:
        return {"always_on": True}
    return {"profiles": _GUARD_PROFILES.get(guard_id)}


def build_default_registry(
    owner_store: OwnerStore | None = None,
    deployed_paths: Iterable[Path] = (),
    repo_root: Path | None = None,
    *,
    compiled_policy_dir: Path | None = None,
    state_root: Path | None = None,
    enable_ola2_guards: bool = False,
    enable_resilience_guards: bool = False,
    owner_vetos_path: Path | None = None,
    profile: str | None = None,
    code_root: Path | None = None,
    protected_files: Iterable[tuple[str, str]] = (),
    undeclared_packages: str = "ask",
    owner_veto_fields: Mapping[str, str] | None = None,
    memory_paths: str | None = None,
    memory_commands: str | None = None,
) -> GuardRegistry:
    """Construye un `GuardRegistry` con las 7 guardas base y opcionalmente las de Ola 2.

    La política compilada llega solo por `compiled_policy_dir` (`HarnessPaths.compiled_dir()`): ya no vive en el
    árbol de ningún repo, así que `repo_root` no implica un compilado. Con `profile` solo quedan las guardas de la
    base de ese perfil y las siempre activas (C12); sin él, todas. `code_root` es el del paquete que corre el hook
    (por defecto, el de este paquete): `harness_self_guard` niega moverlo o borrarlo. `protected_files` son los
    (nombre, patrón) de los ficheros de credenciales que añade la capa, y `undeclared_packages`, si instalar un paquete que
    el proyecto no declara pregunta (`ask`) o se niega (`deny`). `owner_veto_fields` son los nombres de los campos de
    `owner_vetos_path`, y `memory_paths` y `memory_commands`, dónde más se guarda memoria durable."""
    protected_files = tuple(protected_files)
    policy_dir = compiled_policy_dir

    compiled_vetos = policy_dir / "vetos.json" if policy_dir is not None else None
    compiled_perms = policy_dir / "permissions.json" if policy_dir is not None else None

    reg = GuardRegistry(profile=profile)
    reg.register(
        GuardSpec(
            id="credentials_guard",
            **_marks("credentials_guard"),
            sim_id="SIM-001",
            events=(EventType.PRE_TOOL,),
            fn=make_credentials_guard(protected_files),
            fail_closed=True,
        )
    )
    reg.register(
        GuardSpec(
            id="heredoc_guard",
            **_marks("heredoc_guard"),
            sim_id="SIM-002",
            events=(EventType.PRE_TOOL,),
            fn=heredoc_guard,
            fail_closed=False,
        )
    )
    reg.register(
        GuardSpec(
            id="evidence_guard",
            **_marks("evidence_guard"),
            sim_id="SIM-003",
            events=(EventType.POST_TOOL,),
            fn=evidence_guard,
            fail_closed=False,
        )
    )
    reg.register(
        GuardSpec(
            id="prefix_door_guard",
            **_marks("prefix_door_guard"),
            sim_id="SIM-004",
            events=(EventType.PRE_TOOL,),
            fn=make_prefix_door_guard(deployed_paths),
            fail_closed=True,
        )
    )
    reg.register(
        GuardSpec(
            id="harness_self_guard",
            **_marks("harness_self_guard"),
            sim_id="SIM-033",
            events=(EventType.PRE_TOOL,),
            fn=make_harness_self_guard(code_root if code_root is not None else code_root_of_package()),
            fail_closed=True,
        )
    )
    if owner_store is not None or compiled_vetos is not None or owner_vetos_path is not None:
        reg.register(
            GuardSpec(
                id="veto_guard",
                **_marks("veto_guard"),
                sim_id="SIM-005",
                events=(EventType.PRE_TOOL,),
                fn=make_veto_guard(
                    owner_store, compiled_vetos_path=compiled_vetos, owner_vetos_path=owner_vetos_path,
                    owner_veto_fields=owner_veto_fields,
                ),
                fail_closed=True,  # U3: si la guarda de vetos revienta, deniega (el veto_hook de v1 iba cerrado)
            )
        )
    reg.register(
        GuardSpec(
            id="tests_integrity_guard",
            **_marks("tests_integrity_guard"),
            sim_id="SIM-006",
            events=(EventType.PRE_TOOL,),
            fn=make_tests_integrity_guard(
                repo_root=repo_root,
                compiled_permissions_path=compiled_perms,
            ),
            fail_closed=True,
        )
    )
    if enable_ola2_guards:
        reg.register(
            GuardSpec(
                id="permissions_guard",
                **_marks("permissions_guard"),
                sim_id="SIM-007",
                events=(EventType.PRE_TOOL,),
                fn=make_permissions_guard(
                    repo_root=repo_root,
                    compiled_permissions_path=compiled_perms,
                ),
                fail_closed=True,
            )
        )
        reg.register(
            GuardSpec(
                id="unfold_prompt_guard",
                **_marks("unfold_prompt_guard"),
                sim_id="SIM-029",
                events=(EventType.PRE_PROMPT,),
                fn=unfold_prompt_guard,
                fail_closed=False,
            )
        )
        reg.register(
            GuardSpec(
                id="confirm_guard",
                **_marks("confirm_guard"),
                sim_id="SIM-028",
                events=(EventType.PRE_TOOL,),
                fn=make_confirm_guard(
                    state_root=state_root,
                    compiled_permissions_path=compiled_perms,
                ),
                fail_closed=True,
            )
        )
        reg.register(
            GuardSpec(
                id="secrets_scan_guard",
                **_marks("secrets_scan_guard"),
                sim_id="SIM-010",
                events=(EventType.PRE_TOOL,),
                fn=secrets_scan_guard,
                fail_closed=True,
            )
        )
        reg.register(
            GuardSpec(
                id="tool_boundary_guard",
                **_marks("tool_boundary_guard"),
                sim_id="SIM-021",
                events=(EventType.PRE_TOOL,),
                fn=make_tool_boundary_guard(protected_files),
                fail_closed=True,
            )
        )
        # Ola 4.3 T4: lo que se escribe en skills y en la memoria durable (portado de v1; fallan abiertas como allí).
        for gid, sim, fn in (
            ("skill_coupling_guard", "SIM-024", skill_coupling_guard),
            ("memory_index_budget_guard", "SIM-025", make_memory_index_budget_guard()),
            ("memory_quote_guard", "SIM-026", make_memory_quote_guard(memory_paths, memory_commands)),
        ):
            reg.register(GuardSpec(id=gid, sim_id=sim, events=(EventType.PRE_TOOL,), fn=fn, fail_closed=False,
                                   **_marks(gid)))
    if enable_resilience_guards:
        from harness.governance.package_guard import make_package_install_guard  # usa el recorrido de este módulo

        reg.register(
            GuardSpec(
                id="placeholder_truncation_guard",
                **_marks("placeholder_truncation_guard"),
                sim_id="SIM-011",
                events=(EventType.PRE_TOOL,),
                fn=placeholder_truncation_guard,
                fail_closed=False,
            )
        )
        reg.register(
            GuardSpec(
                id="package_install_guard",
                **_marks("package_install_guard"),
                sim_id="SIM-012",
                events=(EventType.PRE_TOOL,),
                fn=make_package_install_guard(undeclared_packages),
                fail_closed=True,
            )
        )
        reg.register(
            GuardSpec(
                id="doom_loop_guard",
                **_marks("doom_loop_guard"),
                sim_id="SIM-013",
                events=(EventType.PRE_TOOL, EventType.POST_TOOL),
                fn=make_doom_loop_guard(state_root=state_root),
                fail_closed=False,
            )
        )
    return reg
