"""N4b del debate de diseño: plantillas por evento según hooks.md, hooks.json a v2,
opción (b) de run_workflow, finish en ui_allowlist, y transcript_full.jsonl."""
from __future__ import annotations

import json
from pathlib import Path

from harness.governance.bridge import handle_runtime_event
from harness.governance.guards import build_default_registry, tool_boundary_guard
from harness.governance.registry import GuardRegistry, GuardSpec
from harness.tools.events import DecisionKind, EventType, GuardDecision, HarnessEvent, RuntimeKind
from harness.verification.sim_measure import extract_recent_antigravity_tool_calls

REPO = Path(__file__).resolve().parents[1]
DRIVERS_DIR = REPO / "adapters" / "drivers"


def _reg_warn(msg: str = "aviso de prueba") -> GuardRegistry:
    reg = GuardRegistry()
    reg.register(
        GuardSpec(
            profiles=("general", "projects"),
            id="warn_probe",
            sim_id="SIM-TEST",
            events=(EventType.PRE_TOOL, EventType.PRE_PROMPT, EventType.SESSION_START, EventType.STOP, EventType.POST_TOOL),
            fn=lambda _ev: GuardDecision("warn_probe", DecisionKind.WARN, msg),
            fail_closed=False,
        )
    )
    return reg


def _reg_deny(msg: str = "bloqueo de prueba") -> GuardRegistry:
    reg = GuardRegistry()
    reg.register(
        GuardSpec(
            profiles=("general", "projects"),
            id="deny_probe",
            sim_id="SIM-TEST",
            events=(EventType.PRE_TOOL, EventType.PRE_PROMPT, EventType.SESSION_START, EventType.STOP),
            fn=lambda _ev: GuardDecision("deny_probe", DecisionKind.DENY, msg),
            fail_closed=True,
        )
    )
    return reg


def test_plantillas_por_evento_antigravity_segun_hooks_md(tmp_path: Path) -> None:
    payload_pre = {"cwd": str(tmp_path), "toolCall": {"name": "run_command", "args": {"CommandLine": "echo hi"}}}

    c_pre_warn, b_pre_warn = handle_runtime_event(
        "antigravity", EventType.PRE_TOOL, payload_pre, _reg_warn("cuidado"), drivers_dir=DRIVERS_DIR
    )
    assert c_pre_warn == 0
    assert b_pre_warn == {"decision": "allow", "reason": "cuidado"}

    c_post, b_post = handle_runtime_event(
        "antigravity",
        EventType.POST_TOOL,
        {**payload_pre, "tool_output": "ok"},
        _reg_warn("nota post"),
        drivers_dir=DRIVERS_DIR,
    )
    assert c_post == 0
    assert b_post == {}

    c_ss, b_ss = handle_runtime_event(
        "antigravity", EventType.SESSION_START, {"cwd": str(tmp_path)}, _reg_warn("arranque"), drivers_dir=DRIVERS_DIR
    )
    assert c_ss == 0
    assert b_ss == {"injectSteps": [{"systemMessage": {"systemMessage": "arranque"}}]}

    c_pi_w, b_pi_w = handle_runtime_event(
        "antigravity",
        EventType.PRE_PROMPT,
        {"cwd": str(tmp_path), "prompt": "hola"},
        _reg_warn("recordatorio"),
        drivers_dir=DRIVERS_DIR,
    )
    assert c_pi_w == 0
    assert b_pi_w == {"injectSteps": [{"systemMessage": {"systemMessage": "recordatorio"}}]}

    c_pi_d, b_pi_d = handle_runtime_event(
        "antigravity",
        EventType.PRE_PROMPT,
        {"cwd": str(tmp_path), "prompt": "hola"},
        _reg_deny("freno prompt"),
        drivers_dir=DRIVERS_DIR,
    )
    assert c_pi_d == 0
    assert b_pi_d == {
        "injectSteps": [{"errorMessage": {"userMessage": "freno prompt"}}],
        "terminationBehavior": "terminate",
    }

    c_stop, b_stop = handle_runtime_event(
        "antigravity", EventType.STOP, {"cwd": str(tmp_path)}, _reg_warn("falta verificar"), drivers_dir=DRIVERS_DIR
    )
    assert c_stop == 0
    assert b_stop == {"decision": "continue", "reason": "falta verificar"}


def test_finish_en_ui_allowlist_pasa_limpio(tmp_path: Path) -> None:
    reg = build_default_registry(enable_ola2_guards=True, enable_resilience_guards=True)
    code, body = handle_runtime_event(
        "antigravity",
        EventType.PRE_TOOL,
        {"cwd": str(tmp_path), "toolCall": {"name": "finish", "args": {"result": "ok"}}},
        reg,
        drivers_dir=DRIVERS_DIR,
        trust_tier="trusted_local",
    )
    assert code == 0
    assert body == {"decision": "allow"}


