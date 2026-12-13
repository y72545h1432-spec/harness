---
name: design-large-feature
description: "Use on your own, without asking, before coding something that changes a contract with the user or with their data: format on disk, MCP tool or schema, installer or updater, accounts, payments. Also when asked to design, specify or plan a feature in depth and have it reviewed. Writes the short feature-spec, and an agent that did not write it reviews it. Not for fixes, medium features, code already written or attacking a decision."
---

# design-large-feature

Put in writing what is expensive to correct later, and nothing else. It delivers a `feature-spec` reviewed by an agent that did
not write it.

It does not implement, review code or say whether it works, judge the wording or flow of a screen, plan the product or attack a
single decision.

## When it applies

When a mistake cannot be undone with a `revert`, because somebody else already has it: a format on disk, an MCP tool or schema,
a config that another part depends on, an installer or updater, accounts, payments. Touching many files, adding a dependency or
not fitting in one session is not enough.

Decide by reading the request and the code, without asking. It is the first thing you write: `applies: <the contract that
changes>` or `does-not-apply: <why>`. If it does not apply, the page below is enough, with no design reviewer, and the normal
flow goes on. If the user asks for the design, do it even when it does not apply.

## The page: every time this guide is opened

What the person will be able to do, when it is ready (something that can be checked) and what it can damage. And for each piece,
these questions, which are the laws of UX applied to systems:

| Question | If the answer is bad |
|---|---|
| What breaks if it does not exist? (Occam) | "Nothing serious": do not build it |
| Who carries the hard part? (Tesler) | "The person" or "a list somebody has to maintain": give it to the AI or to the program |
| Does it take anything reasonable and return something checked? (Postel) | Open the input and tighten the output. Bad data is sent back, not guessed |
| Is it among the few things that give almost all the result? (Pareto) | It waits its turn |
| What goes away in exchange? (Hick) | If nothing does, say why it is worth adding |

These questions trim what the agent adds, not what the user asked for: that is done in full, or you tell the user what is
superfluous and why. They do not remove what prevents a harm that cannot be undone either: losing work, leaking data, spending,
publishing.

## What the spec adds, if it applies

- **The contract:** how it is today, how it will be and what happens to what already exists (an old project, an earlier version).
- **What was rejected,** each option with its reason in one line.
- **How to go back** and how to check it, with the test that goes first.
- **Each figure it sets** (cap, threshold, duration) with `depends on: <case>` or `same for all, because <reason>`: a single
  figure forces on everyone what is right for one case. A figure that belongs to a professional field also needs its source;
  until it has one, it stays open and the status is `not-approved`.
- **What is open,** and what closed each question: `source: <path or url>`, `decided: <reason>` or `user: <question>`. The user
  gets only what is theirs (money, publishing, credentials, deleting, messages to other people, personal taste), all together in
  the final message.

It goes in the folder where the project already keeps its specs or, if there is none, in `docs/specs/`, as
`<date>-<topic>-design.md`: a single file. It starts with its status: `approved`, `approved-except-user` or
`not-approved: <what is missing>`.

## The review

One, of the whole spec, by a new read-only subagent on the most capable model you have. It gets the spec, what the user asked for
in their own words and the paths of the code, never the summary of the author. Its task carries a cap on what it reads and on
what it returns, and the path to the record if the spec cites something measured.

It answers what fails and what is superfluous. What is serious gets corrected, and somebody who did not write the correction
rereads it, twice at most. If something serious is still left, the status is `not-approved` and you say so, because a spec that
looks finished and is not is the one that gets built wrong.

## Done when

- the first line says whether it applies; sign: `applies:` or `does-not-apply:` before anything else is written
- no piece goes in without its harm; sign: each piece of the spec says what breaks without it and what goes away in exchange
- the contract can be undone; sign: the section says what happens to what already exists and how it is reverted
- somebody else reviewed it; sign: the report of the reviewer is cited, with each serious finding corrected or in the status
- the user was asked only for what is theirs; sign: 0 questions about judgment or architecture in the chat

## This skill failed if

The spec is longer than the code it describes; it holds a piece nobody would miss; it trimmed something the user asked for without
telling them; it does not say `not-approved` with something serious still open.
