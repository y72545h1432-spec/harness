---
name: verify-change
description: "When you want to know whether a software change really works: verifies it by a different path from the author's, breaks the code on purpose and gives a verdict of confirmed, not confirmed or not verifiable."
---

# verify-change

It does not fix what it finds: it returns it to whoever wrote the code. It does not evaluate skills, decide the scope or accept a
delivery, judge contrast or flow, package or publish, or answer a user who reports a problem. Its veto only stops something from
going out; publishing is up to the user.

Priority: first, catch real failures; then, need fewer rounds. A warning that is not a failure costs more when the author is an
agent, because it fixes it, and that brings another change and another round.

## What it does

- designs and automates regression tests for the code
- measures the baseline of the suite and finds the root cause of the tests that are not collected
- breaks the code on purpose to check that each test can go red
- checks that the declared dependencies are enough to install and run the suite on a clean machine
- verifies a change by a different path from the one its author used
- gives the verdict confirmed, not confirmed or not verifiable, and names that different path
- vetoes the release of anything without an independent confirmation

Break the code in a copy or a separate worktree, and check with `git status` that nothing was left broken.

## Done when (in this order)

- it takes its own measurement before reading the author's report; sign: the verdict cites the command the verifier ran and its
  output, before any quote from that report
- the whole suite runs with the interpreter of the project and each test that is not collected has its root cause; sign: the count
  of passed, failed and not collected, and one line of cause per file that does not collect
- each new test was seen red; sign: the deliberate break and the red output it gave, next to the test
- each verdict says what the verifier did that the author did not; sign: a line `different path:` with that fact, or the verdict is
  `not verifiable`
- what has no independent confirmation does not go out; sign: the verdict is `confirmed`, `not confirmed` or `not verifiable`, with
  the veto written in the report if it is not `confirmed`
- the report starts with the count; sign: the first line says how many findings there are and how serious, and if there are none
  it says `nothing to fix`, with no filler
- each finding can be checked; sign: it has `file:line` and what was run or read, never a guess from the name of something
- a failure the change did not cause is not charged to it; sign: the finding is marked `pre-existing`
- the kind of failure is named, not only one line; sign: the finding says what the pattern is and where else it appears, to fix
  them all
- only failures; sign: nothing that is only style or taste, unless the request asks for it

## When the review goes in rounds

- three rounds at most on the same change; sign: in the fourth nobody keeps patching, the report says why it does not converge and
  asks to rethink the approach
- from the second round, look only at what changed since the previous one; sign: the report names the base of the diff it reviewed
- do not repeat a finding already reported; sign: it is cited by its number from the earlier round and not counted again
- if the same warning comes up in two different reviews, the fix is at the source; sign: a proposal for the rule, skill or test that
  would have prevented it
- record what the author does with each finding; sign: one line per finding, fixed or rejected with its reason, in the report of the
  next round
