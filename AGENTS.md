# AGENTS.md: guide for contributors

For people and agents who change this repository. The `AGENTS.md` that `harness install` puts in a home folder is another
file: it is compiled from `policy/decisions.json`.

- **Python on Windows:** run `py -X utf8`, never `python`. Put a long script in a file, not in a heredoc.
- **Four boundaries, never mixed:**
  1. Code, in git: this repository. Sources, contracts, tests and skills; nothing generated and nobody's data.
  2. Machine state: `%LOCALAPPDATA%\harness` (compiled policy, locks, logs, backups).
  3. Durable memory: `~/harness-memory`.
  4. Raw data and heavy experiments: `~/harness-data`.
- **Layer order in `harness/`:** `execution` → `tools` → `context` → `lifecycle` → `governance` → `verification` →
  `observability`. A module never imports from a layer to its right; `doctor` checks it. Each layer has its contract in
  `harness/<layer>/SPEC.md`: a change of behavior changes the contract in the same commit.
- **No runtime dependencies.** A new one needs its own discussion first.
- **Guards:** no guard goes in without a profile mark and a SIM (Self-Improvement Memory) card in
  `knowledge/guards/sim.jsonl`: why it exists, when to retire it, p90 under 50 ms, no call over 250 ms and under 5 % false
  positives. Add its cases to the `fp_bank` in `benchmarks` and measure with `py -X utf8 -m harness sim measure`.
- **Profiles:** every decision, guard and skill declares where it runs, and `knowledge/profiles.md` lists it with the
  reason.
- **Decisions:** change `policy/decisions.json` with `py -X utf8 -m harness decide ... --layer base`, never by hand, and
  never edit a compiled file.
- **Private data:** no names, emails, user paths or real credentials, not even in tests. Build a fake credential from
  parts at run time.
- **Language:** everything a user reads is in plain English.
- **Tests first:** write the test, see it fail, then write the code. Never skip or weaken a test to make it pass; if a test
  looks wrong, say so.
- **Try it safely:** `install` and `uninstall` change the home folder of whoever runs them. Use a toy home, as
  `test_install_clean_home.py` does. They refuse to run from a secondary git worktree.

## The gate

Install the test tools once with `py -m pip install -e ".[dev]"`. Before every commit, all four must be green:

```powershell
py -X utf8 -m pytest -q
py -X utf8 -m harness doctor --ci
py -X utf8 -m harness policy verify
py -X utf8 -m harness knowledge lint
```

`-m "not slow" -n 4` gives a quicker test run while you work. Make atomic commits: one change, with its tests and its
contract.
