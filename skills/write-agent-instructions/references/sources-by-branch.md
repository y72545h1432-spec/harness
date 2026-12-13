# Sources by branch: when a strict rule helps or hurts

What each source says, in our words, and how far it goes. All of them are official documentation or papers, read on 2026-10-27; open
the link for the exact text, because pages change. If a new source changes a branch, rewrite the branch: do not complete it from
memory.

## Where it lives

- [Claude Code, best practices](https://code.claude.com/docs/en/best-practices) (official). Prompts, context files and skills are not
  deterministic; hooks, deny rules and managed settings are. Almost every guideline has exceptions, and a hook is for the rule that has
  none. Hooks of type `prompt` or `agent` are not deterministic either.
- [Claude Code, memory](https://code.claude.com/docs/en/memory) (official). A context file informs the model and does not enforce
  anything, however strongly it is worded.
- **Scope:** Claude Code and its current models.

## Emphasis

- [Anthropic, Claude prompting](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices)
  (official). Models that are more sensitive to the system prompt can overreact to aggressive wording; the fix is to soften it.
- [Claude Code, best practices](https://code.claude.com/docs/en/best-practices) (official). More emphasis mostly makes the model apply
  the rule too much.
- [OpenAI, GPT-5 prompting guide](https://developers.openai.com/cookbook/examples/gpt-5/gpt-5_prompting_guide) (official, 2025-08-07,
  archived). A prompt that asked for thoroughness worked with older models and did harm with GPT-5.
- **Scope:** Anthropic says it of Opus 4.5 and 4.6, OpenAI of GPT-5. Both say older models did need the push. It is not an absolute ban:
  the same Anthropic page uses a strong word in one of its examples.

## Reason

- [Anthropic, Claude prompting](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices)
  (official). A ban on ellipses works better when it explains that a text-to-speech engine cannot pronounce them, because the model
  generalizes from the explanation.
- **Scope:** one source, one example and **no comparative figure**. Use it as guidance.

## Concreteness

- [Claude Code, memory](https://code.claude.com/docs/en/memory) (official). It asks for instructions concrete enough to check.
- [IFEval](https://arxiv.org/abs/2311.07911) (paper, 2023-11-14). 541 prompts with 25 types of instruction that code can check. The
  authors warn that very few instructions can be checked completely that way.
- **Scope:** IFEval measures instructions of form, not of judgment, in 2023 models.

## Clash

- [OpenAI, GPT-5 prompting guide](https://developers.openai.com/cookbook/examples/gpt-5/gpt-5_prompting_guide) (official). Contradictory
  or vague instructions hurt GPT-5 more than other models, because it spends reasoning on trying to make them fit.
- [Claude Code, memory](https://code.claude.com/docs/en/memory) (official). If two instructions contradict each other, the model may pick
  either one, also between a user rule and a project rule.
- [OpenAI Model Spec](https://model-spec.openai.com/2026-08-18.html) (official, version 2026-08-18). A chain of command with a rule for
  which level wins. Only that part and the one on applying instructions were read.
- [The Instruction Hierarchy](https://arxiv.org/abs/2404.13208) (paper, 2024-04-19). An explicit hierarchy made GPT-3.5 more robust with
  little loss of ability. It is about prompt injection, not about writing, and only the abstract was read.
- **Scope:** only the OpenAI sources guarantee an order. Claude Code does not between layers, so the text says which one wins.

## Quantity

- [Claude Code, memory](https://code.claude.com/docs/en/memory) (official). It aims for under 200 lines per context file: longer ones use
  more context and are followed less.
- [Claude Code, best practices](https://code.claude.com/docs/en/best-practices) (official). Every hook and deny rule fires sometimes when
  it should not, and if there are dozens, most are preferences the model could weigh alone.
- [IFScale](https://arxiv.org/abs/2507.11538) (paper, 2025-07-15). With 500 instructions the best models followed 68 %. The main error is
  leaving some out, and the earlier ones are followed better, up to a point.
- **Scope:** IFScale uses 20 models from 2025, and its instructions are keywords that a report must include, not rules of conduct.

## Format

- [Let Me Speak Freely?](https://arxiv.org/abs/2408.02442) (paper, 2024-08-05, v3 2024-10-14). Format restrictions lowered reasoning, and
  stricter ones lowered it more. In classification, JSON mode did as well or better.
- **Scope:** 2024 models and a single source. There is a public reply that disputes the result; it was not opened.

## Steps

- [Anthropic, Claude prompting](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices)
  (official). With reasoning on, a general instruction often does better than a plan written by hand.
- [Anthropic, context engineering](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents) (official,
  2025-09-29). Two opposite mistakes: complex, fragile logic inside the prompt, and guidance too vague. Look for the least information
  that fully describes what you expect, which is not always short.

## Examples

- [Anthropic, Claude Opus 5 prompting](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-opus-5)
  (official). For the style of communication, positive examples tend to work better than saying what not to do.
- [Anthropic, Claude prompting](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices)
  (official). Three to five examples, varied so that the model does not copy patterns you did not intend.
- [Anthropic, context engineering](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents) (official). It
  advises against a long list of edge cases.
- [Google, Gemini prompting strategies](https://ai.google.dev/gemini-api/docs/prompting-strategies) (official, updated 2026-10-13). Too
  many examples can overfit the answer.

## Expiry

- [Anthropic, Claude Opus 5 prompting](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-opus-5)
  (official). Asking for a last verification step makes it verify too much. Asking it to report only serious problems is followed
  literally, and it reports less.
- [Claude Code, memory](https://code.claude.com/docs/en/memory) (official). It describes a prompt audit in `/doctor` that looks for
  instructions written for older models. It was not run.

## Order

- [Anthropic, Claude prompting](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices)
  (official). Long data goes first and the question last, for inputs of more than 20 000 tokens.
- [Google, Gemini prompting strategies](https://ai.google.dev/gemini-api/docs/prompting-strategies) (official). Concrete instructions go
  at the end of the prompt.
- **Not used:** the figure Anthropic gives for that improvement, because the page does not link its tests. Only the direction.

## Measuring

- [Anthropic, writing tools for agents](https://www.anthropic.com/engineering/writing-tools-for-agents) (official, 2025-09-11). They used
  held-out cases so as not to overfit, warn against checks that reject a correct answer because of its format, and saw large improvements
  from small changes in a tool description.
- [IFEval](https://arxiv.org/abs/2311.07911) (paper). Instructions that code can check, as a way to test whether they are followed.

## Not verified (do not use as a rule)

- No source compares with figures "explain the reason" and "capitals or never".
- Whether the pieces under `anthropic.com/engineering` are official documentation or a blog. They are marked official here, and no branch
  rests only on them.
- The papers evaluate models from 2023 to 2025, none of the current ones.
- The OpenAI guide is archived, and there may be newer ones.
