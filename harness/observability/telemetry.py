"""Telemetría diaria agregada por guarda (conserva historia tras rotar logs)."""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from harness.context.continuity import REPLACE_TRIES, FileLock
from harness.tools.events import DecisionKind


def _today_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


@dataclass(frozen=True)
class GuardMetricEvent:
    """Evento individual de ejecución de una guarda."""

    guard_id: str
    decision: DecisionKind
    duration_ms: float
    false_positive: bool = False
    saved_chars: int = 0
    day: str = field(default_factory=_today_utc)
    session_id: str = ""


@dataclass(frozen=True)
class GuardDailySummary:
    """Resumen diario de una guarda."""

    guard_id: str
    calls: int
    denies: int
    warns: int
    false_positives: int
    p90_ms: float
    fp_rate: float


def _percentile_90(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(0.90 * len(ordered)))
    return float(ordered[idx])


def _read_daily(daily_file: Path) -> dict | None:
    """El agregado del día, o `None` si no hay. El ilegible se aparta con otro nombre, nunca se borra: si se quedara, cada
    gancho fallaría al leerlo y no se registraría nada más ese día. Un `OSError` sube: estar ocupado no es estar roto."""
    if not daily_file.is_file():
        return None
    try:
        daily = json.loads(daily_file.read_text(encoding="utf-8"))
    except ValueError:  # JSON a medias, o bytes que no son UTF-8
        daily = None
    if isinstance(daily, dict) and isinstance(daily.get("guards", {}), dict):
        return daily
    daily_file.rename(daily_file.with_name(f"{daily_file.name}.unreadable-{time.time_ns()}"))
    return None


class TelemetryStore:
    """Persiste eventos crudos y agregados diarios en JSON por fecha."""

    def __init__(self, logs_dir: Path) -> None:
        self.logs_dir = Path(logs_dir).resolve()
        self.events_path = self.logs_dir / "events.jsonl"
        self.daily_dir = self.logs_dir / "daily"

    def _daily_path(self, day: str) -> Path:
        return self.daily_dir / f"{day}.json"

    def record(self, event: GuardMetricEvent) -> None:
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.daily_dir.mkdir(parents=True, exist_ok=True)

        ev_row = asdict(event)
        ev_row["decision"] = event.decision.value
        if not ev_row.get("session_id"):
            ev_row.pop("session_id", None)  # filas sin sesión (p. ej. MCP) conservan su forma de siempre
        with self.events_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(ev_row, ensure_ascii=False) + "\n")

        # Varios hooks a la vez (Claude Code los lanza en paralelo) leían, sumaban y reescribían el mismo agregado:
        # se perdían llamadas y en Windows el `replace` daba «Acceso denegado». Bajo cerrojo se serializan; sin
        # cerrojo a tiempo la fila ya quedó en `events.jsonl` y el agregado se salta antes que corromperse.
        daily_file = self._daily_path(event.day)
        with FileLock(daily_file.with_name(daily_file.name + ".lock")) as locked:
            if locked:
                self._add_to_daily(daily_file, event)

    def _add_to_daily(self, daily_file: Path, event: GuardMetricEvent) -> None:
        daily = _read_daily(daily_file) or {"day": event.day, "total_saved_chars": 0, "guards": {}}
        daily["total_saved_chars"] = int(daily.get("total_saved_chars", 0)) + event.saved_chars
        guards = daily.setdefault("guards", {})
        g = guards.setdefault(
            event.guard_id,
            {"calls": 0, "denies": 0, "warns": 0, "false_positives": 0, "durations_ms": []},
        )
        g["calls"] += 1
        if event.decision is DecisionKind.DENY:
            g["denies"] += 1
        elif event.decision is DecisionKind.WARN:
            g["warns"] += 1
        elif event.decision is DecisionKind.ASK:
            g["asks"] = int(g.get("asks", 0)) + 1  # agregados de días anteriores no traen la clave
        if event.false_positive:
            g["false_positives"] += 1
        g["durations_ms"].append(float(event.duration_ms))

        tmp = daily_file.with_name(f".{daily_file.name}.{os.getpid()}.tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            fh.write(json.dumps(daily, ensure_ascii=False, indent=2))
            fh.flush()
            os.fsync(fh.fileno())  # sin esto, tras un apagón el nombre ya es el nuevo y los datos son ceros
        for _ in range(REPLACE_TRIES):
            try:
                tmp.replace(daily_file)
                return
            except PermissionError:  # Windows: un lector (informe, mando) tiene el agregado abierto
                time.sleep(0.01)
        tmp.unlink(missing_ok=True)
        raise PermissionError(f"could not replace {daily_file} after {REPLACE_TRIES} tries")

    def summarize_day(self, day: str | None = None) -> dict[str, GuardDailySummary]:
        target_day = day or _today_utc()
        daily_file = self._daily_path(target_day)
        if not daily_file.is_file():
            return {}
        daily = json.loads(daily_file.read_text(encoding="utf-8"))
        summaries: dict[str, GuardDailySummary] = {}
        for guard_id, g in sorted(daily.get("guards", {}).items()):
            calls = int(g.get("calls", 0))
            fp = int(g.get("false_positives", 0))
            durations = [float(x) for x in g.get("durations_ms", ())]
            summaries[guard_id] = GuardDailySummary(
                guard_id=guard_id,
                calls=calls,
                denies=int(g.get("denies", 0)),
                warns=int(g.get("warns", 0)),
                false_positives=fp,
                p90_ms=_percentile_90(durations),
                fp_rate=(fp / calls) if calls > 0 else 0.0,
            )
        return summaries

    def detect_budget_breaches(
        self,
        summaries: dict[str, GuardDailySummary],
        *,
        max_p90_ms: float = 50.0,
        max_fp_rate: float = 0.05,
    ) -> list[str]:
        breaches: list[str] = []
        for gid, s in sorted(summaries.items()):
            if s.p90_ms > max_p90_ms:
                breaches.append(f"{gid}: p90_ms={s.p90_ms:.1f}ms > {max_p90_ms:.1f}ms")
            if s.fp_rate >= max_fp_rate:
                breaches.append(f"{gid}: fp_rate={s.fp_rate:.3f} >= {max_fp_rate:.3f}")
        return breaches
