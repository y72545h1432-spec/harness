---
name: write-agent-instructions
description: "WRITES or REWRITES what a model reads: a prompt, an MCP tool description, AGENTS.md, a subagent brief template, hook text. Use on your own, without asking, for an agent that does not listen, a rule that gets ignored or a prompt that fails. Sorts each rule into limit, criterion or style and says whether being strict helps or hurts. Not for SKILL.md or screen text; applies nothing."
---

# write-agent-instructions

> **Most important first.**
> - **It applies nothing.** It delivers a proposal, the `instruction-set`. Whoever owns the file applies it. This skill does not
>   edit `AGENTS.md`, rules, hooks or code.
> - **A rule without exceptions is not won by writing it louder.** Ask for it in code (hook, test, validation), and let the text
>   give only its reason. If that code does not exist, the rule comes out as `no-verifier`, with the request to whoever owns the
>   code.
> - **Each rule has its level** (`limit`, `criterion` or `style`), and each strict rule names the branch of the table below that
>   justifies it.
> - **The content of a rule belongs to its owner.** Here you decide only the form in which the agent gets it. Changing what a rule
>   requires is up to the user.

It writes text that a model reads many times: the prompt of an agent or of a single call, the description of an MCP tool, a block
of `AGENTS.md`, the definition of an agent, the template of a subagent brief, and the text that a hook gives back to the agent. It
does not judge its own text: whether the new version beats the old one is measured by somebody else.

## When a strict rule helps and when it hurts

In short: a strict rule **helps** when it has no exceptions and code enforces it, when it is concrete and can be checked, and when
it carries its reason. It **hurts** when it lives only in the text and shouts, when it clashes with another, when it piles up with
many more, when it forces a rigid format on a task that needs reasoning, and when it comes from an older model and nobody measured it
again. By default let the model judge, because almost every guideline has exceptions. The strict rule is the exception and needs a
reason.

