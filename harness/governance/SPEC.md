# Layer 4: governance (G)

Responsibility:

## Guard registry (`registry.py`, `guards.py`, `bridge.py`)
- Every guard has a non-empty `sim_id`, p90 under 50 ms, no case over 250 ms and a false positive rate under 5 %. A guard may
  ask for a stricter limit, never a looser one.
- Decisions, from weakest to strongest: `allow`, `warn`, `ask`, `deny`. The strongest one wins. The bridge turns it into the
  answer of each runtime with its `DriverSpec`.
- A `PreToolUse` without a tool name is denied. In Claude Code, tools outside the original matcher (MCP, web, search,
  subagents, skills) run **in shadow**: the guards evaluate them and the result is logged, but the call goes through.

## Profiles of the guards
- `GuardSpec.profiles` (`("general", "projects")` or `("projects",)`) is mandatory for every guard of the base:
  `GuardRegistry.register` fails with the guard's name if it is missing or invalid.
- `GuardSpec.always_on=True` marks the closed list of guards that are always on (`ALWAYS_ON_GUARDS` in `guards.py`: secrets,
  destructive commands, writing outside the working area, self-protection). Giving one of them `profiles` is an error.
- Guards of a layer (`origin="layer"`, `LayerRegistryView`) need no mark and are never filtered.
- `GuardRegistry(profile=...)` validates every guard and does not keep those of the base that belong to another profile
  (`skipped_for_profile()`). The hook builds the registry with `HarnessPaths.profile`; measurements (conformance, false
  positive bank, coverage) use all of them (`all_profiles=True`).
- The denials of the hook outside the registry (broken plugin, broken config, error in the hook) are always on and live in
  `hook_cli.HOOK_DENIALS`. With a broken config only the readings that `credentials_guard` allows and `harness config
  show|check` go through. `knowledge/profiles.md` lists every piece with its profile.

## Decisions (`policy.py`)
- A ledger in layers (`HarnessPaths.decision_layers()`, `LayeredDecisionStore`: one `DecisionStore` per layer). The base uses
  `BASE-NNN` ids and the user's layer `DEC-NNN`. Between layers there is only replacement by `topic_key`, and a `retired`
  decision in the layer turns off the base topic.
- Each base decision carries `spec.profiles`. Compiling takes from the base only those of the active profile, and from the
  layer all of them.
- Inside a layer a new decision supersedes the previous one on its topic, in the 10 domains: `veto`, `permission`, `rule`,
  `model`, `project`, `skill`, `service`, `memory`, `schedule`, `budget`.
- Compilation is atomic, to `compiled_dir()` (`<state_root>/compiled`, or `<overlay>/compiled` with a layer; never inside the
  code tree), with its `AGENTS.md` (`agents_md_out()`, 2560 B at most). A layer may bring the heading of that file in
  `policy/agents_header.md`, where `{src}` is the ledger; `verify` does not watch it, so compile again after changing it.
- `verify_policy` looks for contradictions, broken chains and compiled files out of date; `sweep_ghosts` looks for mentions
  of retired entities. The sweep of `verify` also reads `<overlay>/skills/manifest.json`.

## Security
- Known forms of secrets: `credentials_guard` denies reading or writing a fixed list of credential files (`_SECRET_RULES` in
  `guards.py`; `.pem` and `.key` are not in it), plus the ones a layer adds with `[[protected_files]]`, and dumping the whole
  environment. `secrets_scan_guard` denies the token formats
  of `secrets_scan.py` in what `Write`, `Edit`, `MultiEdit` and `NotebookEdit` write and in the commits a `git push` uploads.
  A `Bearer` followed by a gap of the documentation (`YOUR_…`, `xxxx`) is not a token.
  It does not look for tokens in other shell commands, on purpose: it would stop an `echo` or a commit message.
- A shell command is denied when one of its commands opens a credential file: the readers of `_READERS` and `_TEXT_ARGS`, by any
  path (`/bin/cat`), in a pipe, `$( )`, backticks, `bash -c`, `find -exec` or `xargs`, and the inline code of `python -c`,
  `node -e`, `perl -e`, `ruby -e` or `php -r` that names it and opens something. A search pattern, a `jq` filter, a `sed` or
  `awk` script and code such as `process.env` or `self.env` are text, not files. A command that names a credential file and is
  too long or tangled to read is denied. Not covered: a script on disk, inline code fed by a heredoc, and a name built at run time.
