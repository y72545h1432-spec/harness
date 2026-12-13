"""`INSTALL.md`: how to take the whole harness or only one part of it, generated from `parts.json`.

People rarely download a whole harness: they take the part they came for. `parts.json` says, for each part, the folders
it needs, the folders worth taking with it and why, what it requires, the steps and how to check them. The guide is built
from that file, so the page for people and the map for agents cannot disagree, and `harness knowledge install-guide
--check` fails while the page is out of date or while a folder of the repository belongs to no part.
"""

from __future__ import annotations

import json
from pathlib import Path

HEADER = (
    "# Install the whole harness, or only the part you need\n\n"
    "Generated from [`parts.json`](parts.json): do not edit by hand; change that file and run\n"
    "`python -X utf8 -m harness knowledge install-guide`.\n\n"
    "Most people come for one thing: the rules, a skill, the ideas behind a guard. Each part below says what it is for,\n"
    "which folders it needs, which folders come with it and why, what it requires, the steps and how to check them. The\n"
    "folders that come with a part are what keep a partial download from losing the reasons and the evidence behind it.\n"
)

AGENTS = (
    "## For agents\n\n"
    "[`parts.json`](parts.json) is the same map in a form you can read without parsing this page. When you download one\n"
    "part, also take every folder in its `brings`, and tell the person what else exists: CAPABILITIES.md lists it all.\n"
)


def load(code_root: Path) -> dict:
    return json.loads((code_root / "parts.json").read_text(encoding="utf-8"))


def _paths(part: dict) -> list[str]:
    return [*part["needs"], *(b["path"] for b in part["brings"])]


def _top_level(code_root: Path) -> list[str]:
    """The folders at the top of the repository that hold tracked work (hidden caches and build output aside)."""
    skip = {"build", "dist", "node_modules", "__pycache__"}
    return sorted(
        p.name
        for p in code_root.iterdir()
        if p.is_dir()
        and p.name not in skip
        and not p.name.endswith(".egg-info")
        and (p.name == ".github" or not p.name.startswith("."))
    )


def problems(code_root: Path) -> list[str]:
    """What makes the map wrong: a path that does not exist or is not a folder, or a top folder that no part covers."""
    data = load(code_root)
    found: list[str] = []
    ids = [p["id"] for p in data["parts"]]
    if len(ids) != len(set(ids)):
        found.append("two parts share an id")
    covered: set[str] = set(data.get("whole_only", {}))
    for part in data["parts"]:
        for rel in _paths(part):
            if rel == ".":
                continue
            if not (code_root / rel).is_dir():
                found.append(f"{part['id']}: `{rel}` is not a folder of the repository")
            covered.add(rel.split("/")[0])
    for name in _top_level(code_root):
        if name not in covered:
            found.append(f"`{name}/` belongs to no part: add it to a part of parts.json, or to whole_only with the reason")
    return found


def _code(lines: list[str], lang: str = "powershell") -> str:
    return f"```{lang}\n" + "\n".join(lines) + "\n```\n"


def _download(part: dict, repo: str) -> str:
    if part["needs"] == ["."]:
        return "Clone the whole repository:\n\n" + _code([f"git clone {repo} harness", "cd harness"])
    return (
        "Download only these folders:\n\n"
        + _code([
            f"git clone --filter=blob:none --sparse {repo} harness",
            "cd harness",
            "git sparse-checkout set " + " ".join(_paths(part)),
        ])
    )


def render(code_root: Path) -> str:
    data = load(code_root)
    repo = data["repository"]
    parts = data["parts"]
    out = [HEADER, "\n## Which part do you need?\n\n| Part | For |\n| --- | --- |\n"]
    for part in parts:
        out.append(f"| [{part['title']}](#{part['id']}) | {part['for'].split('. ')[0].rstrip('.')}. |\n")
    out.append(
        "\nIn every partial download, the files at the top of the repository come too: this guide, `parts.json`,\n"
        "`CAPABILITIES.md` with everything the harness does, the README and the license. So does every file that sits\n"
        "directly inside a folder on the way to the ones you asked for. To take another part later, run\n"
        "`git sparse-checkout add` with its folders; to get everything, run `git sparse-checkout disable`. Replace\n"
        f"`{repo}` with the address of this repository.\n"
    )
    for part in parts:
        out.append(f'\n<a id="{part["id"]}"></a>\n\n## {part["title"]}\n\n{part["for"]}\n\n')
        out.append(_download(part, repo))
        if part["brings"]:
            out.append("\nWhat comes with it, and why:\n\n")
            out.extend(f"- `{b['path']}`: {b['why']}.\n" for b in part["brings"])
        out.append("\nRequires: " + "; ".join(part["requires"]) + ".\n\n")
        for step in part["steps"]:
            out.append(step["do"] + "\n\n")
            if step.get("run"):
                out.append(_code(step["run"]) + "\n")
        if part.get("check"):
            out.append(f"Check: {part['check']}\n\n")
        out.extend(f"- {note}\n" for note in part["notes"])
        if part["notes"]:
            out.append("\n")
    return ("".join(out).rstrip() + "\n\n" + AGENTS).replace("\n\n\n", "\n\n")


def stale(code_root: Path) -> bool:
    target = code_root / "INSTALL.md"
    return not target.is_file() or target.read_text(encoding="utf-8") != render(code_root)


def write(code_root: Path) -> bool:
    if not stale(code_root):
        return False
    (code_root / "INSTALL.md").write_text(render(code_root), encoding="utf-8", newline="\n")
    return True
