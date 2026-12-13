# The test harness can lie or leak

Not every false result comes from the code under test. Fixtures, controls and cleanup have their own ways to fail:
they leak state into later tests, write over real files, test a mechanism from inside itself, or race a wall clock.
The symptom usually points at the subject, so the team looks in the wrong place.

## Method

Python and TypeScript suites run by coding agents on Windows 11, August and September 2026. Each case was isolated by
running the failing test alone, by comparing a real file's bytes before and after the suite, or with a small pytest
plugin that records process state between tests.

## Result

- **A call with side effects poisons the rest of the suite (noted 2026-08-30):** six integration tests failed in the full suite and
  passed 89/89 in isolation. A function under test prepended a real tool folder to the process `PATH`, and the test
  class did not restore it; every later test resolved a different binary. There was no `chdir` to search for: the
  leak was an environment variable.
- **`chdir` does not stop absolute paths (noted 2026-08-27):** a fixture did `monkeypatch.chdir(tmp_path)`, but the code wrote to an
  absolute path fixed inside `main()`. Each suite run overwrote a real results file: 170 lines of costly measurements
  (two runs of 605 s and 97 s) were replaced by zeros with the suite green. It showed up hours later in `git status`,
  and only version control saved it.
- **A lock tested from inside the lock (noted 2026-08-12):** a test for an exclusive lock around the verify command ran under that same
  lock, and the "re-entry" marker travelled to child processes through the environment. 6 tests were green without
  taking the lock once. Copying the script to a temporary folder and clearing the marker from the child environment
  closed both holes.
- **A wall-clock limit makes a test flaky (noted 2026-08-28):** a test launched a watcher with a one-minute limit and waited for its
  message. It failed intermittently in the full suite and passed alone (2 of 2), with a fixed test order: under load the
  limit expired first. The assertion then compared against the watcher's "time limit reached" line, so the error message
  never mentioned the limit.
- **A positive control poisons the next assertion (2026-08-13):** in JavaScript a regex with the `g` flag keeps
  `lastIndex` between calls on the same object. A control `expect(re.test(secret)).toBe(true)` followed by
  `expect(re.test(log)).toBe(false)` can pass because the second call starts where the first stopped. The patterns in
  use had no `g`; one line now asserts that none of them does.

## What helped

- Treating isolation as the caller's job: any test that calls real code with side effects restores `os.environ`,
  `sys.path` and module state.
- Output paths as arguments, with the production path only as the default; plus an autouse fixture that compares the
  bytes of real artefacts before and after each test.
- Testing a wrapper of the test runner from a copy outside the tree, without the variables it uses to recognise itself.
- Putting the time limit in the test, by condition (a reader thread with `join(60)`), and an assertion that names the
  timeout when it happens.

## Limits

Each case comes from one suite. The plugin that found the `PATH` leak compares state between tests; it does not find
leaks inside a single test.
