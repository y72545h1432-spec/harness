"""A3 / B2: registro de decisiones por guarda (una línea por guarda y evento), sin texto de mensajes.

Cada línea lleva `decision_id` estable, `guard_id`, `decision` en {allow, warn, deny, error_closed}, `session_id`,
`tool_name`, hora, `policy_hash` del compilado y dos huellas (`input_hash` del `tool_input` y `target_hash` del objetivo
normalizado). Nunca guarda el prompt, la razón de la guarda ni los argumentos: un secreto en `tool_input` no llega al
registro. Escribir es de mejor esfuerzo: si falla, deja un aviso en `guard_decisions.errors` y la decisión de la guarda
no cambia (este código corre en el hook vivo).
"""

from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from harness.governance.registry import ERROR_REASON_PREFIX
from harness.tools.events import DecisionKind

SCHEMA = 1
DECISIONS = ("allow", "warn", "ask", "deny", "error_closed")
_TARGET_KEYS = ("command", "file_path", "path", "notebook_path", "url", "pattern", "query", "prompt_path")
_policy_cache: dict[str, tuple[int, str]] = {}


def decisions_path(state_root: Path) -> Path:
    return Path(state_root) / "logs" / "guard_decisions.jsonl"


def errors_path(state_root: Path) -> Path:
    return Path(state_root) / "logs" / "guard_decisions.errors"


def _sha(text: str, n: int = 16) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="surrogatepass")).hexdigest()[:n]


def input_hash(tool_input: dict[str, Any]) -> str:
    """Huella del `tool_input` completo (nunca el contenido). Vacío sin entrada."""
    if not tool_input:
        return ""
    try:
        return _sha(json.dumps(tool_input, sort_keys=True, ensure_ascii=False, default=str))
    except Exception:  # noqa: BLE001
        return _sha(repr(tool_input))


def normalize_target(tool_input: dict[str, Any]) -> str:
    """Objetivo de la acción en forma comparable: minúsculas, barras `/`, espacios colapsados."""
    for key in _TARGET_KEYS:
        val = tool_input.get(key)
        if isinstance(val, str) and val.strip():
            return " ".join(val.replace("\\", "/").lower().split())
    return ""


def target_hash(tool_input: dict[str, Any]) -> str:
    tgt = normalize_target(tool_input)
    return _sha(tgt) if tgt else ""


def policy_hash(compiled_dir: Path | None) -> str:
    """Hash del `manifest.json` del compilado (cacheado por mtime; vacío si no hay compilado)."""
    if compiled_dir is None:
        return ""
    manifest = Path(compiled_dir) / "manifest.json"
    try:
        mtime = manifest.stat().st_mtime_ns
        cached = _policy_cache.get(str(manifest))
        if cached and cached[0] == mtime:
            return cached[1]
        h = hashlib.sha256(manifest.read_bytes()).hexdigest()[:16]
        _policy_cache[str(manifest)] = (mtime, h)
        return h
    except OSError:
        return ""


def _decision_label(decision: DecisionKind, reason: str) -> tuple[str, bool]:
    is_error = bool(reason) and reason.startswith(ERROR_REASON_PREFIX)
    if is_error and decision is DecisionKind.DENY:
        return "error_closed", True
    return decision.value, is_error


