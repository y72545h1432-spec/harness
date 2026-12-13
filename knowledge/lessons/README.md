# Lessons

Short write-ups of mistakes that are expensive for anyone who works with a coding agent, and how each was measured.
They come from the notes the maintainers kept while building this harness with coding agents on Windows, rewritten
without personal data, projects or paths.

## What gets in

A lesson gets in when it prevents a costly mistake for anyone who uses a coding agent, and it carries its evidence:
what was measured, how, the figure or the observation, and the date. Notes that say the same thing are merged into one
lesson. This first batch starts with the evidence notes ("when a green result proves nothing") and the hard limits of
Windows and git.

Every lesson has a `Method` and a `Result` section. Dates in brackets are those of the case; "noted" means the note gave
no date for the case and the date is the one the note was written. When a case had no figure, the lesson says what was
observed and does not invent one.

## When a green result proves nothing

| Lesson | The mistake it prevents |
| --- | --- |
| [A green result needs a count](green-needs-a-count.md) | Reading "no error" as "it passed". |
| [The exit code after a pipe belongs to the last command](exit-code-after-a-pipe.md) | A trimmed gate that can never fail. |
| [A green suite covers only what its runner looks at](what-the-test-runner-does-not-check.md) | Trusting a suite for types, skipped tests or a run that died. |
| [A test that cannot fail proves nothing](a-test-that-cannot-fail.md) | Tests that stay green with the checked code removed. |
| [The test harness can lie or leak](the-test-harness-leaks.md) | Blaming the code for a fault in fixtures, controls or cleanup. |
| [The measured universe is often smaller than the claim](the-measured-universe-is-short.md) | Exact checks over a set that leaves the defect out. |
| [The right number on the wrong meter](the-wrong-meter.md) | Deciding on a true figure that answers another question. |
| [Not found is not the same as absent](not-found-is-not-absent.md) | Reporting "it does not exist" after a search that could not look. |
| [Some failures look exactly like normal operation](failing-without-a-signal.md) | Fallbacks and checks that fail with no visible sign. |
| [Writes that destroy without saying so](writes-that-destroy-quietly.md) | Losing data or behaviour while every command exits 0. |

## Hard limits of Windows and git

| Lesson | The mistake it prevents |
| --- | --- |
| [Windows shell traps for coding agents](windows-shell-traps.md) | Heredocs, paths, working folders and hooks that fail silently. |
| [Text encoding on Windows breaks scripts and suites quietly](windows-python-text-encoding.md) | Garbled text read as valid, and suites that drop to zero tests. |
| [Windows machine limits that look like something else](windows-machine-limits.md) | Chasing RAM or the network when the disk or a setting is the cause. |
| [Two agent sessions on one checkout share one index](git-two-sessions-one-checkout.md) | Commits that take another session's work. |
| [Git answers that read as something else](git-readings-that-mislead.md) | Misreading diffs, date ranges, ignore rules and undo. |

## Left out

74 source notes went into the 15 lessons above, and 117 were left out. The notes themselves are private;
only the count per reason is published.

| Reason | Notes |
| --- | --- |
| General; left for a later batch | 53 |
| Tied to one third-party tool, service or app version; goes stale fast | 28 |
| About the maintainers' own tools or multi-session setup; does not carry over to another setup | 27 |
| An index of other notes, not a lesson; its notes were read one by one | 5 |
| About the maintainers' own business; not about coding agents | 2 |
| No evidence: neither a figure nor a date | 2 |
| **All left out** | **117** |
