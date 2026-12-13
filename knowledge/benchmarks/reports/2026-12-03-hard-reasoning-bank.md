# 2026-12-03: a hard reasoning bank from public benchmarks, `haiku`

A pre-registered comparison of the two setups on questions where models often fail, and six amendments that show how a
long benchmark run breaks on a laptop. Back to the [index](../README.md).

## Question

The task banks so far were too easy to separate the setups by success (see the
[2026-12-02 calibration](2026-12-02-variance-pilot-calibration-audit.md) and the
[deep tasks pilot](2026-12-03-deep-tasks-pilot.md)). On hard questions with one checkable answer, does the candidate
answer more of them than the baseline?

## Setup

- Agent: Claude Code headless (`claude -p`); version not recorded. Model: alias `haiku` (first; `sonnet` was planned
  after it); version not recorded.
- Arms: baseline (`v1`) and candidate (`v2`), as in [the method](../method.md). In this bank the baseline loaded the
  user's real memory and the candidate ran with an empty memory folder.
- Bank of 132 items, built by a script with a fixed seed:
  - 46 from [BIG-Bench Extra Hard](https://github.com/google-deepmind/bbeh) (2 from each of its 23 reasoning tasks),
    scored by exact match as its official scorer does;
  - 35 from [SuperGPQA](https://github.com/SuperGPQA/SuperGPQA), hard level, up to 3 per discipline in 13
    disciplines, 10 options each (chance is 10 %);
  - 51 closed-answer math problems from [MathArena](https://matharena.ai) sets of 2025 and 2026, compared by exact
    value.
- A second bank of 96 text-only items from [Humanity's Last Exam](https://lastexam.ai): in each of its 8 categories, 6
  multiple choice with a one-letter answer and 6 with an integer answer. Free-form items were left out because their
  official scorer uses a model as judge.
- Items and answers are not in any repository: for license reasons (the Humanity's Last Exam terms ask not to
  redistribute it) and to keep the answers out of the repository. Only ids, sources and answer hashes were committed.

## Method

- Before running: the validator on all 132 (reference answer passes, empty answer fails) and a negative test (a wrong
  answer must fail) on 12 items, 4 per family.
- Paired by item. Primary measure: each arm's success over the 132 and the paired difference. Test: exact McNemar on
  the discordant pairs, two-sided.
- Two looks at most (Pocock, alpha 0.0294 at each): look 1 with `k = 1`; if inconclusive, one fixed extension to
  `k = 3`, analyzed per item as a proportion of 3 with a sign test. Web denied, transcript scan on, 900 s cap.
- Known before running: with 132 items and `k = 1` only a difference of about 10 to 12 points is detectable; telling
  1 % from 3 % would need about 770 attempts per arm unpaired. The harness barely acts on a short-answer question, so a
  tie here says the harness does not change reasoning, not that it does not help agentic work.

## Result

- **Pre-run check.** The validator passed 131 of 132: a math answer of `3^2025` overflowed the scorer's float. The
  math scorer moved to exact comparison at 60 digits, the bank was rebuilt with the same seed (identical manifest), and
  all 51 math items passed again. The negative test: 0 failures in 12.
- **Look 1, `haiku`, `k = 1`** (2026-12-03): baseline 55.3 %, candidate 59.1 %, p = 0.458 (17 items only the
  candidate solved, 12 only the baseline). Inconclusive. Cost: 3.06 against 1.26 USD.
- **Look 2, `haiku`, `k = 3`** (2026-12-04, 792 attempts, the last look): baseline 58.3 %, candidate 59.6 % after
  rescoring (amendment 1), +1.3 points, sign test p = 0.736. Inconclusive. The 95 % interval of the difference is
  -2.8 to +5.3 points, and with 132 items only a difference of about 6.3 points was detectable. Without the rescoring:
  58.1 % against 59.3 %, p = 0.728. Cost: 8.22 against 4.40 USD, and 130.6 against 71.6 million tokens, with about
  the same wall time.
- **Humanity's Last Exam bank, `haiku`, `k = 1`** (96 items, look 1): baseline 35.4 %, candidate 32.3 %, p = 0.607.
  Inconclusive. Cost: 1.76 against 0.76 USD.
- `sonnet` ran only a sample of 6 items (18 attempts), which is not a result. A third arm, the candidate with a
  per-attempt copy of the user's memory (added because the baseline had memory and the candidate did not), ran on both
  banks with `haiku`; the stored record has its runs but no analysis of them against the other two arms.

## What did not work

Six amendments, each written and committed before looking at the results it could affect:

1. **The CLI did not exit after its answer.** 13 `haiku` attempts emitted their final `result` event between 280 and
   832 s, but the process stayed open until the 900 s kill and was scored as a timeout. In 2 of them the answer was
   right. Cause: a background task or a grandchild process (one brute-force script had used 4 h of CPU) kept the output
   pipe open, and the timeout killed only the direct child. Fix: an attempt ends 10 s after its `result`, and the whole
   process tree dies with it (a Windows Job Object). Older attempts were rescored by the same rule for both arms, and
   the unrescored figure is kept.
2. **Attempts shared the temp folder.** 205 of 821 `haiku` attempts wrote to the common temp folder; 13 file names
   were reused by another attempt of the same question. Every reuse created or overwrote the file before reading it, so
   no contamination was seen, but the risk was real. Also, writing the prompt cache was 58 % of the cost, mostly on the
   first turn (baseline median 45 thousand tokens), because the attempt path went into the system prompt and changed
   every time. Fix: one attempt folder per arm and process, empty at start, with `TEMP` inside it.
3. **The hook entry point cost time.** Calling the hooks through the full CLI took a median 0.93 s per call; the light
   entry point the installed harness uses takes 0.6 s and gives the same decisions. On `haiku`, the candidate's hooks
   added 0.6 h to a 20 h run (4.8 calls per attempt on average). `sonnet` was set to use the light entry.
4. **A manual split of the work was uneven** (1.9 h in one process, 8.6 h in the other). Fix: both processes take
   attempts from one shared queue ordered longest first.
5. **The two-look design wasted runs.** A simulation on the `haiku` per-item rates (3,000 replicas per scenario) showed
   it ran the extension 98 % of the time with no real difference (782 attempts on average). For `sonnet` the design
   became alpha spending of Pocock type, `alpha(t) = 0.05 * ln(1 + (e - 1) * t)`, plus a non-binding futility rule (run
   the extension only if conditional power is at least 10 %): about a third fewer attempts (516 on average) with equal
   or better power at +3, +5 and +8 points, and a simulated type I error of 3.6 % to 4.1 %.
6. **The laptop went to sleep.** Without power overnight, 6 attempts showed 1,141 to 12,388 s of wall time against a
   900 s cap. One attempt's computation reached 7 GB and left 0.4 GB free, killing its run at 87 of 96. Queue claims
   stored only a process id, which a reboot can reuse. Fixes: an attempt longer than its cap plus 70 s is an
   infrastructure error and is rerun; the runner asks Windows not to sleep while it runs; each attempt's process tree
   has a 4 GB memory cap; a claim stores the process id and its start time.

A follow-up was pre-registered on 2026-12-04: the candidate at a tagged baseline against the candidate some weeks
later, both run at the same time so they share the model and the API, sign test with alpha 0.05 (detectable
difference about 6 points), and a rule that nobody tunes the harness to items of this bank in between. It has not run.

## Limits: what you cannot conclude

- **Not that the candidate reasons better, nor worse.** Both looks are inconclusive, and the interval at look 2
  (-2.8 to +5.3 points) is too wide to call the two setups equal either.
- **Not a model's capability.** BIG-Bench Extra Hard and SuperGPQA are public and from 2025, and may be in the
  training data. This hits both arms alike, so the paired comparison holds, but the absolute rates are not a measure of
  the model.
- **Not the effect of the harness on coding work.** These are short-answer questions where hooks and rules have little
  to act on.
- **Not the effect of memory.** The baseline had the user's memory and the candidate did not; the arm built to check
  this ran, but its runs were not analyzed.
- `haiku` only: six `sonnet` items say nothing about `sonnet`.
- **Not a cost figure for other work.** The candidate cost about half here, on short-answer questions; the gap
  measures the whole setup of each arm, not one piece.
