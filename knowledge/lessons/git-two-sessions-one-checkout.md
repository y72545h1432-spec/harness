# Two agent sessions on one checkout share one index

Running two coding agents in the same working tree is common and cheap, and git was not designed for it. The index is
one per working tree and has no owner; `stash`, `reset` and `checkout` act on the whole tree. In the cases below each
session did nothing wrong on its own, and work still ended up in the wrong commit or at risk.

## Method

Two or more agent sessions working at the same time in one repository on a Windows 11 laptop, July to September 2026.
Each case was reconstructed from the commits, `git show --stat` and the timestamps, after a commit came out larger
than expected or another session found its changes gone from the index.

## Result

- **A commit without a pathspec takes the other session's staged files (2026-09-06):** one session ran `git status`,
  added its 3 files and committed. In between, the other session staged its own files. The commit took 7 files, with
  483 inserted lines from the other session under a message that did not mention them. The other session's commit then
  said `no changes added to commit`, which looks like lost work and was not. Hours later the same happened the other way
  round, and two wrong figures reached the remote.
- **`git add <file>` takes the other session's edit to the same file (2026-09-07):** both sessions were editing one plan
  file. One added the file by path and committed; the commit carried a block the other had written seconds before. A
  pathspec cannot help: the disk has one version of the file.
- **`--amend` takes the whole index again (2026-07-21):** a partial commit by path left 8 staged renames from another
  session out, as intended. An `--amend` to fix the message then pulled all 8 into the commit. `git reset --soft HEAD~1`
  and a new partial commit undid it without touching the working tree.
- **`git stash` has no scope (2026-09-05):** an agent told to edit only inside one folder used `stash` and `stash pop`
  to measure a gate without its changes. The stash took 5 files another agent was editing at that moment (+270/-65) and
  put them back. It worked by luck: a write by the other agent between the two commands would have conflicted or been
  lost. The scope rule named files; `stash`, `reset`, `checkout` and `clean` act on the whole tree.

## What helped

- Committing by path: `git commit -- <paths>` (or `git commit -F msg.txt -- <paths>`), never an open commit while
  another session works in the same tree.
- Reading the full `git diff -- <file>` before adding a shared file, looking for lines one did not write.
- Splitting work between sessions by file, not by task, or giving each session its own worktree.
- `git commit --amend --only` to change only the message.
- Writing scope rules in commands as well as files: no `stash`, `reset --hard`, `checkout -- .` or `clean` in a shared
  tree.
- After each commit, `git show --stat HEAD` to see what actually went in.

## Limits

Seen with two to three sessions on one machine. Separate worktrees remove the shared index but not a shared stash: the
stash list is shared across all worktrees of a repository.
