# Layer 2: context (C)

Responsibility:
- Compaction of heavy tool output (`agency.py`): the raw text stays on disk and the reply carries its path and a positive
  count. **Off by default** (`HARNESS_AGENCY=1` turns it on), because Claude Code does not read the compacted output.
- Durable memory in `memory_root` (`memory.py`): an index rebuilt within a budget (19 000 B), search, and a reversible purge
  that moves the facts of retired domains and entities to `_archive/`. Automatic recall in each prompt is **off**
  (`MEMORY_AUTO_RECALL` in the bridge): it brought back irrelevant facts too often.
- Migration of loose Markdown notes into durable memory, without duplicates and without retired entities
  (`memory_migrate.py`). The source folders are given on the command line.
- Continuity between sessions (`continuity.py`): a short history per project with the start of each prompt, the files edited
  and the checks run. Known secret formats are redacted before writing. A bare go-ahead ("ok", "dale", "go ahead") is not kept, and
  the search ignores the common words of Spanish and English.
- Board (`tablero_brief.py`, `cierres.py`, SIM-030), **off unless the layer has `[board]`**:
  - SessionStart injects a brief of 15 lines or fewer from a snapshot (`foto.json`, version 1) that another program writes.
    It reads no network and starts no git. With a snapshot older than 15 minutes it starts `board.refresh` detached, once
    every 15 minutes at most; without `board.refresh` it starts nothing.
  - Stop and SessionEnd append one line, version 1, to `cierres.jsonl`: branch, the last `Next:` line of the turn and the
    request ids that match `board.waiting_pattern`. They start no process, and write nothing in the default branch.
  - With a board the continuity history is not written or injected: two summaries of the same work contradict each other.
  - `TABLERO_DIR`, `TABLERO_CIERRES` and `TABLERO_ARCHIVO` move the snapshot, the log and its compressed archive. By default
    they live in `state_root` and `data_root`. The keys of both files are a contract with the program that reads them.
- Notice of the main branch (`master_watch.py`, SIM-031), **off unless the layer has `[watch]`**:
  - It tells each session, once, what landed in the main branch of its own repository and of `watch.repos` (SessionStart,
    UserPromptSubmit and PostToolUse, but not inside a subagent). It reads `.git` and starts git only when something moved.
  - A separate short process, `refrescar`, looks at the remote when a session opens, after a merge or a push, and every 10
    minutes. It notes which checkouts are behind and which remotes did not answer, and the next session is told.
  - It never merges or changes a file of a checkout: it only moves `refs/remotes/origin/<main branch>`.
  - `HARNESS_MASTER_WATCH=0` stops it from looking at the remote.
- Neither of them can change the answer of a hook, and without their table the hook does not import them.
- `SIM` (*Self-Improvement Memory*, `arXiv:2611.18856`): the reason for each component and the condition to retire it
  (`sim.py`). `harness mando` lists as candidates to retire the active cards measured with a model other
  than the reference one: `[sim] current_model` of the layer or, without it, the model of the newest card. With no cards, none.
- Offline consolidation of memory (`dream.py`), following *TrustMem*: a proposal needs citations that resolve locally; one
  that comes from untrusted content (`taint=untrusted_external`), names a retired entity or contradicts an active decision
  is rejected, and nothing is promoted without the user's explicit approval.

Boundary rule:
- `context` (rank 2) imports only from `execution` and `tools`. External paths, exclusions and active policy arrive as
  parameters from upper layers: it does not read `policy/`.
