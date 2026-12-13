# The measured universe is often smaller than the claim

A check can be exact on what it looks at and still say nothing about what it never saw. The cases below share one
shape: the set of things measured came from a single side, a single example, or a single assumption, and the defect
lived outside it.

## Method

Agent sessions on a web project and on tools that check plans and agent runs, Windows 11, August 2026. Each gap was
shown by a mutant that the existing suite let through, or by re-running the measurement on a larger or independent
sample.

## Result

- **Only one side of a difference (2026-08-16):** a behavioural check perturbed an input and listed the keys that
  changed, starting from the keys of the unperturbed output. It saw what changed or disappeared and could never see what
  appeared. A mutant that emitted a new public key only under the perturbed value left 436 tests green and the type
  checker at 0.
- **The aggregate does not check the rows (2026-08-16):** a hand-written table gave one verdict per row and was checked
  by comparing the union of all rows against reality. A set removes duplicates, so a row was pinned only when it was the
  only one to claim a key. Three independent mutants survived with 410 tests green, including one that declared a
  private field public through a key another row already claimed.
- **A corpus built from one example (noted 2026-08-28):** three adversarial reviewers found 21 defects in a plan checker, all by mutating
  the same reference plan. None found the costliest one: 27 of 66 real plans used a heading level the checker did not
  recognise, so in those 27 it saw no tasks at all.
- **Boundaries do not cover format (2026-08-11):** a date field was tested at four boundaries, all green, while
  `"August 1, 2026"`, `"8/1/2026"` and `"2026-8-1 9:00"` were all accepted and stored as text, breaking date order.
- **A clean cut on a tiny sample (2026-08-28):** a predicted failure class went from 4 to 0 between two settings with
  4 tasks. With 10 tasks it was 5 of 30 against 1 of 30 runs, Fisher two-sided p = 0.195.
- **A pre-registered criterion on a field that was always empty (2026-08-28):** the deciding column printed `0/0`
  whatever happened, because the field was never passed to the callback; `.get(field, 0)` turned "missing" into the
  very zero the hypothesis expected.

## What helped

- Building the observable set from both sides (before and after) when measuring change.
- Checking each row on its own, not only the union.
- Taking cases from artefacts written by others, before the tool existed, when a vein of findings dries up.
- Testing the accepted formats, not only the order of values.
- Reporting sample size and a test of significance next to any "clean" cut.
- Failing loudly on a missing field instead of reading it as zero.

## Limits

The cases are from one team's tools. The statistic in the clean-cut case is a single two-sided Fisher test on 60 runs
and supports "not shown", not "no effect".
