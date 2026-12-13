# Harness

Also in Spanish: [README.es.md](README.es.md).

## Vision

A harness anyone can install and use, where the line between an expert at building harnesses and someone just starting
disappears. It is public so that each person can add their part: ideas, what worked for them and what did not. Building
and testing a harness stops being a long project: you download it, use it and see what helps, with the reasons already
written down so that nobody repeats the same mistakes.

## What it is

A harness is the code around a coding agent: the checks that run before it acts, the rules it reads and the skills it can
load. This one installs into your home folder and works in every project. It is plain Python with no runtime
dependencies, and it has four parts:

- **Guards.** Small deterministic checks that run on the agent's hooks. They allow, warn, ask you or deny. They do not
  call a model.
- **Rules.** A ledger of decisions in `policy/decisions.json`, compiled into a short `AGENTS.md` and into the files the
  guards read. You can put your own decisions on top without editing this repository.
- **Skills.** Instructions for recurring work, such as verifying a change or reviewing the design of a large feature.
- **`doctor`.** A command that checks that what is installed is complete, consistent and really blocks what it should.

Claude Code gets all four parts. For Antigravity there is a driver and a hook template, but `install` only deploys the
rules file: its hooks are not installed, so **the guards do not run there** until you set the hooks up yourself.

Why each guard exists, and what it costs, is measured in `knowledge/guards/sim.jsonl`.

Those four parts are only the start. [CAPABILITIES.md](CAPABILITIES.md) lists everything the harness does, generated
from the code so that nothing is left out: every command (memory shared between sessions, false-positive tracking, usage
reports, privacy scan, pull request review, branch protection, an MCP server and more), every skill, every guard with
its measured card and what each layer is responsible for.

## Install

This section installs everything. To take only one part, such as the rules for another agent, a skill or the ideas
behind the guards, with the folders that should come with it, see [INSTALL.md](INSTALL.md).

You need Windows, Python 3.12 or later, git and Claude Code 2.1.295 or later (older versions ignore the setting that
blocks a tool when its hook fails, and `install` warns about it). macOS and Linux are experimental: expect rough edges.

Clone the repository, open a terminal in the clone and run:

```powershell
py -m pip install -e .
py -X utf8 -m harness install
py -X utf8 -m harness doctor
```

`install` writes these files and keeps a copy of anything it replaces:

- `~/AGENTS.md`, the compiled rules;
- `~/.claude/settings.json`: the hooks, the status line, and `cleanupPeriodDays` set to 36500 so that Claude Code does not
  delete your old transcripts. Your other settings and hooks stay;
- `~/.claude/skills/` and `~/.claude/agents/worker-worktree.md`;
- `~/.harness/config.toml`, with the profile you chose.

Running it again without changes prints `no changes`. To update, run `git pull` and then `install` again.

Do not move or delete the clone while the harness is installed: the hooks run its code, and if they cannot find it,
Claude Code blocks every tool.

### If every tool is blocked

The agent cannot fix this. Do it yourself, from your own terminal:

1. In the clone, run `py -X utf8 -m harness uninstall`.
2. If that fails too, delete from `~/.claude/settings.json` the `PreToolUse` entry that runs `harness._hook_entry`.
3. Once the clone is back in its place or repaired, run `install` again.

## Two profiles

| Profile | For | What it adds |
| --- | --- | --- |
| `general` (default) | Any kind of work | The protections that are always on, checks for evidence, weakened tests, unknown packages and truncated code, seven skills and a few short rules |
| `projects` | Long-running projects with several sessions or agents | Everything in `general`, plus rules for commits, branches, handoffs and briefs, a reminder to break down large requests, a guard that keeps one skill from citing another and the `orchestrate-lead-session` skill |

`knowledge/profiles.md` lists every piece, its profile and the reason. To choose the second one:

```powershell
py -X utf8 -m harness install --profile projects
```

To switch, run `uninstall` first. `install` refuses to change the profile of an existing installation.

## What it protects

In every profile, when the agent uses Claude Code's file and shell tools:

