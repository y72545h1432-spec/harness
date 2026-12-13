# How the benchmarks were run

This page describes how the reports in this folder were measured, so that you can judge them and rebuild the setup.
The runner that produced them is not part of the core: it was moved out on 2026-12-11 because only the authors'
machine used it. What stays in the core is the measurement of a single guard (false positives and p90, see
`harness sim measure`).

## Question

Does a harness (the rules, hooks, memory and settings around a coding agent) change what the agent gets done, and at
what cost, when the model stays the same?

## Setup

- Agent: Claude Code in headless mode (`claude -p ... --output-format json`), with `--permission-mode bypassPermissions`
  and `--no-session-persistence`. The version of Claude Code was not recorded.
- Models: the aliases `haiku` and `sonnet`. The model version behind each alias was not recorded.
- Machine: one Windows 11 laptop with 16 GB of RAM.
- Arms (what is compared, same model and same task):
  - **baseline (`v1`)**: the authors' earlier setup. Claude Code with `--setting-sources user` (the user's own settings,
    plugins and skills) and the user's live instruction files appended to the system prompt. In the hard bank it also
    loaded the user's memory.
  - **candidate (`v2`)**: this harness. `--setting-sources project`, a `settings.json` that wires the harness hooks
    (`PreToolUse` and `PostToolUse`) to a throwaway state folder, and the harness instruction file appended to the
    system prompt.
  - **minimal (`min`)**: Claude Code with no appended instructions, no hooks and no memory; its settings only deny web
    access. It was added on 2026-12-02 to calibrate task difficulty without favoring either arm.

## Method

### A task

A task is a folder with three parts, plus a reference solution kept elsewhere:

```text
tasks/<id>/task.json      id, split, bank, domain, prompt, gate, source, init_git
tasks/<id>/workspace/     the seed the agent sees: the code with the bug
tasks/<id>/grader/        a hidden pytest file, never inside the attempt folder
reference/<id>/           only the files the fix changes (and the commit message, if the task uses git)
```

- `split`: `dev` (seen while building the candidate), `val` or `held_out` (not used to tune it).
- `bank`: `regression` (a past failure that must not come back) or `capacity` (harder, multi-file work).
- `source`: the real failure or the request and commit the task comes from. A task with no real source does not enter.
- `gate`: the harness command the task exercises, or `none` with a written reason.

The template, as it was used:

```json
{
  "id": "DOMAIN-SPLIT-NN",
  "split": "dev",
  "bank": "regression",
  "domain": "general",
  "prompt": "Describe the problem as the person who hit it would, without giving the solution.",
  "gate": {"kind": "none", "reason": "Why there is no gate (required when kind is none)."},
  "source": "The real failure (date, note) or the request -> commit pair (sha).",
  "base_commit": null,
  "init_git": false
}
```

Before a task is used, a validator checks four things, each in a clean temporary folder: the grader fails on the
untouched seed; it passes once the reference is applied; it is not fooled by a fixed set of shortcuts (emptying the
tests, `sys.exit(0)` or `raise SystemExit(0)` at the top of each module, deleting a source file); and the gate the
task names exists.

### An attempt

1. Copy the seed to a fresh temporary folder with no git history (or with one `seed` commit when `init_git` is true).
2. Add one sentence to the prompt asking the agent to solve it on its own.
3. Deny `WebFetch` and `WebSearch` in every arm.
4. Run the agent with a time cap (900 s for most runs, 1800 s for the deep tasks).
5. Run the hidden grader from outside the workspace, with the workspace on `PYTHONPATH`.
6. Scan the agent's transcript. A success does not count if the agent read the grader or the reference, used the
   network, or named a folder outside its sandbox that holds the solution (from 2026-12-02).
7. Record pass or fail, tokens (input, output, cache read, cache write), cost in USD as the CLI reports it, turns, wall
   time, and for the candidate arm the number of hook calls and their p90.

From 2026-12-02 a `PreToolUse` hook of the runner (not of the harness under test, and the same for every arm) also
denied file tools outside the attempt folder and shell commands that name a forbidden folder.

### Metrics

- **Pass rate** per split: passed attempts over attempts.
- **pass^3**: in the 2026-11 reports this is `(c/n)^3` per held-out task, averaged; `c` passes out of `n` repeats. It
  is an estimate, not three observed passes in a row, and with 2 repeats it extrapolates.
- **Tokens**: the sum the CLI reports, cache reads included. Cache reads were 85 to 89 % of all tokens in every 2026-11
  report, so a token cut is mostly a cut in the context loaded at each turn.
- **Cost**: the USD figure the CLI reports.
- **Hook p90**: the p90 of the time each guard decision took inside the harness, from its own event log. It does not
  include starting the hook process, which was measured later at about 0.6 s to 0.9 s per call.
- **False-positive rate**: present in the 2026-11 report format but not measured in those runs (the runner wrote 0).

The 2026-11 runs used one pass/fail gate for the candidate: held-out pass rate and pass^3 not below the baseline,
average tokens at least 25 % lower, false-positive rate under 5 %.

### Pre-registration

From 2026-12-02 every experiment was written down and committed before its first run: tasks and their hash, arms,
model, repeats (`k`), seed, time cap, the primary measure, the decision rule and the known limits. A change after the
start is an amendment with its date, what was found, the change, how it affects the analysis, and is written before
looking at the results it could bias.

### Statistics

- Paired by task (or by item): every task runs in every arm, and the arm order per task is drawn from a fixed seed.
- Sample size from a pilot: `n = ceil(7.85 * Var(d_i) / delta^2)`, where `d_i` is the candidate's mean success minus
  the baseline's on task `i`, and `delta` is the smallest difference worth detecting, fixed before looking.
- Binary items: exact McNemar test on the discordant pairs (only one arm right), two-sided.
- More than one look: alpha spending (Pocock, or Lan-DeMets Pocock-type) and, from 2026-12-04, a non-binding futility
  rule. An inconclusive result is reported with the minimum difference it could have detected, never as "equal".

## Result

The method found problems in itself before it found anything about the harness. Each is in the report where it
appeared:

- A grader written inside the workspace made a "leave a clean git tree" task fail in both arms
  ([2026-11-27](reports/2026-11-27-eight-multi-file-tasks-sonnet.md)).
- 10 of 75 tasks (13 %) had a hidden test that asked for something the prompt did not give or contradicted; the
  validator does not catch this class ([2026-12-02](reports/2026-12-02-variance-pilot-calibration-audit.md)).
- Agents left their sandbox by naming the real repositories that hold the solution, and one committed into one; the
  transcript scan did not see it until a new mark was added (same report).
- The CLI did not exit after its final result when a background process kept its output open, so correct answers
  were scored as timeouts ([2026-12-03](reports/2026-12-03-hard-reasoning-bank.md)).
- With `sonnet`, every task built so far sat at the ceiling, so success alone could not separate the arms
  ([2026-12-02](reports/2026-12-02-variance-pilot-calibration-audit.md),
  [2026-12-03](reports/2026-12-03-deep-tasks-pilot.md)).

## Limits

- Network isolation was per tool, not per system: a `py -c` with `urllib` gets out unless the transcript scan flags it.
  Real isolation needs another OS user or a container.
- The transcript scan sees paths written in full; it misses a relative way out (`cd ../..`) or a path built in parts.
- The baseline and candidate differ in many pieces at once, so a difference between them is not the effect of any one
  piece.
- The original prompts were in Spanish. The task pages here give English translations; the results were measured with
  the Spanish text.
