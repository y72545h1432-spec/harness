"""Registro y motor determinista de evaluación de guardas."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

from harness.execution.config import VALID_PROFILES
from harness.tools.events import DecisionKind, EventType, GuardDecision, HarnessEvent


@dataclass(frozen=True)
class GuardSpec:
    """Especificación registrada de una guarda con trazabilidad SIM obligatoria.

    `profiles` (C12): perfiles en los que corre una guarda de la base, `("general", "projects")` o `("projects",)`.
    `always_on`: guarda de la lista cerrada de C12 (secretos, comandos destructivos, escritura fuera del área de
    trabajo, autoprotección): corre en cualquier perfil y no admite `profiles`."""

    id: str
    sim_id: str
    events: tuple[EventType, ...]
    fn: Callable[[HarnessEvent], GuardDecision]
    fail_closed: bool = True
    max_p90_ms: float = 50.0
    max_fp_rate: float = 0.05
    profiles: tuple[str, ...] | None = None
    always_on: bool = False


@dataclass(frozen=True)
class EvaluationReport:
    """Resultado agregado de evaluar todas las guardas suscritas a un evento."""

    final_decision: DecisionKind
    decisions: tuple[GuardDecision, ...]
    total_ms: float


# Prefijo de la razón cuando una guarda falla por excepción (A3 lo distingue del rechazo en el registro de decisiones).
ERROR_REASON_PREFIX = "internal error in guard '"

_PRECEDENCE = {
    DecisionKind.ALLOW: 0,
    DecisionKind.WARN: 1,
    DecisionKind.ASK: 2,
    DecisionKind.DENY: 3,
}


GUARD_ORIGINS = ("base", "layer")
# La regla de guardas del repo (AGENTS.md, Q15): una guarda puede pedirse umbrales más estrictos, nunca más flojos.
# `sim_cards.card_problems` mide cada ficha contra el más estricto de los dos.
RULE_MAX_P90_MS = 50.0
RULE_MAX_FP_RATE = 0.05
# Tope de la cola: el caso más lento de cualquier guarda en el banco. Sale de la decisión `rule.unfold_and_sim`
# (BASE-013 en la base; la capa del dueño la repite): una llamada del hook por encima de ~250 ms ya se nota en cada
# uso, y así un camino caro y raro queda visible y acotado sin entrar en la p90. Cambia junto con esa decisión.
RULE_MAX_TAIL_MS = 250.0


def _valid_profiles(profiles: object) -> bool:
    """C12: tupla o lista no vacía de perfiles válidos que incluye `projects` (`general` es un subconjunto)."""
    return (
        isinstance(profiles, (tuple, list))
        and bool(profiles)
        and all(isinstance(p, str) and p in VALID_PROFILES for p in profiles)
        and "projects" in profiles
    )


class GuardRegistry:
    """Registro central de guardas con presupuesto de latencia y trazabilidad SIM.

    Cada guarda lleva su origen (C12): `base` (núcleo) o `layer` (la registró un plugin de la capa). La capa no marca
    perfiles; lo que cuenta piezas de la base pregunta `is_base`. Con `profile`, una guarda de la base que no es de
    ese perfil se valida y no se guarda (queda en `skipped_for_profile`); las siempre activas y las de capa, siempre."""

    def __init__(self, profile: str | None = None) -> None:
        if profile is not None and profile not in VALID_PROFILES:
            raise ValueError(f"profile must be one of {VALID_PROFILES}, not {profile!r}")
        self.profile = profile
        self._guards: dict[str, GuardSpec] = {}
        self._origins: dict[str, str] = {}
        self._skipped: list[str] = []

    def register(self, spec: GuardSpec, *, origin: str = "base") -> None:
        if origin not in GUARD_ORIGINS:
            raise ValueError(f"origin must be one of {GUARD_ORIGINS}, not {origin!r}")
        if not spec.id.strip():
            raise ValueError("GuardSpec.id cannot be empty")
        if not spec.sim_id.strip():
            raise ValueError(f"guard '{spec.id}' needs a sim_id")
        if spec.max_p90_ms > RULE_MAX_P90_MS or spec.max_fp_rate > RULE_MAX_FP_RATE:
            raise ValueError(
                f"guard '{spec.id}' cannot loosen the rule: max_p90_ms <= {RULE_MAX_P90_MS} and max_fp_rate <= "
                f"{RULE_MAX_FP_RATE} (it has {spec.max_p90_ms} and {spec.max_fp_rate})"
            )
        if origin == "base":
            if spec.always_on and spec.profiles is not None:
                raise ValueError(f"guard '{spec.id}' is always on: it cannot declare profiles")
            if not spec.always_on and not _valid_profiles(spec.profiles):
                raise ValueError(
                    f"guard '{spec.id}' needs profiles {VALID_PROFILES} or ('projects',), not {spec.profiles!r}: every "
                    "base guard says in which profiles it runs"
                )
        if spec.id in self._guards or spec.id in self._skipped:
            raise ValueError(f"repeated guard: '{spec.id}'")
        if not spec.events:
            raise ValueError(f"guard '{spec.id}' must subscribe to at least one event")
        if (
            origin == "base"
            and not spec.always_on
            and self.profile is not None
            and self.profile not in (spec.profiles or ())
        ):
            self._skipped.append(spec.id)
            return
        self._guards[spec.id] = spec
        self._origins[spec.id] = origin

    def skipped_for_profile(self) -> tuple[str, ...]:
        """Guardas de la base que el perfil activo dejó fuera, en orden de registro."""
        return tuple(self._skipped)

    def is_always_on(self, guard_id: str) -> bool:
        return self._guards[guard_id].always_on

    def list_guards(self) -> list[GuardSpec]:
        return list(self._guards.values())

    def origin_of(self, guard_id: str) -> str:
        """`base` o `layer`; `KeyError` si la guarda no está registrada."""
        return self._origins[guard_id]

    def is_base(self, guard_id: str) -> bool:
        return self.origin_of(guard_id) == "base"

    def evaluate(self, event: HarnessEvent) -> EvaluationReport:
        t_start = time.perf_counter()
        decisions: list[GuardDecision] = []
        worst = DecisionKind.ALLOW

        for spec in self._guards.values():
            if event.event_type not in spec.events:
                continue
            g_start = time.perf_counter()
            try:
                res = spec.fn(event)
                elapsed_ms = (time.perf_counter() - g_start) * 1000.0
                decision = GuardDecision(
                    guard_id=res.guard_id or spec.id,
                    decision=res.decision,
                    reason=res.reason,
                    duration_ms=res.duration_ms if res.duration_ms > 0.0 else elapsed_ms,
                )
            except Exception as exc:  # noqa: BLE001
                elapsed_ms = (time.perf_counter() - g_start) * 1000.0
                fallback = DecisionKind.DENY if spec.fail_closed else DecisionKind.WARN
                decision = GuardDecision(
                    guard_id=spec.id,
                    decision=fallback,
                    reason=f"{ERROR_REASON_PREFIX}{spec.id}': {type(exc).__name__}: {exc}",
                    duration_ms=elapsed_ms,
                )

            decisions.append(decision)
            if _PRECEDENCE[decision.decision] > _PRECEDENCE[worst]:
                worst = decision.decision

        total_ms = (time.perf_counter() - t_start) * 1000.0
        return EvaluationReport(
            final_decision=worst,
            decisions=tuple(decisions),
            total_ms=total_ms,
        )