def test_run_workflow_opcion_b_permite_os_path_y_bloquea_destructivos() -> None:
    for ok_script in (
        "import os\nres = os.path.basename('a/b.txt')\n",
        "import os.path as p\nx = p.join('a', 'b')\n",
        "from os import path\nx = path.exists('README.md')\n",
        "import os\ncur = os.getcwd()\n",
    ):
        dec = tool_boundary_guard(
            HarnessEvent(
                event_type=EventType.PRE_TOOL,
                runtime=RuntimeKind.ANTIGRAVITY,
                tool_name="run_workflow",
                tool_input={"script": ok_script},
            )
        )
        assert dec.decision is DecisionKind.ALLOW, f"Debió permitir opción (b): {ok_script!r}"

    for bad_script in (
        "import os\nos.system('dir')\n",
        "import os as o\no.remove('archivo.txt')\n",
        "import os\nos.unlink('archivo.txt')\n",
        "import os\nos.rmdir('dir')\n",
        "import os\nos.rename('a', 'b')\n",
        "import os\nos.replace('a', 'b')\n",
        "import os\nos.popen('dir')\n",
        "import os\nos.kill(1, 9)\n",
        "import os\nos.startfile('a.exe')\n",
        "import os\nos.spawnv(0, 'a', ['a'])\n",
        "import os\nos.execl('a', 'a')\n",
        "from os import path, unlink\nunlink('x')\n",
        "from os import *\n",
        "import runpy\nrunpy.run_module('x')\n",
        "import sys\nsys.modules['os']\n",
        "from sys import modules\n",
        "x = __builtins__\n",
        "compile('1+1', '<x>', 'eval')\n",
        "getattr(object, '__class__')\n",
        "globals()\n",
        "vars()\n",
    ):
        dec = tool_boundary_guard(
            HarnessEvent(
                event_type=EventType.PRE_TOOL,
                runtime=RuntimeKind.ANTIGRAVITY,
                tool_name="run_workflow",
                tool_input={"script": bad_script},
            )
        )
        assert dec.decision is DecisionKind.DENY, f"Debió bloquear en opción (b): {bad_script!r}"


def test_sim_measure_prefiere_transcript_full_jsonl(tmp_path: Path) -> None:
    logs_dir = tmp_path / "conv-1" / ".system_generated" / "logs"
    logs_dir.mkdir(parents=True)
    short_line = json.dumps({"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "run_command", "args": {"CommandLine": '"echo short"'}}]})
    full_line = json.dumps({"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "run_workflow", "args": {"Script": '"import os\\nos.path.join(\'a\', \'b\')"'}}]})
    (logs_dir / "transcript.jsonl").write_text(short_line + "\n", encoding="utf-8")
    (logs_dir / "transcript_full.jsonl").write_text(full_line + "\n", encoding="utf-8")

    calls = extract_recent_antigravity_tool_calls(brain_dir=tmp_path, limit=10)
    assert len(calls) == 1
    assert calls[0]["name"] == "run_workflow"
    assert "os.path.join" in calls[0]["args"]["Script"]

    # Y si no hay transcript_full.jsonl (o está vacío), cae a transcript.jsonl
    logs2 = tmp_path / "conv-2" / ".system_generated" / "logs"
    logs2.mkdir(parents=True)
    (logs2 / "transcript_full.jsonl").write_text("", encoding="utf-8")
    (logs2 / "transcript.jsonl").write_text(short_line + "\n", encoding="utf-8")
    calls2 = extract_recent_antigravity_tool_calls(brain_dir=tmp_path, limit=10)
    assert any(c["name"] == "run_command" for c in calls2)


def test_adapters_antigravity_hooks_json_cumple_hooks_md() -> None:
    hooks_path = REPO / "adapters" / "antigravity-hooks.json"
    assert hooks_path.is_file()
    data = json.loads(hooks_path.read_text(encoding="utf-8"))
    cfg = data["{namespace}"]  # plantilla (C9)
    for flat_ev in ("SessionStart", "PreInvocation", "Stop"):
        handlers = cfg[flat_ev]
        assert isinstance(handlers, list) and handlers
        assert "matcher" not in handlers[0]
        assert "-X utf8 -P -m harness._hook_entry" in handlers[0]["command"]
        assert f"antigravity {flat_ev}" in handlers[0]["command"]
    for grouped_ev in ("PreToolUse", "PostToolUse"):
        groups = cfg[grouped_ev]
        assert isinstance(groups, list) and groups
        assert groups[0]["matcher"] == "*"
        h = groups[0]["hooks"][0]
        assert "-X utf8 -P -m harness._hook_entry" in h["command"]
        assert f"antigravity {grouped_ev}" in h["command"]
