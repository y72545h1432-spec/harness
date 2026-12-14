# What this harness can do

Everything the core offers, in one page. Generated from the code: do not edit by hand; run
`python -X utf8 -m harness knowledge capabilities` after a change, and the test fails while this page is out of date.

## At a glance

- **18 guards** that run on the agent's hooks, each with its measured card: [knowledge/EVIDENCE.md](knowledge/EVIDENCE.md) and one page per guard in [knowledge/guards](knowledge/guards/README.md).
- **8 skills** for recurring work (table below).
- **66 commands and subcommands** (table below).
- **7 layers**, each with a `SPEC.md` that says what it does and what it does not.
- **15 lessons** with evidence in [knowledge/lessons](knowledge/lessons/README.md).

## Commands

Run any of them as `python -X utf8 -m harness ...`; `--help` gives the options.

| Command | What it does |
| --- | --- |
| `harness doctor` | Run the structural checks of the harness |
| `harness paths` | Show the four boundaries, resolved |
| `harness config` | Configuration and private overlay |
| `harness sim` | Self-Improvement Memory (SIM): why each guard exists and what it costs |
| `harness sim list` | List the SIM cards |
| `harness sim seed` | Add the base SIM cards without duplicates |
| `harness sim measure` | Measure the p90 and the false positives of each guard on the bank, and write its cards (knowledge/guards/sim.jsonl and <overlay>/sim.jsonl) |
| `harness sim owner-turns` | SIM owner_turn_interactive: replay real transcripts |
| `harness knowledge` | The knowledge base in knowledge/ |
| `harness knowledge lint` | Check sections, links, JSON lines, the guard cards and that every file is two links from knowledge/README.md; exit 1 with file and reason |
| `harness knowledge guards` | Write one page per guard of the core in knowledge/guards/ from its SIM card, the guard registry and the false-positive bank |
| `harness knowledge evidence` | Write knowledge/EVIDENCE.md summary table of all core guards |
| `harness knowledge capabilities` | Write CAPABILITIES.md: every command, skill, guard and layer |
| `harness knowledge install-guide` | Write INSTALL.md from parts.json: the whole harness or only one part, with what each part brings along |
| `harness knowledge translations` | Check that every <name>.<lang>.md is up to date with its source |
| `harness knowledge new` | Scaffold a new lintable knowledge piece from TEMPLATE.md |
| `harness dev` | Contributor workflows with isolated throwaway state |
| `harness dev gate` | Run the full CI gate safely in an isolated temporary state folder |
| `harness conformance` | Shared conformance matrices (negatives and intent) |
| `harness conformance run` | Send each case through the real bridge and classify it |
| `harness fp` | Mark a false positive (a sentence of yours and its owner_turn_hash) |
| `harness fp-report` | Create an fp_suspect for review |
| `harness fp-review` | Verdict of a reviewer who did not write the guard |
| `harness fp-list` | Recent decisions that were not `allow` (to find the decision_id) |
| `harness fp-rate` | False positive rate of each guard, with its 95 % Clopper-Pearson bound |
| `harness report` | Usage reports, with a starting point computed from the past |
| `harness report weekly` | Weekly report: each figure with its formula, source and count |
| `harness report verify` | Check that each figure of a report leads to its source |
| `harness deploy` | Check the adapters, or deploy them to the runtimes |
| `harness install` | Install the harness in your home folder: config, policy, adapters, hooks and skills, with a backup |
| `harness uninstall` | Remove what install added and give back what was there |
| `harness mirror` | Local mirror of the repository of the harness |
| `harness mirror sync` | Create or update the git mirror of the source repository |
| `harness logs` | Logs of the harness: compress the old ones, delete nothing |
| `harness logs archive` | Compress into harness-data the logs over the size limit |
| `harness prepush` | Pre-push check in shadow mode: reads the refs from stdin; `install --repo <path>` |
| `harness privacy` | Find personal data and secrets before they are published |
| `harness privacy scan` | Scan the tracked files; prints `path:line: kind`, never the value |
| `harness privacy install-hook` | Write a pre-push hook that blocks a push with findings |
| `harness review-pr` | Review the diff of a pull request with an isolated Claude and comment the report on it |
| `harness repo` | Protect the default branch of a GitHub repository, or check that it is protected |
| `harness repo protect` | Show the ruleset that the default branch needs; --apply writes it |
| `harness repo check-protection` | Exit 0 if the default branch is protected, 1 with each difference, 2 if GitHub did not say |
| `harness mando` | Summary of the harness: doctor, guards, policy, permissions and SIM |
| `harness hook` | Run the hook bridge on stdin and stdout |
| `harness mcp` | Start the read-only MCP server on stdio |
| `harness notify-claude` | Wake an idle Claude Code session with a message (a single-use `claude -p`) |
| `harness decide` | Manage your decisions; a new one supersedes the one on the same topic |
| `harness decide list` | List the decisions |
| `harness decide set` | Record a decision and supersede the previous one on the same topic |
| `harness decide retire` | Retire a topic and record the words that should not come back |
| `harness decide history` | Show the history of a topic |
| `harness policy` | Compile and verify the policy, and sweep for retired topics |
| `harness policy compile` | Compile decisions.json and its AGENTS.md into the compiled folder (machine state or overlay) |
| `harness policy verify` | Check for contradictions, broken chains, compiled files out of date, size and retired topics |
| `harness policy sweep` | Look for mentions of retired topics in a file or folder |
| `harness memory` | Migrate and purge the durable memory |
| `harness memory migrate` | Migrate Markdown facts, leaving out the retired ones |
| `harness memory purge` | Archive the facts about retired topics |
| `harness dream` | Proposals that consolidate the memory |
| `harness dream list` | List the pending proposals |
| `harness dream validate` | Check the citations, the taint and the contradictions |
| `harness dream promote` | Promote a proposal after your explicit approval |
| `harness continuity` | Query and search the memory shared by sessions and agents |
| `harness continuity show` | Show the automatic brief of a project and branch |
| `harness continuity search` | Search the activity of earlier sessions (any runtime) |

