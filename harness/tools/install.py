"""`harness install`, `harness uninstall` y `uninstall --restore-backup` (C5, C11, C12).

`install` corre los pasos de C5 en orden (`STEPS`); si falla el paso k sale 1 con su nombre. Antes de la primera
escritura en el home, la corrida deshace ella misma la config y lo compilado (`_Undo`); después, lo escrito se deshace
con `uninstall --restore-backup`. Compilar y el doctor viven en capas superiores (`governance`,
`observability`), así que el CLI los pasa como funciones: `tools` solo importa de `execution`.

Dos registros en `<state_root>`, cada uno para una cosa:
- `deploy_backups/<AAAAMMDDTHHMMSSZ>/`: el respaldo de una corrida (formato de `deploy_targets`, que lee
  `rollback_deploy`), con `kind: install`. Se crea solo si la corrida escribe algo y se guardan los 10 últimos.
- `install/state.json`, `install/originals/` e `install/retired/`: qué desplegó el arnés en cada destino (sha de lo
  último escrito), lo último ajeno que pisó y las skills que retiró. Es lo que lee `uninstall`. Vive fuera de los
  respaldos porque la retención de 10 borraría lo del usuario tras 10 corridas con cambios. Un `state.json` que no se
  entiende nunca se trata como ausente: es la única nota de qué es del usuario.

`settings.json` es una fusión: nunca se restaura de una copia en `uninstall`, porque entre medias es del usuario. Su
«original» solo sirve para devolver el valor de las claves que fija el arnés.

`~/.harness/config.toml` no entra en ningún respaldo (C12): `install` escribe `profile` (y `overlay` con
`--overlay`) de forma atómica conservando lo demás; `uninstall` borra `profile` y deja `overlay`.
"""

from __future__ import annotations

import contextlib
import copy
import ctypes
import errno
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
import tomllib
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

if os.name == "nt":
    import msvcrt
else:
    import fcntl

from harness.execution.config import ENV_OVERLAY, ConfigError, config_file_path, load_overlay
from harness.execution.paths import HarnessPaths, core_adapters_dir, resolve_paths
from harness.tools import deploy, settings_patch
from harness.tools.deploy import (
    AdapterTarget,
    check_retire,
    check_sync,
    deploy_code_root,
    load_skill_plan,
    remove_file,
    rollback_deploy,
    sha256_file,
    skill_files,
    write_atomic,
)

# El paso de adaptadores lleva el nombre de su carpeta, que sale de `paths.py` (C2: ahí vive ese literal).
ADAPTERS_STEP = core_adapters_dir(Path()).name
STEPS = ("config", "compile", ADAPTERS_STEP, "hooks", "skills", "doctor")
BACKUP_KIND = "install"
SETTINGS_KIND = "settings"
PRIVATE = 0o600  # copias de ficheros del usuario: pueden llevar secretos
BACKUP_KEEP = 10  # igual para todos: el respaldo solo sirve para volver atrás de instalaciones recientes (C5)

CompileFn = Callable[[HarnessPaths, Path], Any]  # compila la política de `paths` en la carpeta dada
DoctorFn = Callable[[HarnessPaths, Path], list[str]]  # chequeos en rojo como "nombre: detalle"
# El contenido que va en un destino a partir del que tiene ahora (None si no existe): los bytes y, para
# `settings.json`, lo que pasa a ser su original.
MakeFn = Callable[["bytes | None"], "tuple[bytes, bytes | None]"]


@dataclass
class Outcome:
    code: int
    out: list[str] = field(default_factory=list)
    err: list[str] = field(default_factory=list)


class StepFailed(Exception):
    def __init__(self, step: str, message: str) -> None:
        self.step = step
        super().__init__(message)


class ProfileConflict(Exception):
    """Otro perfil está desplegado (C12): sale 2 sin escribir nada."""


class RecordDamaged(Exception):
    """`state.json` existe y no se entiende."""


class LockBusy(Exception):
    """Otra corrida de `install` o `uninstall` tiene el cerrojo."""


class NotDone(Exception):
    """Un paso de `uninstall` que no se pudo completar; el resto sigue."""


def _key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _now_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _json_bytes(data: Any) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _write_json(path: Path, data: Any) -> None:
    write_atomic(path, _json_bytes(data))


def _read_text(path: Path) -> str:
    """El texto con sus fines de línea tal cual (`read_text` los vuelve `\\n` y la reescritura cambiaría el fichero)."""
    return path.read_bytes().decode("utf-8")