- Dumping the environment is `env`, `printenv`, `set`, `export -p`, `declare -x`, `Get-ChildItem env:`, `/proc/*/environ` and its
  inline forms in Python and Node. Only the names pass (`env | cut -d= -f1`), and so does a filter by literal names that do not
  look like a secret (`_ordinary_env_name`).
- A variable that holds a known token (`_TOKEN_SERVICE`) is denied in a command with `curl`, `wget`, `Invoke-WebRequest` or
  `Invoke-RestMethod`, unless each one goes to its own service: one literal `https` address on the host of that table, only
  options the guard knows, and, if redirections are followed, the token where the client drops it when the host changes
  (`Authorization`). AWS keys have no service. It is also followed through what the same command shows: another variable
  (`T=$GITHUB_TOKEN`, `T=$(… $GITHUB_TOKEN …)`, a list, a hashtable, `for`), which counts from then on even if it is set again,
  and a pipe into the client, which is always denied. Not covered: a token read by another program (`gh auth token`,
  `printenv`), or that goes through a file or a function argument.
- Every `git push` of a command is scanned, wherever it is (a later line, a block, after `sudo`, inside `bash -c`), in the folder
  its own `cd`, `pushd`, `-C` or `--git-dir` gives, also through a variable set in the same command. All of them share one time
  limit (`PUSH_SCAN_S`), and a scan cut by it is denied; one cut by size only warns. Only
  the messages and the added lines count, not the context around them. If a folder cannot be known, the command is denied. Not covered: a push from a script on disk,
  a git alias, `xargs`, another language or another machine (`ssh`, `docker`), and a ref named by a variable it cannot read.
- `permissions_guard`: `Write`, `Edit`, `MultiEdit` and `NotebookEdit` stay inside the repository (or the `cwd`, when it is not in
  one) or in a temporary folder: any called `temp`, `tmp`, `scratch` or `sandboxes` (`_TEMP_PATH_MARKERS`), wherever it is, the
  `/var/folders/…/T/` of macOS and the one in `$TMPDIR`, unless that is the home folder, one above it or a top one. The plans and the
  project memory of Claude Code (`~/.claude/plans/`, `~/.claude/projects/<project>/memory/`) pass too. Without a `repo_root` it
  allows. Without a compiled `permissions.json` it denies what is outside, and says how to compile it. It does not look at writes made by a shell command.
- `confirm_guard` denies the known forms of irreversible commands: hard reset, forced push, forced `clean`, branch deletion
  and `switch`, discarding changes with `checkout` or `restore`, dropping a stash and recursive deletion that git could not
  undo. A rehearsal (`git clean -n`) passes. It finds them anywhere in the command and with their options in any order. The user runs them in their
  own terminal. The confirmation token (`ConfirmTokenStore`) exists, but `NONCES_ACCEPTED` is `False` until there is proof
  that the answer came from the user.
- Recursive deletions are read as the shell would: statements, pipes, `$( )`, blocks, heredocs and what `bash -c`, `cmd /c` or
  `powershell -Command` runs. Each target is judged on its own, so a temp path does not clear the others. It lets through
  (SIM-028) what is in a temporary folder, also through a variable set in the same command; and, inside a git repository,
  tracked files without changes, the folders `node_modules`, `__pycache__`, `.venv` and `.pytest_cache` when everything in them
  is ignored or untracked, and the other folders that a build makes again (`_DELETE_IGNORED_DIRS`: `build`, `dist`, `target`,
  `.next`, `venv`…) only when git ignores them, because people also write those by hand. Outside a repository only a
  `__pycache__` passes, and only when it is a real folder with nothing but `.pyc` files in it: Python writes it again by
  itself, and anything else there (a folder, a note, a link) someone put there.
