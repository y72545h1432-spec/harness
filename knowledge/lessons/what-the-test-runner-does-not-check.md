# A green suite covers only what its runner looks at

A test runner answers a narrower question than "is the code healthy". Some runners do not check types, some let a
focused test silently skip the rest, and a suite can die before it prints the line that says how many tests ran. In
each case below the suite looked green or "mostly fine" while it was not.

## Method

Cases from agent sessions on Windows 11, August and September 2026, each confirmed by provoking the failure on purpose
or by running a second, independent check.

- Vitest with a known type error, then `tsc --noEmit` on the same code.
- Playwright 1.62.1 with a `test.only` left in, then with `forbidOnly: true`; a `.fixme` added, then removed
  (2026-08-12).
- A pytest suite that kills the interpreter from a background Tk thread, read through its log (2026-08-30).
- A unittest file that catches its own `ImportError` (2026-09-07).

## Result

- **Types are not checked by Vitest (noted 2026-08-14):** 25 tests were green with a real `TS2345` inside; Vitest transpiles TypeScript and
  drops the types. Only `tsc --noEmit` found it.
- **Playwright lets `test.only` pass (2026-08-12):** with the default `forbidOnly: false`, a forgotten `test.only` runs
  one test, skips the rest and exits 0. With `forbidOnly: true` the same suite exits 1. A `.fixme` disables a test
  without "skip" in its name, so a lint rule that lists `skip` and `todo` misses it. A `--grep` with no match does fail
  (`No tests found`, exit 1). A file inventory that looks for `*.test.ts` misses Playwright's `*.spec.ts` entirely.
- **The suite dies without a summary (2026-08-30):** the same suite gave `1889 passed, 1 skipped` minutes earlier, then
  died with `Tcl_AsyncDelete: async handler deleted by the wrong thread`. It had printed 2 `F` marks before dying, but
  the final report was lost, so `grep -c "^FAILED"` returned 0 on a run that did have failures. The result varied with
  a fixed test order: adding test files moved the garbage collection and woke the race.
- **The swallowed import accuses the innocent (2026-09-07):** a test wrapped its import in `try/except ImportError`
  and then asserted the module was not `None`. It reported `FAILED (failures=3)`. The code under test had no defect;
  the repository root was missing from `sys.path`. Fixing the path made the 3 pass without touching the code.

## What helped

- Running the type checker on its own, not only the tests.
- Turning on the runner's "forbid focused tests" option, and teaching any lint or inventory every file suffix and every
  way to disable a test that the runner accepts.
- Requiring the summary line (`N passed`) before reading a suite as finished, whatever the exit code says.
- For the Tk crash, the cause was a test that started nine windows and waited for two of them; their background
  threads outlived the test. A teardown that waits for the threads its own test started (compared with a snapshot
  of `threading.enumerate()` taken in `setUp`), and fails with the thread's name after 30 s, closed it: the same
  suite then printed `1896 passed, 1 skipped` with its summary line (2026-08-30).
- Letting a test's import fail loudly; when an optional dependency is missing, a visible skip that names it.

## Limits

Versions matter: the Playwright behaviour was measured on 1.62.1, and runner defaults change. The Tk crash is specific
to a suite that destroys Tk objects from the wrong thread.