def _read_settings(path: Path | None) -> dict[str, Any] | None:
    """Un `settings.json` (puede llevar BOM) como objeto; None si falta o no lo es."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig")) if path is not None else None
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _settings_before(paths: HarnessPaths, entry: dict | None) -> dict[str, Any] | None:
    """El `settings.json` de la persona antes de instalar; None si no se sabe (sin registro, o su copia falta o no se
    lee)."""
    if entry is not None and not entry["original"]:
        return {}
    return _read_settings(_original_path(paths, entry))


# --- config.toml: reescritura de claves de [harness] sin tocar lo demás -------------------------------------------

_HEADER_RE = re.compile(r"^\s*\[\s*harness\s*\]\s*(#.*)?$")
_ANY_HEADER_RE = re.compile(r"^\s*\[")


def set_harness_keys(text: str, updates: dict[str, str | None], *, source: Path) -> str:
    """`text` con las claves de `[harness]` puestas (o quitadas, con `None`), línea a línea: comentarios, otras
    claves y otras tablas quedan como estaban. El resultado se vuelve a leer con `tomllib`; si no dice lo pedido
    (una forma que no se reescribe por líneas, como claves con puntos), `ConfigError` sin escribir nada."""
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    start = next((i for i, ln in enumerate(lines) if _HEADER_RE.match(ln.rstrip("\r\n"))), None)
    if start is None:
        new = {k: v for k, v in updates.items() if v is not None}
        if not new:
            return text
        sep = "" if not text or text.endswith(("\n", "\r")) else nl
        body = f"[harness]{nl}" + "".join(f"{k} = {json.dumps(v, ensure_ascii=False)}{nl}" for k, v in new.items())
        result = text + sep + (nl if text.strip() else "") + body
    else:
        end = next((j for j in range(start + 1, len(lines)) if _ANY_HEADER_RE.match(lines[j])), len(lines))
        body_lines = lines[start + 1:end]
        for key, val in updates.items():
            key_re = re.compile(rf"^\s*(?:{re.escape(key)}|\"{re.escape(key)}\")\s*=")
            hits = [i for i, ln in enumerate(body_lines) if key_re.match(ln)]
            if val is None:
                body_lines = [ln for i, ln in enumerate(body_lines) if i not in hits]
                continue
            line = f"{key} = {json.dumps(val, ensure_ascii=False)}{nl}"
            if hits:
                body_lines[hits[0]] = line
                body_lines = [ln for i, ln in enumerate(body_lines) if i not in hits[1:]]
            else:
                body_lines.insert(0, line)
        head = lines[start] if lines[start].endswith(("\n", "\r")) else lines[start] + nl
        result = "".join(lines[:start]) + head + "".join(body_lines) + "".join(lines[end:])
    try:
        parsed = tomllib.loads(result)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(source, "(file)", f"cannot rewrite it safely ({exc}); edit it by hand") from exc
    table = parsed.get("harness") if isinstance(parsed.get("harness"), dict) else {}
    for key, val in updates.items():
        if table.get(key) != val:
            raise ConfigError(source, key, "cannot rewrite it safely; edit it by hand")
    return result


def _config_is_empty(text: str) -> bool:
    """Solo queda la cabecera `[harness]` (o nada): lo que deja `uninstall` en una config que creó `install`."""
    return all(not ln.strip() or _HEADER_RE.match(ln) for ln in text.splitlines())


# --- registro de lo instalado y respaldo de la corrida --------------------------------------------------------------

def _state_dir(paths: HarnessPaths) -> Path:
    return paths.state_root / "install"


def _is_str_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _record_problem(data: Any) -> str | None:
    """Lo que falta o sobra en un `state.json`; None si está entero."""
    if not isinstance(data, dict):
        return "not a JSON object"
    if data.get("version") != 1:
        return f"unknown version {data.get('version')!r}"
    if not _is_str_list(data.get("created_dirs")):
        return "created_dirs is missing or malformed"
    if not isinstance(data.get("config_created"), bool):
        return "config_created is missing or malformed"
    if not isinstance(data.get("retired"), list) or not all(
            isinstance(r, dict) and isinstance(r.get("destination"), str) and isinstance(r.get("path"), str)
            for r in data["retired"]):
        return "retired is missing or malformed"
    files = data.get("files")
    if not isinstance(files, dict):
        return "files is missing or malformed"
    for key, e in files.items():
        if not (isinstance(e, dict) and all(isinstance(e.get(k), str) for k in ("destination", "kind", "sha256"))
                and isinstance(e.get("existed"), bool) and isinstance(e.get("original", 0), (str, type(None)))
                and _is_str_list(e.get("superseded", []))):
            return f"the entry of {key} is incomplete"
    return None


def _load_state(paths: HarnessPaths) -> dict[str, Any]:
    path = _state_dir(paths) / "state.json"
    if not os.path.lexists(path):
        return {"version": 1, "files": {}, "retired": [], "created_dirs": [], "config_created": False}
    try:
        data = json.loads(path.read_bytes().decode("utf-8"))
    except (OSError, ValueError) as exc:
        raise RecordDamaged(f"{type(exc).__name__}: {exc}") from exc
    problem = _record_problem(data)
    if problem:
        raise RecordDamaged(problem)
    return data


def _items(value: Any) -> list:
    return value if isinstance(value, list) else []


def _kept_destinations(paths: HarnessPaths) -> dict[str, str]:
    """De dónde salió cada copia de `originals/` y `retired/`, con lo que se pueda leer: los manifiestos de los
    respaldos y lo que quede de `state.json`."""
    known: dict[str, str] = {}
    sources = [_read_json(d / "manifest.json") for d in install_backups(paths)]
    raw = _read_json(_state_dir(paths) / "state.json")
    if isinstance(raw, dict):
        files = raw.get("files")
        sources.append({"entries": list(files.values()) if isinstance(files, dict) else [], "retired": raw.get("retired")})
    for source in sources:
        for item in [*_items(source.get("entries")), *_items(source.get("retired"))]:
            if not isinstance(item, dict) or not isinstance(item.get("destination"), str):
                continue
            for rel in (item.get("original"), item.get("path"), *_items(item.get("superseded"))):
                if isinstance(rel, str):
                    known[rel] = item["destination"]
    return known


def _damaged_message(paths: HarnessPaths, problem: str) -> list[str]:
    base = _state_dir(paths)
    known = _kept_destinations(paths)
    kept = [f"{folder}/{p.name}" for folder in ("originals", "retired") if (base / folder).is_dir()
            for p in sorted((base / folder).iterdir())]
    return [f"the install record {base / 'state.json'} is damaged ({problem}); nothing was changed. Put back by hand what "
            "you need from the list below, then move that file away",
            *(f"  {base / rel} (from {known.get(rel, 'an unknown place')})" for rel in kept)]


def _original_path(paths: HarnessPaths, entry: dict | None) -> Path | None:
    path = _state_dir(paths) / entry["original"] if entry and entry.get("original") else None
    return path if path is not None and path.is_file() else None


def _save_state(paths: HarnessPaths, state: dict[str, Any]) -> None:
    path = _state_dir(paths) / "state.json"
    if state["files"] or state["retired"] or state["created_dirs"] or state["config_created"]:
        _write_json(path, state)
    elif path.is_file():
        path.unlink()


def _backups_dir(paths: HarnessPaths) -> Path:
    return paths.state_root / "deploy_backups"


_STAMP_RE = re.compile(r"^(\d{8}T\d{6}Z)(?:_(\d+))?$")


def _stamp_dirs(paths: HarnessPaths) -> list[Path]:
    """Las carpetas de una corrida (de `install` o `deploy`), de la más vieja a la más reciente. Las `skills-<sello>` de
    `deploy` no son una: nunca llevan manifiesto."""
    base = _backups_dir(paths)
    found = [(m, p) for p in base.iterdir() if (m := _STAMP_RE.match(p.name)) and p.is_dir()] if base.is_dir() else []
    return [p for _, p in sorted(found, key=lambda mp: (mp[0][1], int(mp[0][2] or 0)))]


def _next_stamp_dir(paths: HarnessPaths) -> Path:
    """Siempre detrás de la última, aunque el reloj no haya avanzado o vaya hacia atrás: la retención borra las primeras
    y `--restore-backup` toma la última."""
    name = _now_stamp()
    last = _stamp_dirs(paths)[-1:]
    if last and (m := _STAMP_RE.match(last[0].name)) and m[1] >= name:
        name = f"{m[1]}_{int(m[2] or 0) + 1}"
    return _backups_dir(paths) / name


def install_backups(paths: HarnessPaths) -> list[Path]:
    """Respaldos que creó `install` (`kind: install`), del más viejo al más reciente. Los de `deploy` no cuentan."""
    manifests = ((d, _read_json(d / "manifest.json")) for d in _stamp_dirs(paths))
    return [d for d, m in manifests if isinstance(m, dict) and m.get("kind") == BACKUP_KIND]


# --- el cerrojo -----------------------------------------------------------------------------------------------------

def _pid_alive(pid: int) -> bool:
    """Ante la duda (sin permiso para mirarlo), vivo: quitarle el cerrojo a una corrida viva es peor que esperar."""
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except OSError:
            pass
        return True
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    handle = kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER: ese PID no existe
    try:
        return kernel32.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT: aún corre
    finally:
        kernel32.CloseHandle(handle)


def _lock_owner(lock: Path) -> tuple[int | None, bool] | None:
    """`(pid, sigue_vivo)` de quien tiene el cerrojo; None si no hay. No es lo mismo que uno muerto: quien lo borrase se
    llevaría el que otra corrida acaba de crear. Sin PID legible cuenta como vivo unos segundos: está entre crear el
    fichero y escribirlo."""
    try:
        text = lock.read_text(encoding="ascii").strip()
        age = time.time() - lock.stat().st_mtime
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return None, True
    if text.isdigit():
        return int(text), _pid_alive(int(text))
    return None, age < 10


def _create_exclusive(path: Path) -> bool:
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, PRIVATE)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="ascii") as fh:
        fh.write(str(os.getpid()))
    return True


def _busy(path: Path, pid: int | None = None) -> LockBusy:
    who = f" (pid {pid})" if pid else ""
    return LockBusy(f"another harness install or uninstall is running{who}; nothing was changed. Try again when it ends; "
                    f"if none is running, delete {path}")


def _drop_lock(lock: Path) -> bool:
    """En Windows no se puede borrar mientras otra corrida lo está leyendo: es un instante, así que insiste. Si aun así
    queda (False), su PID dejará de vivir y la siguiente lo toma."""
    for _ in range(100):
        try:
            lock.unlink(missing_ok=True)
            return True
        except OSError:
            time.sleep(0.01)
    return False


@contextlib.contextmanager
def _takeover(path: Path) -> Iterator[bool]:
    """Turno para quitar el cerrojo de un muerto; False si lo tiene otra corrida. Lo guarda el sistema y no el fichero:
    si el proceso se corta, queda libre aunque el fichero siga ahí. Con un PID dentro no basta: dos corridas que vieran
    muerto el mismo turno se lo quitarían la una a la otra."""
    fd = os.open(path, os.O_CREAT | os.O_RDWR, PRIVATE)
    ours = False
    try:
        with contextlib.suppress(OSError):
            if os.name == "nt":
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                ours = True
            else:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                # El que lo tenía antes pudo borrar el fichero entre abrirlo y tomarlo: entonces no vale.
                ours = os.path.samestat(os.fstat(fd), path.stat())
        yield ours
    finally:
        if ours and os.name != "nt":
            path.unlink(missing_ok=True)  # antes de soltarlo
        os.close(fd)
        if ours and os.name == "nt":
            with contextlib.suppress(OSError):  # abierto por otra corrida no se deja borrar: lo hará ella
                path.unlink()


def _take_lock(lock: Path) -> None:
    lock.parent.mkdir(parents=True, exist_ok=True)
    while not _create_exclusive(lock):
        owner = _lock_owner(lock)
        if owner is None:
            continue
        if owner[1]:
            raise _busy(lock, owner[0])
        # Solo quien tiene el turno borra el cerrojo de un muerto, y lo vuelve a mirar con él: si no, dos corridas que
        # vieron el mismo muerto se borrarían la una el cerrojo de la otra.
        with _takeover(lock.with_name("lock.takeover")) as ours:
            owner = _lock_owner(lock) if ours else (None, True)
            if owner is not None and (owner[1] or not _drop_lock(lock)):
                raise _busy(lock, owner[0])


@contextlib.contextmanager
def _install_lock(paths: HarnessPaths) -> Iterator[None]:
    lock = _state_dir(paths) / "lock"
    try:
        _take_lock(lock)
    except OSError as exc:
        raise LockBusy(f"cannot take the lock {lock} ({exc}); nothing was changed, try again") from exc
    try:
        yield
    finally:
        _drop_lock(lock)
        _prune_dirs([str(lock.parent)])


def _exclusively(code_root: Path | None, body: Callable[[HarnessPaths], Outcome]) -> Outcome:
    """Lo común a los tres comandos: desde el checkout principal, de uno en uno y con el registro entero."""
    try:
        paths = resolve_paths(code_root)
    except ConfigError as exc:
        return Outcome(2, [], [str(exc)])
    refusal = _worktree_refusal(paths)
    if refusal:
        return Outcome(2, [], [refusal])
    try:
        with _install_lock(paths):
            _load_state(paths)
            return body(paths)
    except LockBusy as exc:
        return Outcome(2, [], [str(exc)])
    except RecordDamaged as exc:
        return Outcome(2, [], _damaged_message(paths, str(exc)))


# --- mover una carpeta ----------------------------------------------------------------------------------------------

def _tree(root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for p in root.rglob("*"):
        rel = p.relative_to(root).as_posix()
        out[rel] = f"link {os.readlink(p)}" if p.is_symlink() else "dir" if p.is_dir() else sha256_file(p)
    return out


def _move_dir(src: Path, dst: Path) -> None:
    """Mueve una carpeta del usuario. Entre volúmenes: copia, comprueba y solo entonces borra."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.rename(src, dst)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
    if src.is_symlink():
        os.symlink(os.readlink(src), dst, target_is_directory=True)
        src.unlink()
        return
    tmp = dst.with_name(f".{dst.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        shutil.copytree(src, tmp, symlinks=True)
        if _tree(tmp) != _tree(src):
            raise OSError(f"the copy of {src} in {tmp.parent} does not match it; {src} was left in place")
        os.rename(tmp, dst)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    shutil.rmtree(src)


def _missing_parents(dest: Path) -> list[str]:
    missing: list[str] = []
    d = dest.parent
    while not d.exists():
        missing.append(str(d))
        d = d.parent
    return missing


class _Undo:
    """Lo que la corrida cambia antes de escribir en el home (la config, lo compilado y el registro), con los bytes de
    antes en memoria. Ningún respaldo los lleva todavía, así que sin esto un fallo temprano dejaría un perfil compilado
    que nadie instaló y la siguiente corrida con otro perfil saldría 2."""

    def __init__(self) -> None:
        self.before: dict[Path, bytes | None] = {}
        self.created_dirs: list[str] = []

    def write(self, dest: Path, data: bytes) -> None:
        if dest not in self.before:
            self.before[dest] = dest.read_bytes() if dest.is_file() else None
            self.created_dirs.extend(_missing_parents(dest))
        write_atomic(dest, data)

    def rollback(self) -> list[str]:
        """Deshace todo lo que puede y devuelve lo que no."""
        problems: list[str] = []
        for dest, data in self.before.items():
            _attempt(problems, dest, lambda: remove_file(dest) if data is None else write_atomic(dest, data))
        _prune_dirs(self.created_dirs)
        return problems


_FAILED = object()


def _attempt(problems: list[str], what: object, fn: Callable[[], Any]) -> Any:
    """`fn()`, o `_FAILED` con el motivo en `problems`: un fichero que no se puede tocar no corta el resto."""
    try:
        return fn()
    except (OSError, ValueError, NotDone) as exc:
        problems.append(f"{what}: {exc}")
        return _FAILED


class _Run:
    """Lo que escribe una corrida de `install` en el home. Cada cambio se anota en el respaldo (creado con el primero) y
    en el registro **antes** de hacerlo: así un corte en cualquier punto se deshace con `--restore-backup`, y deshacer
    algo que no llegó a escribirse no hace nada."""

    def __init__(self, paths: HarnessPaths, profile: str, undo: _Undo, profile_before: str | None,
                 out: list[str]) -> None:
        self.paths = paths
        self.undo = undo
        self.out = out
        self.state = _load_state(paths)
        self.stamp_dir: Path | None = None
        self.touched = False  # ya se anotó algún cambio del home: desde aquí lo deshace `--restore-backup`
        self.new_originals: list[Path] = []
        # `state_before` por entrada, `compiled` y `profile_before`: lo que hace falta para volver a la corrida anterior.
        self.manifest: dict[str, Any] = {"stamp": "", "kind": BACKUP_KIND, "profile": profile,
                                         "profile_before": profile_before, "entries": [], "compiled": [],
                                         "created_dirs": [], "retired": [], "restored": False}
        self.written: list[str] = []

    def _stamp(self) -> Path:
        if self.stamp_dir is None:
            stamp_dir = _next_stamp_dir(self.paths)
            stamp_dir.mkdir(parents=True)
            self.manifest["stamp"] = stamp_dir.name
            try:  # lo primero: una carpeta sin manifiesto es un respaldo que no se sabe leer
                _write_json(stamp_dir / "manifest.json", self.manifest)
            except BaseException:
                shutil.rmtree(stamp_dir, ignore_errors=True)
                raise
            self.stamp_dir = stamp_dir
            compiled = self.paths.compiled_dir()
            for path, data in self.undo.before.items():
                if path.parent != compiled:
                    continue
                rel = "" if data is None else f"compiled/{path.name}"
                if data is not None:
                    write_atomic(stamp_dir / rel, data)
                self.manifest["compiled"].append({"name": path.name, "backup_rel": rel})
            _write_json(stamp_dir / "manifest.json", self.manifest)
            for old in install_backups(self.paths)[:-BACKUP_KEEP]:
                shutil.rmtree(old, ignore_errors=True)
        return self.stamp_dir

    def abort(self) -> list[str]:
        """Deshace una corrida que no llegó a tocar el home: ni su respaldo ni sus copias sirven para nada."""
        problems = self.undo.rollback()
        for path in self.new_originals:
            _attempt(problems, path, lambda: path.unlink(missing_ok=True))
        _prune_dirs([str(_state_dir(self.paths) / "originals")])
        if self.stamp_dir is not None:
            shutil.rmtree(self.stamp_dir, ignore_errors=True)
        return problems

    def _save(self) -> None:
        assert self.stamp_dir is not None
        _write_json(self.stamp_dir / "manifest.json", self.manifest)
        _save_state(self.paths, self.state)

    def _backup(self, data: bytes, folder: str, dest: Path) -> str:
        rel = f"{folder}/{len(self.manifest['entries']):03d}__{dest.name}"
        write_atomic(self._stamp() / rel, data, new_mode=PRIVATE)
        return rel

    def _next_entry(self, before: dict | None, dest: Path, kind: str, current: bytes | None, sha_after: str,
                    settings_original: bytes | None) -> tuple[dict, Path | None]:
        """La entrada del registro tras pisar `current`, y el original que deja de hacer falta. Lo que `uninstall`
        devuelve es siempre lo último ajeno que se pisó: si `current` no es lo que desplegó el arnés, pasa a ser el
        original. El anterior se queda en `originals/` (`superseded`), porque un `uninstall` pudo decir que estaba ahí;
        en `settings.json` no, salvo que el usuario borrara el fichero: su contenido sigue en la fusión."""
        entry = copy.deepcopy(before) if before else {"destination": str(dest), "kind": kind,
                                                      "existed": current is not None, "original": None}
        old = entry["original"]
        new: bytes | None = None
        dropped: Path | None = None
        if before is None:
            new = current
        elif current is None:
            if kind == SETTINGS_KIND:
                entry.update(original=None, existed=False)
        # Un `harness deploy` entre medias se toma como propio del usuario; el original verdadero queda en `originals/`.
        elif hashlib.sha256(current).hexdigest() != before["sha256"]:
            new = settings_original if kind == SETTINGS_KIND else current
            old_path = _original_path(self.paths, entry)
            if old_path is not None and old_path.read_bytes() == new:
                new = None
            elif new is not None and kind == SETTINGS_KIND:
                dropped, old = old_path, None
        if new is not None:
            entry["original"] = f"originals/{uuid.uuid4().hex[:8]}__{dest.name}"
            self.new_originals.append(_state_dir(self.paths) / entry["original"])
            write_atomic(self.new_originals[-1], new, new_mode=PRIVATE)
            if kind != SETTINGS_KIND:
                entry["existed"] = True
        if old is not None and old != entry["original"]:
            entry.setdefault("superseded", []).append(old)
        entry["sha256"] = sha_after
        return entry, dropped

    def write(self, dest: Path, make: MakeFn, *, name: str, kind: str) -> None:
        """Escribe en `dest` lo que `make` saca de su contenido de ahora. Si alguien lo cambia mientras se guardan las
        copias, empieza otra vez sobre lo nuevo."""
        dest = Path(os.path.abspath(dest))
        for _ in range(10):
            if self._write_once(dest, make, name, kind):
                return
        raise OSError(f"{dest} keeps changing; close the program that writes it and try again")

    def _write_once(self, dest: Path, make: MakeFn, name: str, kind: str) -> bool:
        current = _read_current(dest)
        data, settings_original = make(current)
        if data == current:
            return True
        self._stamp()
        key = _key(dest)
        before = self.state["files"].get(key)
        before_path = _original_path(self.paths, before)
        copies = len(self.new_originals)
        sha_after = hashlib.sha256(data).hexdigest()
        item = {
            "name": name, "destination": str(dest), "kind": kind, "existed": current is not None,
            "backup_rel": self._backup(current, "files", dest) if current is not None else "",
            "sha256_before": hashlib.sha256(current).hexdigest() if current is not None else "",
            "sha256_after": sha_after, "state_before": copy.deepcopy(before),
            "original_rel": self._backup(before_path.read_bytes(), "originals", dest) if before_path else "",
        }
        entry, dropped = self._next_entry(before, dest, kind, current, sha_after, settings_original)
        item["original"] = entry["original"]
        if _read_current(dest) != current:
            for path in self.new_originals[copies:]:
                path.unlink()
            del self.new_originals[copies:]
            return False
        self.state["files"][key] = entry
        for d in _missing_parents(dest):
            for bucket in (self.manifest["created_dirs"], self.state["created_dirs"]):
                if d not in bucket:
                    bucket.append(d)
        self.manifest["entries"].append(item)
        self.touched = True
        self._save()
        write_atomic(dest, data)
        self.written.append(str(dest))
        if kind != SETTINGS_KIND and len(self.new_originals) > copies:
            self.out.append(f"[INSTALL] replaced existing {dest}; original kept in {self.new_originals[-1]}")
        if dropped is not None:
            dropped.unlink(missing_ok=True)
        return True

    def retire(self, skill_dir: Path) -> None:
        """La skill pasa a `install/retired/`, anotada como un original más: `uninstall` la devuelve."""
        self._stamp()
        folder = _state_dir(self.paths) / "retired"
        if not folder.is_dir():
            folder.mkdir(parents=True, mode=0o700)  # los ficheros guardan su modo, para volver iguales: cierra la carpeta
        target, n = folder / skill_dir.name, 1
        while os.path.lexists(target):
            target, n = folder / f"{skill_dir.name}_{n}", n + 1
        item = {"destination": str(skill_dir), "path": f"retired/{target.name}"}
        self.manifest["retired"].append(item)
        self.state["retired"].append(item)
        self.touched = True
        self._save()
        _move_dir(skill_dir, target)
        self.written.append(f"retired {skill_dir}")
        self.out.append(f"[INSTALL] retired {skill_dir}; kept in {target} until uninstall")


def _read_current(dest: Path) -> bytes | None:
    return dest.read_bytes() if dest.is_file() else None


def _worktree_refusal(paths: HarnessPaths) -> str | None:
    """`install` y `uninstall` solo corren desde el checkout principal (C11): los hooks ejecutan siempre su código, y
    desde un worktree lo desplegado sería la política, el `AGENTS.md` y las skills de otra rama."""
    here = paths.code_root.resolve()
    main = Path(deploy_code_root(paths.code_root)).resolve()
    if os.path.normcase(str(here)) == os.path.normcase(str(main)):
        return None
    return (f"{here} is a git worktree; the hooks always run the code of the main checkout, so install and uninstall "
            f"only run from there: cd {main} and repeat the command (nothing was changed)")


# --- pasos de install -----------------------------------------------------------------------------------------------

def _compiled_profile(paths: HarnessPaths) -> str | None:
    manifest = _read_json(paths.compiled_dir() / "manifest.json")
    return manifest.get("profile") if isinstance(manifest, dict) else None


def _overlay_value(overlay: str) -> str:
    """Lo que se escribe en `overlay`: tal cual si empieza por `~` (C1 lo expande), si no la ruta absoluta."""
    return overlay if overlay.startswith("~") else str(Path(overlay).resolve())


def _config_profile(text: str) -> str | None:
    table = tomllib.loads(text).get("harness")
    value = table.get("profile") if isinstance(table, dict) else None
    return value if isinstance(value, str) else None


def _config_step(code_root: Path | None, profile: str | None, overlay: str | None, undo: _Undo,
                 out: list[str]) -> tuple[HarnessPaths, str, str | None]:
    """Las rutas con la config ya escrita, el perfil elegido y el que decía la config antes."""
    cfg = config_file_path()
    paths = resolve_paths(code_root)  # una config o capa inválida es ConfigError: sale 2
    updates: dict[str, str | None] = {}
    if overlay is not None:
        value = _overlay_value(overlay)
        root = Path(value).expanduser()
        if not (root / "overlay.toml").is_file():
            raise ConfigError("--overlay", "overlay", f"no overlay.toml in {root}")
        load_overlay(root)
        updates["overlay"] = value
        if os.environ.get(ENV_OVERLAY, "").strip():
            out.append(f"[INSTALL] config: {ENV_OVERLAY} is set and wins over --overlay in this shell")
        else:
            paths = replace(paths, overlay_root=root.resolve())
    compiled = _compiled_profile(paths)
    if profile is not None and compiled is not None and compiled != profile:
        raise ProfileConflict(f"profile {compiled} is installed; run uninstall first")
    chosen = profile or compiled or "general"
    updates = {"profile": chosen, **updates}
    text = _read_text(cfg) if cfg.is_file() else ""
    new_text = set_harness_keys(text, updates, source=cfg)
    created = not cfg.is_file()
    if new_text != text:
        undo.write(cfg, new_text.encode("utf-8"))
        paths = resolve_paths(code_root)
        if created:
            undo.write(_state_dir(paths) / "state.json",
                       _json_bytes({**_load_state(paths), "config_created": True}))
    return paths, chosen, _config_profile(text)


def _same_manifest(a: Any, b: Any) -> bool:
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    return {k: v for k, v in a.items() if k != "compiled_at"} == {k: v for k, v in b.items() if k != "compiled_at"}


def _compile_step(paths: HarnessPaths, compile_fn: CompileFn, undo: _Undo) -> list[str]:
    """Compila en una carpeta temporal y copia solo lo que cambia (la fecha de `manifest.json` no cuenta): una
    segunda corrida no toca el mtime de lo compilado."""
    cache = paths.state_root / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="install_compile_", dir=cache))
    try:
        compile_fn(paths, tmp)
        dest = paths.compiled_dir()
        new_manifest = _read_json(tmp / "manifest.json")
        old_manifest = _read_json(dest / "manifest.json")
        new_active = ((new_manifest or {}).get("counts") or {}).get("active", 0)
        old_active = ((old_manifest or {}).get("counts") or {}).get("active", 0) if isinstance(old_manifest, dict) else 0
        if not new_active and old_active:  # como `compile_policy`: sin capa, el hook se quedaría sin protecciones
            raise StepFailed("compile", f"refusing to replace a compiled policy with {old_active} active decisions "
                                        "by an empty one; set the overlay (HARNESS_OVERLAY or ~/.harness/config.toml)")
        names = sorted(p.name for p in tmp.iterdir() if p.is_file() and p.name != "manifest.json")
        written: list[str] = []
        for name in [*names, "manifest.json"]:
            data = (tmp / name).read_bytes()
            target = dest / name
            same = (_same_manifest(old_manifest, new_manifest) if name == "manifest.json"
                    else target.is_file() and target.read_bytes() == data)
            if not same:
                undo.write(target, data)
                written.append(str(target))
        return written
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _adapters_step(run: _Run, paths: HarnessPaths, home: Path, python: str, out: list[str]) -> None:
    targets = deploy.deploy_targets_for(paths, home, python=python)
    for t in targets:
        if not t.runtime_installed:
            out.append(f"[INSTALL] {ADAPTERS_STEP}: {t.name} skipped (runtime not installed: {t.runtime})")
    targets = [t for t in targets if t.runtime_installed]
    for st, t in zip(check_sync(targets), targets):
        if st.state == "missing_source":
            raise StepFailed(ADAPTERS_STEP, f"missing source for {t.name}: {t.source}")
        if st.state != "in_sync":
            run.write(t.destination, _content_of(t.source), name=t.name, kind="adapter")