- One of these folders that does not exist passes, because there is nothing to lose, only when it is certain where the command
  looks for it: a relative and literal name, read from the starting folder, with its parent on the disk and nothing before it
  that changes folder or moves files, and not inside another shell or as another user. In every other case that it is missing
  proves nothing.
- The test `test_delete_oracle.py` checks all this against a real shell: it runs made-up commands that the guard lets through
  with a fake `rm`, `find` and `Remove-Item` over a toy tree, and fails if one of them reaches a file that is not temporary, or
  that neither git nor a tool would give back. Nothing is deleted: it stops if the fakes are not the ones that run. After a
  change here, do the long run too: `py -X utf8 tests/delete_oracle.py --count 20000 --seed <n> --keep <folder>`, and again with
  `--shell powershell`.
- A recursive deletion that runs on another machine, in a container or with another root (`_ELSEWHERE`: `ssh`, `docker`,
  `podman`, `kubectl`, `wsl`, `chroot`…) is always denied, even in `/tmp`: nothing there can be checked from here, and what
  cannot be checked is denied. It does not matter whether it comes quoted, unquoted, in a heredoc or through a pipe.
- A PowerShell path with a provider or a drive of its own (`HKCU:\…`, `Env:\…`, `data:\…`) is never a path on the disk: denied.
- A target with a part that cannot be read (`$`, a backtick, `%`, `{}` or `()`) is denied, even inside a temporary or output
  folder: that part may be `../..`. Every value a variable may have has to pass. A second assignment adds a value, a value that
  is not literal makes the variable unknown, and one set inside a block (`if`, `for`, `case`, a function, `( )`) or after a
  condition (`[ … ] &&`) is worth nothing outside it. One set after `cd x &&` or `mkdir x &&` is empty if that failed, so
  `$D/a` must then be nothing at the root of the disk.
- A relative target is read from the folder of the last `cd`. A `cd` to a folder that does not exist yet counts inside its `&&`
  chain, where nothing runs if it fails; after the chain the target must be fine in both folders. The same goes for a `cd` that
  may not run (`cond && cd x`, `a || cd x`, a block) or that runs in another shell (`cd x | …`, `cd x &`). After a call to a
  function of the same command that changes folder, the folder is unknown. `env -C x` (also `-iC x`, `--chdir x`,
  `--chdir=x`) runs only its own command in `x`: that deletion is read from `x`, as after a `cd`, and the next one from where it
  was. If `x` does not exist or cannot be read, the folder is unknown.
- What the command itself changes counts: deleting a place where it moved something that could be lost is denied, and a `cd` to
  what it already deleted may fail.
- In `bash -c "… $D …"` and in a heredoc with an unquoted mark, `$D` is what it was outside, not what is set inside.
- What `mktemp -d` created passes as the exact variable (`"$D"`). `$D/a`, `cd "$D"` and `find "$D"` pass only after `&&`, or after
  `|| exit`: if `mktemp` failed the variable is empty. `cd $(mktemp -d)` never gives a folder, because the `cd` hides the failure.
- What `find` or `Get-ChildItem -Recurse` deletes is what it finds, and one rule covers its four forms (`-delete`, `-exec rm`,
  `xargs rm` and `| Remove-Item`), with or without `-r`. It passes if the starting folder passes as a target, or if the search
  is limited by name (`-name`, `-Filter`, `-Include`, `Where-Object { $_.Name -eq … }`) to: folders that a build makes again;
  files that a tool makes again (`_GENERATED_FILE`: `*.pyc`, `*.o`, `*.class`…), inside a repository and only when the deletion
  is not recursive; or a pattern for which git says that every match is tracked and without changes. A `*.log`, `*.orig` or
  `*.tmp` is not one of those files: nobody writes it again. Every repository and worktree below the folder answers for its own
  files. A pattern that may match something inside `.git` is denied. A path given to `Get-ChildItem -Recurse` that is missing
  when it runs is a name it looks for in every folder below, and the command may have moved it before: both readings must pass.
  `find -empty` passes. `xargs rm -r` with an input that cannot be read is denied. Loose files named one by one (`rm a b`) are
  not checked.
