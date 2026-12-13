# Knowledge

Why the rules and guards of this harness exist, what mistakes they prevent and how each one was measured. Every piece
here says what was measured, how, the result with its figure and its date, and its limits; what was not measured is
said, not guessed. Negative results stay: a method that failed, measured, saves the next person the same week.

If you are looking for the reason behind a guard or a rule, start from the table below: every file is at most two links
from this page.

## Index

| Folder | What is in it |
| --- | --- |
| [Guards](guards/README.md) | One page per guard of the core: what it protects, why it exists, what it stops and what it lets through on purpose, its p90 time and false positives, and when it retires. Generated from the SIM cards in `guards/sim.jsonl`. |
| [Evidence](EVIDENCE.md) | Living summary table of all core guards, bank case counts, p90 latency, false-positive rates and reproduction commands. |
| [Lessons](lessons/README.md) | Mistakes that are expensive for anyone who works with a coding agent: when a green result proves nothing, the hard limits of Windows and git, each with its evidence. |
| [Benchmarks](benchmarks/README.md) | The method and the task bank used to measure the harness, and the aggregated reports: what each one measures, with which model, and what cannot be concluded from it. |
| [Research](research/README.md) | Reports on how others solve a problem and which methods hold up. Empty in the first release; they arrive in the first batch. |
| [Profiles](profiles.md) | Which guards, decisions and skills run in the `general` profile and which only in `projects`, and why. |
| [Open questions](OPEN_QUESTIONS.md) | Unresolved questions and falsification challenges where replications, counterexamples and negative results are welcome. |
| [Template](TEMPLATE.md) | The shape every new piece follows, including reproduction steps, falsification criteria and a filled example. |

## How to contribute

Read [`CONTRIBUTING.md`](../CONTRIBUTING.md) first, then copy [`TEMPLATE.md`](TEMPLATE.md) into the folder that fits and add
one line for it to that folder's `README.md`. A pull request with knowledge passes the same CI as code, including:

- `py -X utf8 -m harness knowledge lint`: every piece has a `Method` and a `Result` section, every relative link resolves,
  every `.jsonl` line is JSON, every file is two links from this page, and every guard of the core has its SIM card.
- `py -X utf8 -m harness privacy scan --dir knowledge --generic`: no personal data.

An agent review then checks the evidence, privacy, the rights of the sources it summarizes and any text that tries to
give orders to its reader. A maintainer merges it.

The guard pages are not written by hand: after changing a SIM card or a guard, run
`py -X utf8 -m harness knowledge guards` and commit the pages it writes.