def _content_of(source: Path) -> MakeFn:
    data = source.read_bytes()
    return lambda _current: (data, None)


def _settings_patch_for(paths: HarnessPaths, home: Path, python: str, *, strict: bool) -> dict[str, Any] | None:
    """La plantilla de `settings.json` rellenada; None si el núcleo no la trae."""
    patch = settings_patch.load_patch(paths.adapter_dirs()[0])
    if patch is None:
        return None
    return settings_patch.render(patch, python=python, code_root=str(paths.code_root), home=str(home),
                                 namespace=deploy.deploy_namespace(paths.overlay_root), strict=strict,
                                 where=settings_patch.PATCH_NAME)


def _pretooluse_command(paths: HarnessPaths, home: Path, python: str) -> str:
    """La orden `PreToolUse` del arnés tal cual irá en `settings.json` (la plantilla rellenada); si la plantilla no
    la tiene, la forma de C5."""
    rendered = _settings_patch_for(paths, home, python, strict=True) or {}
    for group in (rendered.get("hooks") or {}).get("PreToolUse") or []:
        for hook in (group.get("hooks") or []) if isinstance(group, dict) else []:
            cmd = str(hook.get("command") or "") if isinstance(hook, dict) else ""
            if settings_patch.is_harness_command(cmd):
                return cmd
    return f'"{python}" -X utf8 -P -m harness._hook_entry claude-code PreToolUse'


