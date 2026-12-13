# Writes that destroy without saying so

Most damaging writes do not raise an error: the file is valid afterwards, just wrong. An agent that edits, publishes or
cleans up files can lose data or break behaviour while every command exits 0.

## Method

Agent sessions editing notes, cleaning disk space, preparing code for publication and editing a web page, Windows 11,
August 2026. Each case was found by a count that did not add up, by a second tool that reads the file system
differently, or by measuring the rendered result.

## Result

- **`open(p, "w")` truncates before the read inside it (2026-08-30):** `with open(p, "w") as f: f.write(p.read_text() +
  block)` replaced the file instead of appending, because opening for writing empties it first. Two files went from
  608 to 40 lines and from 176 to 10, with exit 0. A line count printed by a later check was the only signal. The folder
  was not under version control, so there was no checkout to restore it.
- **A correction leaves stale echoes (2026-08-05):** a false statement was corrected where it was found; the same file
  still asserted the old fact in two other places, one of them labelled "verified on disk".
- **The same hash can be one file (2026-08-27):** two 1.96 GB model files with identical MD5 were reported as a
  duplicate to delete. They were one file with two names (a hard link); `fsutil hardlink list` returned 2 links from
  either path. Deleting "the copy" would have freed nothing.
- **Making code generic for publication breaks it (2026-08-27):** replacing a personal home path by `~` is fine in
  prose, but neither `pathlib` nor `open()` expands `~`. Of 172 Python files, 91 had a `~` after the rewrite, mostly in
  prose; 6 used it as a path, and 18 once constants were included. A clone of the published code would look for a
  folder literally named `~`.
- **Adding lines can change everything:** a change that only adds lines was accepted as unable to alter colours or
  text. In CSS, a rule added later with the same specificity wins: three added lines at the end of a style block
  recoloured the whole page (computed colour `rgb(240,166,60)`), with a diff that deletes nothing.

## What helped

- Read, close, then write; or open in append mode.
- After correcting a fact, searching for the old value everywhere before closing the correction.
- Checking link counts (`fsutil hardlink list` on Windows, `stat` elsewhere) before deleting a "duplicate".
- Making paths generic with `Path.home()` in code and `~` only in prose, then running the published copy once.
- Judging a style change by the computed result in a browser, not by the size of the diff.

## Limits

Single incidents, each measured once. The CSS case applies to cascading styles, not to languages where a later
definition is an error.
