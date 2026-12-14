"""`CAPABILITIES.md`: one page with everything the core does, generated so that nothing is left out.

The page is built from what the code already declares: the commands and their help (the CLI parser), the layers (the
`SPEC.md` of each one), the skills (`skills/manifest.json` and each `SKILL.md`) and the guards (`knowledge/EVIDENCE.md`).
A new command, skill or layer shows up the next time it is generated; `harness knowledge capabilities --check` and its
test fail while the page is out of date.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

HEADER = (
    "# What this harness can do\n\n"
    "Everything the core offers, in one page. Generated from the code: do not edit by hand; run\n"
    "`python -X utf8 -m harness knowledge capabilities` after a change, and the test fails while this page is out of date.\n"
)


def _subparsers(parser: argparse.ArgumentParser) -> argparse._SubParsersAction | None:
    return next((a for a in parser._actions if isinstance(a, argparse._SubParsersAction)), None)


def _commands(parser: argparse.ArgumentParser, prefix: str = "harness") -> list[tuple[str, str]]:
    """Each command and subcommand, in the order the parser declares them, with its help line."""
    sub = _subparsers(parser)
    if sub is None:
        return []
    helps = {a.dest: (a.help or "") for a in sub._choices_actions}
    rows: list[tuple[str, str]] = []
    for name, child in sub.choices.items():
        full = f"{prefix} {name}"
        rows.append((full, " ".join(helps.get(name, "").replace("%%", "%").split())))
        rows.extend(_commands(child, full))
    return rows


def _first_sentence(text: str) -> str:
    text = " ".join(text.split())
    match = re.match(r"(.+?[.:;])(?:\s|$)", text)
    return (match.group(1) if match else text).rstrip(":;").rstrip(".") + "."


def _layers(code_root: Path) -> list[tuple[str, str, list[str]]]:
    """(title, path of the SPEC, what it is responsible for) for each layer, by its number."""
    out = []
    for spec in sorted((code_root / "harness").glob("*/SPEC.md")):
        lines = spec.read_text(encoding="utf-8").splitlines()
        title = lines[0].lstrip("# ").strip() if lines else spec.parent.name
        items = [ln[3:].strip() for ln in lines if ln.startswith("## ")]
        if not items:  # first-level bullets, with the lines that continue them
            bullets: list[str] = []
            for ln in lines:
                if ln.startswith("- "):
                    bullets.append(ln[2:])
                elif bullets and ln.startswith("  ") and not ln.lstrip().startswith("- "):
                    bullets[-1] += " " + ln.strip()
                elif not ln.startswith("  ") and bullets and bullets[-1]:
                    bullets.append("")  # any other line ends the bullet
            items = [_first_sentence(b) for b in bullets if b]
        out.append((title, spec.relative_to(code_root).as_posix(), items))
    return sorted(out, key=lambda t: int(re.search(r"\d+", t[0]).group(0)) if re.search(r"\d+", t[0]) else 99)


def _skill_description(skill_md: Path) -> str:
    """The `description:` of the front matter, also when it is folded over several lines (`>-`)."""
    if not skill_md.is_file():
        return ""
    lines = skill_md.read_text(encoding="utf-8").splitlines()
    for i, ln in enumerate(lines):
        if ln.startswith("description:"):
            value = ln[len("description:"):].strip()
            if value in (">", ">-", "|", "|-"):
                rest = []
                for nxt in lines[i + 1:]:
                    if not nxt.startswith(" "):
                        break
                    rest.append(nxt.strip())
                value = " ".join(rest)
            if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            return value.replace('\\"', '"')
    return ""


def _skills(code_root: Path) -> list[tuple[str, str, str]]:
    manifest = json.loads((code_root / "skills" / "manifest.json").read_text(encoding="utf-8"))
    rows = []
    for entry in manifest.get("keep_core", []):
        name = entry["name"]
        rows.append((name, ", ".join(entry.get("profiles", [])),
                     _skill_description(code_root / "skills" / name / "SKILL.md")))
    return rows


def _guard_count(code_root: Path) -> int:
    evidence = code_root / "knowledge" / "EVIDENCE.md"
    if not evidence.is_file():
        return 0
    return sum(1 for ln in evidence.read_text(encoding="utf-8").splitlines() if ln.startswith("| [`"))


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def render(code_root: Path, parser: argparse.ArgumentParser) -> str:
    code_root = Path(code_root)
    parts = [HEADER]

    guards = _guard_count(code_root)
    lessons = len([p for p in (code_root / "knowledge" / "lessons").glob("*.md") if p.name != "README.md"])
    parts.append(
        "\n## At a glance\n\n"
        f"- **{guards} guards** that run on the agent's hooks, each with its measured card: "
        "[knowledge/EVIDENCE.md](knowledge/EVIDENCE.md) and one page per guard in [knowledge/guards](knowledge/guards/README.md).\n"
        f"- **{len(_skills(code_root))} skills** for recurring work (table below).\n"
        f"- **{len(_commands(parser))} commands and subcommands** (table below).\n"
        f"- **{len(_layers(code_root))} layers**, each with a `SPEC.md` that says what it does and what it does not.\n"
        f"- **{lessons} lessons** with evidence in [knowledge/lessons](knowledge/lessons/README.md).\n"
    )

    parts.append("\n## Commands\n\nRun any of them as `python -X utf8 -m harness ...`; `--help` gives the options.\n\n"
                 "| Command | What it does |\n| --- | --- |\n")
    parts.append("".join(f"| `{cmd}` | {_cell(h)} |\n" for cmd, h in _commands(parser)))

    parts.append("\n## Skills\n\n| Skill | Profiles | When to use it |\n| --- | --- | --- |\n")
    parts.append("".join(f"| [`{n}`](skills/{n}/SKILL.md) | {p} | {_cell(d)} |\n" for n, p, d in _skills(code_root)))

    parts.append("\n## Layers\n")
    for title, spec, items in _layers(code_root):
        parts.append(f"\n### [{title}]({spec})\n\n")
        parts.append("".join(f"- {item}\n" for item in items))

    return "".join(parts)


def stale(code_root: Path, parser: argparse.ArgumentParser) -> bool:
    path = Path(code_root) / "CAPABILITIES.md"
    return not path.is_file() or path.read_text(encoding="utf-8") != render(code_root, parser)


def write(code_root: Path, parser: argparse.ArgumentParser) -> bool:
    """Write `CAPABILITIES.md` if it changed; True if it did."""
    if not stale(code_root, parser):
        return False
    (Path(code_root) / "CAPABILITIES.md").write_text(render(code_root, parser), encoding="utf-8", newline="\n")
    return True
