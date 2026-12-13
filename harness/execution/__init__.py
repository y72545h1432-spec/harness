"""Capa 0 (E): entorno, recursos y fronteras físicas."""
from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

# Reexportaciones perezosas (PEP 562): cada proceso del hook importa solo los módulos que usa de verdad.
# `from harness.execution import X` sigue funcionando; el módulo de X se importa la primera vez que se pide.
_LAZY: dict[str, str] = {
    "CheckpointStore": "harness.execution.checkpoint",
    "SessionCheckpoint": "harness.execution.checkpoint",
    "HarnessPaths": "harness.execution.paths",
    "resolve_paths": "harness.execution.paths",
    "AdmissionDecision": "harness.execution.resources",
    "MemoryStatus": "harness.execution.resources",
    "check_ram_admission": "harness.execution.resources",
    "get_memory_status": "harness.execution.resources",
    "run_in_job_object": "harness.execution.resources",
    "stream_in_job_object": "harness.execution.resources",
}

__all__ = [
    "AdmissionDecision",
    "CheckpointStore",
    "HarnessPaths",
    "MemoryStatus",
    "SessionCheckpoint",
    "check_ram_admission",
    "get_memory_status",
    "resolve_paths",
    "run_in_job_object",
    "stream_in_job_object",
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
    from harness.execution.checkpoint import CheckpointStore, SessionCheckpoint
    from harness.execution.paths import HarnessPaths, resolve_paths
    from harness.execution.resources import (
        AdmissionDecision,
        MemoryStatus,
        check_ram_admission,
        get_memory_status,
        run_in_job_object,
        stream_in_job_object,
    )
