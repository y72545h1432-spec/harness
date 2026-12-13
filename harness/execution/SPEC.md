# Layer 0: execution (E)

Responsibility:
- Keeps the four physical boundaries apart (`code_root`, `state_root`, `memory_root`, `data_root`) and resolves every other
  path from them: decision layers, compiled policy, adapters (`paths.py`). No mutable folder, and no private layer, may live
  inside `code_root`.
- Reads `~/.harness/config.toml` (`profile`, `overlay`) and the layer's `overlay.toml` (`config.py`). `[[protected_files]]`
  (`label`, `pattern`) adds credential files to the list of `credentials_guard`; a pattern that is not a valid regular
  expression, or that matches an empty path, is an error. `[packages] undeclared` (`ask`, the default, or `deny`) is what
  `package_install_guard` does with a package the project does not declare. `[memory] paths` and `commands` are regular
  expressions for other places where durable memory is written (`memory_quote_guard`). `[owner] vetos` is a JSON list of
  `{id, text, pattern, active}`, and `[owner] veto_fields` gives the names that file uses for them. The
  environment variable `HARNESS_OWNER_VETOS` points to another file instead. An invalid config is a `ConfigError` that the
  caller handles; it is never read as "no config".
- Session checkpoints per `(project, branch)` (`checkpoint.py`).
- Machine limits (`resources.py`): admission by free RAM (read on Windows and Linux; anywhere else it is unknown, `None`, and
  nothing is refused for lack of it), and bounded execution in Windows Job Objects
  (`KILL_ON_JOB_CLOSE`), so that no process outlives its parent: each one starts suspended and runs only once it is inside its
  Job Object; if it cannot enter, it never runs. `stream_in_job_object` also feeds a file to the standard
  input, hands over each output line as it arrives and kills the whole tree if the reader refuses one, a line goes over
  8 MB or time runs out.
  The default RAM floor and parallel cap live here and nowhere else.

Boundary rule:
- `execution` is the base layer (rank 0): it imports from no other layer and does not read `policy/`. Policy thresholds
  arrive as parameters from upper layers or the command line.