- All the git processes of one deletion share `DELETE_CHECK_S`; when it runs out, the command is denied.
- A command made to be slow is denied, not let through. Every registered guard decides on any repetitive text of up to 50 KB
  in under 250 ms of processor time (`test_guards_repetitive_input.py` runs them all, a new one too, and those of the layer
  when the suite runs with one; a layer adds its own texts in a `repetitive.json` test fixture). `confirm_guard`,
  `secrets_scan_guard`, `harness_self_guard` and `prefix_door_guard` have a fixed cap of work (`_Budget.MAX_WORK`), and the
  first two also of parentheses inside parentheses and of values of a `for` variable (`_MAX_NESTING`,
  `_ShellWalk.MAX_VALUES`). The cap is over twice what the longest real command needed. Deletions ask git about 60 different
  targets per command at most. A file path of more than 2,000 characters (`_LONGEST_PATH`) is denied.
- Not covered: deletions from another language (`shutil.rmtree`) or a script on disk, loose files named one by one, and commands built from
  variables or base64.
- `tests_integrity_guard`: tests can be edited but not weakened (`perm.edit_tests`, by default
  `allow_with_anti_weakening`). An existing file cannot gain a skip (`skip`, `xfail`, `skipif(True)`, `unittest.skip`), lose
  all its assertions or gain an `assert True`: `Edit` is judged by the text it replaces, `MultiEdit` by each of its changes
  (an assertion that only moves between them is not lost) and `Write` by what is on disk. A `skipif` with a real condition
  passes, and so does a new file born with a `skip`.
- `package_install_guard` (`package_guard.py`, SIM-012) asks before installing a package that no manifest declares, from the
  folder of the command up to the root of its repository (the dependency lists of `pyproject.toml` and `requirements*.txt`, or
  `package.json`): `pip`, also by path or with `python -m`, `uv`, `pipx`, `poetry`, `npm`, `pnpm`, `yarn` and `bun`. A URL, or a
  name it cannot read, asks too. Local paths, requirement files, `pip`, `setuptools` and `wheel` pass. With `[packages]
  undeclared = "deny"` in the layer it denies instead. The word after an option it does not know is taken as its value, not as a
  package. Not covered: what downloads and runs at once (`npx`, `uvx`, `pipx run`) and what runs in a container or another
  machine.
- `unfold_prompt_guard` (SIM-029) asks to break a request down only when it is open or large: a list, three or more
  requests, a whole set, or "what is missing". The same notice asks the agent to trim what it adds itself, never what the user
  asked for (SIM-032): what breaks without it, who carries the hard part, whether it is among the few things that matter most,
  and what goes away in exchange. It reads Spanish and English with the same criterion: a message is read in English only when
  its English function words are more than twice the Spanish ones, and a bounded order over a set ("run all the tests") passes.
- `placeholder_truncation_guard` (SIM-011) and the limits of `SPEC.md` that are kept after compaction (`extract_side_constraints`)
  also read both languages. A comment that explains the code below it is not a mark of omitted code.
- `owner_turns.py` keeps the full text of every message typed in Claude Code in `<state_root>/owner/owner_turns.jsonl`, with
  the known secret formats replaced by a mark (`redact_known_secrets` in `context/continuity.py`). `turn_hash` is the hash of the
  original text. Messages that reach the prompt without a person are kept too, marked as rejected.
- `owner.py` stores the user's vetoes, facts and requests, and recalls the active vetoes at the start of a session. An entry of
  the `[owner] vetos` file without an `id` or a text turns `doctor` red (`owner_vetos_compiled`), and the reminder says that its
  text cannot be read. One with none of the expected fields and a field set to `false` (an inactive veto in an old format) is
  not recalled.

## Content (`content_guards.py`, SIM-024 to SIM-026)
- A `SKILL.md` does not cite another skill, an auto-loaded `MEMORY.md` does not grow past 19 000 B, and durable memory does not
  copy verbatim what was read outside. They fail open: they are not security boundaries.

## Self-protection
- `DecisionKind.ASK` asks the user. The bridge uses the driver's `ask` template (Claude Code: `permissionDecision: "ask"`, exit
  code 0). If the driver has none (Antigravity, the generic one) it denies with `ASK_UNSUPPORTED_SUFFIX`: `ask` never counts
  as `allow`.