CLAUDE_CODE_MIN = (2, 1, 295)  # la primera que mira `onFailure`


def _warn_old_claude(out: list[str]) -> None:
    """Se instala igual: las guardas también deciden en una versión vieja; lo que no hay es red si el hook falla."""
    raw = deploy.read_claude_version()
    found = re.search(r"\d+\.\d+\.\d+", raw or "")
    if found and tuple(map(int, found.group(0).split("."))) >= CLAUDE_CODE_MIN:
        return
    what = f"Claude Code {found.group(0)} is older than" if found else "could not check that Claude Code is at least"
    out.append(f"[INSTALL] warning: {what} {'.'.join(map(str, CLAUDE_CODE_MIN))}. Older versions let a tool call through when "
               "the hook fails or does not start: update Claude Code")


def _hooks_gate(paths: HarnessPaths, home: Path, python: str) -> None:
    """Las puertas del paso `hooks`, antes de escribir nada en el home: con `onFailure: block`, un `PreToolUse` que
    falla deja al agente sin herramientas (el único caso en que una instalación hace eso).

    1. La sonda: los hooks importan el `harness` de este checkout.
    2. La decisiva: el ensayo en seco de la orden `PreToolUse` real (`deploy.hook_dry_run`).
    3. El `settings.json` de ahora se puede fusionar. La fusión que se escribe la calcula `_hooks_write` sobre el
       fichero de ese momento, porque entre medias lo puede cambiar el usuario."""
    want = paths.code_root.resolve()
    fix = f"run `py -m pip install -e {want}`"
    found, detail = deploy.hook_import_target(python)
    if found is None:
        raise StepFailed("hooks", f"the hooks ({python} -X utf8 -P -m harness._hook_entry) cannot import harness: "
                                  f"{detail}; with onFailure block the agent would be left without tools; {fix}")
    if os.path.normcase(str(Path(found).resolve())) != os.path.normcase(str(want)):
        raise StepFailed("hooks", f"the hooks would import harness from {found}, not from {want}; {fix}")
    command = _pretooluse_command(paths, home, python)
    ok, why = deploy.hook_dry_run(command, compiled_dir=paths.compiled_dir() if paths.overlay_root is None else None)
    if not ok:
        raise StepFailed("hooks", f"dry run of the PreToolUse hook failed ({command}): {why}; with onFailure block "
                                  f"the agent would be left without tools; {fix}")
    settings_patch.settings_plan(paths.adapter_dirs()[0], home, python=python, code_root=paths.code_root,
                                 namespace=deploy.deploy_namespace(paths.overlay_root))


