# Open questions

Unresolved questions about this harness where measurements, replications, or counterexamples from other machines,
agents, and workflows are welcome. Every question below is meant to be answered with data — including negative results
or refutations of current defaults.

See [`TEMPLATE.md`](TEMPLATE.md) for how to write up a finding and [`../CONTRIBUTING.md`](../CONTRIBUTING.md) for the
pull-request gate.

## Active questions

| ID | Question | Current state | What would answer or falsify it |
| --- | --- | --- | --- |
| OQ-01 | Can `Grep` graduate out of Claude Code shadow mode without breaking the `< 5%` false-positive cap? | Shadow-only in `LEGACY_MATCHER` (`bridge.py`), so `Grep` over `.env` is currently allowed. | Replay + `fp_bank` cases measuring false positives and `p90 < 50 ms` on real `Grep` calls. |
| OQ-02 | Does reactive memory recall on `PrePrompt` improve task pass rate without inflating tokens or injecting stale rules? | Disabled (`MEMORY_AUTO_RECALL = False` in `bridge.py`) after unfiltered keyword recall caused contradictions. | Paired benchmark comparing topic-triggered, authority-filtered recall (excluding superseded entries) against recall-off. |
| OQ-03 | Which guards have higher false-positive rates or regressions on Linux and macOS compared to Windows? | Windows is primary; POSIX support is experimental (`ubuntu` CI job is advisory). | Replications of `pytest`, `harness sim measure`, and real-session `fp_bank` cases on Linux/macOS. |
| OQ-04 | Do temporary human-authorized escape hatches (e.g., 30-minute phrase-unlocked gates in runtimes without `ask`) reduce friction without weakening safety? | Runtimes without `ask` (such as Antigravity) convert `ask` to hard `deny`. | Prototype + adversarial test suite proving an agent cannot self-authorize the gate. |
| OQ-05 | Are there remaining shell or path-normalization bypasses across `aux_hooks.py`, `credentials_guard`, and `confirm_guard`? | Five audit bypasses were closed with regression tests in `tests/test_security_bypasses_audit.py`. | Any reproducible counterexample submitted via the Bypass Challenge issue template or a PR adding a failing test. |
| OQ-06 | How much wall-clock overhead does hook startup add across Python 3.12, 3.13, and 3.14 on different hardware? | Measured on one Windows 11 laptop (~0.6–0.9 s per call). | Timed runs across Python versions and OSes with median, `p90`, and `max` per hook event. |

## How to challenge an existing claim

1. Pick any guard page under [`guards/`](guards/README.md) or finding under [`lessons/`](lessons/README.md) or
   [`benchmarks/`](benchmarks/README.md).
2. Run its reproduction command (or add a minimal counterexample to `benchmarks/fp_bank/` or `tests/`).
3. Open an issue using the **Replication or Challenge** or **Bypass / Miss** template, or open a pull request adding
   your row to the piece's **Replications & challenges** table.