## Skills

| Skill | Profiles | When to use it |
| --- | --- | --- |
| [`design-large-feature`](skills/design-large-feature/SKILL.md) | general, projects | Use on your own, without asking, before coding something that changes a contract with the user or with their data: format on disk, MCP tool or schema, installer or updater, accounts, payments. Also when asked to design, specify or plan a feature in depth and have it reviewed. Writes the short feature-spec, and an agent that did not write it reviews it. Not for fixes, medium features, code already written or attacking a decision. |
| [`find-professional-practice`](skills/find-professional-practice/SKILL.md) | general, projects | Use before giving from memory a figure, rule or standard of a profession (loudness, deadlines, retention periods), even if you think you know it. For 'where does that come from', 'where does it say so', 'with the regulation' or 'what is the standard', it brings a primary source, its date and the gap. Does not decide, profile professions, survey what is new or give legal advice. |
| [`review-security`](skills/review-security/SKILL.md) | general, projects | Review the security of a product: threat model, where keys and secrets live and how they are rotated, review of the updater, the website and the accounts, secrets leaked in git, vulnerable dependencies and an incident plan. Does not sign, keep keys or fix the code. |
| [`write-agent-instructions`](skills/write-agent-instructions/SKILL.md) | general, projects | WRITES or REWRITES what a model reads: a prompt, an MCP tool description, AGENTS.md, a subagent brief template, hook text. Use on your own, without asking, for an agent that does not listen, a rule that gets ignored or a prompt that fails. Sorts each rule into limit, criterion or style and says whether being strict helps or hurts. Not for SKILL.md or screen text; applies nothing. |
| [`verify-change`](skills/verify-change/SKILL.md) | general, projects | When you want to know whether a software change really works: verifies it by a different path from the author's, breaks the code on purpose and gives a verdict of confirmed, not confirmed or not verifiable. |
| [`orchestrate-lead-session`](skills/orchestrate-lead-session/SKILL.md) | projects | Orchestrate medium or large tasks from ONE lead session without filling its context: use a `SPEC.md` on disk as the only contract, delegate to short-lived subagents that return short receipts, and allow up to 2 `worker-worktree` in parallel, only on separate files and with `>= 1.5 GB` of free RAM. |
| [`optimize-system`](skills/optimize-system/SKILL.md) | general, projects | Reviews a program in depth, function by function, to make it faster, simpler and better: bottlenecks, waits, repeated work, failures and extra steps. Use it for "it is slow", "it takes forever", "optimize this", "what can be improved", "go through it piece by piece", "is there a better way". Not for reviewing a single change or freeing the PC's memory. |
| [`recombine-parts`](skills/recombine-parts/SKILL.md) | general, projects | Looks for what already solves a problem somewhere else (in your own projects, on the internet, in other trades), takes it apart and adapts or combines the parts: system shapes, mechanisms, ideas and structures. Use it for "someone already solved this", "what can we reuse", "combine ideas", "take apart how X does it", "bring something from another field". Not for reviewing a whole repo or optimizing a system. |

