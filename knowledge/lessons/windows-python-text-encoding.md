# Text encoding on Windows breaks scripts and suites quietly

Windows consoles and several Windows defaults still use a legacy code page (cp1252 on a Western European system), not
UTF-8. Agents write a lot of non-ASCII text (accents, arrows, emoji in logs), and the usual fixes have their own traps:
some fail far from the cause, and some turn a whole test suite into zero tests with no red.

## Method

Python 3 tools and their tests run by coding agents on Windows 11, and a PowerShell wrapper run by the Task Scheduler,
August and September 2026. Each case was reproduced by running the same code with and without the fix, and by reading
the bytes that arrived.

## Result

- **`subprocess.run(..., text=True)` decodes with the system code page (2026-08-12):** without `encoding=`, the parent
  decodes the child's UTF-8 output as cp1252, whatever `PYTHONIOENCODING` the child gets. Bytes such as `0x81` or `0x9D`
  raise inside `subprocess` and leave `stdout` as `None`, so the error shows up later as a `TypeError` at an assertion.
  Other bytes decode to mojibake without error: 9 tests with ASCII-only assertions stayed green on garbled text. The
  tenth test, the first whose assertion had an accent, caught it.
- **Re-wrapping `stdout` at import time empties the suite (2026-09-04):** replacing `sys.stdout` with a UTF-8
  `TextIOWrapper` at module level closes the temporary stream pytest uses for capture. Collection died with
  `I/O operation on closed file`, and the summary read `no tests ran`: 32 green tests became 0 without one red.
- **Wrapping `stdout` twice closes it (noted 2026-09-04):** when a module that wraps `stdout` imports another that also
  wraps it, two wrappers share one buffer; the first is garbage-collected and closes it. The next `print`, in innocent
  code, fails with `I/O operation on closed file`. It happened twice in one day.
- **A `.ps1` without a BOM under the Task Scheduler (2026-08-06):** the scheduler runs Windows PowerShell 5.1, which
  reads a BOM-less script in the legacy code page; accented text came out garbled. PowerShell 7 assumes UTF-8, so the
  script looked fine when run by hand.

## What helped

- Always passing `encoding="utf-8"` (and an `errors=` policy) to `subprocess.run` with `text=True`.
- At least one test whose assertion contains a non-ASCII character, so a decoding fault cannot stay green.
- Making the console safe inside a function called from `__main__`, using `sys.stdout.reconfigure(encoding="utf-8")`,
  which is idempotent, instead of wrapping the stream at import time.
- Saving PowerShell scripts that a scheduled task runs as UTF-8 with BOM, and testing them the way the task runs them.
- `py -X utf8` turns on Python's UTF-8 mode for a whole run.

## Limits

The code page depends on the system locale; the byte values above are for cp1252. The cases were seen on Python 3.12 to
3.14. PEP 686 plans UTF-8 mode as the default from Python 3.15, which would change the `subprocess` case; that was not
tested here.
