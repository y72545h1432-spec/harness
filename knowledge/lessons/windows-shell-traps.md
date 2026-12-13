# Windows shell traps for coding agents

On Windows a coding agent usually has two shells (Git Bash and PowerShell), and its hooks run through a third path.
Each of the traps below fails silently: a search returns zero, a hook does nothing, a script gets different bytes from
the ones written. None of them shows an error in a normal session.

## Method

Agent sessions with Claude Code on Windows 11, Git for Windows Bash and PowerShell 7 as the primary shell, July to
September 2026. Each trap was reproduced with the same input in two ways (quoted against unquoted, relative path
against absolute, Bash against PowerShell) and the outputs compared.

## Result

- **A quoted heredoc still collapses escapes (2026-08-27):** in this environment `py - <<'PY'` with `s = "a\\nb"` printed
  `3 [97, 10, 98]`: a real line break instead of a backslash and an `n` (expected `4 [97, 92, 110, 98]`). The same
  happened with `cat > file <<'EOF'`. It cost four incidents in one day: a search string that stopped matching, a broken
  script restored from git, and two patches redone.
- **`grep` with a backslash path returns zero (2026-09-02, twice):** `grep -rlE pattern C:\Users\<user>\project` from a
  Python `subprocess` found 0 files with no error. The same call with a forward-slash or relative path found 34. The
  POSIX `grep` reads `\U` and the like as escapes, does not find the folder and does not say so.
- **`grep -r` from the home folder dies early (2026-08-27):** a recursive search started in the user's home hit a
  directory loop inside `AppData`, stopped, and exited 0. `AppData` sorts before most project folders, so they were never
  searched. It returned 1 file; the same search per project returned 41. With `2>/dev/null` even the warning was gone.
- **Bash's working directory does not persist (2026-09-07):** between tool calls the agent's Bash returned to the
  starting folder; three commands without an explicit `cd` failed with "not a git repository" on a path that existed. A
  hook that decided which repository a `git` command belonged to by the reported working directory used the previous
  command's folder and ignored the `cd` in the same line, and denied a commit in an unrelated repository.
- **Hooks run through Git Bash, which eats `$` (2026-07-16):** hook commands such as
  `powershell -Command "$env:PYTHONUTF8=1; py x.py 2>$null"` reach PowerShell after Bash has expanded `$env` and `$null`
  to nothing. The first form runs `py` without UTF-8; the second is a parse error and `py` never runs. Two session hooks
  had been dead since they were written; only `claude --debug` showed `hook [...] failed`.
- **A hook that matches only Bash is blind to PowerShell (2026-09-04):** the same credential read was denied in Bash
  (`test -f ~/.ssh/id_rsa`) and allowed in PowerShell (`Test-Path`), because the hook's matcher was `Bash`. Fixing the
  matcher alone was not enough: the hook's own code also checked `tool_name == "Bash"` and let the call through.

## What helped

- Writing scripts to a file with the editor tool and running the file, instead of a heredoc; or building escapes with
  `chr(92)` and `chr(10)`.
- Forward slashes or relative paths for POSIX tools; and a positive control for any search that returns zero.
- Searching each project folder and counting hits per folder, instead of one recursive search from the home.
- An explicit `cd <repo> &&` or absolute paths in every call; hooks that resolve the folder from the command line.
- No `$` in hook commands: `py -X utf8 x.py` instead of setting `PYTHONUTF8`, and `2>&1 | Out-Null` instead of
  `2>$null`.
- Hooks that inspect shell commands match `Bash|PowerShell`, and check the same list inside their code. The hooks this
  repository installs match both shells (see `adapters/claude-code-settings.json`).

## Limits

Measured on one machine with the versions of Git for Windows, PowerShell and Claude Code current at the time. The
heredoc behaviour in particular may depend on how the agent passes the command to Bash; testing it once with a known
string is cheap.
