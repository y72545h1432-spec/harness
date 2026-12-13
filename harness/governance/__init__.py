"""Capa 4 (G): registro único de guardas deterministas y soberanía del dueño."""
from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

# Reexportaciones perezosas (PEP 562): cada proceso del hook importa solo los módulos que usa de verdad.
# `from harness.governance import X` sigue funcionando; el módulo de X se importa la primera vez que se pide.
_LAZY: dict[str, str] = {
    "handle_runtime_event": "harness.governance.bridge",
    "ALL_SIM_ENTRIES": "harness.governance.guards",
    "DEFAULT_SIM_ENTRIES": "harness.governance.guards",
    "EXTENDED_SIM_ENTRIES": "harness.governance.guards",
    "OLA2_SIM_ENTRIES": "harness.governance.guards",
    "build_default_registry": "harness.governance.guards",
    "credentials_guard": "harness.governance.guards",
    "unfold_prompt_guard": "harness.governance.guards",
    "evidence_guard": "harness.governance.guards",
    "heredoc_guard": "harness.governance.guards",
    "make_confirm_guard": "harness.governance.guards",
    "make_permissions_guard": "harness.governance.guards",
    "make_prefix_door_guard": "harness.governance.guards",
    "make_tests_integrity_guard": "harness.governance.guards",
    "make_veto_guard": "harness.governance.guards",
    "secrets_scan_guard": "harness.governance.guards",
    "RESILIENCE_SIM_ENTRIES": "harness.governance.resilience_guards",
    "extract_side_constraints": "harness.governance.resilience_guards",
    "make_doom_loop_guard": "harness.governance.resilience_guards",
    "package_install_guard": "harness.governance.package_guard",
    "placeholder_truncation_guard": "harness.governance.resilience_guards",
    "OwnerFact": "harness.governance.owner",
    "OwnerRequest": "harness.governance.owner",
    "OwnerStore": "harness.governance.owner",
    "OwnerVeto": "harness.governance.owner",
    "MAX_COMPILED_AGENTS_BYTES": "harness.governance.policy",
    "VALID_DOMAINS": "harness.governance.policy",
    "VALID_MATCH_SCOPES": "harness.governance.policy",
    "VALID_STATUSES": "harness.governance.policy",
    "Decision": "harness.governance.policy",
    "DecisionStore": "harness.governance.policy",
    "LayeredDecisionStore": "harness.governance.policy",
    "GhostHit": "harness.governance.policy",
    "PolicyCheckResult": "harness.governance.policy",
    "PolicyVerifyReport": "harness.governance.policy",
    "compile_policy": "harness.governance.policy",
    "sweep_ghosts": "harness.governance.policy",
    "verify_policy": "harness.governance.policy",
    "EvaluationReport": "harness.governance.registry",
    "GuardRegistry": "harness.governance.registry",
    "GuardSpec": "harness.governance.registry",
    "ConfirmTokenStore": "harness.governance.secrets_scan",
    "compute_state_digest": "harness.governance.secrets_scan",
    "scan_inline_secrets": "harness.governance.secrets_scan",
}

__all__ = [
    "ALL_SIM_ENTRIES",
    "ConfirmTokenStore",
    "DEFAULT_SIM_ENTRIES",
    "EXTENDED_SIM_ENTRIES",
    "OLA2_SIM_ENTRIES",
    "RESILIENCE_SIM_ENTRIES",
    "Decision",
    "DecisionStore",
    "EvaluationReport",
    "GhostHit",
    "GuardRegistry",
    "GuardSpec",
    "LayeredDecisionStore",
    "MAX_COMPILED_AGENTS_BYTES",
    "OwnerFact",
    "OwnerRequest",
    "OwnerStore",
    "OwnerVeto",
    "PolicyCheckResult",
    "PolicyVerifyReport",
    "VALID_DOMAINS",
    "VALID_MATCH_SCOPES",
    "VALID_STATUSES",
    "build_default_registry",
    "compile_policy",
    "compute_state_digest",
    "credentials_guard",
    "unfold_prompt_guard",
    "evidence_guard",
    "extract_side_constraints",
    "handle_runtime_event",
    "heredoc_guard",
    "make_confirm_guard",
    "make_doom_loop_guard",
    "make_permissions_guard",
    "make_prefix_door_guard",
    "make_tests_integrity_guard",
    "make_veto_guard",
    "package_install_guard",
    "placeholder_truncation_guard",
    "scan_inline_secrets",
    "secrets_scan_guard",
    "sweep_ghosts",
    "verify_policy",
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
    from harness.governance.bridge import handle_runtime_event
    from harness.governance.guards import (
        ALL_SIM_ENTRIES,
        DEFAULT_SIM_ENTRIES,
        EXTENDED_SIM_ENTRIES,
        OLA2_SIM_ENTRIES,
        build_default_registry,
        credentials_guard,
        unfold_prompt_guard,
        evidence_guard,
        heredoc_guard,
        make_confirm_guard,
        make_permissions_guard,
        make_prefix_door_guard,
        make_tests_integrity_guard,
        make_veto_guard,
        secrets_scan_guard,
    )
    from harness.governance.package_guard import package_install_guard
    from harness.governance.resilience_guards import (
        RESILIENCE_SIM_ENTRIES,
        extract_side_constraints,
        make_doom_loop_guard,
        placeholder_truncation_guard,
    )
    from harness.governance.owner import OwnerFact, OwnerRequest, OwnerStore, OwnerVeto
    from harness.governance.policy import (
        MAX_COMPILED_AGENTS_BYTES,
        VALID_DOMAINS,
        VALID_MATCH_SCOPES,
        VALID_STATUSES,
        Decision,
        DecisionStore,
        GhostHit,
        LayeredDecisionStore,
        PolicyCheckResult,
        PolicyVerifyReport,
        compile_policy,
        sweep_ghosts,
        verify_policy,
    )
    from harness.governance.registry import EvaluationReport, GuardRegistry, GuardSpec
    from harness.governance.secrets_scan import (
        ConfirmTokenStore,
        compute_state_digest,
        scan_inline_secrets,
    )
