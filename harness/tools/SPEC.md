# Layer 1: tools (T)

Responsibility:

## Events and drivers (`events.py`)
- One contract for the events of every runtime. Each runtime is a declarative driver (`adapters/drivers/*.json`); the code has
  no branches per agent. `trust_tier` comes from the channel and is never taken from the payload.
- `tool_input` accepts either a dict or a JSON-encoded object string. A driver may declare `unwrap_json_string_args: true` to
  unwrap JSON-double-quoted string arguments, `prompt_wrapper_tag` to extract the inner prompt from XML tags such as
  `<USER_REQUEST>...</USER_REQUEST>`, and `mode: "edit_file"` to normalize both single `Target`/`Replacement` edits and batch
  `Edits` arrays into `old_string`/`new_string`.
- `autoload_rel_home` of a driver lists what that runtime loads by itself as instructions from the home (`folder/`, a file or
  `*`). A new destination under `rules/` adds its folder there.

## Read-only MCP server and snapshots
- `mcp_server.py` (`harness mcp`) has 5 tools, all read-only.
- Snapshots are restored with `--rollback` and checked by SHA-256. They also record that a file did not exist
  (`existed: false`).

## Deploying skills (`deploy.py`)
- `harness deploy` covers the canonical `skills/`: the names in `skills/manifest.json`, that is `keep_core` plus the keys of
  `consolidate_groups`. In the core, `keep_core` is a list of `{name, profiles}`, with `["general", "projects"]` or
  `["projects"]`. A missing mark is a `DeployError` with the name, and a group needs its own marked entry.
- `load_skill_plan(..., profile=)` returns that list in `SkillPlan.keep_core`; with a profile, `names` has only the core
  skills of that profile. `deploy` and the skill search of the MCP server use `HarnessPaths.profile`.
- `<overlay>/skills/manifest.json` is joined to the core's (a repeated name is an error). Its skills always go in and carry no
  `profiles` (having them is an error). Only the layer may declare `retire_from_skills_dir` and `retire_blocked`; naming a
  core skill in `retire_from_skills_dir` or `stub_skills` is an error.
- `<overlay>/skills/additions/<core skill>/` holds files of the layer that are installed inside that core skill (its own
  projects, paths and boards), so the layer never copies a whole skill to change a table. They count for `in_sync` like the
  skill's own files, and `install` records them one by one, so `uninstall` removes them. An addition for a name that is not
  a core skill, or one that would replace a file of the skill, is a `DeployError`; when the skill is outside the profile, its
  addition is not installed either. `additions` is reserved: no layer skill can have that name.
- `--dry-run` lists each skill as `in_sync`, `drifted`, `missing` or `stub_skipped`. Line endings are normalized and extra
  installed files do not count.
- A real run copies the canonical skill to `~/.claude/skills/<name>/`, after saving what it overwrites in
  `deploy_backups/skills-<stamp>/overwritten/`. `stub_skills` are never installed. Those in `retire_from_skills_dir` are
  **moved** to `.../retired/`, never deleted; those in `retire_blocked` (name and reason) stay, and the reason is printed.

## Deploying adapters (`deploy.py`)
- `deploy` joins `adapters/manifest.json`, plus the `instruction_targets` of the drivers (one per destination), with
  `<overlay>/adapters/manifest.json` (same schema, `source` relative to that folder).
- A `name`, `source` or `destination_rel_home` of the layer that the core already has (ignoring case and slash style), or an
  `AGENTS.md` entry in the layer, is an error: `deploy` exits 1 and writes nothing (`overlay_shadow_problems`, also used by
  `doctor`). A malformed manifest is a `DeployError` with the file and the reason.
- Placeholders: `{home}`, `{namespace}` (`[deploy] namespace` of the layer, `harness` by default), `{python}` and
  `{code_root}` (the main checkout, even when deploying from a worktree; with a bare repository or `--separate-git-dir`, the
  `code_root` of the package). `{{` and `}}` escape a literal brace.
- Every adapter `*.json` except `manifest.json` is a template, filled in on the parsed JSON, keys included. So is every entry
  with `"template": true`, by text replacement. `"template": false` wins over the `.json` rule. `destination_rel_home` accepts
  only `{namespace}`.
- An unknown placeholder, or a `settings.json` that does not parse, exits 1 with nothing written: everything is validated
  first.
- Filled templates are written atomically to `<state_root>/rendered/<sha256(code_root)[:12]>/<core|overlay>/`, the source that
  `deploy_targets` and `check_sync` read.
