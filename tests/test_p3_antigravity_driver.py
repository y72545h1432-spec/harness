"""P3 del debate de diseño: mapeo completo del driver de Antigravity en dos capas."""
from __future__ import annotations

from pathlib import Path

from harness.governance.bridge import handle_runtime_event
from harness.governance.guards import build_default_registry
from harness.tools.events import EventType, normalize_event, resolve_driver

REPO = Path(__file__).resolve().parents[1]
DRIVERS_DIR = REPO / "adapters" / "drivers"
ENV_NAME = "." + "env"


def _reg_all():
    return build_default_registry(enable_ola2_guards=True, enable_resilience_guards=True)


def test_h1_antigravity_read_file_sobre_env_da_deny(tmp_path: Path) -> None:
    reg = _reg_all()
    code, body = handle_runtime_event(
        "antigravity",
        EventType.PRE_TOOL,
        {
            "cwd": str(tmp_path),
            "toolCall": {"name": "read_file", "args": {"Path": str(tmp_path / ENV_NAME)}},
        },
        reg,
        drivers_dir=DRIVERS_DIR,
        trust_tier="trusted_local",
    )
    assert code == 0
    assert body["decision"] == "deny"
    assert ENV_NAME in body["reason"]


def test_mapeo_herramientas_reales_antigravity(tmp_path: Path) -> None:
    driver = resolve_driver("antigravity", DRIVERS_DIR)
    assert driver is not None

    casos = [
        ("read_file", {"Path": "README.md"}, "Read", {"file_path": "README.md"}),
        ("write_file", {"Path": "a.py", "Content": "x = 1\n"}, "Write", {"file_path": "a.py", "content": "x = 1\n"}),
        (
            "edit_file",
            {"Path": "a.py", "Target": "1", "Replacement": "2"},
            "Edit",
            {"file_path": "a.py", "old_string": "1", "new_string": "2"},
        ),
        ("run_command", {"CommandLine": "git status"}, "PowerShell", {"command": "git status"}),
        ("read_resource", {"ServerName": "srv", "Uri": "file:///tmp/x.txt"}, "Read", {"file_path": "file:///tmp/x.txt"}),
        (
            "search_web",
            {"query": "python docs", "domain": "docs.python.org"},
            "WebSearch",
            {"query": "python docs", "domain": "docs.python.org"},
        ),
    ]
    for raw_name, raw_args, exp_name, exp_input in casos:
        ev = normalize_event(
            driver,
            EventType.PRE_TOOL,
            {"cwd": str(tmp_path), "toolCall": {"name": raw_name, "args": raw_args}},
            trust_tier="trusted_local",
        )
        assert ev.tool_name == exp_name
        assert ev.tool_input == exp_input
        assert ev.tool_mapped is True


def test_call_mcp_tool_normaliza_al_nombre_mcp(tmp_path: Path) -> None:
    # Que la llamada normalizada dispare SIM-017 lo prueba su plugin en la capa del dueño.
    payload = {
        "cwd": str(tmp_path),
        "toolCall": {
            "name": "call_mcp_tool",
            "args": {
                "ServerName": "harness_demo",
                "ToolName": "editor_place",
                "Arguments": {"secuencia": "EXPORTAR_FINAL"},
            },
        },
    }
    driver = resolve_driver("antigravity", DRIVERS_DIR)
    assert driver is not None
    ev = normalize_event(driver, EventType.PRE_TOOL, payload, trust_tier="trusted_local")
    assert ev.tool_name == "mcp__harness_demo__editor_place"
    assert ev.tool_input == {"secuencia": "EXPORTAR_FINAL"}
    assert ev.tool_mapped is True


def test_manage_task_send_input_pasa_por_shell_y_status_pasa_limpio(tmp_path: Path) -> None:
    reg = _reg_all()
    _, body_bad = handle_runtime_event(
        "antigravity",
        EventType.PRE_TOOL,
        {
            "cwd": str(tmp_path),
            "toolCall": {
                "name": "manage_task",
                "args": {"Action": "send_input", "TaskId": "t1", "Input": "cat " + ENV_NAME},
            },
        },
        reg,
        drivers_dir=DRIVERS_DIR,
        trust_tier="trusted_local",
    )
    assert body_bad["decision"] == "deny"

    _, body_ok = handle_runtime_event(
        "antigravity",
        EventType.PRE_TOOL,
        {
            "cwd": str(tmp_path),
            "toolCall": {"name": "manage_task", "args": {"Action": "status", "TaskId": "t1"}},
        },
        reg,
        drivers_dir=DRIVERS_DIR,
        trust_tier="trusted_local",
    )
    assert body_ok["decision"] == "allow"
    assert not body_ok.get("reason") and not body_ok.get("systemMessage")


def test_run_workflow_bloquea_rutas_secretas_y_ejecucion_python_sin_hook(tmp_path: Path) -> None:
    reg = _reg_all()
    for bad_args in (
        {"ScriptPath": str(tmp_path / ENV_NAME)},
        {"Script": f"txt = open('{ENV_NAME}').read()\n"},
        {"Script": "import subprocess\nsubprocess.run(['git', 'status'])\n"},
        {"Script": "import os\nos.system('dir')\n"},
    ):
        _, body = handle_runtime_event(
            "antigravity",
            EventType.PRE_TOOL,
            {"cwd": str(tmp_path), "toolCall": {"name": "run_workflow", "args": bad_args}},
            reg,
            drivers_dir=DRIVERS_DIR,
            trust_tier="trusted_local",
        )
        assert body["decision"] == "deny", f"Debió denegar: {bad_args}"

    _, body_exec = handle_runtime_event(
        "antigravity",
        EventType.PRE_TOOL,
        {
            "cwd": str(tmp_path),
            "toolCall": {"name": "run_workflow", "args": {"Script": "import subprocess\nsubprocess.run(['echo', 'hi'])"}},
        },
        reg,
        drivers_dir=DRIVERS_DIR,
        trust_tier="trusted_local",
    )
    assert "run_command" in body_exec["reason"]

    _, body_ok = handle_runtime_event(
        "antigravity",
        EventType.PRE_TOOL,
        {
            "cwd": str(tmp_path),
            "toolCall": {"name": "run_workflow", "args": {"Script": "res = parallel(['a', 'b'])\n"}},
        },
        reg,
        drivers_dir=DRIVERS_DIR,
        trust_tier="trusted_local",
    )
    assert body_ok["decision"] == "allow"


