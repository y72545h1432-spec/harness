# Install the whole harness, or only the part you need

Generated from [`parts.json`](parts.json): do not edit by hand; change that file and run
`python -X utf8 -m harness knowledge install-guide`.

Most people come for one thing: the rules, a skill, the ideas behind a guard. Each part below says what it is for,
which folders it needs, which folders come with it and why, what it requires, the steps and how to check them. The
folders that come with a part are what keep a partial download from losing the reasons and the evidence behind it.

## Which part do you need?

| Part | For |
| --- | --- |
| [Everything, in Claude Code](#whole) | You use Claude Code and want the guards, the rules, the skills and `doctor` working together in every project. |
| [Only the rules, for any agent](#rules) | Your agent is not Claude Code, or you want the short rules without the guards. |
| [Skills, one or all](#skills) | You want the agent to follow a tested method for recurring work: verifying a change, reviewing security, designing a large feature and more. |
| [One lead session that delegates](#orchestration) | You work from one lead session and want to hand planning, building and checking to sub-agents and parallel worktrees without filling its context. |
| [Guards for your own harness](#guard-ideas) | You build your own harness and want to know which guards are worth having, what each one stops, what it lets through on purpose, what it costs, and the cases to test yours against. |
| [Lessons and measurements](#knowledge) | You want what was learned and measured, with nothing to install: when a green result proves nothing, the limits of Windows and git, and how the harness was measured. |
| [Change the harness and send a pull request](#contribute) | You want to fix something, add a guard, a skill or a lesson, and send it. |

In every partial download, the files at the top of the repository come too: this guide, `parts.json`,
`CAPABILITIES.md` with everything the harness does, the README and the license. So does every file that sits
directly inside a folder on the way to the ones you asked for. To take another part later, run
`git sparse-checkout add` with its folders; to get everything, run `git sparse-checkout disable`. Replace
`<repository-url>` with the address of this repository.

<a id="whole"></a>

## Everything, in Claude Code

You use Claude Code and want the guards, the rules, the skills and `doctor` working together in every project.

Clone the whole repository:

```powershell
git clone <repository-url> harness
cd harness
```

Requires: Windows (macOS and Linux are experimental); Python 3.12 or later; git; Claude Code 2.1.295 or later.

In the clone, install the package, the hooks, the rules and the skills, then check them:

```powershell
py -m pip install -e .
py -X utf8 -m harness install
py -X utf8 -m harness doctor
```

For long projects with several sessions or agents, choose the second profile instead. It adds the team rules and the orchestration kit:

```powershell
py -X utf8 -m harness install --profile projects
```

Check: `doctor` ends with 0 failed.

- Do not move or delete the clone while the harness is installed: the hooks run its code. README.md explains what to do if every tool is blocked.
- In Antigravity, `install` only deploys the rules file. The hook template is `adapters/antigravity-hooks.json`, and the guards do not run there until you set those hooks up yourself.

<a id="rules"></a>

## Only the rules, for any agent

Your agent is not Claude Code, or you want the short rules without the guards. The rules are plain text that any agent can read.

Download only these folders:

```powershell
git clone --filter=blob:none --sparse <repository-url> harness
cd harness
git sparse-checkout set harness policy knowledge/lessons
```

What comes with it, and why:

- `knowledge/lessons`: the measured mistakes behind several rules; `knowledge/profiles.md`, which comes with it, gives the reason for every rule.

Requires: Python 3.12 or later; git.

In the folder, compile the rules. Nothing is installed: the package runs from the folder, and the last line shows where the file was written.

```powershell
py -X utf8 -m harness policy compile
```

Copy the compiled file to where your agent reads its instructions. In your home folder it applies to every project:

```powershell
Copy-Item "$env:LOCALAPPDATA\harness\compiled\AGENTS.md" "$HOME\AGENTS.md"
```

Check: `py -X utf8 -m harness policy verify` ends with PASS.

- Without the guards, nothing enforces these rules: the agent reads them and may still not follow them.
- If the whole harness is installed on this machine, you already have the rules, and compiling here would replace the installed copy.

<a id="skills"></a>

## Skills, one or all

You want the agent to follow a tested method for recurring work: verifying a change, reviewing security, designing a large feature and more. CAPABILITIES.md describes each skill.

Download only these folders:

```powershell
git clone --filter=blob:none --sparse <repository-url> harness
cd harness
git sparse-checkout set skills knowledge/lessons
```

What comes with it, and why:

- `knowledge/lessons`: the mistakes several skills are written to avoid, each with its evidence.

Requires: Claude Code, or any agent that reads a skill folder with a SKILL.md; Python 3.12 or later only for the scripts of optimize-system and recombine-parts, which use the standard library.

Copy every skill into Claude Code's skills folder:

```powershell
New-Item -ItemType Directory -Force "$HOME\.claude\skills" | Out-Null
Get-ChildItem skills -Directory | Copy-Item -Destination "$HOME\.claude\skills" -Recurse -Force
```

Or copy only the one you want:

```powershell
Copy-Item skills\verify-change "$HOME\.claude\skills" -Recurse -Force
```

Check: `~/.claude/skills/<name>/SKILL.md` exists for each skill you copied. Claude Code picks it up in the next session.

- Each skill's `trigger-set.md` says when it should load and when it should not.
- `orchestrate-lead-session` works best with its kit: see the orchestration part.
- `harness uninstall` does not remove skills you copied by hand.

<a id="orchestration"></a>

## One lead session that delegates

You work from one lead session and want to hand planning, building and checking to sub-agents and parallel worktrees without filling its context.

Download only these folders:

```powershell
git clone --filter=blob:none --sparse <repository-url> harness
cd harness
git sparse-checkout set skills/orchestrate-lead-session adapters/agents docs/guides docs/review
```

What comes with it, and why:

- `docs/guides`: the long version of the skill: where each request goes, how many sub-agents by size, and the five steps.
- `docs/review`: the brief the harness gives an isolated reviewer of a pull request, a worked example of briefing another agent.

Requires: Claude Code.

Copy the skill and the definition of the worktree worker:

```powershell
New-Item -ItemType Directory -Force "$HOME\.claude\skills", "$HOME\.claude\agents" | Out-Null
Copy-Item skills\orchestrate-lead-session "$HOME\.claude\skills" -Recurse -Force
Copy-Item adapters\agents\worker-worktree.md "$HOME\.claude\agents" -Force
```

Check: `~/.claude/skills/orchestrate-lead-session/SKILL.md` and `~/.claude/agents/worker-worktree.md` exist.

- With the whole harness, this kit comes in the `projects` profile, together with the team rules it relies on.

<a id="guard-ideas"></a>

## Guards for your own harness

You build your own harness and want to know which guards are worth having, what each one stops, what it lets through on purpose, what it costs, and the cases to test yours against.

Download only these folders:

```powershell
git clone --filter=blob:none --sparse <repository-url> harness
cd harness
git sparse-checkout set knowledge/guards benchmarks harness/governance
```

What comes with it, and why:

- `harness/governance`: the code of the guards, to read; it runs only together with the rest of the package.

Requires: Nothing to read it; Python 3.12 or later and the whole clone only to run the cases against these guards.

Start at `knowledge/guards/README.md`. Each guard has a page with why it exists, what it stops, what it lets through on purpose, its time and its false positives. `knowledge/EVIDENCE.md`, which comes with it, sums them up in one table.

Test your own guard with the cases in `benchmarks/fp_bank`: `must_stop/` holds actions a guard has to deny, ask about or warn about, and `ambiguous/` holds close but legitimate actions it has to let through. Each case is a hook event as Claude Code sends it, with the expected answer written before it was run. `benchmarks/conformance` adds known gaps, recorded as gaps.

With the whole clone, run the same cases against these guards:

```powershell
py -X utf8 -m harness sim measure
py -X utf8 -m harness conformance run
```

- `sim measure` also writes the times it measures into the cards in `knowledge/guards/sim.jsonl`; `conformance run` writes nothing.

<a id="knowledge"></a>

## Lessons and measurements

You want what was learned and measured, with nothing to install: when a green result proves nothing, the limits of Windows and git, and how the harness was measured.

Download only these folders:

```powershell
git clone --filter=blob:none --sparse <repository-url> harness
cd harness
git sparse-checkout set knowledge
```

Requires: Nothing.

Start at `knowledge/README.md`: every file is at most two links from it.

- `knowledge/OPEN_QUESTIONS.md` lists what is still unresolved. Replications, counterexamples and negative results are welcome.

<a id="contribute"></a>

## Change the harness and send a pull request

You want to fix something, add a guard, a skill or a lesson, and send it.

Clone the whole repository:

```powershell
git clone <repository-url> harness
cd harness
```

Requires: Python 3.12 or later; git; a fork of the repository.

Use the address of your fork in the clone. Then follow CONTRIBUTING.md to set up a throwaway state, and run the whole gate before you open the pull request:

```powershell
py -X utf8 -m harness dev gate
```

Check: the gate ends in green.

## For agents

[`parts.json`](parts.json) is the same map in a form you can read without parsing this page. When you download one
part, also take every folder in its `brings`, and tell the person what else exists: CAPABILITIES.md lists it all.
