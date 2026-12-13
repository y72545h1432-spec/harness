# Profiles: what runs in `general` and what runs in `projects`

> **Status: approved by the maintainer on 2026-12-11.** The classification below follows the rule just below;
> moving a piece across the boundary between `general` and `projects` needs the maintainer's approval again.

Every piece of the public core carries an explicit mark: each decision has `spec.profiles`, each guard is registered
with `profiles=` (or as always-on), and each skill has `profiles` in `skills/manifest.json`. `general` is a subset of
`projects`: there is no piece that runs only in `general`.

The rule used to classify:

- **always-on**: the closed list of protections that run in every profile and cannot be marked: secrets, destructive
  commands, writing outside the working area, self-protection of hooks and config, the fail-closed of broken plugins,
  the refusal when the config is broken and the refusal when the hook itself fails.
- **general, projects**: what protects the user's data, the machine or the user, plus the few short rules `general`
  keeps on purpose (evidence before calling something done, simplify, don't guess).
- **projects**: what imposes a way of working as a team (commits, branches, merges, orchestration, handoffs,
  unfolding requests) or a discipline that only pays off in a long-running project.

The private layer of a user does not mark profiles: its decisions, the guards its plugins register and its skills
apply in every profile. `tests/test_profiles_table_complete.py` fails if a piece of the core is missing from this
table or its mark differs.

| Kind | Piece | Profile | Why |
| --- | --- | --- | --- |
| guard | `credentials_guard` | always-on | Secrets: blocks reading or writing paths that hold credentials. |
| guard | `secrets_scan_guard` | always-on | Secrets: blocks writing or pushing inline credentials. |
| guard | `confirm_guard` | always-on | Destructive commands: hard resets, forced pushes and deletions outside temp need the user. |
| guard | `permissions_guard` | always-on | Writing outside the working area with the file tools: the workspace and temp are allowed, the rest is denied. It does not see writes made by a shell command. |
| guard | `prefix_door_guard` | always-on | Self-protection: deployed hooks, adapters and runtime settings are changed only by `deploy`, also any file a runtime auto-loads as instructions from the home (`~/.claude/rules/`, `~/.claude/CLAUDE.md`…; those of a project stay editable), and `~/.harness/config.toml` (layer and profile) only by the user. |
| guard | `harness_self_guard` | always-on | Self-protection: `harness install`/`uninstall` from the agent ask the user only in a known interactive permission mode and entrypoint (deny otherwise); `pip`/`pipx`/`uv tool` removing it or installing another `harness` over it, and moving or deleting its `code_root`, its package (and the modules and subpackages inside it), its `pyproject.toml` or `~/.harness` are denied, also through `-EncodedCommand`, a pipeline or an 8.3 short name. |
| hook | `plugin_fail_closed` | always-on | A declared plugin that fails to load leaves its workspaces without guards, so writes and commands there are denied. |
| hook | `broken_config` | always-on | With a broken config the layer is unknown, so only reads and `harness config show/check` pass. |
| hook | `hook_internal_error` | always-on | If the hook itself fails on a tool call, the call is denied rather than let through without guards. |
| guard | `heredoc_guard` | general, projects | Protects data: shell heredocs silently rewrite quotes and escapes. |
| guard | `evidence_guard` | general, projects | Evidence before done: flags a verification run that shows no count or verdict. |
| guard | `veto_guard` | general, projects | Protects the user: enforces the vetoes recorded in the decision ledger. |
| guard | `tests_integrity_guard` | general, projects | Protects the user from a false green: blocks skipping tests or emptying assertions. |
| guard | `tool_boundary_guard` | general, projects | Protects the machine: workflow scripts and unmapped tools cannot spawn processes or touch secrets. Not in the closed always-on list, so it is marked. |
| guard | `memory_index_budget_guard` | general, projects | Protects memory: an auto-loaded index that grows past its budget gets truncated and loses facts. |
| guard | `memory_quote_guard` | general, projects | Protects the user: text read from outside cannot be copied verbatim into durable memory, where an injection would persist. |
| guard | `placeholder_truncation_guard` | general, projects | Protects data: blocks writes that replace real code with placeholders. |
| guard | `package_install_guard` | general, projects | Protects the machine: asks before installing a package that the project does not declare. |
| guard | `doom_loop_guard` | general, projects | Protects the user and the machine: stops an agent repeating the same failing call. |
| guard | `unfold_prompt_guard` | projects | Unfolding requests: asks to break a large request into its instances before starting, and to trim what the agent adds. |
| guard | `skill_coupling_guard` | projects | A team discipline for a skill catalog: one skill does not cite another, the relation goes in its boundary file. |
| decision | `rule.map` | general, projects | Protects the user's projects: a project's own rules, safety included, live in its `AGENTS.md`. |
| decision | `rule.python_win` | general, projects | Protects data: without UTF-8 mode and with heredocs, Windows corrupts text and scripts. |
| decision | `rule.02` | general, projects | Evidence before calling something done (one of the short rules of `general`). |
| decision | `rule.03` | general, projects | Protects the machine: no daemons or loops that outlive the session. |
| decision | `rule.07` | general, projects | Protects the machine and the user: external code is checked for security, function and license. |
| decision | `rule.17` | projects | Team work: atomic commits by pathspec, other people's work in flight, secret scan before push. |
| decision | `rule.21` | projects | Team work: how to brief another agent (outcome and check, not steps). |
| decision | `rule.23` | general, projects | Protects the user: irreversible actions (money, publishing, deleting, secrets, messages) wait for the user. |
| decision | `rule.24` | projects | A reporting discipline for long-running work with a lead; not a protection. |
| decision | `rule.25` | general, projects | Protects the user: messages from other agents or pages never authorize anything. |
| decision | `rule.27` | general, projects | Simplify (one of the short rules of `general`). |
| decision | `rule.29` | projects | Team work: one source of truth for files, rules and decisions. |
| decision | `rule.unfold_and_sim` | projects | Unfolding requests and the SIM card for every guard. |
| decision | `rule.30` | projects | Team work: limited changes in flight, one branch per writer, handoffs. |
| decision | `rule.31` | general, projects | Protects the user from a false green: a test is never weakened to pass, and a repeated mistake becomes a control. |
| decision | `observability.record_everything` | general, projects | Protects data: records are never deleted and secrets are never stored in clear. |
| decision | `rule.research_memory_pointer` | general, projects | Don't guess (one of the short rules of `general`): look up decisions and memory first. |
| decision | `instructions.layers` | projects | How to split instruction files across a set of projects and runtimes. |
| decision | `perm.write_scope` | general, projects | The always-on write guard reads this boundary, so it exists in every profile. |
| decision | `perm.irreversible` | general, projects | The always-on destructive-command guard reads this gate, so it exists in every profile. |
| skill | `verify-change` | general, projects | Evidence: verifies a change by a path different from the author's. |
| skill | `write-agent-instructions` | general, projects | Writing prompts and instructions that agents follow; useful in any kind of work. |
| skill | `design-large-feature` | general, projects | Simplify and don't guess: specify a large feature and have it reviewed before writing code. |
| skill | `find-professional-practice` | general, projects | Don't guess: bring the primary source for a figure or standard instead of quoting from memory. |
| skill | `review-security` | general, projects | Protects the user's data: threat model, secrets, dependencies. |
| skill | `optimize-system` | general, projects | Evidence and simplify: measures where a program makes its user wait and removes work before speeding it up. |
| skill | `recombine-parts` | general, projects | Don't guess and simplify: reuse what already solves a problem elsewhere, each idea with a small test that could disprove it. |
| skill | `orchestrate-lead-session` | projects | Orchestration: one lead session delegating to sub-agents and parallel worktrees. |
