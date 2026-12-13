"""Escaneo determinista de secretos inline/env y tokens confirm anti-Loopjacking."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_INLINE_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Anthropic API key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{12,}\b")),
    ("OpenAI/API sk- key", re.compile(r"\bsk-(?:proj-|live-|test-)?[A-Za-z0-9]{20,}\b")),
    ("GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    # `YOUR_TOKEN…` y `xxxx-xxxx` son los huecos que deja la documentación, no un token.
    ("Bearer token", re.compile(r"(?i)\bBearer\s+(?!your[_-]|(?:[a-z]{2,8}[_-])?[x._-]++(?![a-z0-9]))[A-Za-z0-9._-]{20,}")),
    ("JWT token", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    # Cabecera de clave privada SEGUIDA de material de clave (una línea base64 de 40+ caracteres, admitiendo las
    # cabeceras `Proc-Type:`/`DEK-Info:` de una RSA cifrada, una línea en blanco y el `+` de `git log -p`). La
    # cabecera sola no es un secreto: era el falso positivo que bloqueaba todo push (una prueba que escribe la
    # cabecera). Y ahora sí casan las RSA/EC/DSA/OPENSSH/PGP, que el patrón anterior no veía (1 dic).
    ("Private key block", re.compile(
        r"-----BEGIN (?:(?:RSA|EC|DSA|OPENSSH|ENCRYPTED|PGP) )?PRIVATE KEY(?: BLOCK)?-----[ \t]*\r?\n"
        r"(?:\+?[ \t]*[A-Za-z-]+:[^\n]*\r?\n)*(?:\+?[ \t]*\r?\n)?\+?[ \t]*[A-Za-z0-9+/=]{40,}")),
)


def scan_inline_secrets(text: str) -> list[str]:
    """Detecta patrones conocidos de credenciales incrustadas en texto."""
    if not text:
        return []
    hits: list[str] = []
    for label, pattern in _INLINE_SECRET_PATTERNS:
        if pattern.search(text):
            hits.append(label)
    return hits


# U6 / §7.1 (a1): tope de seguridad del escaneo antes de `git push`. Si se supera, la guarda AVISA (WARN) con lo
# que no pudo revisar, en vez de pasar en silencio. 16 MB cubren ~1,3 veces la historia entera de este repo.
MAX_PUSH_SCAN_BYTES = 16 * 1024 * 1024
PUSH_SCAN_TIMEOUT_S = 30.0


@dataclass(frozen=True)
class PushScanResult:
    """Lo que encontró el escaneo previo al push. `error` no vacío = no se pudo revisar (la guarda deniega)."""

    hits: tuple[str, ...] = ()
    error: str = ""
    truncated: bool = False
    criterion: str = ""


def _git_small(root: Path, args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], cwd=str(root), capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=15, check=False,
    )


def _read_capped(cmd: list[str], cwd: Path, max_bytes: int, timeout_s: float) -> tuple[bytes, bool, int, str]:
    """Lee la salida de `cmd` hasta `max_bytes` o `timeout_s`. Devuelve (salida, truncada, rc, stderr)."""
    proc = subprocess.Popen(cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    chunks: list[bytes] = []
    state = {"total": 0, "over": False}

    def _reader() -> None:
        assert proc.stdout is not None
        while True:
            chunk = proc.stdout.read(65536)
            if not chunk:
                return
            chunks.append(chunk)
            state["total"] += len(chunk)
            if state["total"] > max_bytes:
                state["over"] = True
                return

    th = threading.Thread(target=_reader, daemon=True)
    th.start()
    th.join(timeout_s)
    truncated = th.is_alive() or state["over"]
    if truncated:
        proc.kill()
    try:
        _, err = proc.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        err = b""
    th.join(1)
    data = b"".join(chunks)[:max_bytes]
    return data, truncated, proc.returncode if proc.returncode is not None else -1, (err or b"").decode("utf-8", "replace")


# Ronda 1b (SIM-010): `git remote` y un `git rev-parse <rama>^{commit}` costaban ~30 ms cada uno en Windows y dejaban
# la p90 del push por encima de 50 ms. Se leen del disco solo cuando la respuesta es segura; ante cualquier duda las
# funciones devuelven None y se pregunta a git como antes. No poder leer nunca lleva a permitir.
# Variables con las que git ve otro repo, otra config u otras refs: con cualquiera puesta no se adivina, se pregunta.
_GIT_ENV_OVERRIDES = (
    "GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_CEILING_DIRECTORIES", "GIT_DISCOVERY_ACROSS_FILESYSTEM",
    "GIT_NAMESPACE", "GIT_CONFIG", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM",
    "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS",
)
_MSYS_HOME = re.compile(r"^/([A-Za-z])(?=/|$)")
_FULL_OID = re.compile(r"[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?")


def git_dirs(start: str) -> tuple[Path, Path] | None:
    """(gitdir, commondir) del repo que contiene `start`, leídos del disco; None si no se sabe con certeza."""
    if any(os.environ.get(v) for v in _GIT_ENV_OVERRIDES):
        return None
    p = Path(start)
    if not p.is_absolute():
        return None
    for d in (p, *p.parents):
        dot = d / ".git"
        if dot.is_dir():
            gitdir = dot
        elif dot.is_file():
            first = _git_lines(dot.read_text(encoding="utf-8", errors="replace"))[:1]
            if not first or not first[0].startswith("gitdir:"):
                return None
            gitdir = Path(first[0][len("gitdir:"):].strip())
            if not gitdir.is_absolute():
                gitdir = d / gitdir
        elif (d / "HEAD").is_file() and (d / "objects").is_dir():
            return None  # la carpeta misma es un repo desnudo: git lo usaría, aquí no se resuelve
        else:
            continue
        common = gitdir
        cfile = gitdir / "commondir"
        if cfile.is_file():
            rel = cfile.read_text(encoding="utf-8", errors="replace").strip()
            common = Path(rel) if Path(rel).is_absolute() else gitdir / rel
        if not _is_git_directory(gitdir, common):
            return None  # git saltaría esta `.git` y seguiría subiendo: no se adivina adónde
        return gitdir, common
    return None


def _is_git_directory(gitdir: Path, common: Path) -> bool:
    """Lo que pide git (`is_git_directory`) para tomar una carpeta por gitdir."""
    head = gitdir / "HEAD"
    if not head.is_file() or not (common / "objects").is_dir() or not (common / "refs").is_dir():
        return False
    first = (_git_lines(head.read_text(encoding="utf-8", errors="replace"))[:1] or [""])[0].strip()
    return first.startswith("ref: refs/") or _FULL_OID.fullmatch(first) is not None


def _git_lines(text: str) -> list[str]:
    """Líneas como las corta git: solo en `\\n`, quitando el `\\r` de un CRLF."""
    return [line[:-1] if line.endswith("\r") else line for line in text.split("\n")]


def packed_refs(common: Path) -> set[str]:
    """Nombres de las refs de `packed-refs` (vacío si no hay fichero)."""
    f = common / "packed-refs"
    if not f.is_file():
        return set()
    names = set()
    for line in _git_lines(f.read_text(encoding="utf-8", errors="replace")):
        parts = line.split()
        if len(parts) == 2 and not line.startswith(("#", "^")):
            names.add(parts[1])
    return names


def ref_shadowed(name: str, gitdir: Path, common: Path, packed: set[str]) -> bool:
    """¿Hay una ref que `git rev-parse <name>` mira antes que `refs/heads/<name>`? ($GIT_DIR/<n>, refs/<n>, tags)"""
    for ref in (name, f"refs/{name}", f"refs/tags/{name}"):
        if ref in packed or any((d / ref).exists() for d in (gitdir, common)):
            return True
    return False


_PLAIN_BRANCH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._/-]*")
# Fuera de refs/, git solo toma por ref un fichero de $GIT_DIR con nombre de pseudo-ref (FETCH_HEAD, ORIG_HEAD...):
# `config` o `index` no lo son.
_PSEUDO_REF = re.compile(r"[A-Z_-]+")


def branch_on_disk(gitdir: Path, common: Path, rev: str) -> bool | None:
    """True si alguna de las refs que mira `git rev-parse <rev>` existe en el disco, suelta o en packed-refs
    ($GIT_DIR/<n>, refs/<n>, refs/tags/<n>, refs/heads/<n>, refs/remotes/<n>, refs/remotes/<n>/HEAD).

    Un True nunca hace la guarda más laxa: `rev` va tal cual a `git log`, que la resuelve igual que rev-parse; si no
    es un commit, `git log` la ignora (árbol, blob) o falla y la guarda niega. Nunca False: que no esté en el disco no
    prueba que git no la resuelva (`main-worktree/HEAD`, `worktrees/<n>/...`, un sha corto). En ese caso y ante una
    expresión (`HEAD~1`) o un fichero raro, None: que lo diga git."""
    if (not _PLAIN_BRANCH.fullmatch(rev) or _FULL_OID.fullmatch(rev) or ".." in rev or "//" in rev or "/." in rev
            or rev.endswith(("/", ".", ".lock"))):
        return None
    try:
        packed = packed_refs(common)
        candidates = [f"refs/{rev}", f"refs/tags/{rev}", f"refs/heads/{rev}", f"refs/remotes/{rev}",
                      f"refs/remotes/{rev}/HEAD"]
        if rev.startswith("refs/") or _PSEUDO_REF.fullmatch(rev):
            candidates.insert(0, rev)
        for ref in candidates:
            if ref in packed or any((d / ref).is_file() for d in (gitdir, common)):
                return True
        return None
    except (OSError, ValueError):
        return None


def _read_config_text(path: Path) -> str:
    return path.read_text(encoding="utf-8").lstrip("﻿")


_CFG_HEADER = re.compile(r'\[([A-Za-z0-9.-]+)(?:[ \t\v\f]+"((?:[^"\\\n]|\\.)*)")?\]')
_GIT_SPACE = " \t\v\f\r"
_CFG_KEY = re.compile(r"([A-Za-z][A-Za-z0-9-]*)[ \t]*(=?)")
_CFG_ESCAPES = {"\\": "\\", '"': '"', "n": "\n", "t": "\t", "b": "\b"}


def _config_entries(text: str) -> list[tuple[str, str | None, str, str]]:
    """(sección, subsección, clave, valor) de un fichero de config de git; ValueError ante lo que no entiende."""
    entries: list[tuple[str, str | None, str, str]] = []
    section: tuple[str, str | None] | None = None
    lines = _git_lines(text)
    i = 0
    while i < len(lines):
        rest = lines[i].lstrip(_GIT_SPACE)
        i += 1
        if rest.startswith("["):
            m = _CFG_HEADER.match(rest)
            if not m:
                raise ValueError(f"unreadable config header: {rest[:80]!r}")
            name, sub = m.group(1), m.group(2)
            if sub is not None:
                section = (name.lower(), re.sub(r"\\(.)", r"\1", sub))
            elif "." in name:  # cabecera antigua `[remote.origin]`: la subsección va en minúsculas
                head, _, tail = name.partition(".")
                section = (head.lower(), tail.lower())
            else:
                section = (name.lower(), None)
            rest = rest[m.end():].lstrip(_GIT_SPACE)
        if not rest or rest[0] in "#;":
            continue
        km = _CFG_KEY.match(rest)
        if section is None or not km:
            raise ValueError(f"unreadable config line: {rest[:80]!r}")
        buf = rest[km.end():]
        if not km.group(2):
            if buf.strip(_GIT_SPACE) and buf.strip(_GIT_SPACE)[0] not in "#;":
                raise ValueError(f"unreadable config line: {rest[:80]!r}")
            entries.append((*section, km.group(1).lower(), "true"))
            continue
        value: list[str] = []
        quoted = False
        while True:
            j, cont = 0, False
            while j < len(buf):
                ch = buf[j]
                if ch == "\\":
                    if j + 1 == len(buf):
                        cont = True
                        break
                    if buf[j + 1] not in _CFG_ESCAPES:
                        raise ValueError(f"unknown config escape: {buf[j:j + 2]!r}")
                    value.append(_CFG_ESCAPES[buf[j + 1]])
                    j += 2
                    continue
                if ch == '"':
                    quoted = not quoted
                elif ch in "#;" and not quoted:
                    break
                else:
                    value.append(ch)
                j += 1
            if not cont:
                break
            if i >= len(lines):
                raise ValueError("the config ends in a continued line")
            buf = lines[i]
            i += 1
        if quoted:
            raise ValueError("a quote in the config is not closed")
        entries.append((*section, km.group(1).lower(), "".join(value).strip(_GIT_SPACE)))
    return entries


_REMOTE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*")


def _defines_remote(entries: list[tuple[str, str | None, str, str]]) -> bool:
    """¿Alguna clave `remote.<nombre>.<x>`, con cualquier nombre? (para probar que NO hay remotos)."""
    # Cualquier clave crea el remoto para `git remote` (medido con git 2.54: `fetch` o `prune` solos también); una
    # sección vacía o `remote.pushDefault` no.
    return any(s == "remote" and sub is not None for s, sub, _, _ in entries)


def _defines_plain_remote(entries: list[tuple[str, str | None, str, str]]) -> bool:
    """¿Algún remoto con un nombre corriente, que git seguro lista? (para afirmar que SÍ hay remotos)."""
    # git descarta con un aviso el remoto cuyo nombre empieza por «/»; ante cualquier otro nombre raro, se pregunta.
    return any(s == "remote" and sub is not None and _REMOTE_NAME.fullmatch(sub) for s, sub, _, _ in entries)


def _config_bool(value: str) -> bool:
    v = value.strip().lower()
    if v in ("true", "yes", "on", "1"):
        return True
    if v in ("false", "no", "off", "0", ""):
        return False
    raise ValueError(f"unreadable boolean in the config: {value!r}")


def _home_dirs() -> list[Path]:
    """Las carpetas que git puede tomar por HOME; se miran todas (sobra mirar de más, no de menos)."""
    raw = [os.environ.get("HOME"), os.environ.get("USERPROFILE"),
           (os.environ.get("HOMEDRIVE") or "") + (os.environ.get("HOMEPATH") or ""), str(Path.home())]
    homes: list[Path] = []
    for h in raw:
        if not h:
            continue
        p = Path(_MSYS_HOME.sub(lambda m: f"{m.group(1)}:", h))
        if not p.is_absolute():
            raise ValueError(f"HOME cannot be resolved: {h!r}")
        if p not in homes:
            homes.append(p)
    return homes


def _outer_config_files() -> list[Path]:
    """Config global y de sistema que git puede leer además de la del repo."""
    files: list[Path] = []
    for h in _home_dirs():
        files += [h / ".gitconfig", h / ".config" / "git" / "config"]
    if os.environ.get("XDG_CONFIG_HOME"):
        files.append(Path(os.environ["XDG_CONFIG_HOME"]) / "git" / "config")
    exe = shutil.which("git")
    if not exe:
        raise ValueError("git is not in PATH")
    real = Path(exe).resolve()
    # Git para Windows lee `<instalación>/etc/gitconfig` (desde cmd/ o mingw64/bin/); en Unix, /etc/gitconfig. Un git
    # compilado con otra carpeta de sistema quedaría sin mirar: entonces se diría «sin remotos» y el escaneo cubriría
    # más commits que antes (todas las ramas), nunca menos.
    files += [real.parent.parent / "etc" / "gitconfig", real.parent.parent.parent / "etc" / "gitconfig",
              Path("/etc/gitconfig")]
    if os.environ.get("PROGRAMDATA"):
        files.append(Path(os.environ["PROGRAMDATA"]) / "Git" / "config")
    return files


def _config_tree_has_remote(path: Path, seen: set[Path], depth: int = 0) -> bool:
    """¿Define un remoto `path` o algo que incluya? Los `includeIf` se siguen todos, sin evaluar su condición."""
    if depth > 10:
        raise ValueError("too many nested includes")
    if path in seen or not path.is_file():
        return False  # git ignora los ficheros de config que no existen
    seen.add(path)
    entries = _config_entries(_read_config_text(path))
    if _defines_remote(entries):
        return True
    for s, sub, key, value in entries:
        if key != "path" or not ((s == "include" and sub is None) or (s == "includeif" and sub is not None)):
            continue
        if value.startswith("~/"):
            targets = [h / value[2:] for h in _home_dirs()]
        elif Path(value).is_absolute():
            targets = [Path(value)]
        elif value and not value.startswith(("~", "%(")):
            targets = [path.parent / value]
        else:
            raise ValueError(f"include that cannot be resolved: {value!r}")
        if any(_config_tree_has_remote(t, seen, depth + 1) for t in targets):
            return True
    return False


def has_remotes_on_disk(gitdir: Path, common: Path) -> bool | None:
    """Lo mismo que `bool(git remote)`, leído del disco; None si no se puede afirmar."""
    try:
        own = _config_entries(_read_config_text(common / "config"))
        wt_flags = [v for s, sub, k, v in own if s == "extensions" and sub is None and k == "worktreeconfig"]
        if wt_flags and _config_bool(wt_flags[-1]) and (gitdir / "config.worktree").is_file():
            own += _config_entries(_read_config_text(gitdir / "config.worktree"))
        if _defines_plain_remote(own):
            return True  # la config del repo siempre se lee: este remoto git también lo ve
        if _defines_remote(own):
            return None  # solo remotos de nombre raro: lo que haga git con ellos lo dice git
        for legacy in ("remotes", "branches"):  # remotos antiguos en ficheros sueltos: que lo diga git
            d = common / legacy
            if d.is_dir() and any(d.iterdir()):
                return None
        seen: set[Path] = set()
        for f in [common / "config", gitdir / "config.worktree", *_outer_config_files()]:
            if _config_tree_has_remote(f, seen):
                return None  # remoto fuera del repo o tras un include: depende de lo que git evalúe
        return False
    except (OSError, ValueError):
        return None


def scan_commits_to_push(
    repo_root: Path, extra_revs: tuple[str, ...] = (), *, timeout_s: float | None = None
) -> PushScanResult:
    """Escanea lo que un `git push` puede subir (U6).

    - Con remotos: los commits alcanzables desde HEAD (y desde `extra_revs`, las ramas o refs que nombra el push)
      que no están en ningún remoto (`git log -p HEAD ... --not --remotes`).
    - Sin remotos no hay nada «ya subido» conocido: un push a una URL puede subir todo lo alcanzable desde HEAD,
      las ramas y las etiquetas (`--branches --tags`; no `--all`, que incluiría `refs/stash`, que un push normal no
      sube).
    Solo se miran las líneas añadidas y los mensajes (`_added_text`): un secreto ya subido que se borra, o que está al
    lado de lo que cambia, no es nuevo. Si git falla, `error` explica por qué y la guarda deniega (falla cerrado). `timeout_s` es lo que
    le queda a la orden entera cuando trae varios push; sin tiempo, `error`.
    """
    root = Path(repo_root)
    timeout_s = PUSH_SCAN_TIMEOUT_S if timeout_s is None else timeout_s
    if timeout_s <= 0:
        return PushScanResult(error="there is no time left to check every push of the command; run each `git push` in a command of its own")
    if not root.is_dir():
        return PushScanResult(error=f"the folder {root} does not exist")
    try:
        dirs = git_dirs(str(root))
    except (OSError, ValueError):
        dirs = None  # `.git` o `commondir` ilegible: se pregunta a git
    has_remotes = has_remotes_on_disk(*dirs) if dirs else None
    if has_remotes is None:
        try:
            remotes = _git_small(root, ["remote"])
        except (OSError, subprocess.SubprocessError) as exc:
            return PushScanResult(error=f"git could not run ({type(exc).__name__}: {exc})")
        if remotes.returncode != 0:
            return PushScanResult(error=f"git failed: {(remotes.stderr or '').strip()[:200]}")
        has_remotes = bool(remotes.stdout.strip())
    revs = ["HEAD"]
    for rev in extra_revs:
        if rev in ("--branches", "--tags"):  # `push --all/--mirror/--tags`: se pasan tal cual a `git log`
            revs.append(rev)
            continue
        ok = branch_on_disk(*dirs, rev) if dirs else None
        if ok is None:
            try:
                ok = _git_small(root, ["rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"]).returncode == 0
            except (OSError, subprocess.SubprocessError):
                ok = False
        if ok and rev not in revs:
            revs.append(rev)
    if has_remotes:
        criterion = "commits that are not in any remote"
        args = [*revs, "--not", "--remotes"]
    else:
        criterion = "no remotes: everything reachable from HEAD, branches and tags"
        args = [*revs, "--branches", "--tags"]
    cmd = ["git", "log", "-p", "--pretty=medium", "--no-color", "--no-ext-diff", *args, "--"]
    try:
        data, truncated, rc, err = _read_capped(cmd, root, MAX_PUSH_SCAN_BYTES, timeout_s)
    except (OSError, subprocess.SubprocessError) as exc:
        return PushScanResult(error=f"git could not run ({type(exc).__name__}: {exc})", criterion=criterion)
    if not truncated and rc != 0:
        return PushScanResult(error=f"git failed (rc={rc}): {err.strip()[:200]}", criterion=criterion)
    added = _added_text(data.decode("utf-8", errors="replace"))
    return PushScanResult(hits=tuple(scan_inline_secrets(added)), truncated=truncated, criterion=criterion)


_KEY_HEADER = re.compile(r" .*-----BEGIN [A-Z ]*PRIVATE KEY")


def _added_text(log: str) -> str:
    """Los mensajes y las líneas añadidas de un `git log -p`. Se parte solo por `\\n`, como git: con `splitlines`, lo que va
    tras un salto de página dentro de una línea añadida se tomaría por contexto."""
    out: list[str] = []
    in_diff = False
    header = ""  # la cabecera de una clave privada que sigue ahí: si cambia el material, es una clave nueva
    for line in log.split("\n"):
        if line.startswith("commit "):
            in_diff = False
        elif line.startswith("diff --git "):
            in_diff = True
        if line.startswith("+") or not in_diff:
            out += [header, line] if header else [line]
            header = ""
        elif not line.startswith("-"):
            header = line if _KEY_HEADER.match(line) else ""
    return "\n".join(out)


def _git_repo_state(cwd: Path) -> tuple[str, str]:
    if not cwd.exists():
        return "non-git", ""
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if head.returncode != 0:
        return "non-git", ""
    head_sha = head.stdout.strip() or "unborn"
    st = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    diff = subprocess.run(
        ["git", "diff"],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    combined = f"{st.stdout}\n---\n{diff.stdout}".encode("utf-8", errors="replace")
    return head_sha, hashlib.sha256(combined).hexdigest()


def compute_state_digest(cwd: str | Path, tool_name: str, tool_input: dict[str, Any]) -> str:
    """Calcula huella determinista de repo + cwd + tool_name + tool_input (sin nonce)."""
    cwd_path = Path(cwd).resolve() if str(cwd or "").strip() else Path.cwd().resolve()
    head_sha, diff_sha = _git_repo_state(cwd_path)
    clean_input = {k: v for k, v in (tool_input or {}).items() if k != "confirm_nonce"}
    payload = {
        "head_sha": head_sha,
        "status_diff_sha": diff_sha,
        "cwd": str(cwd_path).replace("\\", "/").lower(),
        "tool_name": str(tool_name),
        "tool_input": clean_input,
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class ConfirmTokenStore:
    """Almacén en `state_root/confirm_tokens/` de nonces de un solo uso con TTL."""

    def __init__(self, state_root: Path) -> None:
        self.tokens_dir = Path(state_root).resolve() / "confirm_tokens"

    def _token_path(self, nonce: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_-]+", "", nonce)
        if not safe:
            raise ValueError("empty or invalid confirm_nonce")
        return self.tokens_dir / f"{safe}.json"

    def _write_json(self, path: Path, payload: dict[str, Any]) -> None:
        self.tokens_dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    def issue_token(
        self,
        cwd: str | Path,
        tool_name: str,
        tool_input: dict[str, Any],
        *,
        ttl_seconds: float = 120.0,
        now: float | None = None,
    ) -> dict[str, Any]:
        ts = time.time() if now is None else now
        nonce = f"cnf_{uuid.uuid4().hex[:16]}"
        digest = compute_state_digest(cwd, tool_name, tool_input)
        record = {
            "nonce": nonce,
            "state_digest": digest,
            "issued_at": ts,
            "ttl_seconds": float(ttl_seconds),
            "consumed": False,
        }
        self._write_json(self._token_path(nonce), record)
        return record

    def verify_and_consume(
        self,
        nonce: str,
        cwd: str | Path,
        tool_name: str,
        tool_input: dict[str, Any],
        *,
        now: float | None = None,
    ) -> tuple[bool, str]:
        ts = time.time() if now is None else now
        if not nonce or not str(nonce).strip():
            return False, "This action cannot be undone and has no confirm_nonce"
        try:
            path = self._token_path(str(nonce).strip())
        except ValueError:
            return False, "The confirm_nonce has an invalid format"
        if not path.is_file():
            return False, f"There is no such confirm_nonce: {nonce}"

        record = json.loads(path.read_text(encoding="utf-8"))
        if record.get("consumed", False):
            return False, f"confirm_nonce already used (replay blocked): {nonce}"
        if (ts - float(record.get("issued_at", 0.0))) > float(record.get("ttl_seconds", 0.0)):
            return False, f"confirm_nonce expired: {nonce}"

        actual_digest = compute_state_digest(cwd, tool_name, tool_input)
        if actual_digest != record.get("state_digest"):
            return False, "The state or the parameters changed after the approval (possible Loopjacking TOCTOU)"

        record["consumed"] = True
        record["consumed_at"] = ts
        self._write_json(path, record)
        return True, "Approval checked and used"
