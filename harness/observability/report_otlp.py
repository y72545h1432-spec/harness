"""Mapeo de métricas OTLP de Claude Code a nombres internos y lector de un JSONL local (A2).

Sin receptor ni proceso residente: solo lee un fichero si existe. Cada línea es un `resourceMetrics` OTLP/JSON.
Para producirlo hace falta que el dueño decida activar la telemetría (ver OTLP_SETUP_HINT).
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

OTLP_SETUP_HINT = (
    "not set up: it would need CLAUDE_CODE_ENABLE_TELEMETRY=1, OTEL_METRICS_EXPORTER=otlp and a collector that writes the "
    "JSONL (for example, the file exporter of an OpenTelemetry Collector) in "
    "%LOCALAPPDATA%\\harness\\otlp\\metrics.jsonl; that is a process that stays running, so it is for you to decide"
)

# Nombre OTLP -> (nombre interno, atributo que discrimina el subtipo o None)
METRIC_MAP: dict[str, tuple[str, str | None]] = {
    "claude_code.token.usage": ("tokens", "type"),
    "gen_ai.client.token.usage": ("tokens", "gen_ai.token.type"),
    "claude_code.cost.usage": ("cost_usd", None),
    "claude_code.active_time.total": ("active_seconds", None),
}
TOKEN_TYPES = {
    "input": "input", "output": "output", "cacheRead": "cache_read", "cache_read": "cache_read",
    "cacheCreation": "cache_creation", "cache_creation": "cache_creation",
}


def default_otlp_path(state_root: Path) -> Path:
    return state_root / "otlp" / "metrics.jsonl"


def _attrs(dp: dict) -> dict[str, str]:
    out = {}
    for a in dp.get("attributes", []):
        v = a.get("value", {})
        out[a.get("key", "")] = str(next(iter(v.values()), ""))
    return out


def _num(dp: dict) -> float:
    for k in ("asDouble", "asInt", "sum"):
        if k in dp:
            return float(dp[k])
    return 0.0


def read_otlp(path: Path) -> dict[str, dict[str, float]] | None:
    """Devuelve {día: {nombre_interno: total}} o None si el fichero no existe."""
    if not path.is_file():
        return None
    days: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            doc = json.loads(line)
        except ValueError:
            continue
        for rm in doc.get("resourceMetrics", []):
            for sm in rm.get("scopeMetrics", []):
                for metric in sm.get("metrics", []):
                    mapped = METRIC_MAP.get(metric.get("name", ""))
                    if not mapped:
                        continue
                    name, sub = mapped
                    body = metric.get("sum") or metric.get("gauge") or {}
                    for dp in body.get("dataPoints", []):
                        nanos = int(dp.get("timeUnixNano", 0) or 0)
                        if not nanos:
                            continue
                        from datetime import datetime
                        day = datetime.fromtimestamp(nanos / 1e9).strftime("%Y-%m-%d")
                        label = name
                        if sub:
                            t = TOKEN_TYPES.get(_attrs(dp).get(sub, ""))
                            if t is None:
                                continue
                            label = f"tokens_{t}"
                        days[day][label] += _num(dp)
    return {d: dict(v) for d, v in days.items()}
