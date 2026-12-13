"""Capa 2 (C): eficiencia de contexto (Agency), memoria durable y SIM."""
from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

# Reexportaciones perezosas (PEP 562): cada proceso del hook importa solo los módulos que usa de verdad.
# `from harness.context import X` sigue funcionando; el módulo de X se importa la primera vez que se pide.
_LAZY: dict[str, str] = {
    "CompactedOutput": "harness.context.agency",
    "ContextItem": "harness.context.agency",
    "PruneReport": "harness.context.agency",
    "compact_tool_output": "harness.context.agency",
    "prune_context_items": "harness.context.agency",
    "ContinuityEntry": "harness.context.continuity",
    "SessionContinuityStore": "harness.context.continuity",
    "DreamProposal": "harness.context.dream",
    "DreamStagingStore": "harness.context.dream",
    "validate_proposal": "harness.context.dream",
    "MemoryFact": "harness.context.memory",
    "MemoryStore": "harness.context.memory",
    "format_recall_snippet": "harness.context.memory",
    "migrate_memory_dirs": "harness.context.memory_migrate",
    "SimEntry": "harness.context.sim",
    "SimStore": "harness.context.sim",
}

__all__ = [
    "CompactedOutput",
    "ContextItem",
    "ContinuityEntry",
    "DreamProposal",
    "DreamStagingStore",
    "MemoryFact",
    "MemoryStore",
    "PruneReport",
    "SessionContinuityStore",
    "SimEntry",
    "SimStore",
    "compact_tool_output",
    "format_recall_snippet",
    "migrate_memory_dirs",
    "prune_context_items",
    "validate_proposal",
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
    from harness.context.agency import (
        CompactedOutput,
        ContextItem,
        PruneReport,
        compact_tool_output,
        prune_context_items,
    )
    from harness.context.continuity import ContinuityEntry, SessionContinuityStore
    from harness.context.dream import DreamProposal, DreamStagingStore, validate_proposal
    from harness.context.memory import MemoryFact, MemoryStore, format_recall_snippet
    from harness.context.memory_migrate import migrate_memory_dirs
    from harness.context.sim import SimEntry, SimStore
