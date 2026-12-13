# Benchmarks

How the authors measured this harness against their earlier setup, the tasks, which anyone can rerun by hand (the
runner is not part of the core), and what each run did and did not show. Most of what is here is a negative or a
limit: tasks too easy to separate two setups, bugs in the runner, agents leaving their sandbox. Those are the parts
most likely to save you time.

**What entered:** the method, the tasks of the `general` domain (no private project behind them), and aggregate results
from 2026-11-27 to 2026-12-04, each with the model, the date and a section on what you cannot conclude from it. Figures
come from the reports and pre-registrations of that period, translated and stripped of private data. Nothing here was
rerun for this page.

## Method

- [How the benchmarks were run](method.md): arms, task format and template, an attempt step by step, metrics,
  pre-registration and statistics.

## The task bank

Three tasks of the `general` domain, each with its prompt, seed, hidden grader, reference fix and past results:

| task | what it asks | files | split |
|---|---|---|---|
| [E2E-DEV-06](tasks/E2E-DEV-06.md) | a lock that never expires | 1 | `dev` |
| [E2E-HELD-04](tasks/E2E-HELD-04.md) | a secret filter that blocks every mention | 1 | `val` |
| [HARD-HELD-04](tasks/HARD-HELD-04.md) | a message bus with three bugs and one clean commit | 4 | `val` |

To add a task, follow the template in [the method](method.md#a-task) and the [contribution guide](../../CONTRIBUTING.md).

## Reports

| date | report | model | what it measured |
|---|---|---|---|
| 2026-11-27 | [Ten small fixes](reports/2026-11-27-ten-small-fixes-haiku.md) | `haiku` | baseline against candidate on single-file fixes |
| 2026-11-27 | [Eight multi-file tasks](reports/2026-11-27-eight-multi-file-tasks-sonnet.md) | `sonnet` | the same on harder tasks, and a grader bug |
| 2026-11-29 | [Confirmation run](reports/2026-11-29-confirmation-run-sonnet.md) | `sonnet` | the multi-file suite again after a release |
| 2026-12-02 | [Variance pilot, task audit and calibration](reports/2026-12-02-variance-pilot-calibration-audit.md) | `haiku`, `sonnet` | whether the bank can separate two setups; 13 % of tasks broken; agents leaving the sandbox |
| 2026-12-02 | [Agent sessions on a 16 GB laptop](reports/2026-12-02-parallel-sessions-on-16-gb.md) | `sonnet` | how many sessions run at once before the machine is the limit |
| 2026-12-03 | [Deep tasks pilot](reports/2026-12-03-deep-tasks-pilot.md) | `sonnet` | whether a whole-package workspace and a vague prompt make tasks harder |
| 2026-12-03 | [Hard reasoning bank](reports/2026-12-03-hard-reasoning-bank.md) | `haiku` | baseline against candidate on public hard questions, and six runner failures |

In every comparison, "baseline" is the authors' earlier setup and "candidate" is this harness; they differ in many
pieces at once (see [the method](method.md#setup)).

## What was left out, and why

- **Raw runs** (5 files, one row per attempt): only aggregates are published. Some aggregates on these pages (cache
  share, output tokens, per-task results of the `general` tasks) were computed from them.
- **Tasks of private domains** (72 of the 75 tasks of the bank, plus 4 deep-pilot tasks): they come from private
  projects or need a full private source tree. They appear in the aggregates but cannot be rerun from here.
- **Pre-registrations as files** (8): their design, amendments and recorded outcomes are rewritten inside the reports
  above, without the private paths, names and requests they carried.
- **Items of the hard reasoning bank** (132 plus 96): third-party benchmarks with their own licenses; the report links
  to their sources.
- **Results that are not in the record**: the `sonnet` runs of the hard bank (only a six-item sample ran) and an
  analysis of its memory arm. The reports say so instead of filling the gap.
