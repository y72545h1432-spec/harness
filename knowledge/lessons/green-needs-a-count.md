# A green result needs a count

A check that can only say "no error" cannot tell "it passed" from "it never looked". Every false "done" in the cases
below was inferred from an absence: empty output, exit code 0, no 404, a helper that said "verified". Every true one
carried a positive count: `21 passed`, `11/11`, `26 unique ids`.

## Method

Notes kept during coding-agent sessions on a Windows 11 laptop, July to September 2026. Each case was found when a
result looked green and was then re-measured by another route (running the gate by hand, reading its output line by
line, or breaking its input on purpose).

- One session's five wrong claims were sorted by what each claim rested on (2026-07-19).
- Three installed, documented and green gates were run by hand for the first time (2026-08-27).
- A health score of the form `score = 100 - penalties` was run against a machine with a corrupt settings file
  (2026-08-05).
- 71 command-line instruments were swept and their non-zero exits classified by reading the output, not the code
  (2026-09-07).
- A model download tool was made to fail twice, by a wrong name and by a timeout (2026-08-27).

## Result

- **Absence versus count (2026-07-19):** 5 of 5 failures inferred success from an absence; every success that held had
  a positive count. The textbook case: running a pytest file with `py test_x.py` when the file has no `__main__` block
  collects 0 tests, prints nothing and exits 0. `py -m pytest test_x.py` on the same file exits 5 (no tests collected).
- **Gates with no universe (2026-08-27):** one gate printed `OK: 0 numbers` and exited 0 when both inputs were empty.
  One read a YAML header with a regex while the real consumer parsed YAML, so a header that broke the parser got a clean
  report. One existed only as a comment and had never run. Two of the three fell over the first time they were run by
  hand.
- **A score that cannot go down (2026-08-05):** a check that could not run contributed no findings, so the grade stayed
  at the top mark while a credential check was blind. Split into health and coverage, coverage read 67 %.
- **A script with no `sys.exit` (noted 2026-09-02):** a "gate" with no exit call at all was reported green over several review rounds. It
  could not turn red. Its 20 patterns also matched its own source file; with itself left out of its universe, 10 were
  left and 2 real problems appeared.
- **A red that never looked (2026-09-07):** of 20 non-zero exits in a sweep of 71 instruments, some measured and found a
  defect, some crashed before measuring, some never finished, some ran on a stale path and looked at nothing, and some
  were the sweeper's own wrong call. Three exited 2 on purpose because they had no data, which is correct behaviour.
- **A tool that exits 0 on failure (2026-08-27):** a model download tool printed `artifact does not exist` and then
  `Download failed: Timed-out` and exited 0 both times. Listing the downloaded models was the check that worked.

## What helped

- A gate prints how many things it looked at ("0 leaks in 347 files"), and has a floor: below a minimum it reports a
  third state, "inconclusive", instead of passing.
- A gate reads its input the same way the real consumer does.
- A gate is run once by hand before anyone relies on it. A gate in a comment or a to-do list is not a gate.
- A gate that protects something irreversible (publishing, deleting) fails closed.
- When a check cannot verify something, saying so is a valid result.

## Limits

These are observations from one team's sessions, not a controlled study. The figures count cases, not rates across
projects.
