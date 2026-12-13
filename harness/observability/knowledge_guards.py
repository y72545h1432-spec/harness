"""`harness knowledge guards`: one page per guard of the core in `knowledge/guards/`.

Each page comes from three sources and no other, so that it cannot drift: the last SIM card of the guard in
`knowledge/guards/sim.jsonl` (why it exists, prediction, result, p90, false positives, when it retires), the guard
registry (when it runs, in which profile, what happens if it fails) and the bank `benchmarks/fp_bank/` (what it stops
and what it lets through on purpose). What it protects comes from the guard's row in `knowledge/profiles.md`.

`write` only writes what changed and never deletes: `stale` reports a page that is no longer of any guard.
"""

from __future__ import annotations

import json
import platform
import re
import sys
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

_EVENTS = {"PreTool": "before a tool runs", "PostTool": "after a tool runs", "PrePrompt": "when a prompt is sent"}
_EXAMPLES = 8          # bank cases per list; the rest are counted
_FP_FLOOR = 59         # under 59 reviewed events the Clopper-Pearson bound is not computed (sim_cards)
_REGEN = "py -X utf8 -m harness knowledge guards"


@dataclass(frozen=True)
class GuardInfo:
    id: str
    sim_id: str
    events: tuple[str, ...]
    fail_closed: bool
    profiles: tuple[str, ...] | None
    always_on: bool


def core_guard_info() -> list[GuardInfo]:
    """The guards the core registers in any profile (without the overlay), as `knowledge lint` sees them."""
    from harness.governance.guards import build_default_registry

    with tempfile.TemporaryDirectory(prefix="harness-kguards-") as tmp:
        reg = build_default_registry(owner_vetos_path=Path(tmp) / "vetos.json", state_root=Path(tmp) / "state",
                                     enable_ola2_guards=True, enable_resilience_guards=True)
        return [GuardInfo(g.id, g.sim_id, tuple(e.value for e in g.events), g.fail_closed, g.profiles, g.always_on)
                for g in reg.list_guards()]


