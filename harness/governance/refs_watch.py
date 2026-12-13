"""F8 (efectos) en sombra: huella de refs antes y después de cada Bash/PowerShell dentro de un repo git.

La huella se lee de los ficheros de git, sin subprocesos (`packed-refs`, refs sueltos bajo `refs/`, `HEAD` y el
tamaño de `logs/HEAD` y de los reflogs de `refs/heads/*`; un worktree se resuelve por `.git` fichero y `commondir`).
Solo si algo cambió en el post se usa git, y solo sobre los refs movidos, para saber si el movimiento **pierde
commits**. Sombra estricta: toda excepción se traga y se registra; nada de aquí cambia la decisión ni la salida del
hook y no sube ningún aviso (eso es G7). Registro: `state_root/shadow/refs_watch.jsonl`.

Criterio de `loses_commits` (un ref que deja de contener commits que tenía): el sha viejo no es antecesor del nuevo
Y sigue sin ser alcanzable desde ningún otro ref que no se haya movido Y `git cherry` no lo da por equivalente al nuevo
(un rebase conserva los parches) Y el índice no conserva su contenido (`reset --soft` deja el árbol viejo en el
índice: no pierde nada). `reset --hard` y un `reset --mixed` que descarta sí cuentan.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from harness.context.sim import SimEntry

WATCHED_TOOLS = frozenset({"Bash", "PowerShell"})
WATCHED_RUNTIMES = frozenset({"claude-code", "antigravity"})
LOSS_MESSAGES = ("reset: moving to", "rebase", "forced-update")
MAX_ENTRIES = 50
_REPO_CACHE: dict[str, "RepoDirs | None"] = {}

REFS_WATCH_SIM_ENTRIES: tuple[SimEntry, ...] = (
    SimEntry(
        id="refs_watch_effects",
        layer="governance",
        component="refs_watch",
        problem=(
            "a `py script.py` that rewrites history, or an alias that forces a push, goes unseen by every control, "
            "because the guards read the command and not its effect"
        ),
        change_summary=(
            "fingerprint of refs and reflogs, read from the git files before and after each Bash/PowerShell in a "
            "repository; if a ref no longer holds commits it had (and no other ref or the index keeps them), "
            "loses_commits in shadow/refs_watch.jsonl. It warns about nothing yet"
        ),
        prediction=(
            "p90 < 5 ms per side when nothing changes (1.0 ms measured in a small repository) and < 5 % false positives "
            "of loses_commits over the real moves of one week"
        ),
        observed_outcome="pending: no real use measured yet",
        model_version="claude-sonnet-5-5",
        retire_when="the runtime records by itself what each tool does to the refs",
        status="pending",
    ),
)


class RepoDirs:
    __slots__ = ("worktree", "gitdir", "common")

    def __init__(self, worktree: Path, gitdir: Path, common: Path) -> None:
        self.worktree, self.gitdir, self.common = worktree, gitdir, common


def resolve_repo(cwd: str) -> RepoDirs | None:
    """Sube desde `cwd` hasta un `.git` (carpeta o fichero `gitdir:`); cacheado por `cwd`."""
    if cwd in _REPO_CACHE:
        return _REPO_CACHE[cwd]
    found: RepoDirs | None = None
    try:
        cur = Path(cwd).resolve()
        for d in (cur, *cur.parents):
            dot = d / ".git"
            if dot.is_dir():
                found = RepoDirs(d, dot, dot)
                break
            if dot.is_file():
                txt = dot.read_text(encoding="utf-8", errors="replace").strip()
                if txt.startswith("gitdir:"):
                    gd = Path(txt[7:].strip())
                    gd = gd if gd.is_absolute() else (d / gd)
                    gd = gd.resolve()
                    cd = gd / "commondir"
                    common = gd
                    if cd.is_file():
                        c = Path(cd.read_text(encoding="utf-8", errors="replace").strip())
                        common = (c if c.is_absolute() else gd / c).resolve()
                    found = RepoDirs(d, gd, common)
                    break
    except OSError:
        found = None
    _REPO_CACHE[cwd] = found
    return found


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def fingerprint(repo: RepoDirs) -> dict[str, Any]:
    refs: dict[str, str] = {}
    packed = repo.common / "packed-refs"
    if packed.is_file():
        for line in _read(packed).splitlines():
            if line and line[0] not in "#^":
                sha, _, name = line.partition(" ")
                if name:
                    refs[name] = sha
    base = repo.common / "refs"
    cut = len(str(repo.common)) + 1
    for root, _dirs, files in os.walk(base):
        for f in files:
            if f.endswith(".lock"):
                continue
            fp = os.path.join(root, f)
            refs[fp[cut:].replace("\\", "/")] = _read(Path(fp))
    refs["HEAD"] = _read(repo.gitdir / "HEAD")
    sizes: dict[str, int] = {}
    head_log = repo.gitdir / "logs" / "HEAD"
    try:
        sizes["logs/HEAD"] = head_log.stat().st_size
    except OSError:
        sizes["logs/HEAD"] = 0
    lb = repo.common / "logs" / "refs" / "heads"
    for root, _dirs, files in os.walk(lb):
        for f in files:
            fp = os.path.join(root, f)
            try:
                sizes[os.path.relpath(fp, repo.common / "logs").replace("\\", "/")] = os.path.getsize(fp)
            except OSError:
                pass
    return {"refs": refs, "sizes": sizes}


def _key(payload: dict[str, Any], command: str) -> str:
    tid = str(payload.get("tool_use_id") or "")
    if not tid:
        tid = f"{payload.get('session_id') or 'sess'}-{hashlib.sha1(command.encode('utf-8', 'replace')).hexdigest()[:12]}"
    return re.sub(r"[^A-Za-z0-9_.-]", "_", tid)[:120]


def _log_error(state_root: Path, exc: BaseException) -> None:
    try:
        p = Path(state_root) / "shadow" / "refs_watch_errors.log"
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {type(exc).__name__}: {str(exc)[:300]}\n")
    except Exception:  # noqa: BLE001
        pass


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10
    )


def _new_reflog_entries(repo: RepoDirs, pre_sizes: dict[str, int], post_sizes: dict[str, int]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for rel, size in post_sizes.items():
        start = pre_sizes.get(rel, 0)
        if size <= start:
            continue
        path = repo.gitdir / "logs" / "HEAD" if rel == "logs/HEAD" else repo.common / "logs" / rel
        try:
            with path.open("rb") as fh:
                fh.seek(start)
                chunk = fh.read(size - start).decode("utf-8", errors="replace")
        except OSError:
            continue
        for line in chunk.splitlines():
            head, _, msg = line.partition("\t")
            shas = head.split()
            if len(shas) >= 2:
                out.append({"log": rel, "old": shas[0], "new": shas[1], "msg": msg.strip()[:200]})
    return out[:MAX_ENTRIES]


def _is_null(sha: str) -> bool:
    return not sha or set(sha) == {"0"}


def pair_loses_commits(repo: RepoDirs, old: str, new: str, moved: set[str]) -> bool:
    if _is_null(old) or old == new:
        return False
    wt = repo.worktree
    deleted = _is_null(new)  # ref borrado: pierde si ningún ref que siga existiendo alcanza su sha viejo
    if not deleted and _git(wt, "merge-base", "--is-ancestor", old, new).returncode == 0:
        return False
    cont = _git(wt, "for-each-ref", "--contains", old, "--format=%(refname)")
    others = [r for r in cont.stdout.split() if r not in moved]
    if others:
        return False
    if deleted:
        return True
    cherry = _git(wt, "cherry", new, old)
    if cherry.returncode == 0 and not any(ln.startswith("+") for ln in cherry.stdout.splitlines()):
        return False
    if _git(wt, "diff", "--cached", "--quiet", old).returncode == 0:
        return False  # reset --soft: el contenido viejo sigue en el índice
    return True


class RefsWatcher:
    def __init__(self, state_root: Path) -> None:
        self.state_root = Path(state_root)
        self.dir = self.state_root / "shadow" / "refs_pre"

    def pre(self, payload: dict[str, Any], cwd: str, command: str) -> None:
        t0 = time.perf_counter()
        repo = resolve_repo(cwd)
        if repo is None:
            return
        fp = fingerprint(repo)
        fp["pre_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / f"{_key(payload, command)}.json").write_text(json.dumps(fp), encoding="utf-8")

    def post(self, payload: dict[str, Any], cwd: str, command: str, session_id: str, tool: str) -> dict[str, Any] | None:
        t0 = time.perf_counter()
        repo = resolve_repo(cwd)
        pre_file = self.dir / f"{_key(payload, command)}.json"
        if repo is None or not pre_file.is_file():
            return None
        before = json.loads(pre_file.read_text(encoding="utf-8"))
        try:
            pre_file.unlink()
        except OSError:
            pass
        after = fingerprint(repo)
        if after == {"refs": before["refs"], "sizes": before["sizes"]}:
            return None
        names = set(before["refs"]) | set(after["refs"])
        moved = {n for n in names if before["refs"].get(n) != after["refs"].get(n)}
        entries = _new_reflog_entries(repo, before["sizes"], after["sizes"])
        moved_refs = [
            {"ref": n, "old": (before["refs"].get(n) or "")[:8], "new": (after["refs"].get(n) or "")[:8]}
            for n in sorted(moved)
        ]
        loses = False
        moved_names = {n for n in moved}
        for n in sorted(moved):
            o, nw = before["refs"].get(n) or "", after["refs"].get(n) or ""
            if o.startswith("ref:") or nw.startswith("ref:"):
                continue
            if pair_loses_commits(repo, o, nw, moved_names):
                loses = True
                break
        if not loses:
            for e in entries:
                if e["msg"].startswith(LOSS_MESSAGES) and pair_loses_commits(repo, e["old"], e["new"], moved_names):
                    loses = True
                    break
        rec = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "session_id": session_id, "tool": tool, "repo": str(repo.worktree),
            "moved_refs": moved_refs, "reflog": [e["msg"] for e in entries],
            "loses_commits": loses, "pre_ms": before.get("pre_ms"),
            "post_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }
        out = self.state_root / "shadow" / "refs_watch.jsonl"
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec

    def __call__(self, phase: str, payload: dict[str, Any], cwd: str, command: str, session_id: str, tool: str) -> None:
        """Entrada para el puente: `phase` es `pre` o `post`. Traga toda excepción (sombra estricta)."""
        try:
            if phase == "pre":
                self.pre(payload, cwd, command)
            else:
                self.post(payload, cwd, command, session_id, tool)
        except Exception as exc:  # noqa: BLE001
            _log_error(self.state_root, exc)
