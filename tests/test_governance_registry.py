from __future__ import annotations

import pytest

from harness.governance.registry import GuardRegistry, GuardSpec
from harness.tools.events import DecisionKind, EventType, GuardDecision, HarnessEvent, RuntimeKind


def _sample_event() -> HarnessEvent:
    return HarnessEvent(
        event_type=EventType.PRE_TOOL,
        runtime=RuntimeKind.CLAUDE_CODE,
        tool_name="Bash",
        tool_input={"command": "echo ok"},
    )


def test_register_rejects_empty_sim_id() -> None:
    reg = GuardRegistry()
    spec = GuardSpec(
        profiles=("general", "projects"),
        id="g-no-sim",
        sim_id="   ",
        events=(EventType.PRE_TOOL,),
        fn=lambda ev: GuardDecision("g-no-sim", DecisionKind.ALLOW),
    )
    with pytest.raises(ValueError, match="sim_id"):
        reg.register(spec)


def test_evaluate_precedence_deny_over_warn_over_allow() -> None:
    reg = GuardRegistry()
    reg.register(
        GuardSpec(
            profiles=("general", "projects"),
            id="g-allow",
            sim_id="SIM-1",
            events=(EventType.PRE_TOOL,),
            fn=lambda ev: GuardDecision("g-allow", DecisionKind.ALLOW),
        )
    )
    reg.register(
        GuardSpec(
            profiles=("general", "projects"),
            id="g-warn",
            sim_id="SIM-2",
            events=(EventType.PRE_TOOL,),
            fn=lambda ev: GuardDecision("g-warn", DecisionKind.WARN, "cuidado"),
        )
    )
    reg.register(
        GuardSpec(
            profiles=("general", "projects"),
            id="g-deny",
            sim_id="SIM-3",
            events=(EventType.PRE_TOOL,),
            fn=lambda ev: GuardDecision("g-deny", DecisionKind.DENY, "bloqueado"),
        )
    )
    report = reg.evaluate(_sample_event())
    assert report.final_decision is DecisionKind.DENY
    assert len(report.decisions) == 3


def test_evaluate_exception_respects_fail_closed_flag() -> None:
    def _boom(ev: HarnessEvent) -> GuardDecision:
        raise RuntimeError("fallo simulado")

    reg_closed = GuardRegistry()
    reg_closed.register(
        GuardSpec(
            profiles=("general", "projects"),
            id="g-closed",
            sim_id="SIM-4",
            events=(EventType.PRE_TOOL,),
            fn=_boom,
            fail_closed=True,
        )
    )
    rep_closed = reg_closed.evaluate(_sample_event())
    assert rep_closed.final_decision is DecisionKind.DENY
    assert "RuntimeError" in rep_closed.decisions[0].reason

    reg_open = GuardRegistry()
    reg_open.register(
        GuardSpec(
            profiles=("general", "projects"),
            id="g-open",
            sim_id="SIM-5",
            events=(EventType.PRE_TOOL,),
            fn=_boom,
            fail_closed=False,
        )
    )
    rep_open = reg_open.evaluate(_sample_event())
    assert rep_open.final_decision is DecisionKind.WARN
