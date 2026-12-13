# A test that cannot fail proves nothing

A test is evidence only if some plausible wrong code would turn it red. The cases below were green, had good names and
full line coverage, and yet survived the removal or corruption of the very thing they claimed to check. The only way
they showed up was mutation: break the code on purpose and see whether the test notices.

## Method

Agent sessions on a TypeScript web project and on Python tools, Windows 11, August and September 2026. For each test,
the mechanism it claimed to check was removed or altered by hand, and the suite was rerun.

## Result

- **Denied for the wrong reason (2026-08-11):** three tests checked that an empty identifier does not grant access, by
  comparing `"case-a"` against `""`. Access was denied because the two strings differ, not because one is empty. With
  the validation function deleted, all 33 tests stayed green. The case that discriminates is blank against blank (three
  spaces on both sides): if blank counted as a value it would match itself and grant access.
- **The oracle moves with the code (noted 2026-08-14):** a property test derived both the cases and the expected result from an exported
  constant. A mutant that permuted the constant survived with 398 tests green: the test agreed with whatever the
  constant said.
- **The control written in the code's dialect (2026-09-11):** an evaluator's regexes were written without accents, as
  the code base is, while the subject wrote correct Spanish with accents. The control reported "6 of 6 discriminate" and
  failed a correct answer. After rewriting the control samples in the subject's register, it read 8 of 8 with the fix
  and 6 of 8 with the fix undone.
- **Fixing the only case mutes the guard (2026-08-27, three times in one day):** a guard written right after fixing a
  defect never sees a bad input, because the fix removed the only one. Mutants such as "accept an empty description"
  or "swallow any broken YAML" survived.
- **A decoy that cannot travel (noted 2026-08-14):** a privacy test checked that a page did not contain a coordinate that existed only in
  test files. When a real coordinate was injected into the page props, the test stayed green with the leak inside.
- **Assertions about a path that does not exist (2026-08-12):** two assertions said private fields do not reach a public
  page. No code path could carry them there, so no mutation of today's code could make them fail; they are a tripwire
  for a future change, not a test of the present one. Asserting that the output object has exactly its expected keys
  made them falsifiable.
- **Expecting "nothing" (2026-08-12):** a flow named "the report is stored and not published" stayed green (`2 passed`)
  when the store step was mutated to write nothing. With a control that reads the store, the same mutant died
  (`1 failed | 1 passed`).

## What helped

- Pairing each "bad input is refused" case with a near-identical good input, so the check has to distinguish and not
  just refuse.
- An oracle written separately by hand, not imported from the code under test.
- Control samples taken from the real subject, not typed in the author's own habits.
- For absence tests, a control on the action (it happened, counted) as well as on the query.
- Undoing the fix or the mechanism once and confirming the test turns red.

## Limits

Mutation testing here was manual and targeted. A mutant nobody thinks of proves nothing either: a validator was tested
at its boundaries, but the accepted date formats between the boundaries were never mutated, and a reviewer found that
gap in minutes (see [the measured universe is short](the-measured-universe-is-short.md)).