def _hooks_write(run: _Run, home: Path, python: str) -> None:
    patch = _settings_patch_for(run.paths, home, python, strict=True)
    if patch is None:
        return
    dest = home / ".claude" / "settings.json"

    def make(current: bytes | None) -> tuple[bytes, bytes | None]:
        data = settings_patch.merged_bytes(current, patch, dest)
        if current is None or data == current:
            return data, None
        # Por si el usuario lo cambió desde el último `install`: lo que dejaría `uninstall` ahora mismo, que es de donde
        # saldrán las claves que fija el arnés.
        before = _settings_before(run.paths, run.state["files"].get(_key(dest)))
        return data, _json_bytes(settings_patch.unmerge(json.loads(current.decode("utf-8-sig")), patch, before))

    run.write(dest, make, name=settings_patch.TARGET_NAME, kind=SETTINGS_KIND)


def _skill_plan(paths: HarnessPaths):
    core = paths.code_root / "skills"
    if not (core / "manifest.json").is_file():
        return None
    overlay = paths.overlay_root / "skills" if paths.overlay_root is not None else None
    return load_skill_plan(core, overlay if overlay is not None and (overlay / "manifest.json").is_file() else None,
                           profile=paths.profile)


def _skill_targets(plan, canon_dir: Path, dest_dir: Path, out: list[str]) -> Iterator[AdapterTarget]:
    """Un destino por fichero de skill que falta o difiere (fin de línea normalizado, como `check_skills`)."""
    for name in plan.names:
        src = Path(plan.canon.get(name, canon_dir)) / name
        if not (src / "SKILL.md").is_file():
            out.append(f"[INSTALL] skills: {name} skipped (missing canonical SKILL.md)")
            continue
        if name in plan.stubs:
            continue
        for rel, p in skill_files(name, canon_dir, plan).items():
            dst = dest_dir / name / rel
            if dst.is_file() and dst.read_bytes().replace(b"\r\n", b"\n") == p.read_bytes().replace(b"\r\n", b"\n"):
                continue
            yield AdapterTarget(name=f"skill {name}/{rel}", source=p, destination=dst)