def _cards(path: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    if path.is_file():
        for raw in path.read_text(encoding="utf-8").splitlines():
            try:
                card = json.loads(raw) if raw.strip() else None
            except ValueError:
                continue
            if isinstance(card, dict) and card.get("component"):
                out[str(card["component"])] = card          # the last card of each guard wins
    return out


def _why(profiles_md: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if profiles_md.is_file():
        for line in profiles_md.read_text(encoding="utf-8").splitlines():
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) >= 4 and cells[0] == "guard":
                out[cells[1].strip("`")] = " | ".join(cells[3:])
    return out


def _bank(folder: Path) -> dict[str, dict[str, list[str]]]:
    """guard → {"stop": [titles], "pass": [titles]}, in file and case order."""
    out: dict[str, dict[str, list[str]]] = {}
    for f in sorted(folder.glob("*/*.json")):
        try:
            cases = json.loads(f.read_text(encoding="utf-8")).get("cases", [])
        except (OSError, ValueError, AttributeError):
            continue
        for case in cases:
            if not isinstance(case, dict) or not case.get("guard"):
                continue
            side = "pass" if case.get("expected") == "allow" else "stop"
            out.setdefault(str(case["guard"]), {"stop": [], "pass": []})[side].append(str(case.get("title") or case.get("id")))
    return out


def _ms(v: object) -> str:
    return f"{v} ms" if isinstance(v, (int, float)) else "not measured"


def _pct(v: object) -> str:
    return f"{v * 100:.2f} %" if isinstance(v, (int, float)) else "not measured"


def _runs(g: GuardInfo) -> str:
    return "every profile (always-on)" if g.always_on else "profiles " + ", ".join(g.profiles or ())


def _profile_cell(g: GuardInfo) -> str:
    return "always-on" if g.always_on else ", ".join(g.profiles or ())


def _fp_line(card: dict) -> str:
    reviewed = card.get("fp_reviewed")
    upper = card.get("fp_upper_95")
    bound = (f"95 % upper bound {_pct(upper)}" if isinstance(upper, (int, float))
             else f"no upper bound: fewer than {_FP_FLOOR} events reviewed")
    return f"{_pct(card.get('fp_rate'))} over {reviewed} allowed events it evaluated ({bound})"


def _examples(titles: list[str], none: str) -> list[str]:
    if not titles:
        return [none]
    lines = [f"- {t}" for t in titles[:_EXAMPLES]]
    if len(titles) > _EXAMPLES:
        lines.append(f"- …and {len(titles) - _EXAMPLES} more cases in the bank.")
    return lines


def _page(g: GuardInfo, card: dict, why: str, bank: dict[str, list[str]]) -> str:
    cases = card.get("cases") if isinstance(card.get("cases"), dict) else {}
    when = ", ".join(_EVENTS.get(e, e) for e in g.events)
    when = when[:1].upper() + when[1:]
    broken = ("denies the action (fail-closed)" if g.fail_closed
              else "lets the action through (fail-open)")
    lines = [
        f"# `{g.id}`",
        "",
        f"> Generated from its card {g.sim_id} in [`sim.jsonl`](sim.jsonl), the guard registry and the false-positive",
        f"> bank by `{_REGEN}`. Do not edit it by hand: change the card or the code and run it again.",
        "",
        f"**What it protects.** {why or 'Not described in profiles.md.'}",
        "",
        f"**When it runs.** {when}; in {_runs(g)}. If the guard itself fails, the harness {broken}.",
        "",
        f"**Card.** {g.sim_id}, status `{card.get('status', '?')}`, opened {str(card.get('created_at', '?'))[:10]}; "
        f"model on the card: `{card.get('model_version', '?')}`.",
        "",
        "## Why it exists",
        "",
        str(card.get("problem") or "The card does not say."),
        "",
        "## What changed",
        "",
        str(card.get("change_summary") or "The card does not say."),
        "",
        "## What it stops",
        "",
        "Cases of the bank that this guard must stop (deny, ask or warn):",
        "",
        *_examples(bank.get("stop", []), "- No case of the bank yet."),
        "",
        "## What it lets through on purpose",
        "",
        "Legitimate actions close to the ones it stops; a clumsy version of the guard would block them:",
        "",
        *_examples(bank.get("pass", []), "- No case of the bank yet."),
        "",
        "## Method",
        "",
        f"Prediction on the card: {card.get('prediction') or 'none written.'}",
        "",
        f"Measurement: {card.get('measured_with') or 'not recorded.'}",
        "",
        "## Result",
        "",
        f"- p90 of the guard's own time: {_ms(card.get('p90_ms'))} (the bar is 50 ms).",
        f"- Slowest case: {_ms(card.get('max_ms'))} (`{card.get('max_case', '?')}`; no call may pass 250 ms).",
        f"- False positives: {_fp_line(card)}.",
        f"- False positives on its labeled must-pass cases: {_pct(card.get('fp_relevant'))}.",
        f"- Bank: caught {cases.get('must_stop_caught', '?')} of {cases.get('must_stop', '?')} must-stop cases; "
        f"let through {cases.get('must_pass_ok', '?')} of {cases.get('must_pass', '?')} must-pass cases.",
        f"- Observed: {card.get('observed_outcome') or 'not recorded.'}",
        "",
        "## When it retires",
        "",
        str(card.get("retire_when") or "The card does not say."),
        "",
    ]
    return "\n".join(lines)


def _index(rows: list[tuple[GuardInfo, dict, str]]) -> str:
    lines = [
        "# Guards",
        "",
        "A guard is a small check that runs before or after an agent's action and can deny it, ask the user or warn. Each",
        "guard of the core has one page here: what it protects, why it exists, what it stops and what it lets through on",
        "purpose, how fast it is, how many false positives it gave and when it should be retired.",
        "",
        "Every guard needs a SIM card (Self-Improvement Memory) before it goes in: the problem it solves, a prediction",
        "written before measuring, what was observed, and the figures measured on the false-positive bank of",
        "`benchmarks/fp_bank/`. The bar is p90 under 50 ms, no call over 250 ms and under 5 % false positives. All the",
        "cards are in [`sim.jsonl`](sim.jsonl), one JSON object per line; `CONTRIBUTING.md` says how to add one and",
        "`py -X utf8 -m harness sim measure` measures it.",
        "",
        f"These pages are generated from the cards, the guard registry and the bank by `{_REGEN}`; do not edit them by",
        "hand. `tests/test_knowledge_guard_pages.py` fails while a page is out of date. The sections *Why it exists*,",
        "*What changed* and the prediction are the card's own words, written when the guard was built or changed: dates",
        "without a year are of 2026, and `v1` is the previous version of this harness.",
        "",
        "| Guard | Card | Runs in | What it protects | p90 | False positives |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for g, card, why in rows:
        lines.append(f"| [`{g.id}`]({g.id}.md) | {g.sim_id} | {_profile_cell(g)} | {why} | {_ms(card.get('p90_ms'))} "
                     f"| {_pct(card.get('fp_rate'))} of {card.get('fp_reviewed', '?')} |")
    lines.append("")
    return "\n".join(lines)


def render(code_root: Path, guards: Iterable[GuardInfo] | None = None) -> dict[str, str]:
    """File name in `knowledge/guards/` → its text. Without `guards`, those of the core."""
    code_root = Path(code_root)
    infos = sorted(guards if guards is not None else core_guard_info(), key=lambda g: (g.sim_id, g.id))
    cards = _cards(code_root / "knowledge" / "guards" / "sim.jsonl")
    why = _why(code_root / "knowledge" / "profiles.md")
    bank = _bank(code_root / "benchmarks" / "fp_bank")
    pages: dict[str, str] = {}
    rows = []
    for g in infos:
        card = cards.get(g.id, {})
        pages[f"{g.id}.md"] = _page(g, card, why.get(g.id, ""), bank.get(g.id, {}))
        rows.append((g, card, why.get(g.id, "")))
    pages["README.md"] = _index(rows)
    return pages


def stale(code_root: Path, guards: Iterable[GuardInfo] | None = None) -> list[str]:
    """The pages that differ from their sources, the missing ones and the `.md` files that are of no guard."""
    folder = Path(code_root) / "knowledge" / "guards"
    pages = render(code_root, guards)
    differ = [n for n, text in pages.items()
              if not (folder / n).is_file() or (folder / n).read_text(encoding="utf-8") != text]
    extra = [p.name for p in folder.glob("*.md") if p.name not in pages] if folder.is_dir() else []
    return sorted(differ + extra)


def write(code_root: Path, guards: Iterable[GuardInfo] | None = None) -> list[str]:
    """Write the pages that changed and return their names. Delete nothing."""
    folder = Path(code_root) / "knowledge" / "guards"
    folder.mkdir(parents=True, exist_ok=True)
    changed = []
    for name, text in render(code_root, guards).items():
        p = folder / name
        if not p.is_file() or p.read_text(encoding="utf-8") != text:
            p.write_text(text, encoding="utf-8", newline="\n")
            changed.append(name)
    return sorted(changed)


def render_evidence_table(code_root: Path, guards: Iterable[GuardInfo] | None = None) -> str:
    """Living evidence summary (`knowledge/EVIDENCE.md`) generated from core guards, `sim.jsonl`, and `fp_bank`."""
    code_root = Path(code_root)
    infos = sorted(guards if guards is not None else core_guard_info(), key=lambda g: (g.sim_id, g.id))
    cards = _cards(code_root / "knowledge" / "guards" / "sim.jsonl")
    bank = _bank(code_root / "benchmarks" / "fp_bank")
    lines = [
        "# Evidence",
        "",
        "Measured summary of every guard in the core. Generated from `knowledge/guards/sim.jsonl`, the guard registry,",
        "and `benchmarks/fp_bank/` — do not edit by hand; regenerate with `harness knowledge evidence`.",
        "",
        "| Guard | SIM | Profile | Events | Bank (stop / pass) | p90 | FP rate |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for g in infos:
        card = cards.get(g.id, {})
        b = bank.get(g.id, {"stop": [], "pass": []})
        events = ", ".join(g.events)
        bank_cell = f"{len(b.get('stop', []))} / {len(b.get('pass', []))}"
        fp_cell = f"{_pct(card.get('fp_rate'))} ({card.get('fp_reviewed', '?')})"
        lines.append(
            f"| [`{g.id}`](guards/{g.id}.md) | {g.sim_id} | {_profile_cell(g)} | {events} | {bank_cell} "
            f"| {_ms(card.get('p90_ms'))} | {fp_cell} |"
        )
    lines += [
        "",
        "## How to reproduce or challenge",
        "",
        "```powershell",
        "python -X utf8 -m harness sim measure",
        "python -X utf8 -m harness conformance run",
        "python -X utf8 -m harness knowledge guards --check",
        "python -X utf8 -m harness knowledge evidence --check",
        "```",
        "",
        "See [`OPEN_QUESTIONS.md`](OPEN_QUESTIONS.md) for open challenges and [`TEMPLATE.md`](TEMPLATE.md) for how",
        "to submit a replication or refutation.",
        "",
    ]
    return "\n".join(lines)


def write_evidence_table(code_root: Path, guards: Iterable[GuardInfo] | None = None) -> bool:
    """Write `knowledge/EVIDENCE.md` if changed; return True if updated."""
    path = Path(code_root) / "knowledge" / "EVIDENCE.md"
    text = render_evidence_table(code_root, guards)
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return False
    path.write_text(text, encoding="utf-8", newline="\n")
    return True


_KINDS = {
    "lesson": "lessons",
    "research": "research",
    "benchmark": "benchmarks/reports",
}
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,80}$")


def scaffold_piece(knowledge_root: Path, *, kind: str, slug: str, title: str | None = None) -> Path:
    """Create a new lintable knowledge piece from `TEMPLATE.md` and link it in its folder's `README.md`."""
    if kind not in _KINDS:
        raise ValueError(f"unknown kind {kind!r}; choose from {', '.join(sorted(_KINDS))}")
    if not _SLUG_RE.match(slug):
        raise ValueError(f"invalid slug {slug!r}: use lowercase letters, digits and hyphens")
    kroot = Path(knowledge_root)
    folder = kroot / _KINDS[kind]
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"{slug}.md"
    if dest.exists():
        raise FileExistsError(f"{dest} already exists")

    heading = (title or slug.replace("-", " ").capitalize()).strip()
    sys_info = f"{platform.system()} {platform.release()}; Python {sys.version.split()[0]}"
    today = date.today().isoformat()
    body = "\n".join([
        f"# {heading}",
        "",
        "- **Status:** `proposed`",
        "",
        "State what you wanted to know and why it matters to someone working with a coding agent.",
        "",
        "## Question",
        "",
        f"{heading}",
        "",
        "## Setup",
        "",
        "- **Agent and model:** <agent and model>",
        "- **Harness version:** <commit or tag>",
        f"- **System:** {sys_info}",
        f"- **Date of the runs:** {today}",
        "",
        "## Method",
        "",
        "Describe inputs, runs, baseline comparison, and pre-registered prediction.",
        "",
        "## Data",
        "",
        "Point to scripts, `benchmarks/fp_bank/`, or public datasets (no raw private logs).",
        "",
        "## How to reproduce",
        "",
        "```powershell",
        "python -X utf8 -m harness dev gate --no-pytest",
        "```",
        "",
        "## Result",
        "",
        "Record measured numbers with units and sample counts.",
        "",
        "## What did not work",
        "",
        "Record failed attempts or negative results.",
        "",
        "## What would falsify this",
        "",
        "State the concrete observation or counterexample that would refute this finding.",
        "",
        "## Limits",
        "",
        "State sample size, machine/OS scope, and what must not be concluded.",
        "",
        "## Replications & challenges",
        "",
        "| Date | OS / Python | Agent / Model | Outcome | Reference |",
        "| --- | --- | --- | --- | --- |",
        f"| {today} | {sys_info} | <agent, model> | `proposed` | initial |",
        "",
        "## Sources",
        "",
        "- Add references here.",
        "",
    ])
    dest.write_text(body, encoding="utf-8", newline="\n")

    index = folder / "README.md"
    if index.is_file():
        existing = index.read_text(encoding="utf-8")
        link = f"- [{heading}]({slug}.md)\n"
        if f"({slug}.md)" not in existing:
            sep = "" if not existing or existing.endswith("\n") else "\n"
            index.write_text(existing + sep + link, encoding="utf-8", newline="\n")
    return dest
