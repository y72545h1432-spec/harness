# Layer 6: observability (O)

Responsibility:
- `doctor`: a **registry of checks** (`CHECKS` in `doctor.py`: name → function, marked as optional or as reading the machine).
  - Structure (always run):
    - `layers_present`;
    - `layer_boundaries`;
    - `agents_md_budget`: `AGENTS.md` of the repository at 4096 B at most, plus `verify_policy`;
    - `no_broken_doc_refs`;
    - `no_legacy_refs`;
    - `clean_boundaries`: the four boundaries are apart and `harness/` has no duplicated file;
    - `overlay_no_shadow`: the layer does not shadow an adapter of the core. Same reason for which `deploy` exits 1, without
      deploying;
    - `plugins_loaded`: each `[[plugins]]` loads as it does in the hook. Red with the error, `SystemExit` included; a
      warning when a plugin says it is not acting (`idle_reason`);
    - `plugin_cache`;
    - `disk_free`.
  - Behavior and environment (always run; with the ones above, 17):
    - `conduct_probes`: runs the real entry points of the hooks as `adapters/` deploys them (`-X utf8 -P -m
      harness._hook_entry` with `PYTHONPATH` at `code_root`), with isolated state, and compares allow and deny. Group 1 of
      Antigravity is a warning, not red;
    - `antigravity_hooks_hash`: sha256 of the `hooks.json` deployed in the plugin `[deploy] namespace` against the rendered
      `adapters/antigravity-hooks-transicion.json`, with line endings normalized;
    - `deployed_adapters_hash`: each copy deployed by the union of core and layer against its source, with
      `deploy.check_sync`. Red if it differs or is missing; a warning if its runtime is not installed;
    - `claude_code_version`: a warning if `claude --version` differs from `claude_code_version_measured` in
      `harness/manifest.json`;
    - `profile_consistent`: the profile in the config, the `profile` in the compiled `manifest.json`, the core skills in
      `~/.claude/skills` and the base rules in the compiled `AGENTS.md` agree. Red with what differs and what to do. With
      nothing compiled it is a warning, unless skills of another profile are present. Pieces of the layer do not count;
    - `hook_import_target`: the interpreter in the templates, without `PYTHONPATH` and from a neutral folder, imports the
      `harness` that is deployed (`deploy.deploy_code_root(code_root)`: the main checkout, even if `doctor` runs from a
      worktree). Red if it does not find it, because with `onFailure: "block"` the agent is left without tools, or if it
      imports another checkout. The probe is `deploy.hook_import_target`, also used by the installer;
    - `prepush_hook_active`: looks at the repository of `code_root` and at the one of the current folder. Red if `origin` is the
      `[public_repo] repo` of the layer and the `pre-push` that git runs does not call the privacy scan, or if git cannot tell. In
      any other clone, a warning if `core.hooksPath` turns off a hook already installed, and nothing else.
  - Optional (3, only if `doctor.extra_checks` of the layer names them; the list is `VALID_EXTRA_CHECKS` in the config):
    `owner_vetos_compiled`, `veto_patterns_compile`, `mirror_fresh`.
  - A runtime that is not installed (Antigravity without its `install_marker` `.gemini/antigravity`, or `claude` not on the
    PATH) is the warning `runtime not installed`, not red.
  - A check that raises is red with its error, and the others keep running.
  - `doctor --ci` runs the same registry without the checks that read the machine (`MACHINE_CHECKS`: `disk_free`,
    `plugin_cache`, `claude_code_version`, `deployed_adapters_hash`, `antigravity_hooks_hash`, `profile_consistent`,
    `hook_import_target`, `prepush_hook_active`). An invalid config exits 2.
  - `CheckResult.warn` marks a warning: `ok` stays True and the detail says so.
  - `doctor --fix` repairs only mechanical, reversible drift (recompiles the policy, purges expired locks, rebuilds the memory
    index). It never touches a conflict of meaning.
- `harness knowledge lint` (`knowledge_lint.py`, C10): the signal of the knowledge base. Red, with file and reason, exit 1:
  a `.md` in `knowledge/` without the sections `Method` and `Result`, or with one of them empty (except the `README.md` of
  the root and of the first-level folders, which are indexes, and `TEMPLATE.md` and `profiles.md` at the root); a relative
  link that does not resolve, also when only the case of a name differs (links with a scheme, anchors and code are not
  followed; a drive letter, `file:` and a leading slash are broken); a reference link `[text][ref]` without its
  definition; a code block never closed; a `.jsonl` line that is not JSON; a file that `knowledge/README.md` does not reach in two links (a link
  to a folder leads to its `README.md`); a card in `guards/sim.jsonl` that is not for a guard the core registers in some
  profile, under that guard's SIM id, and a guard without its card. It runs in the CI and in the gate of `AGENTS.md`.
- `harness knowledge guards` (`knowledge_guards.py`): one page per guard of the core in `knowledge/guards/`, plus its
  `README.md` index, generated from three sources only: the last card of the guard in `guards/sim.jsonl`, the guard registry
  (events, profile mark, fail-closed or open) and the cases of `benchmarks/fp_bank/` (what it stops and what it lets through on
  purpose); what it protects comes from its row in `knowledge/profiles.md`. It writes only the pages that changed and never
  deletes: a page that is not of a guard of the core is reported on stderr and exits 1. `--check` writes nothing and exits 1
  if a page is out of date, missing or left over; `tests/test_knowledge_guard_pages.py` fails on the same.
- Daily telemetry that keeps its history when raw logs are rotated (`telemetry.py`). A daily file that cannot be read is
  renamed to `<day>.json.unreadable-*`, never deleted, and a new one is started. There is also a compressed archive that removes a
  raw log only after reading the copy back (`log_archive.py`).
- Usage reports, all local and read-only: each figure carries its formula, source and count, or says why it cannot be computed
  (`report_weekly.py` and the `report_*.py` modules). `harness report weekly` reads the repositories in `[report] repos` of the layer
  (without one, the harness itself) and the local time of the machine. It splits the tokens between `harness`, `other` and the groups
  in `[report.groups]`: `product = ["shop"]` counts every session in a folder whose name starts with `shop`. Changing the groups
  reads the transcripts of the weeks asked for again.
- Claude Code status line (`statusline.py`): folder, model, context and plan limits. It must never fail.
- `harness mando`: a summary as text, JSON or static HTML (`dashboard.py`). There is no server. It lists every active
  permission with its scope (everywhere, or the project of a plugin of the layer) and the command that removes it.

Boundary rule:
- `observability` (rank 6) may import from layers 0 to 5, and no lower layer imports from `observability`.