def _skills_step(run: _Run, paths: HarnessPaths, home: Path, out: list[str]) -> None:
    plan = _skill_plan(paths)
    if plan is None:
        return
    dest_dir = home / ".claude" / "skills"
    for t in _skill_targets(plan, paths.code_root / "skills", dest_dir, out):
        run.write(t.destination, _content_of(t.source), name=t.name, kind="skill")
    for name, state, why in check_retire(dest_dir, plan):
        if state == "retire":
            run.retire(dest_dir / name)
        elif state == "blocked":
            out.append(f"[INSTALL] skills: {name} not retired ({why})")


def run_install(code_root: Path | None, home: Path, *, profile: str | None, overlay: str | None,
                compile_fn: CompileFn, doctor_fn: DoctorFn, python: str | None = None) -> Outcome:
    return _exclusively(code_root, lambda _paths: _install(
        code_root, Path(home), profile=profile, overlay=overlay, compile_fn=compile_fn, doctor_fn=doctor_fn,
        python=python or sys.executable))


def _install(code_root: Path | None, home: Path, *, profile: str | None, overlay: str | None, compile_fn: CompileFn,
             doctor_fn: DoctorFn, python: str) -> Outcome:
    res = Outcome(0)
    undo = _Undo()
    try:
        paths, chosen, profile_before = _config_step(code_root, profile, overlay, undo, res.out)
    except (ProfileConflict, ConfigError) as exc:
        return _failed(res, undo, None, str(exc), code=2)
    except Exception as exc:  # noqa: BLE001  (cualquier fallo del paso sale 1 con su nombre)
        return _failed(res, undo, None, f"install failed at step config: {type(exc).__name__}: {exc}")
    except BaseException:
        undo.rollback()
        raise
    run = _Run(paths, chosen, undo, profile_before, res.out)
    compiled: list[str] = []
    # Las puertas de `hooks` van antes de escribir en el home (necesitan lo compilado): si los hooks no correrían,
    # no se escribe nada que haya que deshacer. Su fallo sale con el nombre `hooks`.
    steps: list[tuple[str, Callable[[], Any]]] = [
        ("compile", lambda: compiled.extend(_compile_step(paths, compile_fn, undo))),
        ("hooks", lambda: _hooks_gate(paths, home, python)),
        (ADAPTERS_STEP, lambda: _adapters_step(run, paths, home, python, res.out)),
        ("hooks", lambda: _hooks_write(run, home, python)),
        ("skills", lambda: _skills_step(run, paths, home, res.out)),
        ("doctor", lambda: _doctor_step(paths, home, doctor_fn)),
    ]
    for step, fn in steps:
        try:
            fn()
        except StepFailed as exc:
            return _failed(res, undo, run, f"install failed at step {exc.step}: {exc}")
        except Exception as exc:  # noqa: BLE001
            return _failed(res, undo, run, f"install failed at step {step}: {type(exc).__name__}: {exc}")
        except BaseException:  # Ctrl+C: con el home ya tocado, lo deshace `--restore-backup`
            if not run.touched:
                run.abort()
            raise
    _warn_old_claude(res.out)
    if not (undo.before or run.written):
        res.out.append("no changes")
        return res
    for path in compiled:
        res.out.append(f"[INSTALL] compile: {path}")
    for path in run.written:
        res.out.append(f"[INSTALL] wrote {path}")
    if run.stamp_dir is not None:
        res.out.append(f"[INSTALL] backup: {run.stamp_dir}")
    res.out.append(f"installed (profile={chosen})")
    return res


def _doctor_step(paths: HarnessPaths, home: Path, doctor_fn: DoctorFn) -> None:
    failures = doctor_fn(paths, home)
    if failures:
        raise StepFailed("doctor", "; ".join(failures))


def _failed(res: Outcome, undo: _Undo, run: _Run | None, message: str, *, code: int = 1) -> Outcome:
    res.code = code
    res.err.append(message)
    if run is not None and run.touched:
        res.err.append(f"what was written is undone with `harness uninstall --restore-backup` ({run.stamp_dir})")
    elif undo.before or (run is not None and run.stamp_dir is not None):
        problems = undo.rollback() if run is None else run.abort()
        res.err.append("nothing was written to the home; the config and the compiled policy are back as they were"
                       if not problems else "nothing was written to the home, but this could not be put back:")
        res.err.extend(f"  {p}" for p in problems)
    return res


# --- uninstall ------------------------------------------------------------------------------------------------------

def _drop_profile_key(paths: HarnessPaths, state: dict[str, Any], out: list[str]) -> None:
    cfg = config_file_path()
    if not cfg.is_file():
        return
    text = _read_text(cfg)
    new_text = set_harness_keys(text, {"profile": None}, source=cfg)
    if state["config_created"] and _config_is_empty(new_text):
        remove_file(cfg)
        out.append(f"[UNINSTALL] removed {cfg}")
        try:
            cfg.parent.rmdir()
        except OSError:
            pass
    elif new_text != text:
        write_atomic(cfg, new_text.encode("utf-8"))
        out.append(f"[UNINSTALL] config: removed profile from {cfg}")
    state["config_created"] = False


def _drop_compiled(paths: HarnessPaths, out: list[str]) -> None:
    """Borra lo que escribe `compile_policy` (los artefactos de su `manifest.json` y el propio manifest); otra cosa
    que viva en esa carpeta no se toca."""
    compiled = paths.compiled_dir()
    manifest = _read_json(compiled / "manifest.json")
    if not isinstance(manifest, dict):
        return
    for name in [*(manifest.get("artifacts") or {}), "manifest.json"]:
        p = compiled / str(name)
        if p.is_file():
            p.unlink()
    out.append(f"[UNINSTALL] removed the compiled policy in {compiled}")
    try:
        compiled.rmdir()
    except OSError:
        pass


