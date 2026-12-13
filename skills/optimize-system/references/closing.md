# Finish or go on?

Brief for a fresh agent that did not take part in the review. Whoever did the review does not answer these questions: they
always find it is done.

It receives: the report, the parts folder, the inventory, the code root, the round number and the answers of the previous
round, if there was one. It only reads and answers. Each "yes" carries its proof (a command and what it gave, a path with a
line, a figure from the report). A "yes" without proof is a "no". "Not applicable" carries its reason.

| # | Question | How it is checked | If it is "no" |
|---|---|---|---|
| 1 | **Was everything looked at?** | `inventory.py status` gives 0 not looked at, and the zones in the inventory are the ones the report promises to review (a misspelled zone does not get in) | Read what is missing |
| 2 | **Was it looked at for real?** | `inventory.py sample` picks 12 functions marked "ok". Read them without looking at their reason first and write, for each one, what it does and what it costs in one line; then look for something worth it | If you find something a journey would feel, another reader reads that whole part |
| 3 | **Was what is not a function looked at?** | The report says what it found in each one: startup, configuration and options, dependencies, stored data and its size, network, what runs in the background, and what happens with a long, damaged or half-written file. "Not looked at" only counts if it is in the open items with its reason and what would settle it | Look at the missing ones |
| 4 | **Was what crosses looked at?** | Each journey is followed end to end, from the tap to the result, with the systems it goes through | Follow the missing ones |
| 5 | **Is it known where the time goes?** | The steps of each journey add up to 90 % of what was measured | Measure the unexplained piece |
| 6 | **Is it enough?** | With the fixes in the plan, the sum for each journey reaches its goal | Look in the largest step left; if there is nothing more there, say how far it falls short and why |
| 7 | **Do the findings hold?** | The ones that add up to 80 % of the savings have a test that could have disproved them. Try to knock down the top three yourself; for a saving, check whether the work disappears or only moves | Test them or downgrade them to suspicions |
| 8 | **Was a different way sought?** | Each of the three biggest problems has at least one way out the team had not thought of, with a source, and why or why not | Look for it outside |
| 9 | **Are the comments useful?** | Take three at random: could someone who was not there make the fix without asking anything? Does it say what the person gains and what could break? | Rewrite them |
| 10 | **Is there a loose end?** | Every "should look at", "maybe" or "could not" in the report and in the parts is closed or in the open items with its reason | Close it or write it down |
| 11 | **What would the user ask that the report does not answer?** | Write the three most likely questions and look for them in the report | Answer them |
| 12 | **Can each figure be reproduced?** | Take three "measured" figures: each one points to its output file next to the report, that file says the same, and the report says how many times it was measured and on which commit | Save the output or downgrade it to "estimated" |

## The decision

Return the table with yes, no or not applicable, its proof, and at the end a single line:

- **`FINISH`**: no "no".
- **`GO ON: <questions answered no>`**: the next round does only that; it does not repeat the review.
- **`FINISH WITH GAPS: <which ones>`**: some "no" remain, but the last round changed no answer and brought no finding a
  journey would feel, or what is missing depends on someone else (a permission, money, a different machine). The gaps go
  at the top of the report, not hidden at the end.

Three rounds at most. In the third, `GO ON` is not allowed: the answer is `FINISH` or `FINISH WITH GAPS`. If big things still
show up, the gap is "the system needs to be split into smaller zones" and you say which ones.

Whoever ordered the review saves each answer as is in `<date>-closing-round-N.md`, next to the report.
