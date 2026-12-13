"""Pruebas de continuidad automática multi-agente (Claude Code <-> Antigravity)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from harness.context import SessionContinuityStore
from harness.execution.checkpoint import CheckpointStore
from harness.governance import build_default_registry, handle_runtime_event
from harness.tools.events import EventType


def test_cross_agent_continuity_antigravity_to_claude_and_reverse(tmp_path: Path) -> None:
    proj = tmp_path / "demo_demo"
    proj.mkdir()
    state = tmp_path / "state"
    cont = SessionContinuityStore(state)
    cp = CheckpointStore(state)
    reg = build_default_registry(repo_root=proj, state_root=state, enable_ola2_guards=True)

    # Sesión 1 en Antigravity: prompt + edit + verify + Stop
    fake_secret = "sk-ant-" + "api03-1234567890abcdef"
    handle_runtime_event(
        "antigravity",
        EventType.PRE_PROMPT,
        {
            "cwd": str(proj),
            "conversationId": "agy-s1",
            "lastUserInput": f"Arreglar filtro ffmpeg usando clave {fake_secret}",
        },
        reg,
        continuity_store=cont,
    )
    handle_runtime_event(
        "antigravity",
        EventType.POST_TOOL,
        {
            "cwd": str(proj),
            "conversationId": "agy-s1",
            "toolCall": {"name": "write_file", "args": {"file_path": str(proj / "ffmpeg_mix.py"), "content": "x=1\n"}},
        },
        reg,
        continuity_store=cont,
    )
    handle_runtime_event(
        "antigravity",
        EventType.POST_TOOL,
        {
            "cwd": str(proj),
            "conversationId": "agy-s1",
            "toolCall": {"name": "run_command", "args": {"command": "pytest -q"}},
            "toolResponse": "4 passed in 0.21s",
        },
        reg,
        continuity_store=cont,
    )
    handle_runtime_event(
        "antigravity",
        EventType.STOP,
        {"cwd": str(proj), "conversationId": "agy-s1"},
        reg,
        checkpoint_store=cp,
        continuity_store=cont,
    )

    # Secreto redactado en JSONL en disco
    raw_log = cont.project_file("demo_demo").read_text(encoding="utf-8")
    assert fake_secret not in raw_log
    assert "[REDACTED_ANTHROPIC]" in raw_log

    # Sesión 2 nueva en Claude Code recibe automáticamente lo hecho por Antigravity
    rc2, resp2 = handle_runtime_event(
        "claude-code",
        EventType.SESSION_START,
        {"cwd": str(proj), "session_id": "cc-s2"},
        reg,
        checkpoint_store=cp,
        continuity_store=cont,
    )
    assert rc2 == 0
    ctx2 = resp2["hookSpecificOutput"]["additionalContext"]
    assert "[continuity demo_demo@main]" in ctx2
    assert "[antigravity]" in ctx2
    assert "ffmpeg_mix.py" in ctx2
    assert "verify=pass" in ctx2

    # Preguntar por un tema previo en PrePrompt dispara [earlier-sessions]
    rc_p, resp_p = handle_runtime_event(
        "claude-code",
        EventType.PRE_PROMPT,
        {"cwd": str(proj), "session_id": "cc-s2", "prompt": "como quedo el filtro ffmpeg"},
        reg,
        continuity_store=cont,
    )
    assert rc_p == 0
    ctx_p = resp_p["hookSpecificOutput"]["additionalContext"]
    assert "[earlier-sessions]" in ctx_p
    assert "antigravity@demo_demo" in ctx_p

    # Sesión 2 en Claude Code hace un cambio y cierra -> Sesión 3 en Antigravity lo hereda
    handle_runtime_event(
        "claude-code",
        EventType.POST_TOOL,
        {
            "cwd": str(proj),
            "session_id": "cc-s2",
            "tool_name": "Edit",
            "tool_input": {"file_path": str(proj / "ui_export.py"), "old_string": "a", "new_string": "b"},
        },
        reg,
        continuity_store=cont,
    )
    handle_runtime_event(
        "claude-code",
        EventType.STOP,
        {"cwd": str(proj), "session_id": "cc-s2"},
        reg,
        checkpoint_store=cp,
        continuity_store=cont,
    )

    rc3, resp3 = handle_runtime_event(
        "antigravity",
        EventType.SESSION_START,
        {"cwd": str(proj), "conversationId": "agy-s3"},
        reg,
        checkpoint_store=cp,
        continuity_store=cont,
    )
    assert rc3 == 0
    msg3 = resp3["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "[claude-code]" in msg3
    assert "ui_export.py" in msg3

    # Aislamiento por proyecto: otro proyecto no ve datos de demo_demo
    other = tmp_path / "otro_repo"
    other.mkdir()
    assert cont.format_startup_brief("otro_repo", "main") == ""


def test_hook_entry_persists_continuity_across_real_subprocesses(tmp_path: Path) -> None:
    proj = tmp_path / "proj_cli"
    proj.mkdir()
    state = tmp_path / "state"
    memory = tmp_path / "memory"
    repo_root = Path(__file__).resolve().parents[1]
    entry = repo_root / "harness" / "_hook_entry.py"

    env = {"HARNESS_CODE_ROOT": str(repo_root), "HARNESS_STATE_ROOT": str(state), "HARNESS_MEMORY_ROOT": str(memory),
           "HARNESS_OVERLAY": "none"}  # sin `[board]` manda el diario
    import os
    full_env = {**os.environ, **env}

    for ev, payload in (
        ("UserPromptSubmit", {"cwd": str(proj), "session_id": "cli-1", "prompt": "Implementar parser SRT"}),
        (
            "PostToolUse",
            {"cwd": str(proj), "session_id": "cli-1", "tool_name": "Write", "tool_input": {"file_path": str(proj / "srt.py"), "content": "x=1\n"}},
        ),
        ("Stop", {"cwd": str(proj), "session_id": "cli-1"}),
    ):
        pr = subprocess.run(
            [sys.executable, "-X", "utf8", str(entry), "claude-code", ev],
            cwd=str(Path.home()),
            env=full_env,
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
            check=False,
        )
        assert pr.returncode == 0, pr.stderr

    start = subprocess.run(
        [sys.executable, "-X", "utf8", str(entry), "claude-code", "SessionStart"],
        cwd=str(Path.home()),
        env=full_env,
        input=json.dumps({"cwd": str(proj), "session_id": "cli-2"}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=10,
        check=False,
    )
    assert start.returncode == 0, start.stderr
    assert "[continuity proj_cli@main]" in start.stdout
    assert "srt.py" in start.stdout


def test_hook_entry_sin_diario_y_con_cierre_en_subprocesos_reales(tmp_path: Path) -> None:
    """Con `[board]` en la capa, `hook_cli` no pasa el diario al puente: los ganchos no lo escriben ni lo inyectan, y
    Stop deja una línea en `cierres.jsonl` (`TABLERO_CIERRES`, puesto por `conftest.py`)."""
    import os

    capa = tmp_path / "capa"
    capa.mkdir()
    (capa / "overlay.toml").write_text("[board]\n", encoding="utf-8")
    proj = tmp_path / "proj_cli"
    (proj / ".git" / "refs" / "remotes" / "origin").mkdir(parents=True)
    (proj / ".git" / "HEAD").write_text("ref: refs/heads/claude/srt\n", encoding="utf-8")
    (proj / ".git" / "refs" / "remotes" / "origin" / "HEAD").write_text(
        "ref: refs/remotes/origin/main\n", encoding="utf-8")
    state = tmp_path / "state"
    memory = tmp_path / "memory"
    repo_root = Path(__file__).resolve().parents[1]
    entry = repo_root / "harness" / "_hook_entry.py"

    env = {"HARNESS_CODE_ROOT": str(repo_root), "HARNESS_STATE_ROOT": str(state), "HARNESS_MEMORY_ROOT": str(memory),
           "HARNESS_OVERLAY": str(capa)}
    full_env = {**os.environ, **env}

    for ev, payload in (
        ("UserPromptSubmit", {"cwd": str(proj), "session_id": "cli-1", "prompt": "Implementar parser SRT"}),
        (
            "PostToolUse",
            {"cwd": str(proj), "session_id": "cli-1", "tool_name": "Write", "tool_input": {"file_path": str(proj / "srt.py"), "content": "x=1\n"}},
        ),
        ("Stop", {"cwd": str(proj), "session_id": "cli-1",
                  "last_assistant_message": "Listo el parser.\nSiguiente: probarlo con un SRT real"}),
    ):
        pr = subprocess.run(
            [sys.executable, "-X", "utf8", str(entry), "claude-code", ev],
            cwd=str(Path.home()),
            env=full_env,
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
            check=False,
        )
        assert pr.returncode == 0, pr.stderr

    start = subprocess.run(
        [sys.executable, "-X", "utf8", str(entry), "claude-code", "SessionStart"],
        cwd=str(Path.home()),
        env=full_env,
        input=json.dumps({"cwd": str(proj), "session_id": "cli-2"}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=10,
        check=False,
    )
    assert start.returncode == 0, start.stderr
    assert "[continuity" not in start.stdout and "srt.py" not in start.stdout
    cont = state / "continuity"
    assert not cont.exists() or [p for p in cont.rglob("*") if p.is_file()] == []
    lineas = Path(os.environ["TABLERO_CIERRES"]).read_text(encoding="utf-8").splitlines()
    assert len(lineas) == 1
    cierre = json.loads(lineas[0])
    assert cierre["carpeta"] == "proj_cli" and cierre["rama"] == "claude/srt" and cierre["sesion"] == "cli-1"
    assert cierre["siguiente"] == "probarlo con un SRT real"
