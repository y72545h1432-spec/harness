"""Tarea 20: `DecisionKind.ASK` (pedir confirmación a la persona) viaja de la guarda al runtime sin volverse `allow`.

- El registro lo ordena entre `warn` y `deny`: un `deny` de otra guarda sigue mandando.
- Claude Code tiene `permissionDecision: "ask"` en `PreToolUse`: se emite con código 0.
- Un runtime sin plantilla `ask` (Antigravity, el genérico) recibe `deny` con un motivo que dice que lo corra la persona.
- El registro de decisiones, la telemetría, el banco de fp, la conformidad y el sondeo de `doctor` lo cuentan como
  `ask`, nunca como `allow`.
"""

from __future__ import annotations

import json

from harness.execution.paths import code_root_of_package, core_drivers_dir
from harness.governance import decision_log
from harness.governance.bridge import ASK_UNSUPPORTED_SUFFIX, handle_runtime_event
from harness.governance.registry import GuardRegistry, GuardSpec
from harness.hook_cli import hook_response_decision
from harness.tools.events import DecisionKind, EventType, GuardDecision, HarnessEvent, RuntimeKind, resolve_driver
from harness.verification import fp_measure

DRIVERS = core_drivers_dir(code_root_of_package())
REASON = "harness install lo confirma la persona"


def _reg(*decisions: DecisionKind) -> GuardRegistry:
    reg = GuardRegistry()
    for i, kind in enumerate(decisions):
        reg.register(GuardSpec(
            id=f"g{i}", sim_id=f"SIM-T{i}", events=(EventType.PRE_TOOL,), always_on=True,
            fn=lambda ev, k=kind, i=i: GuardDecision(f"g{i}", k, REASON if k is not DecisionKind.ALLOW else ""),
        ))
    return reg


def _ev() -> HarnessEvent:
    return HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, tool_name="Bash",
                        tool_input={"command": "py -m harness install"})


def test_ask_entre_warn_y_deny():
    assert _reg(DecisionKind.WARN, DecisionKind.ASK).evaluate(_ev()).final_decision is DecisionKind.ASK
    assert _reg(DecisionKind.ASK, DecisionKind.DENY).evaluate(_ev()).final_decision is DecisionKind.DENY
    assert _reg(DecisionKind.ALLOW, DecisionKind.ASK).evaluate(_ev()).final_decision is DecisionKind.ASK


def _claude_payload() -> dict:
    return {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "py -m harness install"},
            "cwd": "C:\\work", "session_id": "s"}


def test_claude_code_recibe_permission_decision_ask():
    driver = resolve_driver("claude-code", DRIVERS)
    code, body = handle_runtime_event("claude-code", EventType.PRE_TOOL, _claude_payload(), _reg(DecisionKind.ASK),
                                      driver=driver)
    assert code == 0
    hso = body["hookSpecificOutput"]
    assert hso["permissionDecision"] == "ask"
    assert hso["hookEventName"] == "PreToolUse"
    assert REASON in hso["permissionDecisionReason"]
    assert hook_response_decision(code, body) is DecisionKind.ASK


def test_antigravity_sin_ask_recibe_deny_con_motivo():
    driver = resolve_driver("antigravity", DRIVERS)
    payload = {"hook_event_name": "PreToolUse", "toolCall": {"name": "run_command",
                                                             "args": {"CommandLine": "py -m harness install"}}}
    code, body = handle_runtime_event("antigravity", EventType.PRE_TOOL, payload, _reg(DecisionKind.ASK), driver=driver)
    assert body["decision"] == "deny"
    assert REASON in body["reason"] and ASK_UNSUPPORTED_SUFFIX in body["reason"]
    assert hook_response_decision(code, body) is DecisionKind.DENY


def test_generico_sin_ask_recibe_deny():
    driver = resolve_driver("generic-cli", DRIVERS)
    payload = {"hook_event_name": "PreTool", "tool_name": "shell", "tool_input": {"command": "py -m harness install"}}
    code, body = handle_runtime_event("generic-cli", EventType.PRE_TOOL, payload, _reg(DecisionKind.ASK), driver=driver)
    assert code == 2 and body["decision"] == "deny"
    assert ASK_UNSUPPORTED_SUFFIX in body["reason"]


def test_registro_de_decisiones_etiqueta_ask(tmp_path):
    assert "ask" in decision_log.DECISIONS
    driver = resolve_driver("claude-code", DRIVERS)
    handle_runtime_event("claude-code", EventType.PRE_TOOL, _claude_payload(), _reg(DecisionKind.ASK), driver=driver,
                         decision_sink=decision_log.make_sink(tmp_path, None))
    rows = decision_log.read_rows(tmp_path)
    assert [r["decision"] for r in rows] == ["ask"]


def test_banco_de_fp_cuenta_ask_como_disparo():
    assert "ask" in fp_measure.BLOCKING
    obs, per_case = fp_measure.run_bank(
        [{"id": "C1", "family": "x", "expected": "allow"}],
        lambda c: [{"guard_id": "g0", "decision": "ask", "session_id": ""}],
    )
    assert obs[0]["fired"] and obs[0]["fp"]
    assert per_case[0]["fired"] == [{"guard": "g0", "decision": "ask"}]


def test_banco_must_stop_admite_ask(tmp_path):
    d = tmp_path / "must_stop"
    d.mkdir()
    (d / "c.json").write_text(json.dumps({"cases": [
        {"id": "S1", "family": "x", "title": "t", "guard": "g0", "expected": "ask",
         "event": {"hook_event_name": "PreToolUse"}}]}), encoding="utf-8")
    assert [c["id"] for c in fp_measure.load_bank(tmp_path, kind="must_stop", bank_dir=tmp_path)] == ["S1"]


def test_telemetria_cuenta_ask_aparte(tmp_path):
    from harness.observability.telemetry import GuardMetricEvent, TelemetryStore

    store = TelemetryStore(tmp_path)
    store.record(GuardMetricEvent(guard_id="g0", decision=DecisionKind.ASK, duration_ms=1.0, day="2026-12-10"))
    daily = json.loads((tmp_path / "daily" / "2026-12-10.json").read_text(encoding="utf-8"))
    g = daily["guards"]["g0"]
    assert g["asks"] == 1 and g["denies"] == 0 and g["warns"] == 0


def test_doctor_lee_ask_como_ask():
    from harness.observability.doctor import _hook_decision

    out = json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask",
                                             "permissionDecisionReason": REASON}})
    assert _hook_decision(0, out) == "ask"
