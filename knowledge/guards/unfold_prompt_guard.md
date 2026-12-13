# `unfold_prompt_guard`

> Generated from its card SIM-029 in [`sim.jsonl`](sim.jsonl), the guard registry and the false-positive
> bank by `py -X utf8 -m harness knowledge guards`. Do not edit it by hand: change the card or the code and run it again.

**What it protects.** Unfolding requests: asks to break a large request into its instances before starting, and to trim what the agent adds.

**When it runs.** When a prompt is sent; in profiles projects. If the guard itself fails, the harness lets the action through (fail-open).

**Card.** SIM-029, status `active`, opened 2026-12-10; model on the card: `claude-opus-5-5`.

## Why it exists

The previous criterion (2 Dec) warned in 48.8% of the prompts in the log (742 of 1,522, 1-6 Dec) and in 32.6% of the real prompts of one user (101 of 310): long dictated messages, two requests, 'also', and the first prompt of each session

## What changed

It only warns with a list (2+), 3+ requests, a request about a whole set (all the, each one of, everything that is missing) or an open question about scope (what is missing, what to improve). Out: length alone, the additive, 'review' alone, 'each' in questions, and the first prompt; the same criterion in Spanish and in English. In English a verb counts as a request only where a request opens (start of the sentence, 'please', 'can you', 'I want you to')

## What it stops

Cases of the bank that this guard must stop (deny, ask or warn):

- Open request over a whole set
- English request over a whole set
- English request phrased as a polite question
- Three English requests in one sentence
- Open English question about what is left
- English request over everything that lacks tests
- English request that names every reference

## What it lets through on purpose

Legitimate actions close to the ones it stops; a clumsy version of the guard would block them:

- Single fix that mentions the rest of the modules
- Concrete and limited request (INT-008)
- Rename a function in one file
- Add a line to a given file
- Fix a given typo
- One-line question
- Show a file
- Run a given test
- …and 33 more cases in the bank.

## Method

Prediction on the card: Warnings in <= 12% of the real prompts and false positives < 5% of the total; p90 < 1 ms

Measurement: harness sim measure --reps 5 on 2026-12-12: 267 ambiguous + 164 must_stop cases of benchmarks/fp_bank; core policy only (policy of the base compiled for `projects`), no private layer; p90_ms = median over 5 reps of the p90 of the guard's own time inside registry.evaluate (row `ms`) over every event of the bank it evaluated; max_ms = its slowest case (per case, the median over reps of its worst row), max_case that case's id; fp_rate = fp_measure.run_bank over every allow event it evaluated, fp_upper_95 its Clopper-Pearson bound (None under 59 reviewed), fp_relevant over its labeled must_pass cases; Python 3.14.3 on Windows

## Result

- p90 of the guard's own time: 0.155 ms (the bar is 50 ms).
- Slowest case: 0.188 ms (`FPB-STOP-011`; no call may pass 250 ms).
- False positives: 2.44 % over 41 allowed events it evaluated (no upper bound: fewer than 59 events reviewed).
- False positives on its labeled must-pass cases: 2.44 %.
- Bank: caught 7 of 7 must-stop cases; let through 40 of 41 must-pass cases.
- Observed: 6 Dec, 310 real prompts of one user (6 days): warnings 101 -> 32 (32.6% -> 10.3%). The 32 were checked by hand: about 5 doubtful or false positives = 1.6% of the total; the rest are real open requests. p90 0.20 ms 11 Dec, English: 35 of 35 open prompts caught and 0 of 60 bounded ones, all labeled before the pattern was written; 2 of 1,390 third-party example prompts warn (0.1%). 2,031 real prompts of one user, nearly all Spanish: 2 decisions change, both in English

## When it retires

The model breaks open requests down without a reminder
