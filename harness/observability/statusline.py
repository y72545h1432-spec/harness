"""Barra de estado de Claude Code: carpeta, modelo, contexto y límites de plan (5 h / 7 d), más el registro de sus números.

POR QUÉ: nada mostraba el consumo del límite de 5 h / 7 d, que con varias sesiones concurrentes es el número que decide
cuándo parar o relevar una sesión. Corre fuera del proceso del modelo, así que no consume tokens.

COSTE: se lanza SIN `-X utf8` (cuesta ~100 ms más en frío); la salida se reconfigura desde dentro, que es gratis.
Solo biblioteca estándar y el cálculo de `state_root` en línea: arranque rápido.

REGLA DE ORO: esto NUNCA puede reventar. Si falla, Claude Code se queda con la barra vacía y sin mensaje, un fallo
silencioso. De ahí el try/except total y el `get` en cada campo: si un dato no viene (plan sin límites, cliente
antiguo), su tramo se omite y el resto se pinta igual.

REGISTRO: además de pintar, guarda una línea JSONL en `<state_root>/logs/statusline.jsonl` con los números que recibe
por stdin (límites, contexto, coste, modelo, `session_id`, hora). Como mucho una línea por sesión cada 60 s. Nunca
guarda texto de mensajes ni rutas de trabajo.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

DIM, RED, AMBER, RESET = "\x1b[2m", "\x1b[31m", "\x1b[33m", "\x1b[0m"
SEP = f"  {DIM}·{RESET}  "
LOG_EVERY_S = 60.0
STAMP_TTL_S = 2 * 86400


def _pct(v):
    """-> int redondeado, o None si el dato no vino."""
    try:
        return int(round(float(v)))
    except (TypeError, ValueError, OverflowError):
        return None


def _color(p, warn=60, alarm=80):
    if p is None:
        return ""
    return RED if p >= alarm else (AMBER if p >= warn else "")


def build(d: dict) -> str:
    """Línea única (respaldo si `bars` no produce nada)."""
    parts = []
    cwd = (d.get("workspace") or {}).get("current_dir") or d.get("cwd") or ""
    if cwd:
        parts.append(os.path.basename(cwd.rstrip("/\\")) or cwd)
    model = (d.get("model") or {}).get("display_name")
    if model:
        parts.append(f"{DIM}{model}{RESET}")
    ctx = _pct((d.get("context_window") or {}).get("used_percentage"))
    if ctx is not None:
        c = _color(ctx, 70, 85)  # el contexto aprieta más tarde que el límite de plan
        parts.append(f"{c}ctx {ctx}%{RESET}" if c else f"ctx {ctx}%")
    lim = d.get("rate_limits") or {}
    for key, label in (("five_hour", "5h"), ("seven_day", "7d")):
        p = _pct((lim.get(key) or {}).get("used_percentage"))
        if p is None:
            continue
        c = _color(p)
        parts.append(f"{c}{label} {p}%{RESET}" if c else f"{label} {p}%")
    return SEP.join(parts)


def _mini(label, p, warn=60, alarm=80, width=8):
    """Una barra corta para un porcentaje: «contexto ██████░░ 81%»."""
    filled = int(round(max(0, min(100, p)) / 100 * width))
    c = _color(p, warn, alarm) or "\x1b[32m"
    return f"{label} {c}{'█' * filled}{RESET}{DIM}{'░' * (width - filled)}{RESET} {p}%"


def bars(d: dict) -> list[str]:
    """Contexto y los dos límites del plan como barras, en una línea."""
    meters = []
    ctx = _pct((d.get("context_window") or {}).get("used_percentage"))
    if ctx is not None:
        meters.append(_mini("context", ctx, 70, 85))
    lim = d.get("rate_limits") or {}
    for key, label in (("five_hour", "session 5h"), ("seven_day", "week")):
        p = _pct((lim.get(key) or {}).get("used_percentage"))
        if p is not None:
            meters.append(_mini(label, p))
    return [SEP.join(meters)] if meters else []


def state_root() -> Path:
    env = os.environ.get("HARNESS_STATE_ROOT")
    if env:
        return Path(env).expanduser()
    if os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "harness"
    return Path.home() / ".local" / "share" / "harness"


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def numbers(d: dict, now: float) -> dict:
    """Solo cifras e identificadores del payload; sin texto de mensajes ni rutas."""
    lim = d.get("rate_limits") or {}
    ctx = d.get("context_window") or {}
    cost = d.get("cost") or {}
    model = d.get("model") or {}
    five, seven = lim.get("five_hour") or {}, lim.get("seven_day") or {}
    return {
        "ts": now,
        "session_id": str(d.get("session_id") or ""),
        "model": str(model.get("id") or model.get("display_name") or ""),
        "five_hour_pct": _num(five.get("used_percentage")),
        "five_hour_resets_at": _num(five.get("resets_at")),
        "seven_day_pct": _num(seven.get("used_percentage")),
        "seven_day_resets_at": _num(seven.get("resets_at")),
        "context_pct": _num(ctx.get("used_percentage")),
        "context_size": _num(ctx.get("context_window_size")),
        "cost_usd": _num(cost.get("total_cost_usd")),
        "duration_ms": _num(cost.get("total_duration_ms")),
    }


def log_numbers(d: dict, now: float | None = None, root: Path | None = None) -> bool:
    """Añade una línea a `statusline.jsonl` si pasaron 60 s desde la última de esa sesión. True si escribió."""
    now = time.time() if now is None else now
    root = root or state_root()
    row = numbers(d, now)
    sid = re.sub(r"[^A-Za-z0-9_-]", "_", row["session_id"])[:64] or "unknown"
    stamp_dir = root / "cache" / "statusline"
    stamp = stamp_dir / f"{sid}.stamp"
    try:
        if now - stamp.stat().st_mtime < LOG_EVERY_S:
            return False
    except OSError:
        pass  # sin sello previo: primera línea de la sesión
    try:
        log = root / "logs" / "statusline.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        stamp_dir.mkdir(parents=True, exist_ok=True)
        stamp.touch()
        os.utime(stamp, (now, now))
        for old in stamp_dir.glob("*.stamp"):  # los sellos de sesiones viejas no se acumulan
            try:
                if now - old.stat().st_mtime > STAMP_TTL_S:
                    old.unlink()
            except OSError:
                pass
        return True
    except OSError:
        return False


def main(stdin_text: str | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    try:
        raw = sys.stdin.read() if stdin_text is None else stdin_text
        data = json.loads(raw) if raw.strip() else {}
        if not isinstance(data, dict):
            data = {}
        try:
            log_numbers(data)
        except Exception:  # noqa: BLE001  (registrar nunca rompe la barra)
            pass
        lines = bars(data)
        line = "\n".join(lines) if lines else build(data)
    except Exception as exc:  # noqa: BLE001  (una barra vacía es indistinguible de «todo bien»)
        line = f"{DIM}statusline: {type(exc).__name__}{RESET}"
    if not line.strip():
        line = f"{DIM}statusline: no data{RESET}"
    print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
