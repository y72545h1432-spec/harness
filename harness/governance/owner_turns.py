"""G11 en sombra: captura de los turnos del dueño (`owner_turns.jsonl`) y cotejo de una frase suya (U22).

Nada aquí autoriza todavía: `confirm_guard` sigue denegando todo nonce. Solo se registra y se mide (SIM
`owner_turn_interactive`). Solo cuenta un turno de Claude Code con `turnOrigin == "human"`, sin compactación, sin
sidechain y con `entrypoint` interactivo; Antigravity nunca escribe aquí (su `lastUserInput` no trae esa señal)."""
from __future__ import annotations

import hashlib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from harness.context.continuity import redact_known_secrets

INTERACTIVE_ENTRYPOINTS = frozenset({"claude-desktop", "cli"})
TAIL_BYTES = 256 * 1024
RECONCILE_TAIL_BYTES = 4 * 1024 * 1024
MIN_QUOTE_CHARS = 8
_LOCK_WAIT_S = 0.3
_LOCK_STALE_S = 5.0


def owner_turns_path(state_root: Path) -> Path:
    return Path(state_root) / "owner" / "owner_turns.jsonl"


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="surrogatepass")).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _message_text(event: dict[str, Any]) -> str | None:
    """Texto de un mensaje de usuario; `None` si es un resultado de herramienta o no trae texto."""
    content = (event.get("message") or {}).get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if not isinstance(block, dict) or block.get("type") == "tool_result":
                return None
            if block.get("type") == "text" and isinstance(block.get("text"), str):
                parts.append(block["text"])
        return "\n".join(parts) if parts else None
    return None


def read_tail(path: Path, max_bytes: int = TAIL_BYTES) -> bytes:
    """Últimos `max_bytes` del fichero, sin leerlo entero; descarta la línea cortada del principio."""
    with Path(path).open("rb") as fh:
        size = fh.seek(0, os.SEEK_END)
        start = max(0, size - max_bytes)
        fh.seek(start)
        data = fh.read()
    if start > 0:
        nl = data.find(b"\n")
        data = data[nl + 1:] if nl >= 0 else b""
    return data


def iter_user_messages(data: bytes):
    """Mensajes de usuario con texto (dict del evento, texto) de un trozo de transcript, en orden."""
    for raw in data.split(b"\n"):
        if b'"type":"user"' not in raw and b'"type": "user"' not in raw:
            continue
        if b'"tool_result"' in raw:
            continue
        try:
            ev = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(ev, dict) or ev.get("type") != "user":
            continue
        text = _message_text(ev)
        if text is not None:
            yield ev, text


def judge_message(ev: dict[str, Any]) -> tuple[str, str]:
    """`(status, reason)` de un mensaje de usuario del transcript por sus campos."""
    if ev.get("isCompactSummary"):
        return "rejected", "compact_summary"
    if ev.get("isSidechain"):
        return "rejected", "sidechain"
    entry = str(ev.get("entrypoint") or "")
    if entry not in INTERACTIVE_ENTRYPOINTS:
        return "rejected", f"entrypoint:{entry or 'none'}"
    origin = ev.get("turnOrigin")
    if origin != "human":
        return "rejected", f"turn_origin:{origin or 'none'}"
    return "owner", "human_interactive"