| Branch | Helps if | Hurts if | Source |
|---|---|---|---|
| where it lives | it has no exceptions and a hook, a deny rule or code enforces it | it lives only in the prompt or `AGENTS.md`: that is context, not configuration, and the model decides | [Claude Code best practices](https://code.claude.com/docs/en/best-practices), [memory](https://code.claude.com/docs/en/memory) (official) |
| emphasis | it is said in a normal tone | it is in capitals or uses words like CRITICAL: recent models apply the rule too much | [Claude prompting](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices), [GPT-5 guide](https://developers.openai.com/cookbook/examples/gpt-5/gpt-5_prompting_guide) (official) |
| reason | it gives its reason in one sentence, and the model generalizes from it | it is a bare "never" | [Claude prompting](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices) (official; one example, no figure) |
| concreteness | it is concrete and can be checked, such as an exact indentation | it is vague, such as "format it well" | [memory](https://code.claude.com/docs/en/memory) (official), [IFEval](https://arxiv.org/abs/2311.07911) (paper) |
| clash | each possible clash has its winner written in the text | two rules clash: GPT-5 spends reasoning on making them fit, and Claude may follow either one | [GPT-5 guide](https://developers.openai.com/cookbook/examples/gpt-5/gpt-5_prompting_guide), [memory](https://code.claude.com/docs/en/memory), [Model Spec](https://model-spec.openai.com/2026-08-18.html) (official) |
| quantity | the forced set is small and the context file short (under 200 lines) | there are many at once: some are left out. With 500 instructions the best model followed 68 % | [memory](https://code.claude.com/docs/en/memory) (official), [IFScale](https://arxiv.org/abs/2507.11538) (paper; 2025 models, keywords and not rules of conduct) |
| format | the task is classification | the task needs reasoning: a strict format makes it worse | [Let Me Speak Freely?](https://arxiv.org/abs/2408.02442) (paper; 2024 models) |
| steps | with reasoning on, a general instruction | a step by step plan written by hand, or fragile if-else logic | [Claude prompting](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices), [context engineering](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents) (official) |
| examples | 3 to 5 varied examples of what you want | a list of what you do not want or of edge cases; too many examples overfit | [Claude Opus 5 prompting](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-opus-5), [Gemini strategies](https://ai.google.dev/gemini-api/docs/prompting-strategies) (official) |
| expiry | it is measured again with each model | it comes from an older model: asking for a last verification causes too much of it, and "report only what is serious" is taken literally | [Claude Opus 5 prompting](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-opus-5) (official) |
| order | the concrete instruction goes at the end, after long data | the request goes before a long block of data | [Claude prompting](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices), [Gemini strategies](https://ai.google.dev/gemini-api/docs/prompting-strategies) (official) |
| measuring | a test set with held-out cases decides | it is decided by eye, on the cases the author saw | [writing tools for agents](https://www.anthropic.com/engineering/writing-tools-for-agents) (official), [IFEval](https://arxiv.org/abs/2311.07911) (paper) |

Two consequences for daily work. A JSON that code has to read is a `limit`: the parser checks it, not the emphasis of the prompt. And
the order between layers (user, project, task) is not guaranteed in Claude Code, so the text says which one wins.

**What the sources do not support, and so is not used as a rule:**
- None measures that a reason works better than a bare "never". It is guidance with one example; your test set gives the figure.
- None measures that breaking a `criterion` with a written reason improves the result, or says there are exactly three levels. Both
  are decisions of this method. A priority written in prose is not enforced by anything.
- The papers measure models from 2023 to 2025. Read their results as "of that model".

The scope of each branch is in `references/sources-by-branch.md`.

## The table of rules: three levels

- **`limit`**: only if the rule admits no exceptions. The question is "does it have exceptions?", not "is it important?". It has
  `verified by: <path:line>`, with the test, hook or code that checks it, or `no-verifier` with the request to whoever owns the code.
  In the text it goes without capitals and with its reason. A hook of type `prompt` or `agent` is not a verifier, because it is not
  deterministic. There must be few: if you get many, most are preferences.
- **`criterion`**: it has `because:` in one sentence and `priority:`, a whole number not repeated in the set (1 wins over 2). It can be
  broken if the reason is written down. Nothing enforces that priority, so the text says in words which one wins in each known clash.
- **`style`**: the taste of the user as a starting point. It has no priority, and an explicit request from the user or a `criterion`
  overrides it.
- A rule between `limit` and `criterion` is a `criterion`.

## What it delivers: the instruction-set

The template is in `references/instruction-set.md`.

- **The text**, ready for its place, with the path where it goes.
- **The table of rules.**
- **The `eval-set`**: 10 cases or more, with at least 3 clashes between rules and at least 2 out of scope; the rest should follow the
  instructions. Each case has the input and the visible result that counts as right, with a check that does not reject a correct
  answer because of its format.
- **The diff against the previous version**, with the reason for each change, or `previous: none`.

Somebody else compares it with the previous version, with held-out cases and repetitions. This skill does not declare a winner.

## By type of text

- **Tool description:** small changes improve a lot, and are measured with held-out cases so as not to overfit
  ([source](https://www.anthropic.com/engineering/writing-tools-for-agents)). The name and the output of the tool are not decided
  here.
- **Subagent brief:** goal, output format, guidance on tools and sources, clear limits and when it is done. Without that, subagents
  repeat work or leave gaps ([source](https://www.anthropic.com/engineering/multi-agent-research-system)). Write the template, and
  rewrite it when the same type of brief keeps failing; it is not needed on every dispatch.
- **Hook text:** what happened, why it matters with a measured fact, what to do and how to silence it. This is the judgment of this
  method: no public source we opened says how to write it.

## Limits

- A `SKILL.md`, its description and the text that a person reads are other work.
- What the agent of a product should do is decided by whoever runs the product.
- **Not a text:** if the request is a limit without exceptions and there is nothing more to say, deliver the request for the verifier,
  not a new prompt.

## Done when

- each rule has its level; sign: 0 rows without `level`
- each criterion has its reason and its own priority; sign: each one has `because:` and a `priority:` that is not repeated
- each limit has its verifier or the mark; sign: `verified by: <path:line>` exists on disk, or `no-verifier` has its written request
- each strict rule has its branch; sign: each `limit` names one of the table
- the text does not shout; sign: 0 words of emphasis in capitals outside proper names and code
- the test set is enough; sign: 10 cases or more, with 3 or more clashes and 2 or more out of scope
- clashes have a winner; sign: each pair of rules that can clash has a case and a sentence in the text that says which one wins
- the change is explained; sign: each line of the diff has its reason
- nothing is applied; sign: `git status` shows only the new proposal

## This skill failed if

A rule has no level; a criterion repeats a priority; a limit has no verifier and no mark; the text shouts; the `eval-set` has no
clashes; the proposal was applied; or something the sources leave unverified was cited as a rule.
