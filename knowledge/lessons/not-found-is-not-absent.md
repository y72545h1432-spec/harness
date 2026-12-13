# Not found is not the same as absent

A search that finds nothing and a search that could not look produce the same screen. Coding agents search a lot, and
"no matches" is easy to report as "it does not exist". In every case below the empty or low result was wrong, and
nothing in the output said so.

## Method

Agent sessions searching code, plans, public registries and a memory folder, August and September 2026. Each empty
result was checked with a control: a query that must match, the same query by another route, or the version control
history.

## Result

- **Availability searches with no control (2026-08-04 and 05):** six false readings in a row while checking whether a
  name was free. A "no results" message persisted even with 51 rows loaded; a single hit jumped straight to the detail
  page, so no results table ever appeared; a wildcard was not supported; a class filter broke the query (51 results
  without it, 0 with it); a five-term query hit a silent limit; and a random domain also "resolved", because the
  resolver answered everything. None of them looked like an error.
- **A pattern that assumes its context (2026-09-02):** searching for a folder name and a file name on the same line
  returned nothing, because the plan listed them as a tree, on separate lines. Five other plans that did match made the
  sixth look like "it does not claim one". An anchor `^` on a sweep of imports had the same effect.
- **A pattern that counts valid code as defects (2026-08-28):** a search for a stray closing bracket in CSS returned 40
  hits in 8 files. Only 6 were the defect; the other 34 were a valid nested fallback with the same text. Fixing "all 40"
  would have broken 34 good declarations. The 6 were real: each one made the browser drop the whole declaration, so
  the keyboard focus outline was not drawn on two screens.
- **One sample per file hides the siblings (2026-08-30):** a sweep for personal paths grouped hits by file and showed one
  line per file. A second path in the same file appeared only after the first was fixed and the sweep rerun.
- **A word boundary after an accented letter:** in JavaScript `\b` is defined on `[A-Za-z0-9_]`, so a pattern ending in
  an accented vowel followed by `\b` never matches. A detector of Spanish self-corrections missed its two most common
  phrases while the unaccented alternatives passed the tests (noted 2026-08-10).
- **Absent on disk is not absent in git (noted 2026-08-27):** 54 index links (27 %) pointed to files that were not on
  disk; a search of both folders and of the frontmatter names found 0 recoverable. `git status` showed them as deleted
  from the working tree: they were in `HEAD`, and `git checkout` restored them in one command. The next commit would
  have recorded the deletion.

## What helped

- A positive control in the same run: a query that must match, and the same query with one term removed.
- Counting with a pattern that also matches the valid form, then separating the two.
- Listing every hit when each one matters (personal data, secrets); grouping only for tolerable noise.
- Asking version control (`git status`, `git log -- <path>`) before concluding a file is gone.

For searches that return zero because of Windows paths or because they stopped early, see
[Windows shell traps](windows-shell-traps.md).

## Limits

The cases come from one team's work. The availability case was a single afternoon against public search pages whose
behaviour may have changed since.
