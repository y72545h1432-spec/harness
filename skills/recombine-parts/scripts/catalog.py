"""Catalog of pieces that can be carried from one system to another.

    catalog.py add <new.jsonl> --catalog C              adds or updates pieces; exits 1 if any is not valid
    catalog.py search "<shape of the problem>" --catalog C [--intake DIR] [--from-domain D] [--top 15] [--min 2]
    catalog.py use <id> --catalog C --where W --result worked|failed|partial --note N
    catalog.py tree <id> --catalog C                     the piece and its parts, level by level
    catalog.py stats --catalog C

Each piece is described by the SHAPE of the problem it solves, without the words of its area: that way a piece from a
factory shows up when you search a web API problem with the same shape. The search also reads, without copying them, the
mechanisms of an intake book (`--intake`: a `.jsonl` file, or a folder with `ledger.jsonl` and `book/*.jsonl`), except
the ones whose last state discarded them. It only reads and writes the catalog; it runs nothing.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import re
import sys
import time
import unicodedata
from pathlib import Path

KINDS = {"system", "mechanism", "idea", "structure"}
EVIDENCE = {"tested", "cited", "read"}
RESULTS = {"worked", "failed", "partial"}
FIELDS = ("name", "kind", "shape", "gives", "needs", "costs", "domain", "ref", "evidence", "license")
# Legacy keys: values in Spanish are read as their English pair.
ALIASES = {
    "kind": {"forma": "system", "mecanismo": "mechanism", "estructura": "structure"},
    "evidence": {"probado": "tested", "citado": "cited", "leído": "read", "leido": "read"},
    "result": {"probado": "worked", "fallo": "failed", "a-medias": "partial"},
}
STOP = set("""the and for with from that this into are was were been its not but nor yet
what when where which while who whom how than then there these those they them their our your his her
has have had does did can could would should will may might must also very each every any some such
el la los las un una unos unas de del al y o u que en por para con sin se lo le les es son su sus
como mas pero si no ya cuando donde mientras aunque otra otro otras otros este esta estos estas ese esa eso hay
muy tan cada sea ser fue era""".split())
STEM = 5   # letters compared: "change", "changed" and "changing" are the same word
# States of the intake book after which a mechanism is no longer proposed (SKILL.md: what was discarded does not
# come back without new data). `decided`, `planned`, `to_review` and `failed` still show up: the book does not say
# whether the decision was to take it or not. The Spanish states are legacy keys.
CLOSED = {"useless", "false", "expired", "already_have", "implemented", "discarded",
          "no_sirve", "falso", "caducado", "ya_lo_tenemos", "implementado", "descartado"}
# The keys of the intake book, each with its legacy key in Spanish.
BOOK_KEYS = {"type": "tipo", "state": "estado", "source": "fuente", "title": "titulo", "detail": "detalle",
             "what_it_does": "que_hace", "why_it_helps": "por_que_nos_sirve"}


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def _stems(text: str) -> set[str]:
    return {w[:STEM] for w in re.findall(r"[a-z0-9]+", _fold(text)) if len(w) >= 3 and w not in STOP}


def _words(text: str) -> set[str]:
    """Whole words without accents or plural: "factories" and "factory" match; "medicine" and "measurement" do not."""
    out = set()
    for w in re.findall(r"[a-z0-9]+", _fold(text)):
        if len(w) < 3 or w in STOP:
            continue
        if w.endswith("ies") and len(w) > 4:
            w = w[:-3] + "y"
        elif w.endswith("es") and len(w) > 5:
            w = w[:-2]
        elif w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.add(w)
    return out


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", _fold(text)).strip("-")


def _retry(do):
    """On Windows, reading or replacing the catalog fails for an instant while another session has it open: retry."""
    for wait in (0.05, 0.1, 0.2, 0.4, 0.8):
        try:
            return do()
        except PermissionError:
            time.sleep(wait)
    return do()


def load(catalog: Path) -> list[dict]:
    if not catalog.is_file():
        return []
    text = _retry(lambda: catalog.read_text(encoding="utf-8"))
    return [json.loads(x) for x in text.splitlines() if x.strip()]


def save(catalog: Path, rows: list[dict]) -> None:
    catalog.parent.mkdir(parents=True, exist_ok=True)
    tmp = catalog.with_name(f"{catalog.name}.{os.getpid()}.tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    _retry(lambda: tmp.replace(catalog))


class _Lock:
    """One catalog for the whole workspace: two sessions adding at the same time must not lose pieces.

    An operating system lock on a file next to it: if the process dies, the system releases it, so there is never an
    orphan lock that someone has to guess is stale. The `.lock` file stays; it does no harm.
    """

    def __init__(self, catalog: Path, wait_s: float = 30.0) -> None:
        self.path = catalog.with_name(catalog.name + ".lock")
        self.wait_s = wait_s

    def _try(self) -> bool:
        try:
            self.f.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def __enter__(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(self.path, "a+")
        end = time.monotonic() + self.wait_s
        while not self._try():
            if time.monotonic() > end:
                self.f.close()
                raise SystemExit(f"the catalog has been busy with another session for {self.wait_s:.0f} s: {self.path}")
            time.sleep(0.1)

    def __exit__(self, *_: object) -> None:
        self.f.close()   # closing the file releases the lock


def _problems(p: dict) -> list[str]:
    for field in ("kind", "evidence"):
        p[field] = ALIASES[field].get(p.get(field), p.get(field))
    wrong = [k for k in FIELDS if not str(p.get(k) or "").strip()]
    if p.get("kind") not in KINDS:
        wrong.append("kind")
    if p.get("evidence") not in EVIDENCE:
        wrong.append("evidence")
    out = [f"({', '.join(dict.fromkeys(wrong))})"] if wrong else []
    # A shape written with the words of its area is found only by someone already searching that area.
    # It is a word filter: it does not see synonyms ("manufacturing" and "mould"); question 1 of the closing judges that.
    clash = _words(str(p.get("domain") or "")) & _words(str(p.get("shape") or ""))
    if clash:
        out.append(f"the shape uses words of its own area ({', '.join(sorted(clash))}): write it without them")
    return out


def _add(src: Path, catalog: Path) -> int:
    with _Lock(catalog):
        return _add_locked(src, catalog)


def _add_locked(src: Path, catalog: Path) -> int:
    rows = load(catalog)
    by_id = {r["id"]: r for r in rows}
    bad = 0
    for n, line in enumerate(src.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            p = json.loads(line)
        except ValueError:
            p = None
        problems = _problems(p) if isinstance(p, dict) else ["not json"]
        own = f"{p.get('kind')}:{_slug(str(p.get('name') or ''))}" if isinstance(p, dict) else ""
        parent = str(p.get("part_of") or "").strip() if isinstance(p, dict) else ""
        if parent and parent not in by_id:   # the reader may not know the id: the whole piece's name works
            named = [i for i in by_id if i.split(":", 1)[1] == _slug(parent)]
            parent = named[0] if len(named) == 1 else parent
        if parent and (parent not in by_id or parent == own):
            problems.append("(part_of) is not a piece of the catalog: add the whole piece first")
        if own in by_id and _fold(by_id[own]["domain"]).strip() != _fold(str(p.get("domain") or "")).strip():
            problems.append(f"there is already another piece with that name, from {by_id[own]['domain']}: change the name")
        if problems:
            bad += 1
            print(f"  not valid {src.name}:{n}: {'; '.join(problems)}")
            continue
        piece = {k: str(p[k]).strip() for k in FIELDS}
        if parent:
            piece["part_of"] = parent
        piece["id"] = own
        piece["uses"] = by_id.get(piece["id"], {}).get("uses", [])
        if piece["id"] in by_id:
            by_id[piece["id"]].clear()
            by_id[piece["id"]].update(piece)
        else:
            rows.append(piece)
            by_id[piece["id"]] = piece
    save(catalog, rows)
    print(f"{len(rows)} pieces in the catalog · {bad} not valid")
    return 1 if bad else 0


def _get(d: dict, key: str):
    """The key in English, or its legacy key in Spanish."""
    return d.get(key) if d.get(key) is not None else d.get(BOOK_KEYS[key])


def _book(intake: Path | None) -> list[dict]:
    if intake is None:
        return []
    files = [intake] if intake.is_file() else [intake / "ledger.jsonl", *sorted((intake / "book").glob("*.jsonl")),
                                               *sorted((intake / "libro").glob("*.jsonl"))]
    entries: dict[str, dict] = {}
    state: dict[str, str] = {}
    for f in files:   # in order: the last state of each id wins
        if not f.is_file():
            continue
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict) or "id" not in d:
                continue
            state[d["id"]] = str(_get(d, "state") or state.get(d["id"], ""))
            if ALIASES["kind"].get(_get(d, "type"), _get(d, "type")) == "mechanism":
                entries[d["id"]] = d
    out = []
    for d in entries.values():
        if state.get(d["id"]) not in CLOSED:
            info = _get(d, "detail") if isinstance(_get(d, "detail"), dict) else {}
            # Title, what it does and why it helps: with only the first two, 4 of 5 hits were lost (measured 2026-12-12).
            text = " ".join(str(x or "") for x in (_get(info, "title") or _get(d, "title"),
                                                 _get(info, "what_it_does") or _get(d, "detail"), _get(info, "why_it_helps")))
            out.append({"id": d.get("id", "?"), "kind": "mechanism", "domain": str(_get(d, "source") or "outside"),
                        "name": str(_get(d, "title") or ""), "text": text, "book": True})
    return out


def _search(query: str, catalog: Path, intake: Path | None, near: str, top: int, least: int) -> int:
    want = _stems(query)
    near_words = _stems(near)
    pool = [*({**r, "text": " ".join((r["name"], r["shape"], r["gives"]))} for r in load(catalog)), *_book(intake)]
    words = [_stems(p["text"]) for p in pool]
    df: dict[str, int] = {}
    for ws in words:
        for w in ws & want:
            df[w] = df.get(w, 0) + 1
    # A word found in almost every piece ("part", "change") says nothing about the shape.
    idf = {w: math.log((len(pool) + 1) / (n + 0.5)) for w, n in df.items()}
    found = []
    for p, ws in zip(pool, words):
        common = want & ws
        if len(common) < least:
            continue
        far = not (near_words and near_words & _stems(p["domain"]))
        # What is far weighs more: someone working in the same area would already have found what is near.
        found.append((sum(idf[w] for w in common) * (1.5 if far else 1.0), p))
    found.sort(key=lambda x: -x[0])
    for score, p in found[:top]:
        where = "book" if p.get("book") else p["kind"]
        whole = f"  (part of {p['part_of']})" if p.get("part_of") else ""
        print(f"{score:5.1f}  {where:10}  {p['domain'][:28]:28}  {p['id']}  {p['name'][:90]}{whole}")
    if not found:
        print(f"nothing with at least {least} words in common (--min {least}): write the shape with more words or other ones")
    return 0


def _use(pid: str, catalog: Path, where: str, result: str, note: str) -> int:
    with _Lock(catalog):
        return _use_locked(pid, catalog, where, result, note)


def _use_locked(pid: str, catalog: Path, where: str, result: str, note: str) -> int:
    rows = load(catalog)
    piece = next((r for r in rows if r["id"] == pid), None)
    result = ALIASES["result"].get(result, result)
    if piece is None or result not in RESULTS or not where.strip() or not note.strip():
        print("not recorded: the id does not exist, --where or --note is missing, or the result is not worked, failed or partial")
        return 1
    piece.setdefault("uses", []).append({"where": where.strip(), "result": result, "note": note.strip(),
                                         "date": dt.date.today().isoformat()})
    save(catalog, rows)
    return 0


def _tree(pid: str, catalog: Path) -> int:
    rows = load(catalog)
    by_id = {r["id"]: r for r in rows}
    if pid not in by_id:
        print("there is no piece with that id")
        return 1
    seen: set[str] = set()

    def show(node: dict, depth: int) -> None:
        if node["id"] in seen:   # a cycle written by hand does not hang the output
            return
        seen.add(node["id"])
        print(f"{'  ' * depth}{node['name']}  [{node['kind']} · {node['id']}]  shape: {node['shape']}")
        for child in (r for r in rows if r.get("part_of") == node["id"]):
            show(child, depth + 1)

    show(by_id[pid], 0)
    return 0


def _stats(catalog: Path) -> int:
    rows = load(catalog)
    uses = sum(len(r.get("uses", [])) for r in rows)
    print(f"{len(rows)} pieces · {uses} reuse{'' if uses == 1 else 's'}")
    for field in ("kind", "domain"):
        count: dict[str, int] = {}
        for r in rows:
            count[r[field]] = count.get(r[field], 0) + 1
        print(f"  by {field}: " + " · ".join(f"{k} {n}" for k, n in sorted(count.items(), key=lambda x: -x[1])))
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=("add", "search", "use", "tree", "stats"))
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--catalog", type=Path, required=True)
    ap.add_argument("--intake", type=Path)
    ap.add_argument("--from-domain", default="")
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--min", type=int, default=2)
    ap.add_argument("--where", default="")
    ap.add_argument("--result", default="")
    ap.add_argument("--note", default="")
    a = ap.parse_args(argv)
    if a.action in ("add", "search", "use", "tree") and not a.arg:
        ap.error("the file, the shape or the id is missing")
    if a.action == "add":
        return _add(Path(a.arg), a.catalog)
    if a.action == "search":
        return _search(a.arg, a.catalog, a.intake, a.from_domain, a.top, a.min)
    if a.action == "use":
        return _use(a.arg, a.catalog, a.where, a.result, a.note)
    if a.action == "tree":
        return _tree(a.arg, a.catalog)
    return _stats(a.catalog)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main(sys.argv[1:]))
