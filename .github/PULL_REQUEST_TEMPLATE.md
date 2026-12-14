## What changed and why

<!-- State the problem, the hypothesis or bug, and what this pull request changes. -->

## Evidence & reproduction

<!-- Exact command(s) a reviewer can run to verify the fix, measurement, or counterexample. -->

```powershell
# Example:
python -X utf8 -m pytest -q tests/test_...
```

## Falsification / negative cases

<!-- What false-positive or adversarial cases were added to prove this works and does not over-block? -->

## Gate checklist

- [ ] Tests written first (or regression/counterexample added) and passing locally
- [ ] `python -X utf8 -m harness privacy scan --generic --history --base origin/main` reports 0 findings
- [ ] `python -X utf8 -m harness policy compile` and `policy verify` pass (with isolated `HARNESS_STATE_ROOT`)
- [ ] `python -X utf8 -m harness doctor --ci` passes
- [ ] `python -X utf8 -m harness knowledge lint` passes
- [ ] No personal names, emails, user paths, or real credentials in code, tests, or docs
