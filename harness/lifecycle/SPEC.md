# Layer 3: lifecycle (L)

Responsibility:
- Where each request goes (here, a subagent or the board) is decided by the guide `docs/guides/lead-orchestrator.md`, not by
  code: the topology chooser and the model router were removed on 2026-12-12 because nothing called them. The model of each
  role is data of the layer, in the `model.roles` decision compiled into `models.json`.
- Coordination between sessions (`multisession.py`): locks with `ttl_seconds`, PID and heartbeat, and a mailbox whose
  messages inform and never authorize. It is a library: no hook or command calls it yet. The handoff at `SessionStart` and
  `Stop` is done by the bridge in `governance`.
- Skill catalog (`skills.py`): reads each `SKILL.md`, measures the budget of the descriptions (500 B each, 12 000 B in all)
  and filters out retired skills.
- Auxiliary Claude Code hooks (`aux_hooks.py`): a sound when permission is requested, approval of recursive deletions that
  stay entirely inside the temp folder, and a log of config changes. They are not guards; the approval does nothing when in
  doubt.
- Plugins of the private layer (`plugins.py`), declared in `[[plugins]]` of `overlay.toml`, never discovered.
  `register(registry, ctx)` runs only for calls inside their workspaces (active root, `cwd`, `file_path` of a write, absolute
  paths of a command) and gets a view of the registry that marks each guard as coming from the layer (`origin="layer"`).
  `cli(subparsers)` is optional, and so is `idle_reason(overlay)`, which says why the plugin is loaded but not acting (a
  setting it needs is missing); `doctor` shows it. If a plugin does not load, the hook denies `Write`, `Edit`, `NotebookEdit`, `Bash` and
  `PowerShell` inside its workspaces.

Boundary rule:
- `lifecycle` (rank 3) imports only from `execution`, `tools` and `context`. All policy is injected from above: it does not
  read `policy/`.
