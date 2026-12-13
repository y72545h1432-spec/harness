"""Capa 6 (O): diagnóstico estructural (doctor), telemetría diaria y panel."""
from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

# Reexportaciones perezosas (PEP 562): cada proceso del hook importa solo los módulos que usa de verdad.
# `from harness.observability import X` sigue funcionando; el módulo de X se importa la primera vez que se pide.
_LAZY: dict[str, str] = {
    "build_mando_snapshot": "harness.observability.dashboard",
    "render_mando_html": "harness.observability.dashboard",
    "render_mando_text": "harness.observability.dashboard",
    "CheckResult": "harness.observability.doctor",
    "DoctorReport": "harness.observability.doctor",
    "run_doctor": "harness.observability.doctor",
    "GuardDailySummary": "harness.observability.telemetry",
    "GuardMetricEvent": "harness.observability.telemetry",
    "TelemetryStore": "harness.observability.telemetry",
}

__all__ = [
    "CheckResult",
    "DoctorReport",
    "GuardDailySummary",
    "GuardMetricEvent",
    "TelemetryStore",
    "build_mando_snapshot",
    "render_mando_html",
    "render_mando_text",
    "run_doctor",
]


def __getattr__(name: str) -> Any:
    module = _LAZY.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(module), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_LAZY))


if TYPE_CHECKING:  # para el editor y los chequeos estáticos; no se ejecuta
    from harness.observability.dashboard import (
        build_mando_snapshot,
        render_mando_html,
        render_mando_text,
    )
    from harness.observability.doctor import CheckResult, DoctorReport, run_doctor
    from harness.observability.telemetry import GuardDailySummary, GuardMetricEvent, TelemetryStore
