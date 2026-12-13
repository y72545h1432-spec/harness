# Git answers that read as something else

Git output is exact, but several common commands answer a slightly different question from the one an agent or a
reviewer has in mind. Each case below gave a plausible answer that was wrong for the decision being made.

## Method

Agent sessions reviewing branches, auditing history and preparing code for publication on Windows 11, July to September
2026. Each reading was checked by a second command that answers the intended question directly, run on the same
repository.

## Result

- **`git diff main..branch` is not what the merge brings (2026-07-28):** a branch that touched 11 lines showed -807 lines
  in that diff: it included undoing everything `main` gained after the branch point. The real merge, three-way, changed
  the 11 lines and had a one-line conflict.
- **`--since` without a time slides (2026-09-10):** git fills the missing time of day with the current time, not
  midnight. On one repository at one moment, `--since=2026-09-10` gave 0 commits (there were two that day),
  `--since=2026-09-10T00:00:00` gave 47. A count over a closed month changed from 418 to 433 between 10:07 and 13:33 the
  same day with no new commits in that month; with `T00:00:00` it was 417 every time.
- **Commit dates are not work dates (2026-07-23):** auditing 80 closed tasks by the first commit of each file flagged 70
  rows as "artefact after closing". All 70 came from bulk commits: an initial backup and two back-fills, one of 8 commits
  in 90 seconds. The same timestamp repeated on 50 rows was the tell.
- **A `.gitignore` rule does not evict tracked files (2026-08-30):** files added with `git add -f` before a rule existed
  stay tracked in that repository, so everything looks fine there. A fresh tree built from the same paths drops them
  silently: a set of model files under an ignored `assets/` folder vanished from a clean build. A `!assets/models/**`
  line cannot re-include anything under an excluded directory; excluding `assets/*` and then re-including
  `!assets/models/` and `!assets/models/**` does.
- **Rewinding a conversation does not undo commits (2026-08-05):** after an agent conversation was rewound, a file
  committed before the rewind still carried a conclusion whose reasoning was gone, and it contradicted its own annex.
  Redoing the work after the rewind felt like independent confirmation and was not.

## What helped

- `git log --oneline main..branch` for the commits a branch brings, and `git diff main...branch` (three dots) for its
  changes since the branch point.
- A full timestamp in every `--since` and `--until`.
- Dating work by the timestamps inside its own outputs (logs, run files), not by commits.
- Building the public or release tree from a fresh clone once, and comparing its file list with the source.
- Checking `git log` after an undo in the agent, since the agent's undo does not reach git.

## Limits

The `--since` behaviour is git's documented approximate date parser; the figures come from one repository. The rewind
case concerns one agent tool's conversation undo.
