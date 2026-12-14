"""Translations that cannot fall behind: each `<name>.<lang>.md` says which version of its source it translates.

The first line of a translation is a stamp, `<!-- translation of README.md, sha256 <hash> -->`, with the hash of the
source (line endings as LF). When the source changes and its translation does not, the hashes differ:
`harness knowledge translations` and its test fail and name the file. After updating the text of the translation,
`harness knowledge translations --stamp <translation>` writes the new hash.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

STAMP_RE = re.compile(r"^<!-- translation of (?P<source>\S+), sha256 (?P<sha>[0-9a-f]{64}) -->$")
_TRANSLATION_RE = re.compile(r"^(?P<stem>.+)\.(?P<lang>[a-z]{2})\.md$")


def source_hash(path: Path) -> str:
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def translations(code_root: Path) -> list[Path]:
    """Every `*.<lang>.md` of the repository, outside `.git`."""
    root = Path(code_root)
    return sorted(p for p in root.rglob("*.md")
                  if _TRANSLATION_RE.match(p.name) and ".git" not in p.relative_to(root).parts)


def problems(code_root: Path) -> list[str]:
    """One line per translation without a stamp, with a missing source or behind its source."""
    root = Path(code_root)
    out = []
    for tr in translations(root):
        rel = tr.relative_to(root).as_posix()
        first = tr.read_text(encoding="utf-8").splitlines()[:1]
        match = STAMP_RE.match(first[0]) if first else None
        if match is None:
            out.append(f"{rel}: the first line is not a stamp `<!-- translation of <source>, sha256 <hash> -->`")
            continue
        source = tr.parent / match["source"]
        if not source.is_file():
            out.append(f"{rel}: its source {match['source']} does not exist")
        elif source_hash(source) != match["sha"]:
            out.append(f"{rel}: {match['source']} changed after it was translated; update the translation, then run "
                       f"`harness knowledge translations --stamp {rel}`")
    return out


def stamp(translation: Path) -> str:
    """Write in the first line of the translation the hash of its source as it is now; return the stamp."""
    match = _TRANSLATION_RE.match(translation.name)
    if match is None:
        raise ValueError(f"{translation.name} is not named <name>.<lang>.md")
    source_name = f"{match['stem']}.md"
    if not (translation.parent / source_name).is_file():
        raise ValueError(f"the source {source_name} does not exist next to {translation.name}")
    line = f"<!-- translation of {source_name}, sha256 {source_hash(translation.parent / source_name)} -->"
    lines = translation.read_text(encoding="utf-8").replace("\r\n", "\n").split("\n")
    if lines and STAMP_RE.match(lines[0]):
        lines[0] = line
    else:
        lines.insert(0, line)
    translation.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return line
