"""Capa 1 (T): eventos normalizados multi-runtime, ACI y despliegue."""
from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

# Reexportaciones perezosas (PEP 562): cada proceso del hook importa solo los módulos que usa de verdad.
# `from harness.tools import X` sigue funcionando; el módulo de X se importa la primera vez que se pide.
_LAZY: dict[str, str] = {
    "AdapterTarget": "harness.tools.deploy",
    "SyncStatus": "harness.tools.deploy",
    "check_sync": "harness.tools.deploy",
    "deploy_targets": "harness.tools.deploy",
    "sha256_file": "harness.tools.deploy",
    "DecisionKind": "harness.tools.events",
    "EventType": "harness.tools.events",
    "GuardDecision": "harness.tools.events",
    "HarnessEvent": "harness.tools.events",
    "RuntimeKind": "harness.tools.events",
    "from_antigravity_payload": "harness.tools.events",
    "from_claude_payload": "harness.tools.events",
}

__all__ = [
    "AdapterTarget",
    "DecisionKind",
    "EventType",
    "GuardDecision",
    "HarnessEvent",
    "RuntimeKind",
    "SyncStatus",
    "check_sync",
    "deploy_targets",
    "from_antigravity_payload",
    "from_claude_payload",
    "sha256_file",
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
    from harness.tools.deploy import AdapterTarget, SyncStatus, check_sync, deploy_targets, sha256_file
    from harness.tools.events import (
        DecisionKind,
        EventType,
        GuardDecision,
        HarnessEvent,
        RuntimeKind,
        from_antigravity_payload,
        from_claude_payload,
    )
