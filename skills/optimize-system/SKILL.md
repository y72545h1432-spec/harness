---
name: optimize-system
description: "Reviews a program in depth, function by function, to make it faster, simpler and better: bottlenecks, waits, repeated work, failures and extra steps. Use it for \"it is slow\", \"it takes forever\", \"optimize this\", \"what can be improved\", \"go through it piece by piece\", \"is there a better way\". Not for reviewing a single change or freeing the PC's memory."
---

# optimize-system

Finds what makes the person wait or work more than needed, proves it with numbers and leaves the fix ready. It works for an
app, a website, a script or the harness itself.

> **What matters most.**
> - **What the person waits for comes first**, not the ugliest function. Each finding says which journey improves and by
>   how many seconds.
> - **Measure before giving an opinion.** A cause read in the code is a suspicion until a test confirms it.
> - **Everything gets looked at.** The inventory says which functions are missing; the report gives that number even when
>   it is not zero.
> - **First what can be removed or not repeated; speeding up comes after.** Making something faster that should not exist
>   is wasted work.
> - **The one who did the review does not decide it is finished; the questions** of part 6 do.
> - **Finding is not fixing.** You deliver the ranked list and build what the user approves or what the request already
>   included.

## 1. The goal, in seconds

Write down the journeys: what the person really does (open a file, change something, undo, build a report, call an API). For each
one, how long it takes today, with what material, and how long it should take.

| The person… | Should feel | If that is not possible |
|---|---|---|
| presses a button | instant: under 0.1 s | answer at once and work in the background |
| asks for a small change | without losing the thread: 0.4 to 1 s | show first the part they are looking at |
| waits for something big | under 10 s | say how much is left, allow cancelling and let them do something else |

The competition also sets the goal: if another program opens the same thing in 2 seconds, 50 is not "normal".

Before reading code, look for what the project already knows: measurements, research, the backlog and decisions about
speed. What was recommended and nobody applied is the cheapest finding there is; what was tried and failed is not repeated.

Measure with the real program and real-size material (short, normal and long), three times, with the machine idle: if
another suite is running, wait or say so. If the project has no command that measures its journeys, **building it is the
first thing you deliver** (it is part of finding, not a fix: it does not touch the program); without it nobody will know
whether something improved. Break each journey into steps until 90 % of its time is explained. With Python, `cProfile`; with
spawned processes (a compiler, git, a model), the time of each one.

## 2. The inventory: piece by piece

```
py -X utf8 <skill>/scripts/inventory.py scan <root> --only <folders> --ledger <project>/docs/performance/reviewed.jsonl
py -X utf8 <skill>/scripts/inventory.py split <parts> --ledger … --lines 1500
py -X utf8 <skill>/scripts/inventory.py merge <parts> --ledger …
```

`scan` keeps what was already looked at, also in other zones, and reopens only what changed: the second review costs a
fraction. It splits Python and JavaScript or TypeScript function by function; other code comes in as a whole file that is
read too, and it says which generated folders it left out. A zone that matches nothing stops it. `merge` sorts the findings
by seconds and exits with 1 while any function is missing or a finding lacks its data.

One fresh reader per part: a sub-agent with its model stated, two at a time at most, checking free memory right before
launching each one against your machine's floor. Its brief is `references/reader.md` with the blanks filled in; the most
expensive part of the journey goes first and with the model that reasons best. Say how many parts there are and what they
cost before launching more than six. If the request is about one zone, inventory that zone and what it calls, and say what
was left out.

The readers see functions; **you look at what crosses them**: the same work done in two places, a journey that hits the disk
three times, two systems doing the same thing, a lock that slows everyone down.

## 3. The questions, in order

Ask them of each journey, system and function. The order matters: the ones at the top save more and cost less.

1. **Is it needed?** What happens if it is removed?
2. **Was it already done?** A result that can be stored and recognized by its content. Opening, undoing and going back
   should almost never compute anything.
3. **Does it do too much?** The whole file when one piece changed, the whole list when ten items are shown, final quality
   for a quick preview.
4. **Does anyone wait without need?** What can run in the background, in parallel, ahead of time or after showing the first
   thing.
5. **Is it done by what does it best?** Graphics card, library, format, algorithm, one call instead of a hundred.
6. **Who carries the hard part?** Every step the person takes that the program could take.
7. **What fails?** Silent errors, memory or disk that keep growing, what cannot be cancelled, what breaks with a long file.
8. **Is there a better way out there?** For the three biggest problems, look for how the best in the trade solve them, with
   a source. In familiar code the team repeats its own idea.

`references/patterns.md` lists the patterns that show up most and how to test each one.

## 4. Test what you believe

Take the findings that add up to 80 % of the savings. For each one, run the smallest test that could **disprove** it: a
prediction with a figure, a single thing changed, before and after under the same conditions. Test outside the live code.
Also write down what did not work, so nobody repeats it.

A saving that changes the result (quality, precision, what gets stored) is not a free saving: say how much it changes and
who decides.

## 5. The delivery

A report in `<project>/docs/performance/<date>-<topic>.md`:

- **The journeys:** today, goal and with the fixes, with material and machine. Every "measured" figure points to its output
  file saved next to the report and says how many times it was measured; one without that is "estimated".
- **The findings, ranked by seconds saved × how often it happens ÷ effort.** Each one: where (`path:line`), what happens,
  `measured`, `estimated` or `read`, how much it saves and in which journey, the simplest fix that works, what it could
  break and how it is checked.
- **A short plan:** the few changes that together reach the goal. If three findings share a root, it is one fix.
- **What was not looked at** and what could not be measured.

To the user, in plain words: what will feel different, not function names. What is not done now goes to the backlog,
ranked by benefit.

## 6. Finish or go on?

With the report written, a fresh agent that did not do the review (a reviewer, with its model stated) answers the twelve
questions of `references/closing.md`, each with its proof: whether everything was looked at and for real, what is not a
function, what crosses, whether the time is explained, whether it reaches the goal, whether the findings hold, whether
another way was sought, whether the comments are useful, which loose end is left, what the user would ask and whether each
figure can be reproduced.

Its answer rules: `GO ON` opens another round only with what failed; `FINISH` closes; `FINISH WITH GAPS` closes and the gaps
go first in the report. Three rounds at most; in the third, `GO ON` is not allowed. Each answer is saved as is next to the
report, and the report carries the table of the last round.

## 7. Fix, if asked

One fix per change, with the test first. It is done when the journey was measured again, the result is the same as before
(or the difference is approved) and the new figure is written down. If what was predicted did not improve, undo it and say
so. A fix may uncover the next bottleneck: measure again before choosing the next one.

## Limits

- Nothing that costs money, publishes, deletes or lowers quality without the user's yes.
- Tests and guards are not loosened to gain time. A slow guard is a finding.
- Measuring scripts use copies and test data, never the person's work.
- Read and measure a fixed commit, in your own copy: if another session works in that copy, the lines shift and the
  measurements mix versions.
- The goal is a figure, not "perfect": what saves less than it costs to do is written down and left.
