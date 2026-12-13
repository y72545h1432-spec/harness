# The exit code after a pipe belongs to the last command

Trimming output to save context (`| tail`, `| Select-Object -First 6`) is a common habit with coding agents. It also
turns any gate into a permanent exit 0: in Bash `$?` after a pipe is the status of the last command, and `tail` almost
never fails. The bias only goes one way: a pipe cannot invent a failure, it can only hide one.

## Method

Seen while checking a TypeScript web project with an agent on Windows 11, in Git Bash and in PowerShell 7, on
2026-08-11 and 2026-08-12. The same commands were rerun without the trimming to compare. The third variant was seen on
2026-09-07 in Git Bash, in a loop over five Python check scripts, and rerun with the code saved on the next line.

## Result

- **Bash (2026-08-11):** `npm run typecheck 2>&1 | tail -12; echo "exit=$?"` printed `exit=0` with two `TS2352` errors
  printed just above it.
- **PowerShell (2026-08-12):** `npm test 2>&1 | Select-String ... | Select-Object -First 6` followed by
  `"exit=$LASTEXITCODE"` printed `exit=0` with `Test Files 1 failed` two lines above. `Select-Object -First N` stops
  the pipeline as soon as it has N items, so the native command is no longer awaited and `$LASTEXITCODE` does not hold
  its code. With a larger `-First` the same pipeline printed `exit=1`: the false green is intermittent.
- **Without a pipe (2026-09-07):** `echo "$(basename $g) EXIT=$?"` printed `EXIT=0` for five scripts, and one of them
  printed a failing verdict. The substitution `$(basename $g)` runs before `$?` is expanded, so the code shown was the
  one of `basename`. With `rc=$?` on the next line, that script gave 1.

## What helped

- In Bash, `${PIPESTATUS[0]}` gives the status of the first command of the pipe.
- Saving the code in a variable on the very next line (`rc=$?`), before anything else runs, also outside a pipe.
- PowerShell has no equivalent. Writing the whole output to a file first (`cmd 2>&1 | Out-File $log;
  $code = $LASTEXITCODE`) and filtering the file afterwards keeps the code; `Out-File` drains the pipeline,
  `Select-Object -First` does not.
- In both shells, a positive count that does not depend on the exit code (number of files checked, number of messages
  in a JSON report) is evidence; a trimmed exit code is not.

## Limits

Measured with one project and the shells shipped with Git for Windows and PowerShell 7 at the time. The PowerShell
behaviour depends on timing, so a single run that shows `exit=1` does not prove the pipeline is safe.