- `prefix_door_guard` covers every deployed file, `~/.harness/config.toml` (added by `hook_cli._deployed_paths`) and, deployed
  or not, everything a runtime loads by itself as instructions from the home (`autoload_rel_home` in the drivers:
  `~/.claude/rules/`, `~/.claude/CLAUDE.md` and so on). The `.claude/rules/` of a project stay editable. The text of an `echo`
  does not count as a target unless it has a pipe, a substitution, or `( … )` or `>( … )` outside quotes; `>|` and `>&` are
  redirections.
- `harness_self_guard` (SIM-033, always on):
  - `harness install|uninstall` from the agent, anywhere in the command, is `ask` only with `permission_mode` `default`,
    `acceptEdits` or `plan` and the entrypoint `cli` or `claude-desktop` (`owner_turns.INTERACTIVE_ENTRYPOINTS`). Anything
    else is `deny`.
  - `pip`, `pipx` or `uv tool` commands that remove harness or install another one over it (by name, `code_root`,
    `pyproject.toml`, wheel, sdist or URL) are `deny`.
  - Moving or deleting is `deny` for the `code_root`, a folder that contains it, its `harness/` (also what is directly inside:
    `__init__.py`, `__main__.py`, `_hook_entry.py` and each subpackage), its `pyproject.toml`, a wildcard directly under the
    root, or `~/.harness`. They are also protected as a destination, including that of `robocopy /MIR|/PURGE`. The guard
    follows `cd` and looks behind `cmd /c`, `-c`, `{` and pipes.
  - `-EncodedCommand` is decoded, and denied if it cannot be read. What arrives through a pipe or `$_` counts as a path, and
    8.3 short names are resolved.
- The bank (`_fp_bank_decide`) decides with the entrypoint of each case (`setup.entrypoint`, `cli` by default).

## Privacy scan (`privacy_scan.py`, C7)
- `harness privacy scan` prints `path:line: kind` and never the value it found: paths are redacted, errors quote nothing they
  read, and the exit code is 0 clean, 1 findings, 2 the scan could not run. When in doubt, it is a finding.
- Scope: the tracked files in `HEAD`, which is what gets published, in the index and on disk (a finding that the disk no longer has
  is shown as `HEAD:path` or `index:path`), or a plain folder (`--dir`); `--history` adds every file version reachable from
  `HEAD` (`<blob>:path:line`) and `--metadata` adds commits and tags (only GitHub noreply addresses pass, and names and messages
  are scanned too). `--base <commit>` leaves out of both what that commit already has. It walks git objects instead
  of `git log -p`, which hides what only a merge commit adds.
- The generic patterns are in `_RULES`. A user folder counts as Windows, WSL, Cygwin, a URL, JSON or the project folders of Claude
  Code write it. `git@` is exempt only at public hosts (`_PUBLIC_GIT_HOSTS`): anywhere else the domain says who someone works for.
  In an assignment, a password may have spaces or start with `$`; a variable, a template and, for tokens and API
  keys, a value made of words (`nextToken`) do not count.
- `unscannable` is what cannot be read in full: a known binary or compressed format, any control character (a NUL anywhere), bytes
  that are no text encoding, more than 2 MB, a Git LFS pointer. Its raw bytes are searched all the same, as UTF-8, cp1252 and
  UTF-16, for the private list and, in runs of 10 or more characters, for the generic patterns.
- `.privacy-allow` only lifts `unscannable`, for one path and one content: its lines are `<sha256> <path>`, and the scan prints the
  one to add. What can be read inside the file is still a finding. A file over 100 MB cannot be exempted.
- The private list is `--denylist <file>`, or `privacy/denylist.txt` of the overlay; an overlay without that file is an error unless
  `--generic` is given, and so is a list with control characters or odd line breaks (UTF-16 without a mark), which would match
  nothing. Its `re:` entries work line by line.
- An entry of several words matches however its words are separated: spaces of any kind, line breaks (also written `\n`), and the
  mark of a quote, a comment or a table at the start of the next line. An invisible character hides nothing, inside a word or
  between two.