- **Secrets.** It cannot read or write a fixed list of credential files: `.env` and `<name>.env`, SSH private keys (`id_rsa`,
  `id_ed25519`, `id_ecdsa`, `id_dsa`), AWS credentials, `.netrc`, `.npmrc`, `.pypirc`, the credentials of Claude Code
  (`.claude.json`, `.credentials.json`), MCP configuration (`.mcp.json`), `creds.json` and exported cookies (`cookies.txt`).
  In the shell that covers the usual commands that read or copy a file (`cat`, `sed`, `jq`, `base64`, `cp` and so on), also
  behind `bash -c`, `find -exec` and `xargs`, and one-line code such as `python -c` and `node -e` that names the file. It cannot
  dump the whole environment, only list the names or look for one that does not sound like a secret. An environment variable
  with a known token can only go to its own service, such as `GITHUB_TOKEN` to `https://api.github.com`. Text with a known token
  format (Anthropic, OpenAI, GitHub, bearer, JWT or a private key block) cannot be written with the file tools or uploaded with
  `git push`.
- **Destructive commands.** The common forms of `git reset --hard`, forced pushes, discarding changes and recursive deletions
  of anything git could not give back, outside temporary folders, are denied. You run those yourself, in your own terminal.
  Deleting what a build makes again (`build`, `dist`, `target` and the like) goes through when git ignores it; `node_modules`,
  `__pycache__`, `.venv` and `.pytest_cache` also when they are just untracked. What `find`, `xargs` or
  `Get-ChildItem | Remove-Item` delete counts like `rm -rf`, except files that a tool makes again, such as `*.pyc`. A
  recursive deletion on another machine or in a container (`ssh`, `docker exec`, `wsl`) is always denied, even in its `/tmp`,
  because nothing there can be checked from here. Other ways of writing them can get through.
- **Files outside the project.** The file tools can only write in the current repository (or in the current folder, if it is
  not in one), in any folder called `temp`, `tmp`, `scratch` or `sandboxes`, wherever it is, in the temp folder of the system,
  and in the plans and project memory of Claude Code.
- **The harness itself.** The agent cannot edit the installed hooks, settings or profile. `install` and `uninstall` ask
  you first, or are denied when nobody is there to answer.

If the hook itself fails, or its guards take more than 20 seconds, the tool call is blocked instead of going through
unchecked.

## What it does not protect

The guards catch mistakes. They are not a sandbox, and they will not stop someone determined to get around them.

- **Shell commands can still write outside the project.** The write boundary covers the file tools only; `echo x > ../y` goes
  through.
- **The guards read the text of a command and do not run it.** A script that opens a credential file and a path built at run time
  are not seen, and code fed to an interpreter through a heredoc may not be. Neither are deletions made from code, such as
  `python -c "shutil.rmtree(...)"`, nor deleting files by their names, one by one.
- **A token can still reach its own service.** The guard checks where a token goes, not what is asked there: with
  `GITHUB_TOKEN`, `curl` can delete a repository through the API. It knows the variables `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`,
  `GITHUB_TOKEN`, `GH_TOKEN`, `CLOUDFLARE_API_TOKEN`, `STRIPE_SECRET_KEY` and the two AWS keys (which it lets go nowhere), and only
  in `curl`, `wget` and the web commands of PowerShell. A token copied to another variable or sent through a pipe is followed
  inside the same command. One that comes from a variable with another name, from another program (`gh auth token`) or
  through a file is not seen.
- **A package can still run without being installed.** `npx`, `uvx` and `pipx run` download a package and run it at once, and
  the guard that asks about undeclared packages does not look at them, nor at what a requirements file lists.
- **Without git there is nothing to check a deletion against.** In a folder that is not in a git repository, every recursive
  deletion outside temporary folders is denied, even of `node_modules`.
- **Not every secret is covered.** `.pem` and `.key` files are not on the list, and a token written with a shell command is
  not looked for.
