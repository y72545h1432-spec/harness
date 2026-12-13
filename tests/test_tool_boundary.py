"""tool_boundary_guard: los ficheros que protege una capa, y a qué driver manda a mapear una herramienta."""
from __future__ import annotations

import pytest

from harness.governance.guards import make_tool_boundary_guard
from harness.tools.events import DecisionKind, EventType, HarnessEvent

VAULT = [("my vault", r"(?i)my-vault[/\\\\]")]


@pytest.mark.parametrize("ti", [
    {"file_path": "C:/x/my-vault/flow.py"}, {"cwd": "C:/x/my-vault/"}, {"script": "print(open('my-vault/a.txt').read())"},
])
def test_run_workflow_respeta_los_ficheros_protegidos_de_la_capa(ti):
    event = HarnessEvent(EventType.PRE_TOOL, "antigravity", tool_name="run_workflow", tool_input=ti)
    assert make_tool_boundary_guard(VAULT)(event).decision is DecisionKind.DENY
    assert make_tool_boundary_guard()(event).decision is DecisionKind.ALLOW


@pytest.mark.parametrize("runtime", ["antigravity", "generic-cli"])
def test_el_mensaje_nombra_el_driver_del_runtime(runtime):
    event = HarnessEvent(EventType.PRE_TOOL, runtime, tool_name="x", raw_tool_name="x", tool_input={"path": "a.txt"},
                         tool_mapped=False, unmapped_policy="deny_io_warn_other")
    decision = make_tool_boundary_guard()(event)
    assert decision.decision is DecisionKind.DENY
    assert f"adapters/drivers/{runtime}.json" in decision.reason