- Text is compared in NFC and without case. One with escapes (`%5C`, `\u00f1`, `\/`, `&ntilde;`) is searched with and without them,
  and one that is not valid UTF-8 is read as UTF-8, cp1252 and cp850. The list is searched in GitHub noreply addresses too.
- `harness privacy install-hook` writes a `pre-push` hook that fails closed and scans what each ref uploads, its name included. What
  the remote already has comes from the remote itself (`git ls-remote`), not from the local `origin/*` refs, which are wrong after
  `origin` is pointed at another repository; if the remote does not answer in 30 seconds, its process tree is killed and the whole
  history is scanned. The `.privacy-allow` it obeys is the one of the pushed commits. It only runs the
  `harness` of the folder it was installed from: another copy on the machine could be an older scanner. A hook that was already
  there is kept with `--chain`, which runs it first, as git would: in Windows one without a `#!` line is refused, because git
  cannot run it and blocks the push.
- Not covered: `git push --no-verify`; data encoded inside a text (base64) or compressed inside a file that a person exempted; a
  word of the list broken by a hyphen at the end of a line, or two words with markup between them (`</td><td>`); a password
  without quotes (YAML, shell variables). CI scans every file version of a pull request, but not its commit messages or emails.

## Review of pull requests (`review_pr.py`, C6)
- `harness review-pr <n> [-R owner/name] [--dry-run]` hands the diff of a pull request to an isolated Claude and comments its
  report. It informs the maintainer; it does not merge or approve. Exit codes: 0 published, whatever the verdict; 2 no
  trustworthy review, so nothing was published; 3 daily cap. `--dry-run` does everything except publishing, spends a review
  of the cap and prints the comment.
- Run it as `py -P -X utf8 -m harness review-pr <n> -R owner/name`, in a folder that is not a clone: it does not need one.
  Without `-P`, `-m harness` loads the `harness` folder it finds where you are. Never run it while the branch of the pull
  request is checked out there, or in the folder an editable install points to: that branch would run with your GitHub
  credential. The command does not check for this, because the check would be in the code of that same branch.
- Every child process (`gh` and `claude`) starts in an empty temporary folder, with `NoDefaultCurrentDirectoryInExePath` set,
  so that none of them runs a program or reads a setting from the folder you are in.
- The repository is `-R` or `[public_repo] repo` of the overlay, in that order, and the command says which one it used.
- One commit from start to end: the `windows` check of GitHub Actions has to be green on it, the diff is asked for by its SHA
  (not with `gh pr diff`, which gives whatever is there at that moment) and has to hold every changed file and as many added and
  removed lines as GitHub counts, or it was cut and there is no review. If the head or the base branch moved before publishing,
  nothing is published.
- The brief is `docs/review/pr-review-agent.md` at the tip of the default branch, read through the GitHub API: the base of an old
  pull request may hold a brief that was fixed later. A pull request against any other branch is refused. The diff travels
  after the brief on the standard input, byte by byte, between two lines with a random marker.
- The reviewer is `claude -p --restricted --tools "" --strict-mcp-config` with an empty MCP file, an empty folder, a closed list
  of environment variables and no saved session. If its `init` event does not show an empty list of tools and connectors, and
  Claude Code 2.1.327 or later, its whole process tree is killed at once.
- Any doubt is an error, never a `PASS`: a first line that is not exactly `VERDICT: PASS|CHANGES|BLOCK`, a second verdict, a
  `PASS` followed by anything but `No findings.`, a `CHANGES` or `BLOCK` without a finding (a line that starts with `- `), no
  report or two of them, a failed process, or one that runs past 15 minutes.
- Nothing that the diff does not show gets a `PASS`: with a binary file, a submodule, a Git LFS file, a change of file mode only,
  or a file that comes without its content (renamed whole, empty, or cut by GitHub), the harness publishes `CHANGES` instead and
  names the kind above the report. An empty file counts because the diff does not tell it from a cut one.
