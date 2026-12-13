"""Verificación de sincronía y despliegue por SHA-256 hacia runtimes."""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import shutil
import stat
import subprocess
import sys
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Literal

from harness.tools.events import load_driver_specs

SyncState = Literal["in_sync", "drifted", "missing_target", "missing_source"]
AGENTS_MD_SOURCE = "AGENTS.md"  # `source` de las entradas que resuelve `agents_md_out()` (C9)

# Plantillas (C9): los únicos marcadores válidos. Cualquier otro `{identificador}` en una plantilla es error.
TEMPLATE_MARKERS = ("home", "namespace", "python", "code_root")
MARKER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
# `{{` y `}}` escapan una llave literal en cualquier plantilla (`${{CLAUDE_PROJECT_DIR}}` -> `${CLAUDE_PROJECT_DIR}`).
_TOKEN_RE = re.compile(r"\{\{|\}\}|\{([A-Za-z_][A-Za-z0-9_]*)\}")
# Cómo dice el hook en stderr que ha negado; el español es el de un hook desplegado antes de traducir sus mensajes.
_BLOCKED_RE = re.compile(r"\b(?:blocked|bloqueado)\b", re.IGNORECASE)
DEFAULT_NAMESPACE = "harness"
# Claves de una entrada de manifiesto (`adapters/manifest.json`, `instruction_targets` de un driver) y su tipo.
_ENTRY_TYPES: dict[str, type] = {"name": str, "source": str, "destination_rel_home": str, "template": bool, "runtime": str}
_ENTRY_REQUIRED = ("source", "destination_rel_home")


class DeployError(ValueError):
    """Configuración de despliegue inválida: `deploy` no escribe nada y sale 1."""


class TemplateError(DeployError):
    """Marcador desconocido (o sin valor) en una plantilla."""


@dataclass(frozen=True)
class AdapterTarget:
    """Par origen canónico -> destino desplegado."""

    name: str
    source: Path
    destination: Path
    runtime: str = ""  # runtime del que es la copia (driver que la declara o `runtime` de la entrada); "" = de todos
    runtime_installed: bool = True  # False: su runtime no está instalado en ese home; `deploy` no la escribe


@dataclass(frozen=True)
class SyncStatus:
    """Estado de sincronía de un `AdapterTarget`."""

    name: str
    state: SyncState
    source_sha256: str
    destination_sha256: str