def _chars(value: Any) -> int:
    try:
        return len(value) if isinstance(value, str) else len(json.dumps(value, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        return 0


def _measure_fields(event: Any, tool_input: dict[str, Any]) -> dict[str, Any]:
    """Campos para medir velocidad y tokens sin guardar texto (4 dic, «registro de todo»): `tool_use_id` empareja
    PreToolUse y PostToolUse (duración de la herramienta), `agent_id`/`agent_type` separan subagentes, y los
    tamaños en caracteres de la entrada y de la salida dicen qué herramientas llenan el contexto."""
    raw = event.raw if isinstance(getattr(event, "raw", None), dict) else {}
    out: dict[str, Any] = {}
    for key in ("tool_use_id", "agent_id", "agent_type"):
        val = raw.get(key)
        if isinstance(val, str) and val:
            out[key] = val[:120]
    if tool_input:
        out["input_chars"] = _chars(tool_input)
    if "tool_response" in raw:
        out["output_chars"] = _chars(raw["tool_response"])
    return out


def build_rows(
    event: Any,
    report: Any,
    *,
    policy: str = "",
    event_name: str = "",
    shadow: bool = False,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """Una fila por decisión de guarda del `report`. Sin texto: ni prompt, ni razón, ni argumentos."""
    t = time.time() if now is None else now
    ts = datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="milliseconds")
    ti = event.tool_input if isinstance(event.tool_input, dict) else {}
    ihash, thash = input_hash(ti), target_hash(ti)
    ev_type = getattr(event.event_type, "value", str(event.event_type))
    t_ns = time.time_ns() if now is None else int(t * 1e9)
    extra = _measure_fields(event, ti)
    rows: list[dict[str, Any]] = []
    for d in report.decisions:
        label, is_error = _decision_label(d.decision, d.reason or "")
        did = _sha(f"{event.session_id}|{ev_type}|{event.tool_name}|{d.guard_id}|{ihash}|{t_ns}")
        row: dict[str, Any] = {
            "v": SCHEMA,
            "decision_id": did,
            "ts": ts,
            "t": round(t, 3),
            "session_id": event.session_id,
            "event": ev_type,
            "event_name": event_name,
            "tool_name": event.tool_name,
            "guard_id": d.guard_id,
            "decision": label,
            "policy_hash": policy,
            "input_hash": ihash,
            "target_hash": thash,
            "ms": round(float(d.duration_ms), 3),
            **extra,
        }
        if shadow:
            row["shadow"] = True
        if is_error:
            row["error"] = True
        rows.append(row)
    return rows


def write_rows(state_root: Path, rows: list[dict[str, Any]]) -> None:
    """Anexa todas las filas en una sola escritura. Nunca lanza."""
    if not rows:
        return
    try:
        path = decisions_path(state_root)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in rows)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(payload)
    except Exception as exc:  # noqa: BLE001
        try:
            with errors_path(state_root).open("a", encoding="utf-8") as fh:
                fh.write(f"{datetime.now(timezone.utc).isoformat()} {type(exc).__name__}\n")
        except Exception:  # noqa: BLE001
            pass


def make_sink(state_root: Path, compiled_dir: Path | None):
    """`decision_sink` del puente: registra las decisiones de cada evento evaluado."""

    def sink(event: Any, report: Any, meta: dict[str, Any]) -> None:
        write_rows(
            state_root,
            build_rows(
                event,
                report,
                policy=policy_hash(compiled_dir),
                event_name=str(meta.get("event_name") or ""),
                shadow=bool(meta.get("shadow")),
            ),
        )

    return sink


def archive_dir_for(state_root: Path) -> Path | None:
    """Dónde `harness logs archive` deja las filas comprimidas (`<data_root>/logs-archive/guard_decisions`), solo
    para el `state_root` real; uno de prueba no ve el archivo de la máquina."""
    from harness.execution.paths import resolve_paths

    try:
        paths = resolve_paths()
    except Exception:  # noqa: BLE001
        return None
    if Path(state_root).resolve() != Path(paths.state_root).resolve():
        return None
    return Path(paths.data_root) / "logs-archive" / "guard_decisions"


def iter_raw_lines(state_root: Path, archive_dir: Path | None = None):
    """Todas las filas, archivadas (en orden) y vivas: archivar no puede esconder historia a quien la lee."""
    import gzip

    arch = archive_dir if archive_dir is not None else archive_dir_for(state_root)
    if arch is not None and Path(arch).is_dir():
        for gz in sorted(Path(arch).glob("*.jsonl.gz")):
            with gzip.open(gz, "rt", encoding="utf-8", errors="replace") as fh:
                yield from (line.rstrip("\n") for line in fh)
    path = decisions_path(state_root)
    if path.is_file():
        yield from path.read_text(encoding="utf-8", errors="replace").splitlines()


def read_rows(state_root: Path, archive_dir: Path | None = None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for raw in iter_raw_lines(state_root, archive_dir):
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("decision_id"):
            out.append(rec)
    return out
