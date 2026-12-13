"""`harness knowledge lint` (C10): the Goal 6 signal over `knowledge/`.

Red, with file and reason:
- a `.md` without the sections `Method` and `Result`, or with one of them empty. The `README.md` of the root and of the
  first-level folders are indexes and are exempt, as are `TEMPLATE.md` and `profiles.md` of the root;
- a relative link that does not resolve, also when only the case of a name differs (Windows would open it, a clone on
  Linux would not). Links with a scheme, such as `https:`, and anchors `#x` are not followed; a drive letter (`C:/`),
  `file:` and a leading slash are broken links, because they point outside the repository. What is inside a code block
  or a code span is not a link;
- a reference link `[text][ref]` whose `[ref]: target` is not defined in the same file;
- a code block that is never closed;
- a line of a `.jsonl` that is not JSON;
- a file that cannot be reached from `README.md` in two links at most (CUJ 5: whoever looks for why a guard exists gets
  there in two hops). A link to a folder leads to its `README.md`;
- a card in `guards/sim.jsonl` that is not for a guard registered in the core, or a guard without its card.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

# Files of the root that are not knowledge pieces: they carry no `Method` or `Result`.
_NOT_PIECES = {"TEMPLATE.md", "profiles.md", "OPEN_QUESTIONS.md", "EVIDENCE.md"}
_SECTIONS = ("Method", "Result")
_HOPS = 2
_CARDS = Path("guards") / "sim.jsonl"

_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
_INLINE_CODE = re.compile(r"`+[^`\n]*`+")
_INLINE_LINK = re.compile(r"!?\[[^\]\n]*\]\(\s*<?([^)\s>]+)>?(?:\s+[\"'(][^)\n]*)?\)")
_REF_DEF = re.compile(r"^[ \t]{0,3}\[([^\]\n]+)\]:\s*<?(\S+?)>?(?:\s|$)")
_REF_USE = re.compile(r"\[([^\]\n]+)\]\[([^\]\n]*)\]")
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
# A one-letter scheme is a drive letter; `file:` and a leading slash also leave the repository.
_ABSOLUTE = re.compile(r"^(?:[A-Za-z]:|file:|[/\\])", re.IGNORECASE)


@dataclass(frozen=True)
class Problem:
    path: str
    reason: str
    line: int | None = None

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.reason}" if self.line else f"{self.path}: {self.reason}"


@dataclass(frozen=True)
class _Line:
    n: int
    text: str
    in_code: bool       # inside a code block, its fences included


def _scan(text: str) -> tuple[list[_Line], int | None]:
    """Each line marked in or out of a code block, and the line of the block that never closes (`None` if all do).

    As in CommonMark, a block closes with a fence of the same character, at least as long and with nothing after it."""
    out: list[_Line] = []
    fence: str | None = None
    opened = 0
    for n, raw in enumerate(text.splitlines(), start=1):
        m = _FENCE.match(raw)
        if fence is None and m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
            fence, opened = m.group(1), n
            out.append(_Line(n, raw, True))
        elif fence is not None:
            closes = (m is not None and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence)
                      and not m.group(2).strip())
            out.append(_Line(n, raw, True))
            if closes:
                fence = None
        else:
            out.append(_Line(n, raw, False))
    return out, (opened if fence is not None else None)


def _prose(lines: list[_Line]) -> list[tuple[int, str]]:
    """The lines outside code blocks, with their code spans removed."""
    return [(ln.n, _INLINE_CODE.sub("", ln.text)) for ln in lines if not ln.in_code]


def _label(s: str) -> str:
    return " ".join(s.split()).casefold()


def _links(lines: list[_Line]) -> list[tuple[int, str]]:
    """`(line, target)` of each link, outside code blocks and code spans."""
    out: list[tuple[int, str]] = []
    for n, line in _prose(lines):
        out += [(n, t) for t in _INLINE_LINK.findall(line)]
        out += [(n, t) for _, t in _REF_DEF.findall(line)]
    return out


def _undefined_refs(lines: list[_Line]) -> list[tuple[int, str]]:
    """`(line, [label])` of each reference link whose definition is missing; `[text][]` uses the text as label."""
    prose = _prose(lines)
    defined = {_label(lab) for _, line in prose for lab, _ in _REF_DEF.findall(line)}
    out = []
    for n, line in prose:
        for text, ref in _REF_USE.findall(line):
            if _label(ref or text) not in defined:
                out.append((n, f"[{ref or text}]"))
    return out


def _sections(lines: list[_Line]) -> dict[str, bool]:
    """Section found → whether some heading of that name has text under it (a non-empty code block counts; a
    subheading does not, but the text under it does)."""
    found: dict[str, bool] = {}
    current: list[tuple[str, int]] = []       # the open sections and their heading level
    for ln in lines:
        h = None if ln.in_code else _HEADING.match(ln.text)
        if h:
            level = len(h.group(1))
            current = [(s, lv) for s, lv in current if lv < level]
            for s in _SECTIONS:
                if re.fullmatch(rf"{s}s?", h.group(2).strip(), re.IGNORECASE):
                    found.setdefault(s, False)
                    current.append((s, level))
            continue
        has_text = bool(ln.text.strip()) and not (ln.in_code and _FENCE.match(ln.text))
        if has_text:
            for s, _ in current:
                found[s] = True
    return found


def _is_exact(path: Path, root: Path, cache: dict[Path, set[str]]) -> bool:
    """Whether every name of `path` below `root` (or below its drive, if outside) is written as on disk.

    `exists()` does not see case on Windows, and `resolve()` rewrites the case to the real one, so each name is
    compared with the exact entries of its folder."""
    try:
        parts, cur = path.relative_to(root).parts, root
    except ValueError:
        parts, cur = path.parts[1:], Path(path.anchor)
    for part in parts:
        if cur not in cache:
            try:
                cache[cur] = set(os.listdir(cur))
            except OSError:
                return False
        if part not in cache[cur]:
            return False
        cur = cur / part
    return True


def _target(source: Path, link: str) -> Path | None:
    """The file or folder a relative link points to, without resolving it; `None` if it is not followed (a scheme
    or an anchor)."""
    if _SCHEME.match(link) or link.startswith("#"):
        return None
    path = unquote(link.split("#", 1)[0].split("?", 1)[0])
    return Path(os.path.normpath(source.parent / path)) if path else None


def _read(p: Path) -> str | None:
    try:
        return p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _is_index(rel_parts: tuple[str, ...]) -> bool:
    """A `README.md` of the root or of a first-level folder."""
    return rel_parts[-1] == "README.md" and len(rel_parts) <= 2


def lint(root: Path, *, guards: Mapping[str, str] | None = None) -> list[Problem]:
    """The problems of `root` (the `knowledge/` folder), in a stable order. `guards` is guard → id of its card;
    with `None` the cards are not checked against the guards."""
    root = Path(root).resolve()
    label = root.name
    listing: dict[Path, set[str]] = {}

    def rel(p: Path) -> str:
        return f"{label}/{p.relative_to(root).as_posix()}"

    files = sorted(p for p in root.rglob("*") if p.is_file())
    index = root / "README.md"
    problems: list[Problem] = []
    if not index.is_file():
        problems.append(Problem(rel(index), "the index is missing"))

    edges: dict[Path, set[Path]] = {}
    for p in files:
        parts = p.relative_to(root).parts
        if p.suffix.lower() == ".jsonl":
            text = _read(p)
            if text is None:
                problems.append(Problem(rel(p), "cannot be read as UTF-8"))
                continue
            for n, raw in enumerate(text.splitlines(), start=1):
                if raw.strip():
                    try:
                        json.loads(raw)
                    except ValueError:
                        problems.append(Problem(rel(p), "not valid JSON", n))
            continue
        if p.suffix.lower() != ".md":
            continue
        text = _read(p)
        if text is None:
            problems.append(Problem(rel(p), "cannot be read as UTF-8"))
            continue
        lines, unclosed = _scan(text)
        if not _is_index(parts) and "/".join(parts) not in _NOT_PIECES:
            found = _sections(lines)
            for s in _SECTIONS:
                if s not in found:
                    problems.append(Problem(rel(p), f"missing the section `{s}`"))
                elif not found[s]:
                    problems.append(Problem(rel(p), f"the section `{s}` is empty"))
        targets: set[Path] = set()
        for n, link in _links(lines):
            if _ABSOLUTE.match(link):
                problems.append(Problem(rel(p), f"broken link `{link}`", n))
                continue
            t = _target(p, link)
            if t is None:
                continue
            if not t.exists() or not _is_exact(t, root, listing):
                problems.append(Problem(rel(p), f"broken link `{link}`", n))
                continue
            if t.is_dir():
                t = t / "README.md"
                if not t.is_file():
                    problems.append(Problem(rel(p), f"broken link `{link}` (directory has no README.md)", n))
                    continue
            targets.add(t)
        edges[p] = targets
        problems += [Problem(rel(p), f"undefined reference `{ref}`", n) for n, ref in _undefined_refs(lines)]
        if unclosed is not None:
            problems.append(Problem(rel(p), "code block never closed", unclosed))

    if guards is not None:
        problems += _card_problems(root / _CARDS, rel(root / _CARDS), guards)

    # Hops from the index: the index is 0; what it links, 1; what those link, 2.
    depth = {index: 0} if index.is_file() else {}
    frontier = [index] if index.is_file() else []
    for hop in range(1, _HOPS + 1):
        nxt = []
        for p in frontier:
            for t in edges.get(p, ()):
                if t not in depth:
                    depth[t] = hop
                    nxt.append(t)
        frontier = nxt
    problems += [Problem(rel(p), "not reachable from README.md in two links")
                 for p in files if p not in depth and p != index]
    return problems


def _card_problems(path: Path, label: str, guards: Mapping[str, str]) -> list[Problem]:
    out: list[Problem] = []
    seen: set[str] = set()
    text = _read(path) if path.is_file() else ""
    for n, raw in enumerate((text or "").splitlines(), start=1):
        try:
            card = json.loads(raw) if raw.strip() else None
        except ValueError:
            continue                                    # already red as a line that is not JSON
        if not isinstance(card, dict):
            continue
        sim_id, component = str(card.get("id") or ""), str(card.get("component") or "")
        if component not in guards:
            out.append(Problem(label, f"card {sim_id} is for `{component}`, which is not a guard of the core", n))
        elif guards[component] != sim_id:
            out.append(Problem(label, f"card {sim_id} is for `{component}`, whose card is {guards[component]}", n))
        elif component in seen:
            out.append(Problem(label, f"duplicate card {sim_id} for `{component}`", n))
        else:
            seen.add(component)
    out += [Problem(label, f"guard `{g}` has no card {guards[g]}") for g in sorted(guards) if g not in seen]
    return out


def core_guards() -> dict[str, str]:
    """Guard → id of its card, for every guard the core registers in any profile (without the overlay)."""
    from harness.governance.guards import build_default_registry

    with tempfile.TemporaryDirectory(prefix="harness-klint-") as tmp:
        reg = build_default_registry(owner_vetos_path=Path(tmp) / "vetos.json", state_root=Path(tmp) / "state",
                                     enable_ola2_guards=True, enable_resilience_guards=True)
        return {g.id: g.sim_id for g in reg.list_guards()}
