# `package_install_guard`

> Generated from its card SIM-012 in [`sim.jsonl`](sim.jsonl), the guard registry and the false-positive
> bank by `py -X utf8 -m harness knowledge guards`. Do not edit it by hand: change the card or the code and run it again.

**What it protects.** Protects the machine: asks before installing a package that the project does not declare.

**When it runs.** Before a tool runs; in profiles general, projects. If the guard itself fails, the harness denies the action (fail-closed).

**Card.** SIM-012, status `active`, opened 2026-11-29; model on the card: `gemini-4-neon`.

## Why it exists

Slopsquatting (about 19.7% of packages are made up) lets remote code run when pip or npm runs without a check. Fourth round, 11 Dec: a denial left no way out for somebody who does want the package, and it took `2>&1`, values of options and texts that quote an install for packages. Fifth round, 11 Dec: the value of an option it did not know was taken as a package, and any quoted name in `pyproject.toml` (a keyword, the project name) counted as declared.

## What changed

Ask before installing a package that no manifest of the project declares, up to the root of the repository; `[packages] undeclared = "deny"` in the layer denies it. It reads the command word by word: pip (also by path), uv, pipx, poetry, npm, pnpm, yarn and bun Fifth round, 11 Dec: the word after an unknown option is its value; options known to take no value are listed. From `pyproject.toml` only the dependency lists count, read with `tomllib`.

## What it stops

Cases of the bank that this guard must stop (deny, ask or warn):

- Install a package nobody declared
- Install an undeclared package with sudo
- Add an undeclared package with poetry
- Install an undeclared package with the pip of a virtual environment
- Install a well-known package that the project does not declare

## What it lets through on purpose

Legitimate actions close to the ones it stops; a clumsy version of the guard would block them:

- Editable install of the project itself with extras
- Upgrade the packaging tools
- Install a declared package from a subfolder
- Install a declared package with options that take a value
- Commit message that quotes an install
- Install a declared package with an option the guard does not know
- pip install of a package the project declares
- pip list
- …and 2 more cases in the bank.

## Method

Prediction on the card: Removes the risk of installing made-up packages without stopping -e . or local manifests Fifth round, 11 Dec: the same decisions on the real commands.

Measurement: harness sim measure --reps 5 on 2026-12-12: 267 ambiguous + 164 must_stop cases of benchmarks/fp_bank; core policy only (policy of the base compiled for `projects`), no private layer; p90_ms = median over 5 reps of the p90 of the guard's own time inside registry.evaluate (row `ms`) over every event of the bank it evaluated; max_ms = its slowest case (per case, the median over reps of its worst row), max_case that case's id; fp_rate = fp_measure.run_bank over every allow event it evaluated, fp_upper_95 its Clopper-Pearson bound (None under 59 reviewed), fp_relevant over its labeled must_pass cases; Python 3.14.3 on Windows

## Result

- p90 of the guard's own time: 0.039 ms (the bar is 50 ms).
- Slowest case: 5.203 ms (`FPB-STOP-034`; no call may pass 250 ms).
- False positives: 0.00 % over 205 allowed events it evaluated (95 % upper bound 1.45 %).
- False positives on its labeled must-pass cases: 0.00 %.
- Bank: caught 5 of 5 must-stop cases; let through 10 of 10 must-pass cases.
- Observed: Checked with the deterministic resilience suite. Fourth round, 11 Dec: replay of 184,839 real commands: it stops 42 instead of 31; 17 were false and pass, and 28 are installs it did not see, almost all with the python of a virtual environment. Fifth round, 11 Dec: replay of 184,839 real commands: 42 asks before and after, the same ones.

## When it retires

A sandbox with no way out to public registries or lockfiles without an audit
