"""Capa 3 (L): multisesión y catálogo único de skills."""
from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

# Reexportaciones perezosas (PEP 562): cada proceso del hook importa solo los módulos que usa de verdad.
# `from harness.lifecycle import X` sigue funcionando; el módulo de X se importa la primera vez que se pide.
_LAZY: dict[str, str] = {
    "LockInfo": "harness.lifecycle.multisession",
    "MailboxMessage": "harness.lifecycle.multisession",
    "MultisesionStore": "harness.lifecycle.multisession",
    "SkillMeta": "harness.lifecycle.skills",
    "SkillsAuditReport": "harness.lifecycle.skills",
    "audit_skills_budget": "harness.lifecycle.skills",
    "discover_skills": "harness.lifecycle.skills",
    "filter_active_skills": "harness.lifecycle.skills",
    "search_skills": "harness.lifecycle.skills",
}

DEFAULT_TOPOLOGY = "single_agent"

__all__ = [
    "DEFAULT_TOPOLOGY",
    "LockInfo",
    "MailboxMessage",
    "MultisesionStore",
    "SkillMeta",
    "SkillsAuditReport",
    "audit_skills_budget",
    "discover_skills",
    "filter_active_skills",
    "search_skills",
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
    from harness.lifecycle.multisession import LockInfo, MailboxMessage, MultisesionStore
    from harness.lifecycle.skills import (
        SkillMeta,
        SkillsAuditReport,
        audit_skills_budget,
        discover_skills,
        filter_active_skills,
        search_skills,
    )
