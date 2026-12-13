# Windows machine limits that look like something else

Running several agent sessions, test suites and local models on one Windows laptop hits machine limits. The traps below
share one feature: the visible symptom points at the wrong cause (RAM, the network, the hooks), and the fix aimed at
that cause does nothing.

## Method

A Windows 11 laptop with 16 GB of RAM running Claude Code sessions, local models and background jobs, July to November
2026. Each case was measured while it was happening, with the operating system's own counters (commit charge, free
disk, kernel pool, process lists), and checked again after the fix.

## Result

- **The agent app closes because of the disk, not the RAM (2026-08-26):** with the app closing on its own, Task Manager
  showed RAM at 95 % (0.83 GB free of 15.2 GB). The cause was the disk: 7.8 GB free of 475.9 GB (1.6 %), so the page
  file could not grow, and the commit charge stood at 52.9 of 61.2 GB (86 %). A first diagnosis read the page file's
  allocated size as a ceiling; it is the size already reserved on disk.
- **Commit charge, not working set (2026-08-28):** one system process had 0.83 GB of working set and 6.20 GB of commit
  charge. Measured by working set it looked harmless; it was the one filling the page file.
- **`http.postBuffer` of 500 MB blocks every push (2026-09-20):** with `http.postBuffer = 524288000` in the global git
  config, git reserves that buffer on every HTTP push. Without half a gigabyte of commit charge free, no push from any
  repository worked. The last two error lines blamed the network (`unexpected disconnect`, `remote end hung up`); the
  first line asked for the same 524288000 bytes every time, which marks a setting, not a network fault.
- **Bursts of `git` processes grow the kernel pool (2026-11-08):** with plugin auto-update on, 1,973 `git` processes ran
  in 4 minutes and the kernel gained 30,313 File objects; without the burst it lost 79 in 2.5 minutes. The pool had
  reached 12.45 GB at about 1.7 GB per hour the night before. With auto-update off, at most 6 plugin `git` processes
  per minute were seen over 32 minutes and 11 new sessions (about 700 per minute before). What holds the objects was
  not measured; a growth of about 0.45 GB per hour under heavy suites stayed unexplained.
- **A scheduled task has three silent traps (2026-08-06, repeated 2026-09-16):** a BOM-less `.ps1` is read in the legacy
  code page (see [text encoding](windows-python-text-encoding.md)); `$ErrorActionPreference = 'Stop'` aborts on the
  first line a native program writes to stderr, before it reaches the log, so a failed start leaves an empty log; and
  `Stop-ScheduledTask` stops the PowerShell wrapper but not its child, so the daemon keeps its lock and port while the
  task says `Ready`. In the repeat, 44 child processes survived the stop. None of the three shows when the script is
  run by hand.

## What helped

- Watching free disk and commit charge (`TotalVirtualMemorySize - FreeVirtualMemory`) rather than the RAM bar.
- Keeping `http.postBuffer` at its default unless a specific server needs more.
- Turning off automatic updates of plugin catalogues when many sessions start in a row.
- Stopping a scheduled daemon by the PID it writes, and testing a scheduled task by starting it as the scheduler does.

## Limits

One laptop, one set of drivers. The kernel pool case measured the trigger, not the component that holds the objects; a
public report points at a graphics driver, which was not confirmed here.