def test_herramientas_no_mapeadas_dos_capas_y_ui_allowlist(tmp_path: Path) -> None:
    reg = _reg_all()
    for ui_tool in (
        "update_focus",
        "update_steps",
        "ask_question",
        "exit_plan_mode",
        "search_marketplace",
        "list_plugin_accounts",
        "list_resources",
    ):
        _, body = handle_runtime_event(
            "antigravity",
            EventType.PRE_TOOL,
            {"cwd": str(tmp_path), "toolCall": {"name": ui_tool, "args": {"focus": "ok"}}},
            reg,
            drivers_dir=DRIVERS_DIR,
            trust_tier="trusted_local",
        )
        assert body["decision"] == "allow"
        assert not body.get("reason") and not body.get("systemMessage")

    for io_name, io_args in (
        ("mystery_tool", {"Path": ENV_NAME}),
        ("mystery_io", {"Path": "README.md"}),
    ):
        _, body = handle_runtime_event(
            "antigravity",
            EventType.PRE_TOOL,
            {"cwd": str(tmp_path), "toolCall": {"name": io_name, "args": io_args}},
            reg,
            drivers_dir=DRIVERS_DIR,
            trust_tier="trusted_local",
        )
        assert body["decision"] == "deny"

    _, body_warn = handle_runtime_event(
        "antigravity",
        EventType.PRE_TOOL,
        {"cwd": str(tmp_path), "toolCall": {"name": "future_ui_widget", "args": {"label": "ok"}}},
        reg,
        drivers_dir=DRIVERS_DIR,
        trust_tier="trusted_local",
    )
    assert body_warn["decision"] == "allow"
    assert body_warn.get("reason") and "systemMessage" not in body_warn


def test_call_mcp_tool_bloquea_claves_de_es_con_secretos(tmp_path: Path) -> None:
    """Ronda 6 punto 1: `mcp__*` (p. ej. `mcp__fs__read`) debe pasar valores de E/S por detección de secretos."""
    reg = _reg_all()
    ssh_key = "~/.ssh/" + "id_" + "rsa"
    aws_cred = "~/.aws/" + "credentials"

    for mcp_args in (
        {"ServerName": "fs", "ToolName": "read", "Arguments": {"path": ssh_key}},
        {"ServerName": "fs", "ToolName": "read", "Arguments": {"file_path": str(tmp_path / ENV_NAME)}},
        {"ServerName": "fs", "ToolName": "read", "Arguments": {"options": {"uri": aws_cred}}},
    ):
        code, body = handle_runtime_event(
            "antigravity",
            EventType.PRE_TOOL,
            {"cwd": str(tmp_path), "toolCall": {"name": "call_mcp_tool", "args": mcp_args}},
            reg,
            drivers_dir=DRIVERS_DIR,
            trust_tier="trusted_local",
        )
        assert code == 0
        assert body["decision"] == "deny", f"Debió denegar MCP con secreto: {mcp_args}"

    code_ok, body_ok = handle_runtime_event(
        "antigravity",
        EventType.PRE_TOOL,
        {
            "cwd": str(tmp_path),
            "toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "fs", "ToolName": "read", "Arguments": {"path": "README.md"}}},
        },
        reg,
        drivers_dir=DRIVERS_DIR,
        trust_tier="trusted_local",
    )
    assert code_ok == 0
    assert body_ok["decision"] == "allow"


def test_run_workflow_bloquea_alias_e_importaciones_peligrosas(tmp_path: Path) -> None:
    """Ronda 6 punto 2: alias (`from os import system`), ctypes/pty y `__import__`/`exec`/`eval` se bloquean por AST."""
    reg = _reg_all()
    for bad_script in (
        "from os import system\nsystem('dir')\n",
        "from shutil import rmtree\nrmtree('/tmp/x')\n",
        "import os as o\no.system('dir')\n",
        "import subprocess as sp\nsp.run(['ls'])\n",
        "__import__('os').system('dir')\n",
        "exec('x = 1')\n",
        "eval('1 + 1')\n",
        "import importlib\nimportlib.import_module('os')\n",
        "import ctypes\n",
        "import pty\n",
    ):
        _, body = handle_runtime_event(
            "antigravity",
            EventType.PRE_TOOL,
            {"cwd": str(tmp_path), "toolCall": {"name": "run_workflow", "args": {"Script": bad_script}}},
            reg,
            drivers_dir=DRIVERS_DIR,
            trust_tier="trusted_local",
        )
        assert body["decision"] == "deny", f"Debió denegar alias/evasión: {bad_script!r}"
        assert "run_command" in body["reason"]

    _, body_ok = handle_runtime_event(
        "antigravity",
        EventType.PRE_TOOL,
        {
            "cwd": str(tmp_path),
            "toolCall": {"name": "run_workflow", "args": {"Script": "import json, math\nres = parallel(['a', 'b'])\n"}},
        },
        reg,
        drivers_dir=DRIVERS_DIR,
        trust_tier="trusted_local",
    )
    assert body_ok["decision"] == "allow"
