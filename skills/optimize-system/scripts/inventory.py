"""Inventory of a program's functions and what was said about each one.

    inventory.py scan <root> --ledger L [--only src/app ...]   lists every function
    inventory.py split <folder> --ledger L [--lines 1500]      splits them into parts for the readers
    inventory.py merge <folder> --ledger L                     merges the verdicts and sorts the findings by
                                                               seconds; exits with 1 if any function is missing
    inventory.py status --ledger L                             how many are left, per file
    inventory.py sample --ledger L [--count 12] [--seed 1]     picks "ok" functions at random to read them again

It exists because a reader says "I reviewed everything" without having done it. The signals only help to order the
reading: a function without signals is read too. It only reads the code; it never runs it.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import random
import re
import sys
from pathlib import Path

SKIP = {".git", "node_modules", ".venv", "venv", "__pycache__", ".claude"}
# Usually generated or third-party copies: not inventoried, but the number of files left out is reported.
GENERATED = {"dist", "build", "_site", "vendor"}
JS_EXT = {".js", ".mjs", ".cjs", ".ts", ".mts", ".cts", ".jsx", ".tsx"}
# Code this script cannot split: it comes in whole, as one row that must be read too.
OTHER_CODE = {".rs", ".go", ".java", ".kt", ".swift", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".rb", ".php",
              ".html", ".htm", ".css", ".scss", ".sass", ".less", ".vue", ".svelte", ".sh", ".ps1", ".bat", ".cmd", ".lua", ".dart", ".scala", ".sql"}
VERDICTS = {"ok", "finding"}
EVIDENCE = {"measured", "estimated", "read"}
# Legacy keys: values in Spanish mean the same.
EVIDENCE_ALIASES = {"medido": "measured", "estimado": "estimated", "leído": "read", "leido": "read"}
FIELDS = ("id", "title", "where", "what", "evidence", "basis", "fix", "risk", "test")

PY_SIGNALS = {
    "process": r"\bsubprocess\b|\bPopen\(|os\.system\(",
    "sleep": r"\bsleep\(",
    "disk": r"\bopen\(|read_text\(|write_text\(|read_bytes\(|write_bytes\(|shutil\.|rglob\(|\.glob\(|os\.walk",
    "network": r"urlopen\(|requests\.|httpx\.|socket\.",
    "parse": r"json\.loads?\(|json\.dumps?\(|yaml\.|ast\.parse",
    "thread": r"Thread\(|Executor\(|\.join\(\s*(timeout|\d|\))",
    "copy": r"deepcopy\(",
}
JS_SIGNALS = {
    "timer": r"setInterval\(|setTimeout\(|requestAnimationFrame\(",
    "dom": r"innerHTML|querySelectorAll\(|insertAdjacentHTML|replaceChildren\(",
    "layout": r"getBoundingClientRect\(|offset(Width|Height|Top|Left)|getComputedStyle\(",
    "network": r"\bfetch\(|XMLHttpRequest",
    "parse": r"JSON\.(parse|stringify)\(",
}
JS_START = re.compile(
    r"^[ \t]*(?:export\s+(?:default\s+)?)?(?:"
    r"(?:async\s+)?function\s*\*?\s*(?P<f>[\w$]*)\s*(?:<[^>\n]*>)?\s*(?=\()"
    r"|(?:const|let|var)\s+(?P<c>[\w$]+)(?:\s*:[^=\n]+)?\s*=\s*(?:async\s*)?"
    r"(?:function\b|\([^)\n]*\)\s*(?::\s*[^=\n]+?)?\s*=>|[\w$]+\s*=>))", re.M)
JS_CLASS = re.compile(r"^[ \t]*(?:export\s+(?:default\s+)?)?(?:abstract\s+)?class\s+(?P<k>[\w$]+)[^{\n]*\{", re.M)
JS_METHOD = re.compile(
    r"^[ \t]+(?:(?:public|private|protected|static|readonly|override|async|get|set)\s+)*\*?"
    r"(?P<m>#?[\w$]+)\s*(?:<[^>\n]*>)?\s*(?=\()"
    r"|^[ \t]+(?P<p>#?[\w$]+)\s*(?::[^=\n]+)?=\s*(?:async\s*)?\([^)\n]*\)\s*(?::[^=\n]+?)?\s*=>", re.M)
JS_KEYWORDS = {"if", "for", "while", "switch", "catch", "function", "return", "with", "do", "else", "new", "typeof"}
JS_PARENS = re.compile(r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`|[()]", re.S)
JS_TOKEN = re.compile(r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`|[{}]", re.S)


def _signals(text: str, table: dict[str, str]) -> list[str]:
    return [name for name, rx in table.items() if re.search(rx, text)]


def _loop_signals(node: ast.AST, lines: list[str]) -> list[str]:
    """Expensive work that repeats: a process, a read or a call inside a loop."""
    out: set[str] = set()
    for n in ast.walk(node):
        if isinstance(n, (ast.For, ast.While, ast.AsyncFor)):
            body = "\n".join(lines[n.lineno - 1:n.end_lineno])
            out |= {f"{s}_in_loop" for s in _signals(body, PY_SIGNALS) if s in ("process", "disk", "network", "parse")}
            if any(isinstance(m, (ast.For, ast.While)) for c in n.body for m in ast.walk(c)):
                out.add("nested_loops")
    return sorted(out)


def _rest(lines: list[str], taken: set[int]) -> str:
    return "\n".join(x for i, x in enumerate(lines, 1) if i not in taken and x.strip())


def _row(rel: str, name: str, start: int, end: int, text: str, signals: list[str]) -> dict:
    size = sum(1 for x in text.splitlines() if x.strip())
    return {"id": f"{rel}:{name}", "start": start, "end": end, "lines": size, "signals": signals,
            "hash": hashlib.sha256(text.encode("utf-8")).hexdigest()[:16], "verdict": "pending", "why": ""}


def _python(rel: str, text: str) -> list[dict]:
    lines, rows, taken = text.splitlines(), [], set()

    def visit(body: list[ast.stmt], prefix: str) -> None:
        for n in body:
            if isinstance(n, ast.ClassDef):
                visit(n.body, f"{prefix}{n.name}.")
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                start = min([n.lineno, *(d.lineno for d in n.decorator_list)])
                src = "\n".join(lines[start - 1:n.end_lineno])
                taken.update(range(start, n.end_lineno + 1))
                rows.append(_row(rel, prefix + n.name, start, n.end_lineno, src,
                                 _signals(src, PY_SIGNALS) + _loop_signals(n, lines)))
            else:                                       # inside an `if`, `try`, `with`, `for` or `match`
                inner = [s for f in ("body", "orelse", "finalbody") for s in getattr(n, f, None) or []
                         if isinstance(s, ast.stmt)]
                inner += [s for h in [*getattr(n, "handlers", []), *getattr(n, "cases", [])] for s in h.body]
                if inner:
                    visit(inner, prefix)

    visit(ast.parse(text).body, "")
    rest = _rest(lines, taken)
    if rest:
        rows.append(_row(rel, "<module>", 1, len(lines), rest, _signals(rest, PY_SIGNALS)))
    return rows


def _js_end(text: str, at: int) -> int:
    """Where the brace opened at `at` closes, not counting those in strings and comments."""
    depth = 0
    for m in JS_TOKEN.finditer(text, at):
        if m[0] == "{":
            depth += 1
        elif m[0] == "}":
            depth -= 1
            if depth <= 0:
                return m.end()
    return len(text)


def _after_parens(text: str, at: int) -> int:
    """Skips the parameter list that starts at `at`, so that a brace in a default value does not count."""
    depth = 0
    for m in JS_PARENS.finditer(text, at):
        if m[0] == "(":
            depth += 1
        elif m[0] == ")":
            depth -= 1
            if depth <= 0:
                return m.end()
    return len(text)


def _javascript(rel: str, text: str) -> list[dict]:
    lines, rows, taken, upto = text.splitlines(), [], set(), 0
    classes = [(m["k"], m.end() - 1, _js_end(text, m.end() - 1)) for m in JS_CLASS.finditer(text)]
    found = [(m.start(), m, "") for m in JS_START.finditer(text)]
    for name, a, b in classes:
        found += [(m.start(), m, name) for m in JS_METHOD.finditer(text, a, b)]
    for start, m, owner in sorted(found, key=lambda x: x[0]):
        if start < upto:                # a function inside another is read with the outer one
            continue
        if owner:
            name = m["m"] or m["p"]
            if name in JS_KEYWORDS:
                continue
        elif m["f"] is not None:
            name = m["f"] or ("default" if "default" in m[0] else "<anon>")
        else:
            name = m["c"]
        line_end = text.find("\n", m.end())
        line_end = len(text) if line_end < 0 else line_end
        if (owner and m["m"]) or (not owner and m["f"] is not None) or m[0].rstrip().endswith("function"):
            body = _after_parens(text, m.end())
            brace, semi = text.find("{", body), text.find(";", body)
            if brace < 0 or (0 <= semi < brace):    # signature without a body (TypeScript overload)
                continue
            end = _js_end(text, brace)
        else:
            end = _js_end(text, m.end()) if "{" in text[m.end():line_end] else line_end
        upto = end
        a, b = text.count("\n", 0, start) + 1, text.count("\n", 0, end) + 1
        src = "\n".join(lines[a - 1:b])
        taken.update(range(a, b + 1))
        rows.append(_row(rel, f"{owner}.{name}" if owner else name, a, b, src, _signals(src, JS_SIGNALS)))
    rest = _rest(lines, taken)
    if rest:
        rows.append(_row(rel, "<module>", 1, len(lines), rest, _signals(rest, JS_SIGNALS)))
    return rows


def _zones(only: list[str]) -> list[str]:
    return [o.replace("\\", "/").strip("/") for o in only if o.strip("/\\")]


def _in(rel: str, zones: list[str]) -> str | None:
    return next((z for z in zones if rel == z or rel.startswith(z + "/")), None)


def scan(root: Path, only: list[str], left_out: dict[str, int] | None = None,
         used: set[str] | None = None) -> list[dict]:
    """The functions of `root` (or of its zones). Records in `left_out` the generated folders it skipped and in
    `used` which zones matched some file."""
    rows: dict[str, dict] = {}
    zones = _zones(only)
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        ext = p.suffix.lower()
        kind = ".py" if ext == ".py" else "js" if ext in JS_EXT else "other" if ext in OTHER_CODE else ""
        if not kind or not p.is_file() or ".min." in p.name:
            continue
        parts = Path(rel).parts[:-1]
        zone = _in(rel, zones)
        if SKIP & set(parts) or (zones and zone is None):
            continue
        if GENERATED & set(parts) and not (zone and GENERATED & set(zone.split("/"))):   # unless it was asked for
            if left_out is not None:
                key = "/".join(parts[:parts.index(next(x for x in parts if x in GENERATED)) + 1])
                left_out[key] = left_out.get(key, 0) + 1
            continue
        if used is not None and zone is not None:
            used.add(zone)
        text = p.read_text(encoding="utf-8", errors="replace")
        try:
            if kind == "other":
                found = [_row(rel, "<file>", 1, text.count("\n") + 1, text, ["whole_file"])]
            else:
                found = _python(rel, text) if kind == ".py" else _javascript(rel, text)
        except SyntaxError:
            found = [_row(rel, "<file>", 1, text.count("\n") + 1, text, ["does_not_parse"])]
        for r in found:                 # two with the same name (property and its setter): numbered
            base, n = r["id"], 2
            while r["id"] in rows:
                r["id"], n = f"{base}#{n}", n + 1
            rows[r["id"]] = r
    return list(rows.values())


def load(ledger: Path) -> dict[str, dict]:
    if not ledger.is_file():
        return {}
    return {r["id"]: r for r in map(json.loads, filter(None, ledger.read_text(encoding="utf-8").splitlines()))}


def save(ledger: Path, rows: dict[str, dict]) -> None:
    ledger.parent.mkdir(parents=True, exist_ok=True)
    tmp = ledger.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows.values()), encoding="utf-8")
    tmp.replace(ledger)


def _status(rows: dict[str, dict]) -> int:
    pending = [r for r in rows.values() if r["verdict"] == "pending"]
    found = sum(r["verdict"] == "finding" for r in rows.values())
    print(f"{len(rows)} functions · {len(rows) - len(pending)} looked at · {found} with a finding · {len(pending)} not looked at")
    by_file: dict[str, int] = {}
    for r in pending:
        by_file[r["id"].rsplit(":", 1)[0]] = by_file.get(r["id"].rsplit(":", 1)[0], 0) + 1
    for name, n in sorted(by_file.items(), key=lambda x: -x[1]):
        print(f"  not looked at {n:4} {name}")
    return 1 if pending else 0


MOLD = 10  # how many "ok" with the same reason give away a script; with fewer, it may be chance


def _lines(folder: Path, pattern: str):
    for f in sorted(folder.glob(pattern)):
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if line.strip():
                try:
                    data = json.loads(line)
                except ValueError:
                    data = None
                yield f"{f.name}:{n}: {line[:120]}", data if isinstance(data, dict) else {}


def _mold(why: str) -> str:
    """The reason without numbers, names or its last word: "helper 3", "Helper 7.", "returns field_a" and
    "number one" against "number two" are the same mold."""
    words = re.sub(r"[^\w#\s]", " ", re.sub(r"\d+", "#", why.lower())).split()
    words = ["#" if "_" in w or "#" in w else w for w in words]
    return " ".join(words[:-1] if len(words) > 3 else words)


def _merge(folder: Path, rows: dict[str, dict]) -> bool:
    """Puts the verdicts into the inventory and prints the findings. Says whether everything delivered was valid."""
    bad = []
    oks: dict[str, list[str]] = {}
    said: set[str] = set()              # the "finding" verdicts this merge brings; those of earlier rounds are not touched
    for where, v in _lines(folder, "verdicts-*.jsonl"):
        why = str(v.get("why") or "").strip()
        if v.get("verdict") == "ok" and len(why.split()) < 3:
            bad.append(f"(short reason) {where}")       # "Text" does not say what was read
        elif v.get("id") in rows and v.get("verdict") in VERDICTS and why:
            rows[v["id"]].update(verdict=v["verdict"], why=why)
            if v["verdict"] == "finding":
                said.add(v["id"])
            short = v["id"].rsplit(":", 1)[-1].split("#")[0].rsplit(".", 1)[-1].lower()
            # Honest twins (several getters): one that names its own function talks about it and does not count in the mold.
            if v["verdict"] == "ok" and not (len(short) >= 3 and short in why.lower()):
                oks.setdefault(_mold(why), []).append(v["id"])
        else:
            bad.append(where)
    # The same reason on many functions was written by a script, not by someone who read: it does not count as looked at.
    for why, ids in oks.items():
        if len(ids) >= MOLD:
            for i in ids:
                rows[i].update(verdict="pending", why="")
            bad.append(f"mold: {len(ids)} \"ok\" verdicts with the same reason \"{why[:60]}\"; back to not looked at")
    found = []
    for where, f in _lines(folder, "findings-*.jsonl"):
        f["evidence"] = EVIDENCE_ALIASES.get(f.get("evidence"), f.get("evidence"))
        wrong = [k for k in FIELDS if not str(f.get(k) or "").strip()]
        wrong += ["evidence"] if f.get("evidence") not in EVIDENCE else []
        s = f.get("seconds")
        wrong += ["seconds"] if isinstance(s, bool) or not isinstance(s, (int, float)) or not math.isfinite(s) \
            or s < 0 else []
        wrong += ["id"] if f.get("id") not in rows else []
        if wrong:
            bad.append(f"({', '.join(dict.fromkeys(wrong))}) {where}")
        else:
            found.append(f)
    # A "finding" without its written finding is an "ok" in disguise: it does not count as looked at.
    told = {f["id"] for f in found}
    for r in (rows[i] for i in said):
        if r["verdict"] == "finding" and r["id"] not in told:
            r.update(verdict="pending", why="")
            bad.append(f"(no finding written) {r['id']}")
    for f in sorted(found, key=lambda f: -f["seconds"]):
        print(f"{f['seconds']:8.1f} s  {f['evidence']:8}  {f['where']}  {f['title']}")
    for where in bad:
        print(f"  rejected {where}")
    return not bad


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=("scan", "split", "merge", "status", "sample"))
    ap.add_argument("path", nargs="?", type=Path)
    ap.add_argument("--ledger", type=Path, required=True)
    ap.add_argument("--only", nargs="*", default=[])
    ap.add_argument("--lines", type=int, default=1500)
    ap.add_argument("--count", type=int, default=12)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args(argv)
    if a.action in ("scan", "split", "merge") and a.path is None:
        ap.error("the folder is missing")
    rows = load(a.ledger)
    if a.action == "scan":
        left_out: dict[str, int] = {}
        used: set[str] = set()
        zones = _zones(a.only)
        fresh = {r["id"]: r for r in scan(a.path, a.only, left_out, used)}
        missing = [z for z in zones if z not in used]
        if missing or not fresh:
            # A misspelled zone would give "0 not looked at" without having read anything.
            print(f"matches no code file: {', '.join(missing) or a.path}; nothing was saved")
            return 2
        for i, r in fresh.items():
            old = rows.get(i)
            if old and old["hash"] == r["hash"]:
                r["verdict"], r["why"] = old["verdict"], old["why"]
        # What other zones already reviewed is kept: scanning a new zone does not erase the previous one.
        kept = {i: r for i, r in rows.items() if zones and _in(i.rsplit(":", 1)[0], zones) is None}
        save(a.ledger, kept | fresh)
        for folder, n in sorted(left_out.items()):
            print(f"left out of the inventory (generated or third-party): {folder}/ · {n} files")
        _status(kept | fresh)
        return 0
    if a.action == "split":
        a.path.mkdir(parents=True, exist_ok=True)
        parts, size = [[]], 0
        for r in (r for r in rows.values() if r["verdict"] == "pending"):
            if parts[-1] and size + r["lines"] > a.lines:
                parts.append([])
                size = 0
            parts[-1].append(f"{r['id']} | {r['start']}-{r['end']} | {','.join(r['signals']) or '-'}")
            size += r["lines"]
        for n, part in enumerate(filter(None, parts), 1):
            (a.path / f"part-{n:02}.txt").write_text("\n".join(part) + "\n", encoding="utf-8")
            print(f"part-{n:02}.txt: {len(part)} functions")
        return 0
    if a.action == "sample":
        # Longer ones weigh more: that is where a reader in a hurry skips things.
        left = [r for r in rows.values() if r["verdict"] == "ok"]
        rng = random.Random(a.seed)
        for _ in range(min(a.count, len(left))):
            r = rng.choices(left, weights=[r["lines"] for r in left])[0]
            left.remove(r)
            print(f"{r['id']} | {r['start']}-{r['end']} | {','.join(r['signals']) or '-'}")
        return 0
    if a.action == "merge":
        good = _merge(a.path, rows)
        save(a.ledger, rows)
        return _status(rows) or (0 if good else 1)
    return _status(rows)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main(sys.argv[1:]))
