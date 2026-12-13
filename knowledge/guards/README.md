# Guards

A guard is a small check that runs before or after an agent's action and can deny it, ask the user or warn. Each
guard of the core has one page here: what it protects, why it exists, what it stops and what it lets through on
purpose, how fast it is, how many false positives it gave and when it should be retired.

Every guard needs a SIM card (Self-Improvement Memory) before it goes in: the problem it solves, a prediction
written before measuring, what was observed, and the figures measured on the false-positive bank of
`benchmarks/fp_bank/`. The bar is p90 under 50 ms, no call over 250 ms and under 5 % false positives. All the
cards are in [`sim.jsonl`](sim.jsonl), one JSON object per line; `CONTRIBUTING.md` says how to add one and
`py -X utf8 -m harness sim measure` measures it.

These pages are generated from the cards, the guard registry and the bank by `py -X utf8 -m harness knowledge guards`; do not edit them by
hand. `tests/test_knowledge_guard_pages.py` fails while a page is out of date. The sections *Why it exists*,
*What changed* and the prediction are the card's own words, written when the guard was built or changed: dates
without a year are of 2026, and `v1` is the previous version of this harness.

| Guard | Card | Runs in | What it protects | p90 | False positives |
| --- | --- | --- | --- | --- | --- |
| [`credentials_guard`](credentials_guard.md) | SIM-001 | always-on | Secrets: blocks reading or writing paths that hold credentials. | 0.242 ms | 0.00 % of 205 |
| [`heredoc_guard`](heredoc_guard.md) | SIM-002 | general, projects | Protects data: shell heredocs silently rewrite quotes and escapes. | 0.005 ms | 0.00 % of 205 |
| [`evidence_guard`](evidence_guard.md) | SIM-003 | general, projects | Evidence before done: flags a verification run that shows no count or verdict. | 0.034 ms | 0.00 % of 28 |
| [`prefix_door_guard`](prefix_door_guard.md) | SIM-004 | always-on | Self-protection: deployed hooks, adapters and runtime settings are changed only by `deploy`, also any file a runtime auto-loads as instructions from the home (`~/.claude/rules/`, `~/.claude/CLAUDE.md`…; those of a project stay editable), and `~/.harness/config.toml` (layer and profile) only by the user. | 0.575 ms | 0.00 % of 205 |
| [`veto_guard`](veto_guard.md) | SIM-005 | general, projects | Protects the user: enforces the vetoes recorded in the decision ledger. | 0.471 ms | 0.00 % of 205 |
| [`tests_integrity_guard`](tests_integrity_guard.md) | SIM-006 | general, projects | Protects the user from a false green: blocks skipping tests or emptying assertions. | 0.011 ms | 0.00 % of 205 |
| [`permissions_guard`](permissions_guard.md) | SIM-007 | always-on | Writing outside the working area with the file tools: the workspace and temp are allowed, the rest is denied. It does not see writes made by a shell command. | 0.003 ms | 0.00 % of 205 |
| [`secrets_scan_guard`](secrets_scan_guard.md) | SIM-010 | always-on | Secrets: blocks writing or pushing inline credentials. | 0.018 ms | 0.00 % of 205 |
| [`placeholder_truncation_guard`](placeholder_truncation_guard.md) | SIM-011 | general, projects | Protects data: blocks writes that replace real code with placeholders. | 0.017 ms | 0.00 % of 205 |
| [`package_install_guard`](package_install_guard.md) | SIM-012 | general, projects | Protects the machine: asks before installing a package that the project does not declare. | 0.039 ms | 0.00 % of 205 |
| [`doom_loop_guard`](doom_loop_guard.md) | SIM-013 | general, projects | Protects the user and the machine: stops an agent repeating the same failing call. | 1.787 ms | 0.00 % of 233 |
| [`tool_boundary_guard`](tool_boundary_guard.md) | SIM-021 | general, projects | Protects the machine: workflow scripts and unmapped tools cannot spawn processes or touch secrets. Not in the closed always-on list, so it is marked. | 0.005 ms | 0.00 % of 205 |
| [`skill_coupling_guard`](skill_coupling_guard.md) | SIM-024 | projects | A team discipline for a skill catalog: one skill does not cite another, the relation goes in its boundary file. | 0.014 ms | 0.00 % of 205 |
| [`memory_index_budget_guard`](memory_index_budget_guard.md) | SIM-025 | general, projects | Protects memory: an auto-loaded index that grows past its budget gets truncated and loses facts. | 0.005 ms | 0.00 % of 205 |
| [`memory_quote_guard`](memory_quote_guard.md) | SIM-026 | general, projects | Protects the user: text read from outside cannot be copied verbatim into durable memory, where an injection would persist. | 0.005 ms | 0.00 % of 205 |
| [`confirm_guard`](confirm_guard.md) | SIM-028 | always-on | Destructive commands: hard resets, forced pushes and deletions outside temp need the user. | 0.851 ms | 0.00 % of 205 |
| [`unfold_prompt_guard`](unfold_prompt_guard.md) | SIM-029 | projects | Unfolding requests: asks to break a large request into its instances before starting, and to trim what the agent adds. | 0.155 ms | 2.44 % of 41 |
| [`harness_self_guard`](harness_self_guard.md) | SIM-033 | always-on | Self-protection: `harness install`/`uninstall` from the agent ask the user only in a known interactive permission mode and entrypoint (deny otherwise); `pip`/`pipx`/`uv tool` removing it or installing another `harness` over it, and moving or deleting its `code_root`, its package (and the modules and subpackages inside it), its `pyproject.toml` or `~/.harness` are denied, also through `-EncodedCommand`, a pipeline or an 8.3 short name. | 0.207 ms | 0.00 % of 205 |