def sha256_file(path: Path) -> str:
    """Calcula el SHA-256 hexadecimal completo de un fichero."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check_sync(targets: Iterable[AdapterTarget]) -> list[SyncStatus]:
    """Compara cada fuente canónica contra su destino sin escribir en disco."""
    results: list[SyncStatus] = []
    for target in targets:
        if not target.source.is_file():
            dst_hash = sha256_file(target.destination) if target.destination.is_file() else ""
            results.append(
                SyncStatus(
                    name=target.name,
                    state="missing_source",
                    source_sha256="",
                    destination_sha256=dst_hash,
                )
            )
            continue

        src_hash = sha256_file(target.source)
        if not target.destination.is_file():
            results.append(
                SyncStatus(
                    name=target.name,
                    state="missing_target",
                    source_sha256=src_hash,
                    destination_sha256="",
                )
            )
            continue

        dst_hash = sha256_file(target.destination)
        # Solo el fin de línea no es deriva: un worktree con core.autocrlf=true deja la fuente en CRLF y el
        # desplegado en LF (auditoría del 2 dic: `claude-code.md` salía «drifted» por eso).
        same = src_hash == dst_hash or (
            target.source.read_bytes().replace(b"\r\n", b"\n") == target.destination.read_bytes().replace(b"\r\n", b"\n")
        )
        state: SyncState = "in_sync" if same else "drifted"
        results.append(
            SyncStatus(
                name=target.name,
                state=state,
                source_sha256=src_hash,
                destination_sha256=dst_hash,
            )
        )
    return results


def deploy_targets(
    targets: Iterable[AdapterTarget],
    *,
    backup_dir: Path | None = None,
) -> list[SyncStatus]:
    """Copia cada fuente canónica hacia su destino guardando snapshot opcional para rollback."""
    target_list = list(targets)
    for target in target_list:
        if not target.source.is_file():
            raise FileNotFoundError(f"the source file does not exist: {target.source}")

    entries: list[dict[str, Any]] = []
    stamp_dir: Path | None = None
    if backup_dir is not None:
        base_bkp = Path(backup_dir).resolve()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        stamp_dir = base_bkp / stamp
        suffix = 1
        while stamp_dir.exists():
            stamp_dir = base_bkp / f"{stamp}_{suffix}"
            suffix += 1
        stamp_dir.mkdir(parents=True, exist_ok=True)

    for idx, target in enumerate(target_list):
        existed = target.destination.is_file()
        sha_before = sha256_file(target.destination) if existed else ""
        backup_rel = ""
        if stamp_dir is not None and existed:
            backup_rel = f"files/{idx:02d}__{target.destination.name}"
            bkp_file = stamp_dir / backup_rel
            bkp_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target.destination, bkp_file)

        target.destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(target.source, target.destination)
        sha_after = sha256_file(target.destination)
        if stamp_dir is not None:
            entries.append(
                {
                    "name": target.name,
                    "destination": str(target.destination),
                    "existed": existed,
                    "backup_rel": backup_rel,
                    "sha256_before": sha_before,
                    "sha256_after": sha_after,
                }
            )

    if stamp_dir is not None:
        manifest_path = stamp_dir / "manifest.json"
        tmp = manifest_path.with_name(f".manifest.{os.getpid()}.tmp")
        tmp.write_text(
            json.dumps({"stamp": stamp_dir.name, "entries": entries}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp.replace(manifest_path)

    return check_sync(target_list)


def rollback_deploy(
    backup_dir: Path,
    *,
    stamp: str | None = None,
    before: Callable[[dict[str, Any]], None] | None = None,
    errors: list[tuple[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """Revierte un despliegue desde snapshot, borrando destinos que no existían (`existed: false`).

    `before` se llama con cada entrada justo antes de tocar su destino. Con `errors`, un destino que no se puede revertir
    se apunta ahí como `(destino, motivo)` y sigue con los demás; sin ella, el primer fallo corta."""
    base_bkp = Path(backup_dir).resolve()
    if not base_bkp.is_dir():
        raise FileNotFoundError(f"the backup folder does not exist: {base_bkp}")

    if stamp:
        target_dir = base_bkp / stamp
    else:
        candidates = sorted(p for p in base_bkp.iterdir() if p.is_dir() and (p / "manifest.json").is_file())
        if not candidates:
            raise FileNotFoundError(f"no deploy snapshots in {base_bkp}")
        target_dir = candidates[-1]

    manifest_path = target_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"the snapshot {target_dir} has no manifest.json")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))

    restored: list[dict[str, Any]] = []
    for item in data.get("entries", []):
        try:
            if before is not None:
                before(item)
            restored.append(_rollback_entry(target_dir, item))
        except (OSError, RuntimeError) as exc:
            if errors is None:
                raise
            errors.append((str(item["destination"]), str(exc)))
    return restored


def _rollback_entry(target_dir: Path, item: dict[str, Any]) -> dict[str, Any]:
    dst = Path(str(item["destination"]))
    if not item.get("existed"):
        if not dst.is_file():
            return {"destination": str(dst), "action": "already_absent", "sha256": ""}
        remove_file(dst)
        return {"destination": str(dst), "action": "removed", "sha256": ""}
    src_bkp = target_dir / str(item["backup_rel"])
    if not src_bkp.is_file():
        raise FileNotFoundError(f"backup file missing: {src_bkp}")
    data = src_bkp.read_bytes()
    actual_sha = hashlib.sha256(data).hexdigest()
    expected_sha = str(item.get("sha256_before") or "")
    if expected_sha and actual_sha != expected_sha:
        raise RuntimeError(f"the SHA-256 of the backup does not match for {dst}: {src_bkp}")
    write_atomic(dst, data, new_mode=stat.S_IMODE(src_bkp.stat().st_mode))
    return {"destination": str(dst), "action": "restored", "sha256": actual_sha}


def render_str(text: str, values: dict[str, str | None], *, strict: bool, where: str = "") -> str:
    """Rellena `{marcador}` con `values`. `strict`: un marcador desconocido o sin valor es `TemplateError`;
    sin `strict` queda tal cual (uso histórico de `settings_patch.render`)."""

    def _sub(m: re.Match[str]) -> str:
        if m.group(1) is None:  # `{{` o `}}`: llave literal
            return m.group(0)[0]
        key = m.group(1)
        val = values.get(key)
        if val is not None:
            return val
        if strict:
            why = "has no value" if key in values else f"is unknown (use {', '.join(TEMPLATE_MARKERS)})"
            raise TemplateError(f"{where or 'template'}: the marker {{{key}}} {why}")
        return m.group(0)

    return _TOKEN_RE.sub(_sub, text)


def template_values(*, home: Path, namespace: str, python: str, code_root: Path) -> dict[str, str]:
    """Valores de los cuatro marcadores de C9."""
    return {"home": str(home), "namespace": namespace, "python": python, "code_root": str(code_root)}


def deploy_namespace(overlay_root: Path | None) -> str:
    """`[deploy] namespace` de la capa (C1); sin capa, `harness`."""
    if overlay_root is None:
        return DEFAULT_NAMESPACE
    from harness.execution.config import load_overlay

    return load_overlay(Path(overlay_root)).deploy.namespace


def _config_namespace() -> str:
    from harness.execution.config import load_config

    cfg = load_config()
    return cfg.overlay.deploy.namespace if cfg.overlay is not None else DEFAULT_NAMESPACE


HOOK_IMPORT_PROBE = "import harness, sys; print(harness.__file__)"
HOOK_IMPORT_TIMEOUT_S = 30


def hook_import_target(python: str) -> tuple[Path | None, str]:
    """`(code_root, detalle)` del `harness` que importa la orden desplegada (`"{python}" -X utf8 -P -m ...`, C5):
    sin `PYTHONPATH` (la orden de `settings.json` no lo lleva), con el resto del entorno real (`PYTHONNOUSERSITE`
    incluido) y desde una carpeta neutra. `None` si no importa; el detalle es el error. Lo usan `doctor`
    `hook_import_target` y el instalador: con `onFailure: "block"`, un hook que no importa deja al agente sin
    herramientas."""
    import tempfile

    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    with tempfile.TemporaryDirectory(prefix="hook_import_") as neutral:
        try:
            proc = subprocess.run(
                [python, "-X", "utf8", "-P", "-c", HOOK_IMPORT_PROBE], capture_output=True, text=True,
                encoding="utf-8", errors="replace", env=env, cwd=neutral, timeout=HOOK_IMPORT_TIMEOUT_S, check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return None, f"{type(exc).__name__}: {exc}"[:300]
    out = (proc.stdout or "").strip().splitlines()
    if proc.returncode != 0 or not out:
        return None, " ".join((proc.stderr or "").strip().splitlines()[-1:])[:300] or f"rc={proc.returncode}"
    if out[-1] == "None":  # paquete de espacio de nombres: una carpeta `harness/` sin `__init__.py`
        return None, "it imports a `harness` without __init__.py (a namespace package)"
    return Path(out[-1]).resolve().parents[1], out[-1]


HOOK_DRY_RUN_SESSION = "harness-install-dry-run"


def read_claude_version() -> str | None:
    """`claude --version` con timeout de 10 s; None si `claude` no está en el PATH o no responde."""
    exe = shutil.which("claude")
    if exe is None:
        return None
    try:
        proc = subprocess.run(
            [exe, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=10, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    out = (proc.stdout or "").strip()
    return out or None


def hook_dry_run(command: str, *, compiled_dir: Path | None = None,
                 env: dict[str, str] | None = None) -> tuple[bool, str]:
    """`(ok, detalle)` de un ensayo en seco de la orden `PreToolUse` desplegada (C5), antes de escribirla en
    `settings.json`: la orden tal cual la lanzará Claude Code, desde una carpeta temporal neutra, sin `PYTHONPATH`
    y con un `Read` benigno de un fichero temporal por stdin. Exige salida 0 y que no niegue: una negativa ante esa
    lectura solo sale de un error interno del hook (`hook_internal_error`, el paquete que no importa). Una config
    rota (`broken_config`) deja pasar las lecturas en silencio; `install` ya la rechaza en su paso `config`.

    El hook escribe registros en su `state_root`: aquí es temporal (con una copia de `compiled_dir`, lo compilado sin
    capa) y se borra, así el ensayo no deja nada ni cambia ningún mtime. `env` (pruebas) sustituye al entorno
    real, que se usa sin `PYTHONPATH`."""
    import shlex
    import tempfile

    base = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"} if env is None else dict(env)
    with tempfile.TemporaryDirectory(prefix="hook_dry_run_") as tmp_s:
        tmp = Path(tmp_s)
        neutral = tmp / "cwd"
        neutral.mkdir()
        probe = neutral / "dry_run.txt"
        probe.write_text("harness install dry run\n", encoding="utf-8")
        if compiled_dir is not None and Path(compiled_dir).is_dir():
            shutil.copytree(compiled_dir, tmp / "state" / "compiled")
        base.update(HARNESS_STATE_ROOT=str(tmp / "state"), HARNESS_STATE_DIR=str(tmp / "state"),
                    HARNESS_MEMORY_ROOT=str(tmp / "memory"), HARNESS_DATA_ROOT=str(tmp / "data"),
                    LOCALAPPDATA=str(tmp / "localappdata"))
        payload = {"tool_name": "Read", "tool_input": {"file_path": str(probe)}, "cwd": str(neutral),
                   "session_id": HOOK_DRY_RUN_SESSION, "hook_event_name": "PreToolUse"}
        args: Any = command if os.name == "nt" else shlex.split(command)
        try:
            proc = subprocess.run(args, input=json.dumps(payload), capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", env=base, cwd=neutral, timeout=HOOK_IMPORT_TIMEOUT_S, check=False)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            return False, f"{type(exc).__name__}: {exc}"[:300]
    out = (proc.stdout or "").strip()
    err_lines = (proc.stderr or "").strip().splitlines()
    why = (err_lines[-1] if err_lines else out)[:300]
    if proc.returncode != 0:
        return False, f"exit {proc.returncode}: {why or 'no output'}"
    if '"deny"' in out or any(_BLOCKED_RE.search(ln) for ln in err_lines):
        return False, f"denied a benign Read: {why}"
    return True, "allows a benign Read"


def deploy_code_root(code_root: Path) -> Path:
    """Raíz que va en `{code_root}`: el checkout principal aunque se despliegue desde un worktree (los hooks
    desplegados no deben apuntar a una copia que se borra). Sin git, el propio `code_root`.

    Solo se usa el padre del common-dir si es un árbol de trabajo cuyo `.git` es ese common-dir. Con un repo bare o
    `--separate-git-dir` no lo es: entonces el `code_root` del propio paquete, sin adivinar."""
    from harness.execution.paths import code_root_of_package

    root = Path(code_root)
    if not (root / ".git").is_file():
        return root
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return root
    if not out:
        return root
    common = Path(out)
    main_git = common.parent / ".git"
    try:
        is_worktree_root = main_git.is_dir() and main_git.resolve() == common.resolve()
    except OSError:
        is_worktree_root = False
    return common.parent if is_worktree_root else code_root_of_package()


def rendered_key(code_root: Path) -> str:
    """Subcarpeta de `<state_root>/rendered/` de un checkout: `sha256(code_root)[:12]`, así dos checkouts que
    comparten `state_root` no se pisan las plantillas rellenadas."""
    norm = os.path.normcase(str(Path(code_root).resolve()))
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]


def _link_target(path: Path) -> Path:
    """El fichero al que lleva `path` si es un enlace (aunque cuelgue); si no, `path` tal cual."""
    return Path(os.path.realpath(path)) if os.path.islink(path) else Path(path)


def write_atomic(path: Path, data: bytes, *, new_mode: int | None = None) -> None:
    """Escribe `data` en un temporal hermano y lo mueve con `os.replace`: nadie lee un fichero a medias.

    Si `path` es un enlace se escribe su destino: `os.replace` sobre el enlace lo cambiaría por un fichero normal. En
    POSIX el resultado conserva el modo del fichero que había; `new_mode` es el de uno nuevo (sin él, el de `umask`), y
    el temporal nace cerrado para que el contenido no se vea ni un momento."""
    path = _link_target(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = None
    if os.name != "nt":  # en Windows manda la ACL de la carpeta
        try:
            mode = stat.S_IMODE(os.stat(path).st_mode)
        except FileNotFoundError:
            mode = new_mode
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(tmp, flags, 0o666 if mode is None else 0o600), "wb") as fh:
            fh.write(data)
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def remove_file(path: Path) -> None:
    """Borra el fichero, o el destino si es un enlace: el enlace es del usuario y se queda."""
    _link_target(path).unlink(missing_ok=True)


def is_template(source: Path, entry: dict | None = None) -> bool:
    """Regla de C9: es plantilla un `.json` de adaptadores (salvo `manifest.json`) o una entrada del manifiesto
    con `"template": true`; `"template": false` en la entrada gana a la regla de los `.json`. Un `.md` sin la
    marca se copia tal cual aunque lleve llaves."""
    if entry is not None and isinstance(entry.get("template"), bool):
        return entry["template"]
    return source.suffix.lower() == ".json" and source.name != "manifest.json"


def template_files(adapters_dir: Path) -> list[Path]:
    """Plantillas de un directorio de adaptadores: los `*.json` de primer nivel (salvo los que su entrada marca
    `"template": false`) y las entradas marcadas."""
    base = Path(adapters_dir)
    by_source = {os.path.normcase(str((base / str(i["source"])).resolve())): i for i in _manifest_items(base)}
    out = [p for p in sorted(base.glob("*.json")) if is_template(p, by_source.get(os.path.normcase(str(p.resolve()))))]
    for item in _manifest_items(base):
        src = base / str(item["source"])
        if is_template(src, item) and src not in out:
            out.append(src)
    return out


def render_file(path: Path, values: dict[str, str]) -> bytes:
    """Plantilla rellenada. `.json`: sobre el JSON ya parseado (claves y valores, sin escapar) y volcado con
    sangría 2; lo demás, reemplazo de texto conservando los bytes."""
    from harness.tools.settings_patch import render

    path = Path(path)
    text = path.read_bytes().decode("utf-8-sig")
    if path.suffix.lower() == ".json":
        try:
            parsed = json.loads(text)
        except ValueError as exc:
            raise DeployError(f"{path}: not valid JSON: {exc}") from exc
        rendered = render(parsed, strict=True, where=str(path), **values)
        return (json.dumps(rendered, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    return render_str(text, values, strict=True, where=str(path)).encode("utf-8")


def _check_entries(raw: Any, where: str) -> list[dict]:
    """Entradas de manifiesto con su forma comprobada: lista de objetos con `source` y `destination_rel_home`
    (texto no vacío) y, si están, `name`/`runtime` de texto y `template` booleano. Si no, `DeployError` con dónde."""
    if not isinstance(raw, list):
        raise DeployError(f"{where}: expected a list of entries, not {type(raw).__name__}")
    out: list[dict] = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise DeployError(f"{where}: entry {i}: expected an object, not {type(item).__name__}")
        label = f"{where}: entry {i} ({item.get('name') or item.get('source') or '?'})"
        for key in _ENTRY_REQUIRED:
            if key not in item:
                raise DeployError(f"{label}: {key!r} is missing")
        for key, typ in _ENTRY_TYPES.items():
            if key in item and not isinstance(item[key], typ):
                raise DeployError(f"{label}: {key!r} must be {typ.__name__}, not {type(item[key]).__name__}")
        for key in _ENTRY_REQUIRED:
            if not item[key].strip():
                raise DeployError(f"{label}: {key!r} is empty")
        out.append(dict(item))
    return out


def _manifest_items(adapters_dir: Path) -> list[dict]:
    manifest_path = Path(adapters_dir) / "manifest.json"
    if not manifest_path.is_file():
        return []
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        raise DeployError(f"{manifest_path}: not valid JSON: {exc}") from exc
    return _check_entries(raw, str(manifest_path))


def _driver_specs(drivers_dir: Path) -> dict[str, Any]:
    try:
        return load_driver_specs(Path(drivers_dir))
    except (ValueError, KeyError, TypeError) as exc:
        raise DeployError(f"drivers in {drivers_dir}: {type(exc).__name__}: {exc}") from exc


def runtime_markers(drivers_dir: Path) -> dict[str, str]:
    """`driver_id` -> su señal de instalación (`install_marker`, relativa al home); "" = sin señal (se da por
    instalado). Antigravity: `.gemini/antigravity`, su carpeta de datos, que Gemini CLI no crea."""
    return {d: str(getattr(s, "install_marker", "") or "") for d, s in _driver_specs(drivers_dir).items()}


def runtime_installed(home: Path, marker: str) -> bool:
    """Un runtime está instalado en `home` si no declara señal o si su señal existe."""
    return not marker or (Path(home) / marker).exists()


def _core_items(adapters_dir: Path, drivers_dir: Path | None) -> list[dict]:
    """Manifiesto del núcleo más los `instruction_targets` de los drivers, cada uno con `runtime` = su driver."""
    items = _manifest_items(adapters_dir)
    d_dir = Path(drivers_dir) if drivers_dir is not None else (Path(adapters_dir) / "drivers")
    for spec in _driver_specs(d_dir).values():
        for item in _check_entries(list(spec.instruction_targets), f"driver {spec.driver_id} ({d_dir})"):
            item.setdefault("runtime", spec.driver_id)
            items.append(item)
    return items


def _render_dest(rel: str, namespace: str | None) -> str:
    """`destination_rel_home` solo admite `{namespace}`."""
    if "{" not in rel:
        return rel
    ns = namespace if namespace is not None else _config_namespace()
    return render_str(rel, {"namespace": ns}, strict=True, where=f"destination_rel_home {rel!r}")


def _entry_name(item: dict) -> str:
    return str(item.get("name") or item["source"])


def _load_entries(
    base_dir: Path,
    home: Path,
    items: list[dict],
    *,
    agents_md: Path | None,
    namespace: str | None,
    markers: dict[str, str] | None = None,
    strict_runtime: bool = False,
) -> list[tuple[AdapterTarget, dict]]:
    seen_dests: set[Path] = set()
    out: list[tuple[AdapterTarget, dict]] = []
    markers = markers or {}
    for item in items:
        dest = (Path(home) / _render_dest(str(item["destination_rel_home"]), namespace)).resolve()
        if dest in seen_dests:
            continue
        seen_dests.add(dest)
        source_rel = str(item["source"])
        source = Path(agents_md) if agents_md is not None and source_rel == AGENTS_MD_SOURCE else Path(base_dir) / source_rel
        runtime = str(item.get("runtime") or "")
        if strict_runtime and runtime and runtime not in markers:
            raise DeployError(f"entry {_entry_name(item)!r}: unknown runtime {runtime!r} (use a driver_id: "
                              f"{', '.join(sorted(markers)) or 'none'})")
        installed = runtime_installed(home, markers.get(runtime, "")) if runtime else True
        out.append((AdapterTarget(name=_entry_name(item), source=source, destination=dest, runtime=runtime,
                                  runtime_installed=installed), item))
    return out


def load_deploy_targets(
    adapters_dir: Path,
    home: Path,
    *,
    drivers_dir: Path | None = None,
    agents_md: Path | None = None,
    namespace: str | None = None,
) -> list[AdapterTarget]:
    """Fusiona el `manifest.json` del directorio de adaptadores y los `instruction_targets` de los drivers,
    deduplicando por destino.

    `agents_md` (C9): toda entrada cuyo `source` sea `AGENTS.md` toma como fuente el `AGENTS.md` compilado
    (`HarnessPaths.agents_md_out()`), que ya no vive en el árbol de adaptadores. `{namespace}` en
    `destination_rel_home` se rellena con `namespace` o, si falta, con el `[deploy] namespace` de la config.
    Las fuentes son las de disco, sin rellenar: la unión con plantillas es `resolve_deploy_targets`."""
    base_dir = Path(adapters_dir)
    d_dir = Path(drivers_dir) if drivers_dir is not None else base_dir / "drivers"
    items = _core_items(base_dir, d_dir)
    markers = runtime_markers(d_dir)
    return [t for t, _ in _load_entries(base_dir, home, items, agents_md=agents_md, namespace=namespace,
                                        markers=markers)]


def _norm_dest(rel: str) -> str:
    """Ruta relativa comparable: barras `/`, sin `./` ni barras sobrantes y en minúsculas."""
    return posixpath.normpath(rel.replace("\\", "/").strip("/")).lower()


def overlay_shadow_problems(
    core_dir: Path,
    overlay_dir: Path | None,
    *,
    namespace: str,
    drivers_dir: Path | None = None,
) -> list[str]:
    """Problemas de la capa frente al núcleo (C9), sin desplegar: una entrada `AGENTS.md` en la capa, o un
    `name`, `source` o `destination_rel_home` de la capa que ya está en el núcleo (manifiesto más drivers).
    Lista vacía si no hay capa o no hay problemas. La usa `deploy` y la usará `doctor` (`overlay_no_shadow`)."""
    if overlay_dir is None:
        return []
    core = _core_items(Path(core_dir), drivers_dir)
    names = {_norm_dest(_entry_name(i)) for i in core}
    sources = {_norm_dest(str(i["source"])) for i in core}
    dests = {_norm_dest(_render_dest(str(i["destination_rel_home"]), namespace)) for i in core}
    agents_key = _norm_dest(AGENTS_MD_SOURCE)
    problems: list[str] = []
    for item in _manifest_items(Path(overlay_dir)):
        name, src = _entry_name(item), str(item["source"])
        if agents_key in (_norm_dest(name), _norm_dest(src)):
            problems.append(f"the overlay cannot declare {AGENTS_MD_SOURCE} (entry {name!r}): the compiled policy provides it")
            continue
        dest = _render_dest(str(item["destination_rel_home"]), namespace)
        if _norm_dest(name) in names:
            problems.append(f"overlay: name {name!r} is already in the core")
        if _norm_dest(src) in sources:
            problems.append(f"overlay: source {src!r} is already in the core")
        if _norm_dest(dest) in dests:
            problems.append(f"overlay: destination_rel_home {dest!r} is already in the core")
    return problems


def resolve_deploy_targets(
    core_dir: Path,
    home: Path,
    *,
    values: dict[str, str],
    rendered_dir: Path,
    overlay_dir: Path | None = None,
    agents_md: Path | None = None,
    drivers_dir: Path | None = None,
) -> list[AdapterTarget]:
    """Unión núcleo + capa (C9) con las plantillas rellenadas en `rendered_dir`, que pasan a ser la fuente.

    Todo se valida y se rellena en memoria antes de escribir: ante sombra, `AGENTS.md` en la capa, un manifiesto
    mal escrito o un marcador desconocido en *cualquier* plantilla de los dos directorios (también las que no se
    despliegan) lanza `DeployError` sin haber escrito nada. Cada fichero rellenado se escribe de forma atómica."""
    namespace = values["namespace"]
    d_dir = Path(drivers_dir) if drivers_dir is not None else Path(core_dir) / "drivers"
    problems = overlay_shadow_problems(core_dir, overlay_dir, namespace=namespace, drivers_dir=d_dir)
    if problems:
        raise DeployError("; ".join(problems))
    markers = runtime_markers(d_dir)
    layers: list[tuple[str, Path, list[tuple[AdapterTarget, dict]]]] = [
        ("core", Path(core_dir), _load_entries(Path(core_dir), home, _core_items(Path(core_dir), d_dir),
                                               agents_md=agents_md, namespace=namespace, markers=markers,
                                               strict_runtime=True)),
    ]
    if overlay_dir is not None:
        layers.append(("overlay", Path(overlay_dir), _load_entries(Path(overlay_dir), home,
                                                                   _manifest_items(Path(overlay_dir)), agents_md=None,
                                                                   namespace=namespace, markers=markers,
                                                                   strict_runtime=True)))
    rendered: dict[Path, bytes] = {}
    for _layer, base, _entries in layers:
        for tpl in template_files(base):
            rendered[tpl] = render_file(tpl, values)
    pending: list[tuple[AdapterTarget, Path | None, bytes]] = []
    for layer, base, entries in layers:
        for target, item in entries:
            is_agents = agents_md is not None and target.source == Path(agents_md)
            if is_agents or not target.source.is_file() or not is_template(target.source, item):
                pending.append((target, None, b""))
                continue
            out = Path(rendered_dir) / layer / target.source.relative_to(base)
            data = rendered.get(target.source)
            pending.append((target, out, data if data is not None else render_file(target.source, values)))
    targets: list[AdapterTarget] = []
    for target, out, data in pending:
        if out is None:
            targets.append(target)
            continue
        if not out.is_file() or out.read_bytes() != data:
            write_atomic(out, data)
        targets.append(replace(target, source=out))
    return targets


def deploy_targets_for(
    paths: Any,
    home: Path,
    *,
    rendered_dir: Path | None = None,
    python: str | None = None,
) -> list[AdapterTarget]:
    """`resolve_deploy_targets` con lo que da `HarnessPaths`: núcleo `adapter_dirs()[0]`, capa si existe,
    `agents_md_out()`, `[deploy] namespace` de la capa y las plantillas en `<state_root>/rendered/<rendered_key>/`."""
    dirs = paths.adapter_dirs()
    values = template_values(
        home=Path(home),
        namespace=deploy_namespace(paths.overlay_root),
        python=python or sys.executable,
        code_root=deploy_code_root(paths.code_root),
    )
    return resolve_deploy_targets(
        dirs[0],
        home,
        values=values,
        rendered_dir=rendered_dir if rendered_dir is not None else paths.state_root / "rendered" / rendered_key(paths.code_root),
        overlay_dir=dirs[1] if len(dirs) > 1 else None,
        agents_md=paths.agents_md_out(),
        drivers_dir=dirs[0] / "drivers",
    )


# --- Skills: canon del repo (`skills/`) -> `~/.claude/skills/<nombre>/` --------------------------------------

SkillState = Literal["in_sync", "drifted", "missing", "stub_skipped", "missing_source"]
RetireState = Literal["retire", "already_absent", "blocked"]


@dataclass(frozen=True)
class SkillStatus:
    """Estado de una skill canónica frente a su copia instalada."""

    name: str
    state: SkillState
    detail: str = ""


ADDITIONS_DIR = "additions"  # <capa>/skills/additions/<skill del núcleo>/


@dataclass(frozen=True)
class SkillPlan:
    """Qué skills se despliegan, cuáles son stubs sin instalar y cuáles se retiran.

    `canon`: carpeta canónica de las skills que no viven en la del núcleo (las de la capa).
    `additions`: skill del núcleo -> carpeta de la capa con ficheros que se instalan junto a los suyos."""

    names: tuple[str, ...]
    stubs: frozenset[str]
    retire: tuple[str, ...]
    retire_blocked: dict[str, str]
    canon: dict[str, Path] = field(default_factory=dict)
    keep_core: tuple[tuple[str, tuple[str, ...]], ...] = ()  # (nombre, perfiles) del núcleo, sin filtrar (C12)
    additions: dict[str, Path] = field(default_factory=dict)


def _core_marks(raw: dict, path: Path) -> list[tuple[str, tuple[str, ...]]]:
    """`keep_core` del núcleo como `[(nombre, perfiles)]`: cada entrada es `{name, profiles}` con
    `["general", "projects"]` o `["projects"]` (C12). Un grupo de `consolidate_groups` también es skill del núcleo y
    necesita su entrada marcada en `keep_core`. Sin marca, `DeployError` con el nombre de la skill."""
    from harness.execution.config import VALID_PROFILES

    marks: list[tuple[str, tuple[str, ...]]] = []
    for entry in raw.get("keep_core", []):
        name = entry.get("name") if isinstance(entry, dict) else entry
        profiles = entry.get("profiles") if isinstance(entry, dict) else None
        ok = (isinstance(profiles, list) and bool(profiles) and "projects" in profiles
              and all(isinstance(x, str) and x in VALID_PROFILES for x in profiles))
        if not isinstance(name, str) or not name.strip() or not ok:
            raise DeployError(f"{path}: core skill {name!r} does not say its profiles (expected "
                              f'{{"name", "profiles"}} with {list(VALID_PROFILES)} or ["projects"])')
        marks.append((name, tuple(profiles)))
    marked = {n for n, _ in marks}
    for group in raw.get("consolidate_groups", {}):
        if str(group) not in marked:
            raise DeployError(f"{path}: core group {group!r} does not say its profiles: add it to keep_core with them")
    return marks


def _layer_names(raw: dict, path: Path) -> list[str]:
    """`keep_core` de la capa: nombres (o `{name}`); la capa no marca perfiles (C12), así que `profiles` es error."""
    out: list[str] = []
    for entry in raw.get("keep_core", []):
        if isinstance(entry, dict):
            if "profiles" in entry:
                raise DeployError(f"{path}: overlay skill {entry.get('name')!r} has profiles: the skills of an overlay "
                                  "work in every profile, so remove them")
            entry = entry.get("name")
        if not isinstance(entry, str) or not entry.strip():
            raise DeployError(f"{path}: a keep_core entry without a name: {entry!r}")
        out.append(entry)
    return out


def _skill_manifest(skills_dir: Path, *, core: bool = False) -> tuple[list[str], dict, list]:
    path = Path(skills_dir) / "manifest.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        raise DeployError(f"{path}: not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise DeployError(f"{path}: expected an object, not {type(raw).__name__}")
    for key in ("keep_core", "stub_skills", "retire_from_skills_dir"):
        if not isinstance(raw.get(key, []), list):
            raise DeployError(f"{path}: {key!r} must be a list")
    for key in ("consolidate_groups", "retire_blocked"):
        if not isinstance(raw.get(key, {}), dict):
            raise DeployError(f"{path}: {key!r} must be an object")
    marks = _core_marks(raw, path) if core else []
    listed = [n for n, _ in marks] if core else _layer_names(raw, path)
    names: list[str] = []
    for name in [*listed, *raw.get("consolidate_groups", {}).keys()]:
        if str(name) not in names:
            names.append(str(name))
    return names, raw, marks


def load_skill_plan(skills_dir: Path, overlay_skills_dir: Path | None = None, *,
                    profile: str | None = None) -> SkillPlan:
    """Lee `skills/manifest.json`: `keep_core` + claves de `consolidate_groups` son las skills a desplegar.

    En el núcleo `keep_core` es una lista de `{name, profiles}` (C12) y el plan la devuelve en `keep_core`; con
    `profile`, `names` lleva solo las del núcleo de ese perfil. Las de la capa no llevan perfil y entran siempre.

    `stub_skills`: canónicas sin contenido completo (no se instalan). `retire_from_skills_dir`: se mueven al
    respaldo. `retire_blocked` (nombre -> motivo): se excluyen del retiro y el motivo queda a la vista.
    `overlay_skills_dir`: el `manifest.json` de la capa, mismo esquema, se une al del núcleo; un nombre que ya
    está en el núcleo es `DeployError`, y también que su `retire_from_skills_dir` o sus `stub_skills` nombren una
    skill del núcleo (la capa no retira ni vacía lo del núcleo). Sus skills se toman de esa carpeta.

    `<capa>/skills/additions/<skill del núcleo>/`: ficheros de la capa que se instalan dentro de esa skill (sus
    proyectos, sus rutas), sin copiarla entera. Nombrar una skill que no es del núcleo o pisar uno de sus ficheros es
    `DeployError`: la capa añade, nunca reemplaza. Si la skill no entra en el perfil, su añadido tampoco."""
    all_core, raw, marks = _skill_manifest(skills_dir, core=True)
    in_profile = {n for n, profs in marks if profile is None or profile in profs}
    names = [n for n in all_core if n in in_profile]
    layers = [raw]
    canon: dict[str, Path] = {}
    additions: dict[str, Path] = {}
    if overlay_skills_dir is not None:
        ov_names, ov_raw, _ = _skill_manifest(overlay_skills_dir)
        repeated = [n for n in ov_names if n in all_core]
        if repeated:
            raise DeployError(f"overlay skills that are already in the core: {', '.join(repeated)}")
        for key in ("retire_from_skills_dir", "stub_skills"):
            touched = [str(n) for n in ov_raw.get(key, []) if str(n) in all_core]
            if touched:
                raise DeployError(f"{Path(overlay_skills_dir) / 'manifest.json'}: {key} names core skills: "
                                  f"{', '.join(touched)}")
        additions = _skill_additions(Path(skills_dir), Path(overlay_skills_dir), all_core, ov_names)
        names.extend(ov_names)
        canon = {n: Path(overlay_skills_dir) for n in ov_names}
        layers.append(ov_raw)
    blocked = {str(k): str(v) for layer in layers for k, v in layer.get("retire_blocked", {}).items()}
    retire = tuple(
        str(n) for layer in layers for n in layer.get("retire_from_skills_dir", []) if str(n) not in blocked
    )
    return SkillPlan(
        names=tuple(names),
        stubs=frozenset(str(n) for layer in layers for n in layer.get("stub_skills", [])),
        retire=retire,
        retire_blocked=blocked,
        canon=canon,
        keep_core=tuple(marks),
        additions={n: d for n, d in additions.items() if n in names},
    )


def _skill_additions(core_dir: Path, overlay_dir: Path, core_names: list[str], overlay_names: list[str]
                     ) -> dict[str, Path]:
    root = overlay_dir / ADDITIONS_DIR
    if ADDITIONS_DIR in overlay_names:
        raise DeployError(f"{overlay_dir / 'manifest.json'}: {ADDITIONS_DIR!r} is reserved for additions to core skills")
    if not root.is_dir():
        return {}
    out: dict[str, Path] = {}
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        if folder.name not in core_names:
            raise DeployError(f"{folder}: {folder.name!r} is not a skill of the core, so there is nothing to add to")
        clash = sorted(set(_tree(folder)) & set(_tree(core_dir / folder.name)))
        if clash:
            raise DeployError(f"{folder}: an addition cannot replace a file of the core skill: "
                              + ", ".join(f"{folder.name}/{rel}" for rel in clash))
        out[folder.name] = folder
    return out


def skill_files(name: str, canon_dir: Path, plan: SkillPlan) -> dict[str, Path]:
    """Ruta relativa -> fichero de origen de todo lo que se instala en la skill `name`: los suyos y su añadido."""
    roots = [Path(plan.canon.get(name, canon_dir)) / name] + ([plan.additions[name]] if name in plan.additions else [])
    return {rel: root / rel for root in roots for rel in _tree(root)}


def _tree(root: Path) -> dict[str, bytes]:
    """Ficheros de una carpeta (ruta relativa -> bytes con fin de línea normalizado a LF)."""
    return {
        p.relative_to(root).as_posix(): p.read_bytes().replace(b"\r\n", b"\n")
        for p in sorted(root.rglob("*"))
        if p.is_file() and "__pycache__" not in p.parts
    }


def check_skills(canon_dir: Path, dest_dir: Path, plan: SkillPlan) -> list[SkillStatus]:
    """Compara cada skill canónica con la instalada sin escribir. Los ficheros extra instalados no cuentan."""
    out: list[SkillStatus] = []
    for name in plan.names:
        src = Path(plan.canon.get(name, canon_dir)) / name
        dst = Path(dest_dir) / name
        if not (src / "SKILL.md").is_file():
            out.append(SkillStatus(name, "missing_source", "its SKILL.md is missing in the source"))
            continue
        if name in plan.stubs:
            out.append(SkillStatus(name, "stub_skipped", "its source is a stub: not installed"))
            continue
        if not dst.is_dir():
            out.append(SkillStatus(name, "missing"))
            continue
        have = _tree(dst)
        bad = sorted(rel for rel, f in skill_files(name, canon_dir, plan).items()
                     if have.get(rel) != f.read_bytes().replace(b"\r\n", b"\n"))
        out.append(SkillStatus(name, "drifted" if bad else "in_sync", ", ".join(bad)))
    return out


def deploy_skills(canon_dir: Path, dest_dir: Path, plan: SkillPlan, *, backup_dir: Path) -> list[SkillStatus]:
    """Copia canon -> instalado donde hay `drifted`/`missing`; respalda la carpeta instalada antes de pisarla."""
    todo = [s for s in check_skills(canon_dir, dest_dir, plan) if s.state in ("drifted", "missing")]
    for st in todo:
        dst = Path(dest_dir) / st.name
        if dst.is_dir():
            shutil.copytree(dst, Path(backup_dir) / "overwritten" / st.name)
        for rel, source in skill_files(st.name, canon_dir, plan).items():
            target = dst / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
    return check_skills(canon_dir, dest_dir, plan)


def check_retire(dest_dir: Path, plan: SkillPlan) -> list[tuple[str, RetireState, str]]:
    """Qué retiraría `retire_skills`, sin mover nada."""
    rows: list[tuple[str, RetireState, str]] = []
    for name in plan.retire:
        rows.append((name, "retire" if (Path(dest_dir) / name).is_dir() else "already_absent", ""))
    for name, why in plan.retire_blocked.items():
        rows.append((name, "blocked", why))
    return rows


def retire_skills(dest_dir: Path, plan: SkillPlan, *, backup_dir: Path) -> list[tuple[str, RetireState, str]]:
    """Mueve (nunca borra) las skills retiradas a `<backup_dir>/retired/<nombre>`."""
    rows = check_retire(dest_dir, plan)
    for name, state, _ in rows:
        if state == "retire":
            target = Path(backup_dir) / "retired" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(Path(dest_dir) / name), str(target))
    return rows