- A driver may declare `install_marker` (Antigravity: `.gemini/antigravity`), and its `instruction_targets` belong to that
  runtime; a manifest entry may declare `runtime`. If the runtime is not installed in the home, that copy is skipped and
  reported (`runtime not installed: <runtime>`).

## Hooks as a module
- The hook templates and the status line call `"{python}" -X utf8 -P -m harness._hook_entry <runtime> <event>` (and
  `-m harness._aux_entry`), not a file path. `-P` keeps a `harness/` in the current folder from running instead of the package.
- The `PreToolUse` of Claude Code has `"onFailure": "block"` ([hooks](https://code.claude.com/docs/en/hooks.md), since
  2.1.295). Without it, an exit code other than 0 and 2, a timeout or a command that does not start lets the tool through. With
  it, a missing package closes the tool, and the person recovers with `harness uninstall` or by editing `settings.json`. No
  other event has it: a `Stop` that blocks on failure would not let the session end. `install` warns, and goes on, if
  `claude --version` is older or cannot be read.
- The hook does not wait for that. If a `PreToolUse` has no decision after `_hook_entry.BUDGET_S` (20 s, under 70 % of the
  `timeout` of every template), it prints the driver's denial with the reason and ends. A native timer does it on Windows and
  the parent process elsewhere, which keeps what its child writes so that only one answer comes out, because a stuck regular expression never gives a Python thread a turn. Antigravity needs it:
  since its CLI 1.5.25 a hook that times out or fails lets the tool through, so there is no `onFailure` to rely on. A timer
  that could not be armed is recorded in `hook_entry_failures.jsonl`. Not covered: an interpreter that does not start.
- In `settings.json` a command belongs to the harness if it contains `-m harness._hook_entry` or `-m harness._aux_entry`, or
  the older `\harness\_hook_entry.py` or `\harness\_aux_entry.py` (`settings_patch.is_harness_command`). In each event of the
  harness, `deploy` removes those entries, puts the canonical ones first and keeps the others behind, without duplicates.

## Installer (`install.py`)

### `harness install [--profile general|projects] [--overlay <path>]`
- Steps, in order: `config` → `compile` → `adapters` → `hooks` → `skills` → `doctor`. If one fails it exits 1 with
  `install failed at step <name>: ...`. Before the first write in the home (`config`, `compile` and the gates of `hooks`) the
  run undoes its own config and compiled policy and says so. After it, `harness uninstall --restore-backup` undoes what was
  written.
- `install` and `uninstall` run **only from the main checkout** (`code_root == deploy_code_root(code_root)`). The hooks always
  run its code, and from a worktree the policy, `AGENTS.md` and skills would be those of another branch. Otherwise they exit 2
  and touch nothing.
- One run at a time, with an exclusive lock at `<state_root>/install/lock` (`O_CREAT|O_EXCL`, the PID inside, removed at the
  end). Held by a live process: exit 2. Left by a dead one: it is taken, or exit 2 if it cannot be removed. The turn to remove
  it, `lock.takeover`, is held by the operating system (`msvcrt.locking` or `flock`), so it is free if the run is cut, and two
  runs cannot take it from each other.
- Compilation and `doctor` arrive from the command line as functions, because `tools` imports nothing from upper layers.
- `config`: `--profile` is compared with the `profile` of the compiled `manifest.json`, never with the config. Without compiled
  policy there is no conflict; another deployed profile exits 2 with `profile <p> is installed; run uninstall first`. Without
  `--profile` it takes the compiled one, or `general`. It writes `profile` (and `overlay`) atomically in
  `~/.harness/config.toml` and keeps comments, keys and tables.
- `compile` works in a temporary folder and copies only what changes. The date of the manifest does not count.
- `hooks`: its gates run after compiling and before anything is written in the home. The probe
  `deploy.hook_import_target(python)` must give `code_root`. The decisive one, `deploy.hook_dry_run`, runs the `PreToolUse`
  command exactly as it will be in `settings.json`, from a neutral temporary folder, without `PYTHONPATH`, with a harmless
  `Read` and a temporary `state_root`: it must exit 0 without denying. If a gate fails it exits 1 at `hooks`, with no backup or
  files left, and suggests `py -m pip install -e <code_root>`.
- The merge of `settings.json` is computed right before writing it, on the file as it is then, and again if it changes while the
  copies are saved. `deploy` does not write `settings.json` from a worktree either.
- `doctor` runs the checks of `doctor --ci` plus two that measure the installation: `profile_consistent` and
  `hook_import_target`.
- A second run prints `no changes` and changes no mtime.

### Backups and records
- Each run that writes something leaves a backup in `<state_root>/deploy_backups/<YYYYMMDDTHHMMSSZ>/`. Its `manifest.json` has
  `kind: install`, `profile`, `profile_before`, the compiled policy it replaced and, per entry, `existed`, `backup_rel`, the
  SHA-256 before and after and `state_before`. The manifest is the first thing written in the folder and each entry is saved
  before its file, so that a cut run can be undone. The name always sorts after the last one, even if the clock does not advance.
- The last 10 of `install` are kept; those of `deploy` are not touched. `config.toml` is never in a backup.
- `<state_root>/install/state.json` keeps the SHA-256 of what was last deployed to each destination, and `install/originals/`
  the last content of someone else that it overwrote, outside the limit of 10. If a destination does not hold what the harness
  last deployed, that content becomes the original; the previous one stays in `originals/` and `uninstall` says where.
  `install` reports each one (`replaced existing X; original kept in ...`).
- Skills it retires go to `install/retired/<name>/`, also recorded and outside the limit. `uninstall` gives them back, unless
  the user has put another one with that name: then it leaves it and says where the retired one is. Between volumes it copies,
  checks and deletes. If the source cannot be deleted completely and a remainder stays in the place of the skill (all of it is
  in the copy), `uninstall` and `--restore-backup` exit 1 with the path of the copy; a remainder in `retired/` is deleted by the
  next run.
- If `state.json` exists but cannot be read or lacks fields, `install`, `uninstall` and `--restore-backup` exit 2 and touch
  nothing. They say the record is damaged and list what is in `originals/` and `retired/`, with its destination if known. It is
  never treated as missing. It holds only paths and hashes.

### `harness uninstall`
- Each destination that is still as deployed gets its original back or is deleted. One that changed later stays, and it says so.
- It undoes the merge on the current `settings.json` (`settings_patch.unmerge`): it removes only what belongs to the harness and
  never restores the file from a copy, because since `install` it belongs to the user. The original is used only for the
  previous value of the keys that the harness sets. If that is not known (no record, or a missing or unreadable copy), it
  removes only the hooks and the status line of the harness, leaves the other keys and says so. It deletes the file if it ended
  up empty and did not exist before. When the undone merge says exactly what the original said (nobody changed the file
  since), the original bytes come back as they were: BOM, indentation and CRLF included. Otherwise the file keeps the line
  ending it has now.
- It removes the skills it installed, the `profile` of the config (`overlay` stays) and the compiled policy. Backups stay,
  marked as closed (`closed_by: "uninstall"` and `closed_at`).
- It deletes `state.json` when there is nothing left to give back. Otherwise it keeps only the originals that did not return
  (their destination changed or disappeared) and says where they are.

### `harness uninstall --restore-backup`
- It runs `rollback_deploy` on the latest `install` backup that has not been restored. Before that, it copies to
  `<state_root>/install/displaced/<stamp>/` each destination that is no longer what that run wrote, and says so. It gives back
  the retired skills and the record from before the run.
- If nothing of the harness is left in `settings.json`, it deletes `profile` and the compiled policy. If something is left (it
  was not the first run), the `profile` and compiled policy from before that run come back.
- Without a backup it exits 2. Also if the latest one is closed (`the last install was already uninstalled; nothing to restore`,
  with the path), or if the latest folder has no readable `manifest.json` (it names it).

### Writes
- In `uninstall` and `--restore-backup`, a file that cannot be touched does not stop the rest: they exit 1 with the list, save
  the record, and the same command finishes later. While the hooks are still there, the profile and the compiled policy stay.
- `deploy.write_atomic` and `remove_file`: if the destination is a symbolic link, they write or delete what it points to and
  the link stays. On macOS and Linux the mode of the destination is kept; copies (`files/`, `originals/`, `displaced/`) are
  created as 0600, and `retired/` is a 0700 folder whose files keep their mode.

## Waking a session (`notify.py`)
- `harness notify-claude` wakes an idle Claude Code session from outside, with a single-use `claude -p` limited to
  `ListAgents` and `SendMessage`, without persistence or live processes. It fails closed, and reports `destino_inesperado` if
  the message went to another session.

Boundary rule:
- `tools` (rank 1) imports only from `execution` and does not read `policy/`.
