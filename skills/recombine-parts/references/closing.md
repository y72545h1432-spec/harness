# Finish or go on?

Brief for a fresh agent that did not take part in the search. Whoever searched does not answer these questions: they
always find it is done.

It receives: the report, the folder with what the readers brought, the catalog, the round number and the answers of the
previous round, if there was one. It only reads and answers. Each "yes" carries its proof (a command and what it gave, a
path with a line, a figure from the report). A "yes" without proof is a "no". "Not applicable" carries its reason.

| # | Question | How it is checked | If it is "no" |
|---|---|---|---|
| 1 | **Is the shape well written?** | It is there in its three ways (plain, abstract and reversed) and none uses words of the problem's field | Rewrite it and search again |
| 2 | **Was the search done in the three circles?** | The report names what it found in your own systems, outside digital and outside the digital, with how many candidates and from which fields | Search in the missing one |
| 3 | **Was the search really far?** | At least a third of the candidates come from fields that share no words with the problem's. Count them yourself | Send a reader to two more far fields |
| 4 | **Was what is used taken apart?** | Each piece in a proposal has its parts in the catalog (`catalog.py tree`), the part that does the work and its assumptions | Take it apart |
| 5 | **Was combining tried?** | At least one proposal joins parts from two sources, or the report says why no fusion works here | Try a fusion |
| 6 | **Does each proposal have its test?** | A prediction with a figure written before and the result saved next to the report; the "read" ones are marked so and do not go first | Test it or downgrade it to "read" |
| 7 | **Do the best ones hold?** | Try to knock down the top three yourself: does the piece's assumption hold in the destination? Is there a reason written in the code for not doing it that way? Does the work disappear or only move? | Downgrade it or correct it |
| 8 | **Can what comes from outside be used?** | Each piece of outside code has a license that allows it, a security review and zero cost; each idea, its source | Remove it or mark it "idea only" |
| 9 | **Did the catalog grow well?** | `catalog.py stats` before and after; the new pieces have a shape without words of their field; each test was recorded with `use`, also the ones that failed | Complete it |
| 10 | **Are the comments useful?** | Take three proposals at random: could someone who was not there build it without asking anything? Does it say what the person gains and what could break? | Rewrite them |
| 11 | **Is there a loose end?** | Every "should look at", "maybe" or "not found" in the report and from the readers is closed or in the open items with its reason | Close it or write it down |
| 12 | **What would the user ask that the report does not answer?** | Write the three most likely questions and look for them in the report | Answer them |

## The decision

Return the table with yes, no or not applicable, its proof, and at the end a single line:

- **`FINISH`**: no "no".
- **`GO ON: <questions answered no>`**: the next round does only that; it does not repeat the search.
- **`FINISH WITH GAPS: <which ones>`**: some "no" remain, but the last round changed no answer and brought no new
  proposal worth it, or what is missing depends on someone else (a permission, money, a different machine). The gaps go
  at the top of the report.

Three rounds at most. In the third, `GO ON` is not allowed: the answer is `FINISH` or `FINISH WITH GAPS`.

Whoever ordered the search saves each answer as is in `<date>-closing-round-N.md`, next to the report.
