# Guide: one lead session that orchestrates

Use it when you work from **one lead session** and want to delegate planning, building, parallel work in worktrees and
checking without filling its context. The skill `orchestrate-lead-session` is the short version.

## 1. Where each request goes

- **Where each request goes.** Split requests that arrive together and send each one where it costs least: here, to the open
  work that already touches those folders, to a subagent (inside a repository, one with few tools before a general-purpose
  one) or to the board if it is an idea for later. A change of architecture or contract, or a broad investigation, goes through
  the 5 steps below even if it touches few folders. You decide, and you tell the user in one line.
- **How many subagents, by size:** none for a question or a simple fix; 2 to 4 for a comparison or a bounded investigation;
  more for something large, up to about 20, which is a ceiling and not a goal. A multi-agent system spends about 15 times the
  tokens of a chat (Anthropic, *How we built our multi-agent research system*).

## 2. The protocol, in 5 steps

1. **Quick map (optional, read-only).** If you still have to find the code, send a read-only explorer and keep only its short
   map.
2. **Plan and contract on disk (`SPEC.md`).** Send a read-only planner with a cap on what it reads and writes. Keep the result in
   a short `SPEC.md`: the goal, the fixed contracts and signatures, the exact files of each block, **the test that goes first** and
   when it is done. Whatever the agent added and the user did not ask for answers three questions first: what breaks without it,
   who carries the hard part, and what goes away in exchange.
3. **Build in a fresh context.**
   - Blocks that depend on each other, or less than 1.5 GB of free RAM: one after another, each in a new implementer subagent
     that gets the path to the `SPEC.md`.
   - Two blocks at most, with no file in common and 1.5 GB or more of free RAM: in parallel with `worker-worktree`. Each one
     works in its own git worktree, touches **only** its list of files and runs only the tests of its block.
   - Both numbers are the defaults of the harness. A `budget.ram_limits` decision changes them.
4. **Integrate in the lead, one block at a time.** Check for conflicts and run the whole suite, or an outside verifier, once at
   the end.
5. **An independent review before saying it is done.** One reviewer per delivery: a fresh-context checker of claims if it
   brings figures or claims (a report, an investigation), a code reviewer if it is code. The reviewer gets only paths: the
   `SPEC.md`, the changed files and the real evidence. Its report says how many claims it corrected.
   - **A source in each receipt.** The receipt gives the path to the record of what ran (the transcript of the session or the
     log of the command) and the environment behind its figures (Python version and git `HEAD`). If the text of the receipt and
     the record disagree, the record wins. A report with weekly figures also passes `harness report verify`.
   - **The reviewer checks against the record.** It gets the receipt and the path to the record, not the opinion of the author.
     It marks a result that never ran, tests said to pass with no output, a step of the `SPEC.md` not done, and any figure that
     does not point to the command, file or fact behind it, or that contradicts its source. It also says what is superfluous:
     anything added that nobody asked for and that prevents no harm. The author fixes or explains each finding before closing.
     Criteria that the user adds are on top of these; they never remove or loosen them. The reviewer does not run the work
     again: it compares what was said with what is on record.

## 3. Keep the context of the lead clean

- **Notes, not sessions.** Each subagent leaves the detail on disk, in the repository next to the `SPEC.md` or in durable
  memory, never in a scratchpad or `%TEMP%`, which are deleted with the session. It returns **15 lines or fewer** to the lead:
  status, files changed, count of tests, what is pending and the path. Never paste long logs in the main thread.
- **Do not repeat the `SPEC.md` in prompts.** Pass its path instead of writing long instructions again in each dispatch.
- **Never two heavy suites at once.** No two subagents run whole test suites or heavy builds at the same time.
- **Closing a project.** When you change repository or finish something large, save the handoff and open a new session: the
  `SessionStart` hook loads the last checkpoint by itself.