def _prune_dirs(dirs: list[str]) -> None:
    for d in sorted(set(dirs), key=len, reverse=True):
        try:
            Path(d).rmdir()
        except OSError:
            pass


def _uninstall_settings(paths: HarnessPaths, home: Path, entry: dict | None, out: list[str]) -> None:
    """Deshace la fusión sobre el fichero de ahora: quita solo lo del arnés y deja lo demás como esté."""
    dest = home / ".claude" / "settings.json"
    original_path = _original_path(paths, entry)
    if not dest.is_file():
        if original_path is not None:
            out.append(f"[UNINSTALL] {dest} is gone; its previous content is kept in {original_path}")
        return
    current = _read_settings(dest)
    if current is None:
        raise NotDone("not a valid JSON object; fix it (or remove the harness hooks by hand) and run it again")
    patch = _settings_patch_for(paths, home, sys.executable, strict=False)
    if patch is None:
        return
    before = _settings_before(paths, entry)
    new = settings_patch.unmerge(current, patch, before)
    if not new and entry is not None and not entry["existed"]:
        remove_file(dest)
        out.append(f"[UNINSTALL] removed {dest}")
    elif new != current:
        # Lo que había vuelve tal cual (BOM, sangría, CRLF) si la fusión deshecha dice lo mismo; si no, al menos con el
        # fin de línea que tiene el fichero ahora.
        if new == before and original_path is not None:
            data = original_path.read_bytes()
        else:
            data = _json_bytes(new)
            if b"\r\n" in dest.read_bytes():
                data = data.replace(b"\n", b"\r\n")
        write_atomic(dest, data)
        out.append(f"[UNINSTALL] removed the harness entries from {dest}")
    if before is None and (entry is not None or new != current):
        why = (f"there was a file of yours before install and its copy is missing or unreadable "
               f"({_state_dir(paths) / entry['original']})") if entry is not None else "there is no record of it before install"
        doubtful = ", ".join(k for k, v in (patch.get("set") or {}).items() if k in new and new[k] == v)
        out.append(f"[UNINSTALL] {dest}: {why}; only the harness hooks and status line were removed"
                   + (f". Check {doubtful}: that value is the one the harness sets" if doubtful else ""))
    elif original_path is not None:
        original_path.unlink()


def _put_back(paths: HarnessPaths, dest: Path, entry: dict, out: list[str]) -> None:
    """Lo desplegado sigue igual a lo que se escribió: vuelve el original (si había) o se borra."""
    original_path = _original_path(paths, entry)
    if original_path is not None:
        write_atomic(dest, original_path.read_bytes())
        original_path.unlink()
        out.append(f"[UNINSTALL] restored {dest}")
    elif entry["original"]:
        out.append(f"[UNINSTALL] kept {dest}: there was a file of yours before install and its copy is missing "
                   f"({_state_dir(paths) / entry['original']})")
    else:
        remove_file(dest)
        out.append(f"[UNINSTALL] removed {dest}")


def _uninstall_file(paths: HarnessPaths, entry: dict, out: list[str]) -> None:
    dest = Path(entry["destination"])
    original_path = _original_path(paths, entry)
    kept = f"; its previous content is kept in {original_path}" if original_path else ""
    if not dest.is_file():
        if original_path is not None:
            out.append(f"[UNINSTALL] {dest} is gone{kept}")
    elif sha256_file(dest) == entry["sha256"]:
        _put_back(paths, dest, entry, out)
    elif original_path is not None and original_path.read_bytes() == dest.read_bytes():
        original_path.unlink()  # ya está en su sitio (una corrida cortada antes de escribirlo)
    else:
        out.append(f"[UNINSTALL] kept {dest} (changed after install){kept}")


def _is_leftover(part: Path, whole: Path) -> bool:
    """Todo lo que hay en la carpeta `part` está igual en `whole`: es el resto de un movimiento entre discos que no pudo
    borrar el origen."""
    if any(d.is_symlink() or not d.is_dir() for d in (part, whole)):
        return False
    return _tree(part).items() <= _tree(whole).items()


def _return_skill(paths: HarnessPaths, item: dict[str, str], tag: str, out: list[str]) -> bool:
    """Devuelve una skill retirada a su sitio; False si hay otra y la retirada se queda donde está. Un resto en su sitio
    no es otra skill: sin decirlo, la persona se quedaría con media."""
    kept, dest = _state_dir(paths) / item["path"], Path(item["destination"])
    if not os.path.lexists(kept):
        if not os.path.lexists(dest):
            out.append(f"[{tag}] the skill retired from {dest} is missing: it was in {kept}")
        return True
    if _is_leftover(kept, dest):
        shutil.rmtree(kept)
        out.append(f"[{tag}] skill back: {dest}")
        return True
    if _is_leftover(dest, kept):
        raise NotDone(f"the place is taken by a leftover of that skill; the whole copy is in {kept}. Move {dest} away")
    if os.path.lexists(dest):
        out.append(f"[{tag}] kept {dest}; the skill retired from there is in {kept}")
        return False
    _move_dir(kept, dest)
    out.append(f"[{tag}] skill back: {dest}")
    return True


def _pending_backups(paths: HarnessPaths) -> list[tuple[Path, dict[str, Any]]]:
    """Los respaldos de `install` sin restaurar, cerrados o no, del más viejo al más reciente."""
    found = [(d, _read_json(d / "manifest.json")) for d in install_backups(paths)]
    return [(d, m) for d, m in found if not m.get("restored")]


def _close_backups(paths: HarnessPaths) -> None:
    """Tras un `uninstall`, restaurar una corrida que no era la primera devolvería hooks del arnés sin política
    compilada: los respaldos se conservan, pero cerrados."""
    for stamp_dir, manifest in _pending_backups(paths):
        if not manifest.get("closed_by"):
            _write_json(stamp_dir / "manifest.json", {**manifest, "closed_by": "uninstall", "closed_at": _now_stamp()})


def _not_finished(res: Outcome, command: str, problems: list[str]) -> Outcome:
    res.code = 1
    res.err.append(f"{command} could not finish; fix this and run it again:")
    res.err.extend(f"  {p}" for p in problems)
    return res


def run_uninstall(code_root: Path | None, home: Path) -> Outcome:
    return _exclusively(code_root, lambda paths: _uninstall(paths, Path(home)))