## Layers

### [Layer 0: execution (E)](harness/execution/SPEC.md)

- Keeps the four physical boundaries apart (`code_root`, `state_root`, `memory_root`, `data_root`) and resolves every other path from them.
- Reads `~/.harness/config.toml` (`profile`, `overlay`) and the layer's `overlay.toml` (`config.py`).
- Session checkpoints per `(project, branch)` (`checkpoint.py`).
- Machine limits (`resources.py`).
- `execution` is the base layer (rank 0).

### [Layer 1: tools (T)](harness/tools/SPEC.md)

- Events and drivers (`events.py`)
- Read-only MCP server and snapshots
- Deploying skills (`deploy.py`)
- Deploying adapters (`deploy.py`)
- Hooks as a module
- Installer (`install.py`)
- Waking a session (`notify.py`)

### [Layer 2: context (C)](harness/context/SPEC.md)

- Compaction of heavy tool output (`agency.py`).
- Durable memory in `memory_root` (`memory.py`).
- Migration of loose Markdown notes into durable memory, without duplicates and without retired entities (`memory_migrate.py`).
- Continuity between sessions (`continuity.py`).
- Board (`tablero_brief.py`, `cierres.py`, SIM-030), **off unless the layer has `[board]`**.
- Notice of the main branch (`master_watch.py`, SIM-031), **off unless the layer has `[watch]`**.
- Neither of them can change the answer of a hook, and without their table the hook does not import them.
- `SIM` (*Self-Improvement Memory*, `arXiv:2611.18856`).
- Offline consolidation of memory (`dream.py`), following *TrustMem*.
- `context` (rank 2) imports only from `execution` and `tools`.

### [Layer 3: lifecycle (L)](harness/lifecycle/SPEC.md)

- Where each request goes (here, a subagent or the board) is decided by the guide `docs/guides/lead-orchestrator.md`, not by code.
- Coordination between sessions (`multisession.py`).
- Skill catalog (`skills.py`).
- Auxiliary Claude Code hooks (`aux_hooks.py`).
- Plugins of the private layer (`plugins.py`), declared in `[[plugins]]` of `overlay.toml`, never discovered.
- `lifecycle` (rank 3) imports only from `execution`, `tools` and `context`.

### [Layer 4: governance (G)](harness/governance/SPEC.md)

- Guard registry (`registry.py`, `guards.py`, `bridge.py`)
- Profiles of the guards
- Decisions (`policy.py`)
- Security
- Content (`content_guards.py`, SIM-024 to SIM-026)
- Self-protection
- Privacy scan (`privacy_scan.py`, C7)
- Review of pull requests (`review_pr.py`, C6)
- Protection of the repository (`repo_protection.py`, C6)
- In shadow

### [Layer 5: verification (V)](harness/verification/SPEC.md)

- Measurement of the guards.
- The prompts a person really typed, told apart from what the app or another agent sends by the same channel, replayed on past transcripts (`sim_owner_turns.py`), and the cost of a guard on real tool calls (`sim_measure.py`).
- `verification` (rank 5) imports only from `execution`, `tools`, `context`, `lifecycle` and `governance`.

### [Layer 6: observability (O)](harness/observability/SPEC.md)

- `doctor`.
- `harness knowledge lint` (`knowledge_lint.py`, C10).
- `harness knowledge guards` (`knowledge_guards.py`).
- Daily telemetry that keeps its history when raw logs are rotated (`telemetry.py`).
- Usage reports, all local and read-only.
- Claude Code status line (`statusline.py`).
- `harness mando`.
- `observability` (rank 6) may import from layers 0 to 5, and no lower layer imports from `observability`.