- **A session opened inside the clone can change the guards.** The clone is then the current repository, so the agent can
  edit the code of the guards that check it. Open one there only to work on the harness.
- **MCP tools, web tools, search and subagent calls are only observed.** In Claude Code the guards evaluate them and log
  what they would have decided, but always let them through. A search over a `.env` file is one example.
- **A broken hook does not block Antigravity.** Since version 1.5.25 of its command line, a hook that fails or runs out of
  time lets the tool through, unless an organization requires that hook
  ([changelog](https://github.com/google-antigravity/antigravity-cli/blob/main/CHANGELOG.md)). The 20 second limit still
  works there, because the hook itself says no. A hook that does not start cannot.
- **Rules are advice.** A model can ignore `AGENTS.md`; only the guards are enforced. Claude Code also reads `~/AGENTS.md`
  only in projects inside your home folder, and only if no `CLAUDE.md` is in the project or above it
  ([documentation](https://code.claude.com/docs/en/memory#agents-md)).
- **There are false alarms.** Each guard must stay under 5 % on the test bank, which is not your work. If a guard stops
  something legitimate, please open an issue with the command.

### What it records

Everything stays on your machine, in `%LOCALAPPDATA%\harness`:

- the decision of each guard, without the text of the command or of your message;
- the full text of every message you send in Claude Code, in `owner\owner_turns.jsonl`. It is there to check that a decision
  said to be yours quotes something you wrote;
- a short history per project with the start of your prompts, the files edited and the checks run, used to brief your next
  session.

Known secret formats are removed from the messages and from the history before they are written. Nothing is sent anywhere.

## Your own layer

Your decisions, skills and plugins can live in a private folder that is loaded on top of this repository. That folder is your
layer, and the commands call it the overlay. An empty `overlay.toml` in it is enough to start:

```powershell
py -X utf8 -m harness install --overlay C:\path\to\my-layer
py -X utf8 -m harness config show
```

From then on `harness decide set` writes there, and a decision of yours replaces the base decision on the same topic.

A skill of this repository can carry notes of yours, such as where the open problems of your projects live, without a
copy of the whole skill: put the files in `skills/additions/<skill>/` of your layer and they are installed next to the
skill's own files. They add, never replace: a file with the same name as one of the skill's is refused.

`[[protected_files]]` adds your own credential files to the ones the guards protect. `pattern` is a regular expression,
looked for in the path of a file and in shell commands:

```toml
[[protected_files]]
label = "tax software key"
pattern = '(?i)tax-tool[/\\]keys[/\\]'
```

Installing a package that your project does not declare asks you first, because models sometimes make up package names. To
block it instead:

```toml
[packages]
undeclared = "deny"   # "ask" by default
```

Two more tables of `overlay.toml` turn on optional pieces. Without them, the hooks do not even load the code:

```toml
[watch]                                # tell every open session when something lands in the main branch
repos = ["~/one-project", "~/other"]   # besides the repository of the session
rule_files = ["AGENTS.md"]             # name these when they change

[board]                                # start each session with a brief of the branches in progress
refresh = ["{python}", "-m", "my_board", "generate"]   # your program that writes the snapshot
view_command = "my_board show"
```

`[watch]` asks the remote of those repositories for changes with your own `git`, and it never merges or changes your files. The
format of the snapshot that `[board]` reads is in `harness/context/SPEC.md`.

## Uninstall

```powershell
py -X utf8 -m harness uninstall
```

It removes what `install` put there and gives back what it had replaced. Files you changed afterwards are kept, and it says
so. To undo only the last run of `install`:

```powershell
py -X utf8 -m harness uninstall --restore-backup
```

The records and backups in `%LOCALAPPDATA%\harness` stay until you delete them. `pip uninstall harness` removes the package;
run it after `harness uninstall`, never before.

## Contribute

Ideas, fixes and results are welcome, and a result that did not work is as useful as one that did. Start with `AGENTS.md`:
it explains the layers, the boundaries and the gate every change must pass. A new guard also needs a measured card that
says why it exists, how long it takes and how often it is wrong.