def classify(prompt: str, transcript_path: str | Path | None, env_entrypoint: str = "",
             *, max_bytes: int = TAIL_BYTES, data: bytes | None = None) -> dict[str, Any]:
    """Clasifica el prompt de un `UserPromptSubmit`. Busca en la cola del transcript el último mensaje de usuario
    con ese texto; si no está (el hook puede correr antes de que se escriba), `pending` con el entorno anotado.
    Si el prompt viene del almacén y perdió un secreto, se compara con el mensaje pasado por el mismo redactor."""
    if data is None and transcript_path:
        try:
            data = read_tail(Path(transcript_path), max_bytes)
        except OSError:
            data = None
    found: dict[str, Any] | None = None
    if data:
        wanted = prompt.strip()
        redacted = "[REDACTED_" in wanted
        for ev, text in iter_user_messages(data):
            if text.strip() == wanted or (redacted and redact_known_secrets(text).strip() == wanted):
                found = ev
    if found is not None:
        status, reason = judge_message(found)
        return {"status": status, "reason": reason, "via": "transcript",
                "entrypoint": str(found.get("entrypoint") or ""), "turn_origin": found.get("turnOrigin")}
    env = (env_entrypoint or "").strip()
    if env and env not in INTERACTIVE_ENTRYPOINTS:
        return {"status": "rejected", "reason": f"env_entrypoint:{env}", "via": "env",
                "entrypoint": env, "turn_origin": None}
    return {"status": "pending", "reason": "not_in_transcript_yet", "via": "env",
            "entrypoint": env, "turn_origin": None}


def _last_line(path: Path) -> bytes:
    try:
        size = path.stat().st_size
    except OSError:
        return b""
    chunk = 65536
    while True:
        with path.open("rb") as fh:
            start = max(0, size - chunk)
            fh.seek(start)
            data = fh.read().rstrip(b"\r\n")
        nl = data.rfind(b"\n")
        if nl >= 0:
            return data[nl + 1:]
        if start == 0:
            return data
        chunk *= 4


def _acquire(lock: Path) -> bool:
    deadline = time.monotonic() + _LOCK_WAIT_S
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return True
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > _LOCK_STALE_S:
                    lock.unlink()
                    continue
            except OSError:
                pass
        except OSError:
            return False
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.005)


