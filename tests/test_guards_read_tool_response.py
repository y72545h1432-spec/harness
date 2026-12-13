"""Las guardas de PostToolUse leen la salida con el campo que manda Claude Code (`tool_response`), no solo
`tool_output` (hallazgo de la matriz de conformidad A4, caso OK-006: evidence_guard avisaba siempre)."""

from harness.governance.guards import evidence_guard
from harness.governance.resilience_guards import make_doom_loop_guard
from harness.tools.events import DecisionKind, EventType, HarnessEvent, RuntimeKind


def _post(raw: dict, command: str = "py -X utf8 -m pytest -q", session: str = "s1") -> HarnessEvent:
    return HarnessEvent(
        EventType.POST_TOOL,
        RuntimeKind.CLAUDE_CODE,
        tool_name="Bash",
        tool_input={"command": command},
        session_id=session,
        raw=raw,
    )


def test_evidence_guard_ve_la_salida_en_tool_response_dict():
    ev = _post({"tool_response": {"stdout": "691 passed in 80.1s", "stderr": "", "interrupted": False}})
    assert evidence_guard(ev).decision is DecisionKind.ALLOW


def test_evidence_guard_ve_la_salida_en_tool_response_texto():
    ev = _post({"tool_response": "12 passed"})
    assert evidence_guard(ev).decision is DecisionKind.ALLOW


def test_evidence_guard_sigue_avisando_sin_conteo():
    ev = _post({"tool_response": {"stdout": "collected 0 items", "stderr": ""}})
    assert evidence_guard(ev).decision is DecisionKind.WARN


def test_evidence_guard_sigue_leyendo_tool_output():
    ev = _post({"tool_output": "3 passed"})
    assert evidence_guard(ev).decision is DecisionKind.ALLOW


def test_doom_loop_cuenta_fallos_leidos_de_tool_response(tmp_path):
    guard = make_doom_loop_guard(tmp_path, threshold=2)
    raw = {"tool_response": {"stdout": "FAILED tests/test_x.py::test_a - AssertionError\n1 failed", "stderr": ""}}
    first = guard(_post(raw))
    second = guard(_post(raw))
    assert first.decision is DecisionKind.ALLOW
    assert second.decision is DecisionKind.WARN


def test_evidence_guard_acepta_el_veredicto_de_ruff():
    # Falso positivo medido en el banco ambiguo de A3: `ruff check .` sin hallazgos dice «All checks passed!».
    ev = _post({"tool_response": {"stdout": "All checks passed!\n", "stderr": ""}}, command="ruff check .")
    assert evidence_guard(ev).decision is DecisionKind.ALLOW


# Claude Code sends `tool_response` as a dict. Serialized with json.dumps, the newline before "40 passed" became
# the two characters `\n`, so `\b\d+\s+passed` found no word boundary and both guards missed a green run.
_PYTEST_GREEN = {
    "tool_response": {
        "stdout": "........ [100%]\n40 passed in 3.21s",
        "stderr": "",
        "interrupted": False,
        "isImage": False,
    }
}


def test_extract_tool_output_joins_stdout_and_stderr_as_real_text():
    from harness.tools.events import extract_tool_output

    raw = {"tool_response": {"stdout": "line one\n40 passed", "stderr": "a warning", "interrupted": False}}
    assert extract_tool_output(None, raw) == "line one\n40 passed\na warning"


def test_extract_tool_output_keeps_other_shapes():
    from harness.tools.events import extract_tool_output

    assert extract_tool_output(None, {"tool_response": "plain text"}) == "plain text"
    assert extract_tool_output(None, {}) == ""
    assert extract_tool_output(None, {"tool_response": {"content": "x"}}) == '{"content": "x"}'
    assert extract_tool_output(None, {"tool_response": ["a", "b"]}) == '["a", "b"]'


def test_evidence_guard_sees_count_at_line_start_in_dict_response():
    assert evidence_guard(_post(_PYTEST_GREEN, command="pytest -q")).decision is DecisionKind.ALLOW


def test_doom_loop_resets_streak_after_green_run_in_dict_response(tmp_path):
    guard = make_doom_loop_guard(tmp_path, threshold=3)
    edit = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        tool_name="Edit",
        tool_input={"file_path": "C:\\repo\\mod.py"},
        session_id="s1",
        raw={},
    )
    decisions = []
    for _ in range(2):
        decisions.append(guard(edit))
        decisions.append(guard(_post(_PYTEST_GREEN, command="pytest -q")))
    decisions.append(guard(edit))
    assert all(d.decision is DecisionKind.ALLOW for d in decisions)
