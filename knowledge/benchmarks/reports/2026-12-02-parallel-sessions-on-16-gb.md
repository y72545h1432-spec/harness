# 2026-12-02: how many agent sessions a 16 GB laptop holds

A pre-registered short protocol to set the limit of coding-agent sessions running at once on one Windows laptop.
Back to the [index](../README.md).

## Question

How many Claude Code sessions can work at the same time on a 16 GB Windows laptop before the machine, not the model,
becomes the limit?

## Setup

- Machine: one Windows 11 laptop, 16 GB of RAM. A web browser stayed open during the runs.
- Agent: Claude Code headless (`claude -p`); version not recorded. Model: alias `sonnet`; version not recorded.
- Arm: candidate (`v2`), this harness, as in [the method](../method.md).
- Work: 20 `dev` tasks of the bank (10 from the harness's own history, 10 from a private project), shuffled with a
  fixed seed; each session starts at its own point in the list and rotates.

## Method

- `N` = 2 and 3 sessions at once, an "editing" profile (each session chains attempts for 30 minutes, then starts no new
  one and waits up to 10 minutes for the one in flight), 3 repeats of each `N`, run in the order 2, 3, 2, 3, 2, 3 to
  spread the drift of the machine. `N` = 1 and `N` of 4 or more were not run, to keep the protocol to about 3 hours
  instead of about 27 for the full grid.
- Each attempt ran in a Windows Job Object, so stopping a run killed its whole process tree.
- Counters every 15 s while running: available memory, committed memory in use, pages per second, page reads per
  second, disk time per transfer, CPU, and working set and private bytes of the agent, `node` and Python processes.
  Source chain: `typeperf`, then `Get-Counter`, then a library fallback; the source used is recorded.
- Safety floor before each attempt: at least 1.5 GB free.
- Stop rules: committed memory above 80 % for 4 samples in a row; less than 500 MB available for 2 samples in a row
  (hard paging); a guard decision slower than the hook timeout (the agent would go on without the guard).
- `N*` = the largest `N` whose median successes per hour (3 repeats) beat the previous `N`, with no hard paging and no
  guard failing open. Operating limit = 70 % of `N*`, rounded down, at least 1.

## Result

Recorded on 2026-12-03. 6 of 6 valid runs: 0 hard paging, 0 guards failing open, 0 stops for RAM.

| measure | `N` = 2 | `N` = 3 |
|---|---|---|
| successes per hour, median of 3 | 133.4 | 194.0 (+45 %) |
| successes per hour per session | 66.7 | 64.7 |
| lowest available RAM | 3.95 GB | 2.21 GB |
| task failures | 0 of 215 | 4 of 314 |

Highest committed memory 74.5 % (under the 80 % stop); slowest disk transfer 43 ms. `N* = 3` and the operating limit is
`floor(0.7 * 3) = 2`. The record gives 701 attempts in all; the per-`N` failure counts above cover 529 of them, and the
record does not say where the rest fall.

A rule in use at the time, "admit a second writer only with 4.0 GB free", would have stopped runs that were healthy:
with 3 sessions free RAM went down to 2.2 GB without paging.

## What did not work

- **The sampler went silent.** `typeperf` stopped writing when processes were born and died, and left two runs blind
  (40.6 % and 98.3 % of the time without samples). They were set aside and repeated. Now a source silent for 60 s is
  replaced by `Get-Counter`, and a run more than 10 % blind does not count; the repeated runs were blind at most 37 s
  out of about 1,830.
- **The browser ate the margin.** An earlier run with 2 sessions stopped at the 1.5 GB floor (1.37 GB free with the
  browser at 4.8 GB) and was repeated.
- One run used the code from before the sampler fix, with the same protocol.

## Limits: what you cannot conclude

- **Not that 3 is the most this machine holds.** `N* = 3` is a lower bound: throughput was still rising and 4 or more
  was not measured.
- **Not the gain over one session.** `N` = 1 was not measured.
- **Not other workloads.** Only the editing profile ran. Idle sessions with many MCP servers, or heavy test suites and
  media tools, were not measured.
- **Not another machine.** One laptop, its own background load (the browser included), one model.
