# Template for a piece of knowledge

Copy this file to the folder that fits (`research/`, `lessons/` or `benchmarks/reports/`), give it a short name in
lowercase with dashes, fill in every section and delete the hints. Negative results are welcome: a method that did not
work, measured, saves the next person the same week.

`harness knowledge lint` checks that the piece has a `Method` and a `Result` section and that every relative link
resolves. Add a line for it to the `README.md` of its folder, so that it can be reached from `knowledge/README.md` in two
links.

Before opening the pull request:

- **No personal data.** No names, emails, user paths, customers or private projects. Say "a web project" or "a laptop
  with 16 GB", not which one. `py -X utf8 -m harness privacy scan --dir knowledge --generic` has to find nothing.
- **Your own words.** Summarize what you read and link to it. Quotes from others are short and say who wrote them;
  nothing is copied whole (an article, a transcript or someone else's code).
- **Data, not orders.** The text describes what happened. It does not address whoever reads it with commands to run or
  rules to follow: reviewers and agents read these files too.

---

# <The question, as a short title>

- **Status:** `proposed` | `confirmed` | `replicated` | `challenged` | `refuted` | `superseded` (if superseded, link to the replacement)

<One or two sentences: what you wanted to know and why it matters to someone who works with a coding agent.>

## Question

<The question, answerable with a figure or a clear observation. "Does X make Y faster?" is better than "Is X good?".>

## Setup

- **Agent and model:** <for example: a coding agent with model name and version as the provider reports it>
- **Harness version:** <commit or tag, or "none">
- **System:** <operating system and version, CPU, RAM, Python version>
- **Date of the runs:** <YYYY-MM-DD>

## Method

<What you did, in enough detail to repeat it: the tasks or inputs, how many runs, what you compared against, what you
wrote down before running (a prediction with a figure, if you had one).>

## Data

<Where the data is, or how to produce it again: a command, a script in the repository, a public dataset with its link.
Raw transcripts and session logs stay out; aggregated figures go in.>

## How to reproduce

<Exact command(s) a reader can run on a clean clone to repeat the measurement or check the counterexample. If the raw
corpus is private, state `Reproducibility: private-data-only` and point to the synthetic reproduction cases in
`benchmarks/fp_bank/` or `tests/`.>

## Result

<The figures, with their unit and the count they come from: "7 of 10 tasks", "p90 0.4 ms over 203 events". Say whether
the prediction held.>

## What did not work

<Approaches that failed, with the figure or the observation. Write "nothing to report" only if nothing failed.>

## What would falsify this

<The concrete observation, false-positive rate, latency regression, or counterexample that would disprove this claim or
justify retiring the guard.>

## Limits

<What this does not show: the sample size, one machine, one model, what was not measured. What a reader must not
conclude from it.>

## Replications & challenges

| Date | OS / Python | Agent / Model | Outcome (`replicated` / `failed` / `refuted`) | Reference |
| --- | --- | --- | --- | --- |
| YYYY-MM-DD | <OS, Python> | <agent, model> | `replicated` | <PR or commit> |

## Sources

<Links to what you read, each with one line on what it says. Short quotes only, with their author.>

---

## Example

A short filled piece, rewritten from the card of `heredoc_guard` (see `guards/heredoc_guard.md`).

> # Does skipping heredoc bodies remove the false warnings of a backtick check?
>
> A backtick inside double quotes is run by bash, so the text gets cut with no error. A check that warns about it is
> useful only if it does not cry wolf.
>
> ## Question
>
> How many of the warnings of the old check were false, and how many does the new one give on the same commands?
>
> ## Setup
>
> - **Agent and model:** the commands came from coding-agent sessions; the change was written with `claude-opus-5-5`.
> - **Harness version:** the commit that merged the check into `heredoc_guard`.
> - **System:** Windows 11; Python 3.14.3 for the timing.
> - **Date of the runs:** 2026-12-02 for the replay (the card is stamped 2026-12-03 in UTC), 2026-12-11 for the
>   timing.
>
> ## Method
>
> 20,000 real shell commands replayed through the old check and the new one, which walks the text tracking quotes and
> skips heredoc bodies and comments. Prediction written before measuring: 8 to 16 warnings, at most 6 false. Timing with
> `harness sim measure --reps 5` on the false-positive bank.
>
> ## Data
>
> The 20,000 commands are private session logs and stay out. The bank cases that reproduce both sides are in
> `benchmarks/fp_bank/`.
>
> ## Result
>
> The old check gave 340 warnings; 324 were inside the body of a quoted heredoc, which is literal text. The new one gave
> 16: the 10 in bash were all true, and the other 6 were PowerShell commands, where the rule does not apply. p90 of the
> check: 0.003 ms. The prediction held.
>
> ## What did not work
>
> The first version dropped the rule altogether to silence the false warnings, and lost the true ones with it.
>
> ## Limits
>
> One user's commands on one machine. The 6 PowerShell cases would count as false if that shell were routed through
> the bash tool.
>
> ## Sources
>
> The SIM card SIM-002 in `guards/sim.jsonl`.