def append_line(path: Path, record: dict[str, Any]) -> dict[str, Any]:
    """Anexa una línea con `prev_hash` (sha256 de la línea anterior). Nunca reescribe lo previo."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_name(path.name + ".lock")
    locked = _acquire(lock)
    try:
        prev = _last_line(path)
        rec = {**record, "prev_hash": hashlib.sha256(prev).hexdigest() if prev else ""}
        line = (json.dumps(rec, ensure_ascii=False) + "\n").encode("utf-8", errors="replace")
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT)
        try:
            os.write(fd, line)
        finally:
            os.close(fd)
        return rec
    finally:
        if locked:
            try:
                lock.unlink()
            except OSError:
                pass


def log_shadow_error(state_root: Path, exc: BaseException) -> None:
    try:
        p = Path(state_root) / "owner" / "owner_turns_errors.log"
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as fh:
            fh.write(f"{_now()} {type(exc).__name__}: {str(exc)[:300]}\n")
    except Exception:  # noqa: BLE001
        pass


def reconcile_session(state_root: Path, payload: dict[str, Any]) -> int:
    """Resuelve en sombra los `pending` de la sesión del payload (cola de transcript y de almacén; sin excepciones).
    Sin `transcript_path` o `session_id` no hace nada."""
    try:
        tp, sid = payload.get("transcript_path"), payload.get("session_id")
        if not tp or not sid:
            return 0
        return reconcile(state_root, max_bytes=TAIL_BYTES, session_id=str(sid), store_tail_bytes=TAIL_BYTES,
                         transcript_path=str(tp))
    except Exception as exc:  # noqa: BLE001
        log_shadow_error(state_root, exc)
        return 0


def capture_turn(state_root: Path, payload: dict[str, Any], env: dict[str, str] | None = None) -> dict[str, Any] | None:
    """Registra en sombra el turno de un `UserPromptSubmit` de Claude Code. Traga cualquier excepción: la captura
    nunca bloquea el prompt ni cambia la respuesta del hook. El llamador solo la invoca para Claude Code.
    El texto se guarda sin los secretos de formato conocido; `turn_hash` es siempre el del texto original."""
    try:
        prompt = payload.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            return None
        env = os.environ if env is None else env
        reconcile_session(state_root, payload)  # el turno anterior pasa a owner cuando llega el siguiente
        verdict = classify(prompt, payload.get("transcript_path"), env.get("CLAUDE_CODE_ENTRYPOINT", ""))
        return append_line(owner_turns_path(state_root), {
            "kind": "turn", "ts": _now(), "session_id": str(payload.get("session_id") or ""),
            "turn_hash": text_hash(prompt), "prompt": redact_known_secrets(prompt),
            "transcript_path": str(payload.get("transcript_path") or ""),
            "entrypoint": verdict["entrypoint"], "turn_origin": verdict["turn_origin"], "via": verdict["via"],
            "status": verdict["status"], "reason": verdict["reason"],
        })
    except Exception as exc:  # noqa: BLE001
        log_shadow_error(state_root, exc)
        return None


def read_turns(path: Path, tail_bytes: int | None = None) -> list[dict[str, Any]]:
    """Líneas del almacén; con `tail_bytes` solo la cola (para no leer un fichero que crece)."""
    if not Path(path).is_file():
        return []
    out: list[dict[str, Any]] = []
    if tail_bytes is None:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    else:
        lines = read_tail(Path(path), tail_bytes).decode("utf-8", errors="replace").splitlines()
    for raw in lines:
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def reconcile(state_root: Path, *, max_bytes: int = RECONCILE_TAIL_BYTES, session_id: str | None = None,
              store_tail_bytes: int | None = None, transcript_path: str | Path | None = None) -> int:
    """Resuelve los `pending` contra su transcript. Añade una línea `reconcile` por cada uno que ya se pueda
    decidir; no edita nada. Con `session_id` solo los de esa sesión; con `store_tail_bytes` lee solo la cola del
    almacén; con `transcript_path` usa ese transcript en lugar del anotado. Devuelve cuántos resolvió."""
    path = owner_turns_path(state_root)
    latest: dict[str, dict[str, Any]] = {}
    first: dict[str, dict[str, Any]] = {}
    for rec in read_turns(path, store_tail_bytes):
        h = rec.get("turn_hash")
        if h and (session_id is None or rec.get("session_id") == session_id):
            latest[h] = rec
            first.setdefault(h, rec)
    resolved = 0
    for h, rec in latest.items():
        if rec.get("status") != "pending":
            continue
        turn = first[h]
        verdict = classify(str(turn.get("prompt") or ""), transcript_path or turn.get("transcript_path"), "",
                           max_bytes=max_bytes)
        if verdict["via"] != "transcript":
            continue
        append_line(path, {
            "kind": "reconcile", "ts": _now(), "session_id": turn.get("session_id", ""), "turn_hash": h,
            "entrypoint": verdict["entrypoint"], "turn_origin": verdict["turn_origin"], "via": "transcript",
            "status": verdict["status"], "reason": verdict["reason"],
        })
        resolved += 1
    return resolved


def owner_prompts(turns_path: Path | None) -> dict[str, str]:
    """`{turn_hash: prompt}` de los turnos cuyo estado vigente (el de la última línea con ese hash) es `owner`."""
    if turns_path is None:
        return {}
    status: dict[str, Any] = {}
    prompts: dict[str, str] = {}
    for rec in read_turns(turns_path):
        h = rec.get("turn_hash")
        if not isinstance(h, str):
            continue
        if h not in prompts and isinstance(rec.get("prompt"), str):
            prompts[h] = rec["prompt"]
        status[h] = rec.get("status")
    return {h: prompts[h] for h, st in status.items() if st == "owner" and h in prompts}


def quote_in_owner_turn(prompts: dict[str, str], quote: Any, turn_hash: Any) -> bool:
    """G11: hash presente con estado `owner` y la frase es subcadena del `prompt` de ese turno."""
    if not isinstance(quote, str) or len(quote.strip()) < MIN_QUOTE_CHARS or not isinstance(turn_hash, str):
        return False
    prompt = prompts.get(turn_hash)
    return prompt is not None and quote.strip() in prompt


def verify_owner_quote(turns_path: Path | None, quote: Any, turn_hash: Any) -> bool:
    return quote_in_owner_turn(owner_prompts(turns_path), quote, turn_hash)