def _uninstall(paths: HarnessPaths, home: Path) -> Outcome:
    res = Outcome(0)
    out, problems = res.out, []
    state = _load_state(paths)
    settings = home / ".claude" / "settings.json"
    if not state["files"]:
        out.append("[UNINSTALL] no install record: only settings.json entries, profile and compiled policy")
    # Antes que los ficheros: una skill que puso el arnés y luego retiró vuelve para que se borre con los demás. Al
    # revés que se retiraron: de dos con el mismo sitio vuelve la última.
    state["retired"] = [item for item in reversed(state["retired"]) if _attempt(
        problems, item["destination"], lambda: _return_skill(paths, item, "UNINSTALL", out)) is not True][::-1]
    failed: set[str] = set()
    for key, entry in state["files"].items():
        if key != _key(settings) and _attempt(
                problems, entry["destination"], lambda: _uninstall_file(paths, entry, out)) is _FAILED:
            failed.add(key)
    hooks_gone = _attempt(problems, settings, lambda: _uninstall_settings(
        paths, home, state["files"].get(_key(settings)), out)) is not _FAILED
    if not hooks_gone:
        failed.add(_key(settings))
    for entry in state["files"].values():
        for rel in entry.get("superseded") or []:
            if (_state_dir(paths) / rel).is_file():
                out.append(f"[UNINSTALL] an older version of {entry['destination']} is kept in {_state_dir(paths) / rel}")
    _prune_dirs(state["created_dirs"])
    if hooks_gone:  # unos hooks sin política compilada no pueden quedar: si siguen puestos, ella también
        # Los respaldos, antes de borrar lo compilado, por si se corta en medio.
        _attempt(problems, _backups_dir(paths), lambda: _close_backups(paths))
        _attempt(problems, config_file_path(), lambda: _drop_profile_key(paths, state, out))
        _attempt(problems, paths.compiled_dir(), lambda: _drop_compiled(paths, out))
    # El registro se queda solo con lo que aún hay que devolver o no se pudo quitar. Sin nada así, `state.json`,
    # `originals/` y `retired/` desaparecen.
    state["files"] = {k: e for k, e in state["files"].items() if k in failed or _original_path(paths, e) is not None}
    state["created_dirs"] = [d for d in state["created_dirs"] if problems and Path(d).is_dir()]
    _attempt(problems, _state_dir(paths) / "state.json", lambda: _save_state(paths, state))
    _prune_dirs([str(_state_dir(paths) / d) for d in ("originals", "retired")])
    if problems:
        return _not_finished(res, "uninstall", problems)
    out.append("uninstalled")
    return res


def _displace_changed(paths: HarnessPaths, stamp: str, item: dict[str, Any], out: list[str]) -> None:
    """Copia a `install/displaced/<sello>/` lo que la vuelta atrás va a pisar o borrar y no escribió esa corrida."""
    dest = Path(item["destination"])
    if not dest.is_file() or sha256_file(dest) in (item["sha256_after"], item["sha256_before"]):
        return
    target = _state_dir(paths) / "displaced" / stamp / f"{uuid.uuid4().hex[:8]}__{dest.name}"
    write_atomic(target, dest.read_bytes(), new_mode=PRIVATE)
    out.append(f"[RESTORE] {dest} changed after install; that version is kept in {target}")


def _restore_entry(paths: HarnessPaths, stamp_dir: Path, item: dict[str, Any], state: dict[str, Any]) -> None:
    """La entrada del registro vuelve a ser la de antes de la corrida, con el original que tenía."""
    key = _key(Path(item["destination"]))
    before = item.get("state_before")
    now = _original_path(paths, state["files"].get(key))
    if before is None:
        state["files"].pop(key, None)
        if now is not None:
            now.unlink()
        return
    state["files"][key] = before
    if now is not None and now != _original_path(paths, before):
        now.unlink()
    if item.get("original_rel") and _original_path(paths, before) is None:
        write_atomic(_state_dir(paths) / before["original"], (stamp_dir / item["original_rel"]).read_bytes(),
                     new_mode=PRIVATE)


def _back_to_previous_run(paths: HarnessPaths, stamp_dir: Path, manifest: dict[str, Any], state: dict[str, Any],
                          out: list[str]) -> None:
    """Los hooks que quedan en `settings.json` son de la corrida anterior (o de un `deploy`): vuelven el perfil y lo
    compilado que tenía. Borrarlos dejaría esos hooks sin política."""
    compiled = paths.compiled_dir()
    for item in manifest.get("compiled") or []:
        if item["backup_rel"]:
            write_atomic(compiled / item["name"], (stamp_dir / item["backup_rel"]).read_bytes())
        else:
            (compiled / item["name"]).unlink(missing_ok=True)
    profile = manifest.get("profile_before")
    if profile is None:
        _drop_profile_key(paths, state, out)
    else:
        cfg = config_file_path()
        text = _read_text(cfg) if cfg.is_file() else ""
        new_text = set_harness_keys(text, {"profile": profile}, source=cfg)
        if new_text != text:
            write_atomic(cfg, new_text.encode("utf-8"))
    out.append(f"[RESTORE] the harness hooks of the previous run stay, with its compiled policy (profile={profile})")
    if not (compiled / "manifest.json").is_file():
        out.append("[RESTORE] there is no compiled policy for those hooks: run `harness install`, or `harness "
                   "uninstall` to remove them")


def run_restore_backup(code_root: Path | None, home: Path) -> Outcome:
    """`rollback_deploy` sobre el respaldo más reciente que creó `install` y no se restauró ya; si un `uninstall` lo
    cerró, sale 2. Después, si en `settings.json` no queda nada del arnés, borra la clave `profile` y lo compilado
    (C12); si queda, vuelven los de la corrida anterior."""
    return _exclusively(code_root, lambda paths: _restore_backup(paths, Path(home)))


def _restore_backup(paths: HarnessPaths, home: Path) -> Outcome:
    newest = _stamp_dirs(paths)[-1:]
    if newest and not isinstance(_read_json(newest[0] / "manifest.json"), dict):
        return Outcome(2, [], [f"the most recent backup, {newest[0]}, has no readable manifest.json: that run was cut "
                               "before it could record what it did, so restoring an older one could undo the wrong run. "
                               "Nothing was changed; look at that folder, move it away and run it again"])
    pending = _pending_backups(paths)
    if not pending:
        return Outcome(2, [], [f"no install backup to restore in {_backups_dir(paths)}"])
    stamp_dir, manifest = pending[-1]
    if manifest.get("closed_by"):
        return Outcome(2, [], ["the last install was already uninstalled; nothing to restore (its backups are kept in "
                               f"{_backups_dir(paths)})"])
    res = Outcome(0)
    out, problems = res.out, []
    state = _load_state(paths)
    errors: list[tuple[str, str]] = []
    for act in rollback_deploy(_backups_dir(paths), stamp=stamp_dir.name, errors=errors,
                               before=lambda item: _displace_changed(paths, stamp_dir.name, item, out)):
        out.append(f"[RESTORE] {act['action']}: {act['destination']}")
    problems.extend(f"{dest}: {why}" for dest, why in errors)
    failed = {_key(Path(dest)) for dest, _ in errors}
    for item in reversed(manifest["retired"]):
        if _attempt(problems, item["destination"], lambda: _return_skill(paths, item, "RESTORE", out)) is True:
            state["retired"] = [r for r in state["retired"] if r != item]
    _prune_dirs(manifest["created_dirs"])
    for item in manifest["entries"]:
        if _key(Path(item["destination"])) not in failed:
            _attempt(problems, item["destination"], lambda: _restore_entry(paths, stamp_dir, item, state))
    state["created_dirs"] = [d for d in state["created_dirs"]
                             if d not in manifest["created_dirs"] or (problems and Path(d).is_dir())]
    settings = home / ".claude" / "settings.json"
    if _key(settings) in failed:
        pass  # siguen puestos los hooks de esta corrida: su política se queda con ellos
    elif settings.is_file() and settings_patch.has_harness_entries(_read_settings(settings)):
        _attempt(problems, paths.compiled_dir(), lambda: _back_to_previous_run(paths, stamp_dir, manifest, state, out))
    else:
        _attempt(problems, config_file_path(), lambda: _drop_profile_key(paths, state, out))
        _attempt(problems, paths.compiled_dir(), lambda: _drop_compiled(paths, out))
    _attempt(problems, _state_dir(paths) / "state.json", lambda: _save_state(paths, state))
    _prune_dirs([str(_state_dir(paths) / d) for d in ("originals", "retired")])
    if problems:
        return _not_finished(res, "uninstall --restore-backup", problems)
    _write_json(stamp_dir / "manifest.json", {**manifest, "restored": True})
    out.append(f"restored {stamp_dir}")
    return res