- Before publishing, the report and the comment go through the privacy scan with the private list of the overlay, and through a
  search for the email of the Claude account, also when it is spelled out, and for the name of the user folder as a word. If
  Claude Code has a session but does not say its email, there is no review. A finding names the kind, never the value, and is
  added to `[report] buzon` of the overlay if there is one. The report stays in `<state_root>/reviews/pr-<n>/`, and the notice says
  that it comes from the text of a stranger, so a person reads it and no agent opens it. The diff is never saved.
- In the comment, the report is inside a code block whose fence is longer than any in it, so mentions, references, HTML, links
  and images do nothing; hidden characters are shown as escapes. The first line, `<!-- harness-review sha=… verdict=… -->`, is
  the only HTML comment.
- A pull request runs its own copy of CI, so the green check is weak evidence, and the comment always says so. Above the report
  the harness, not the reviewer, names what the diff touches, with fixed labels and never with a path the author chose. There are
  two levels. Serious, where the green check proves nothing: `.github/`, `CODEOWNERS`, any `conftest.py`, the configuration of
  pytest or packaging in any folder, a new file or package in the root folder (a `pip.py` there replaces the real one),
  `harness/__main__.py`, `harness/governance/`, `harness/verification/`, `policy/`, `.privacy-allow`, `.gitleaks*`,
  `docs/review/` and a path it cannot read. Smaller: `tests/` and everything else that is not prose (`.md`, `.rst`, `.txt`) in
  `docs/` or `knowledge/`.
- Caps: a diff over 204 800 bytes gets `CHANGES` without calling the reviewer, also when it is so large that GitHub refuses to
  send it or cuts the answer, which the comment says. At most 20 reviews run per day. Each one takes a file in
  `<state_root>/reviews/daily/<date>/` that only one process can create; a failed review counts.
- Not covered: Claude Code puts the email of the account and the path of the temp folder in the context of the reviewer, and an
  encoded email or user name (base64, reversed) would pass the search. A folder name under 4 characters, or one that is a common
  word (`admin`, `mark`), is only caught inside a user path. That rules and memory stay out cannot be seen in `init`:
  `test_reviewer_isolation` checks it against a control. It spends quota, so it only runs with `HARNESS_LIVE_REVIEWER=1`; run it
  when you update Claude Code and write the version in the first line of the brief.

## Protection of the repository (`repo_protection.py`, C6)
- `harness repo protect [-R owner/name] [--apply]` keeps one ruleset, `harness: default branch`, on the default branch of a GitHub
  repository. Without `--apply` it prints the differences and what it would send, and changes nothing. With it, it creates the
  ruleset or updates the one with that name, and then reads it again. A second run finds nothing to change.
- The ruleset: active, on `~DEFAULT_BRANCH` with no branch excluded; a pull request with one approval or more, from a code owner,
  dropped by a later push; the `windows` check of GitHub Actions (app 15368, so that no other app can post one with that name),
  strict; no force push, no deletion. The only exception is the administrator role in `pull_request` mode, which skips the rules
  only to merge a pull request.
- `harness repo check-protection [-R owner/name]` exits 0 if all of it is in place, 1 with each difference by name, 2 if it could
  not find out: no network, no access, no repository, two rulesets with the name, an answer with an unexpected shape, or any other
  failure. "I could not read it" is never green. GitHub shows `bypass_actors` only with write access, so less than that is a 2.
- Anything stricter is not a difference, and `protect` keeps it: more approvals, more checks, other rules.
- It also reports what makes the code owner rule ask for nobody: no CODEOWNERS file, or a line that GitHub ignores, for example
  because it names an account that cannot write to the repository. `protect` cannot fix that: it is a file of the repository.
- The repository is `-R` or `[public_repo] repo` of the overlay, as in `review-pr`, and every call goes through `gh`.
- Not covered: whether CODEOWNERS names every path, who the administrators are, and what they do with their exception.

## In shadow
- `prepush.py` and `refs_watch.py` record pushes and commands that would lose commits. They never block.
- `decision_log.py` writes one line per guard and event, without the text of the command, the prompt or the reason.

Boundary rule:
- `governance` (rank 4) imports only from `execution`, `tools`, `context` and `lifecycle`, and injects the compiled
  configuration (`compiled_dir()`) downwards.
