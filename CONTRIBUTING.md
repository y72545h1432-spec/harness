# Contributing

Fixes, guards, skills and knowledge are all welcome, and so are negative results. Fork the repository, work on a branch
and open a pull request. The owner merges every change in person, so a pull request may wait a few days.

## Set up

You need Python 3.12 or later and git. Windows is the supported system; Linux and macOS are experimental.

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

Before you run anything, point the harness at a throwaway state. Otherwise `policy compile` writes into the installation
you may be using on this machine:

```powershell
$env:HARNESS_OVERLAY = "none"
$env:HARNESS_STATE_ROOT = "$env:TEMP\harness-dev"
```

Commits are public, and so is the email in them. To use your
[GitHub noreply address](https://docs.github.com/en/account-and-profile/how-tos/email-preferences/setting-your-commit-email-address)
and stop personal data before it leaves your machine:

```powershell
git config user.email "<id>+<login>@users.noreply.github.com"
python -X utf8 -m harness privacy install-hook --generic
```

## The gate

A pull request needs all of this in green. CI runs the same commands (`.github/workflows/ci.yml`), plus gitleaks. The
`windows` job decides; `ubuntu` only informs.

```powershell
python -X utf8 -m harness privacy scan --generic --history --base origin/main
python -X utf8 -m pytest -q -n auto
python -X utf8 -m harness policy compile
python -X utf8 -m harness policy verify
python -X utf8 -m harness doctor --ci
python -X utf8 -m harness knowledge lint
python -X utf8 -m harness privacy scan --dir knowledge --generic
```

- Write the test first, and do not weaken an existing one to get to green.
- A new command, skill or layer goes in `CAPABILITIES.md`: run `python -X utf8 -m harness knowledge capabilities` and commit
  the page. A test fails while it is out of date.
- A new top folder, or a change in what a part needs, goes in `parts.json`: run
  `python -X utf8 -m harness knowledge install-guide` and commit `INSTALL.md`. A test fails while a folder belongs to no part.
- A file with a translation next to it (`README.es.md` next to `README.md`, `INSTALL.es.md` next to `INSTALL.md`) changes
  together with it, in the same pull request: update the text of the translation, then run
  `python -X utf8 -m harness knowledge translations --stamp <translation>`, for example `--stamp README.es.md`.
  A test fails while a translation is behind its source.
- `privacy scan` prints where a value is, never the value. In examples and tests use the documentation markers:
  `C:\Users\<user>`, `/home/you`, `someone@example.com`. A binary or a file over 2 MB needs a line in `.privacy-allow` once a
  person has reviewed it: the scan prints that line, and a new version of the file needs a new one.
- CI reads every commit of the branch, because all of them become public. Removing a value in a later commit is not enough:
  rewrite the commits that have it, and force-push the branch.
- A false positive of gitleaks goes in `.gitleaksignore`, in a pull request of its own: CI reads that file from the base branch, and
  ignores `gitleaks:allow` comments and any `.gitleaks.toml`.
- A pull request runs its own copy of CI, so a green `windows` proves nothing about one that changes `.github/`, `CODEOWNERS`,
  `docs/review/`, a `conftest.py`, any pytest or packaging configuration, `harness/__main__.py`, `harness/governance/` (the guards
  and the scanners), `harness/verification/`, `policy/`, `.privacy-allow` or `.gitleaks*`, or that adds a new file or package in the
  root folder, and little about one that changes `tests/`. If yours does, say why in its description: the maintainer reads those
  lines by hand.
- A module never imports from a higher layer. `AGENTS.md` has the order of the layers, and `doctor` checks it.

## Guards need a SIM card

A guard runs on every tool call of every user, so it has to prove its worth. `tests/test_every_guard_has_sim.py` rejects
one without a card in `knowledge/guards/sim.jsonl` that states:

- the problem it solves, what changed, what you predicted and what you observed;
- when it should be retired;
- its measured cost: p90 under 50 ms and under 5 % false positives.

Add its cases to `benchmarks/fp_bank/` (what it must stop, and what looks similar and must pass) and take the numbers from
`python -X utf8 -m harness sim measure`.

## Knowledge

Findings, lessons and benchmarks go in `knowledge/`, following [`knowledge/TEMPLATE.md`](knowledge/TEMPLATE.md).

## Keep your own copy

A fork has the files of this repository and none of its protection. To run one that other people can contribute to:

1. Put your own account in `.github/CODEOWNERS`. GitHub ignores a line that names someone who cannot write to the repository, and
   says nothing.
2. Turn on GitHub Actions in the fork: it starts with them off.
3. Log in to `gh` as an administrator of the repository, look at the change and then make it:

   ```powershell
   python -X utf8 -m harness repo protect -R <owner>/<name>
   python -X utf8 -m harness repo protect -R <owner>/<name> --apply
   python -X utf8 -m harness repo check-protection -R <owner>/<name>
   ```

`protect` keeps one [ruleset](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/about-rulesets)
on the default branch: every change needs a pull request, a green and up to date `windows` check from GitHub Actions and the approval
of a code owner; a new push drops old approvals; nobody can force-push or delete the branch. The one exception is for administrators,
and only to merge a pull request, because GitHub does not let you approve your own: `gh pr merge <n> --admin`. `protect` never loosens
what you made stricter by hand.

`check-protection` exits 0 if all of that is in place, 1 with each difference, and 2 if it could not find out, which is not a yes.
It needs write access, because GitHub hides the exceptions from everyone else. Rulesets work in any public repository; a private one
needs a paid plan (GitHub Pro or Team).

## License

By opening a pull request you agree that your contribution is released under the [MIT license](LICENSE) of this
repository, and that you have the right to contribute it.
