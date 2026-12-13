"""Pruebas del lanzador `_hook_entry.py`, resolución de `repo_root` externo y auto-recall."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from harness.context.memory import MemoryFact, MemoryStore

_REPO_ROOT = Path(__file__).resolve().parents[1]
_ENTRY = _REPO_ROOT / "harness" / "_hook_entry.py"


def _run_hook(
    event_name: str,
    payload: dict,
    *,
    proc_cwd: Path,
    state_root: Path,
    memory_root: Path,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["HARNESS_CODE_ROOT"] = str(_REPO_ROOT)
    env["HARNESS_STATE_ROOT"] = str(state_root)
    env["HARNESS_MEMORY_ROOT"] = str(memory_root)
    env["HARNESS_DATA_ROOT"] = str(state_root / "data")
    env.pop("PYTHONPATH", None)
    return subprocess.run(
        [sys.executable, "-X", "utf8", str(_ENTRY), "claude-code", event_name],
        cwd=str(proc_cwd),
        env=env,
        input=json.dumps(payload, ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=10,
        check=False,
    )


def test_hook_entry_allows_external_project_and_blocks_escapes(tmp_path: Path, seed_compiled) -> None:
    proj = tmp_path / "demo_app"
    proj.mkdir()
    state_root = tmp_path / "state"
    seed_compiled(state_root / "compiled")  # la política compilada vive en `<state_root>/compiled`
    memory_root = tmp_path / "memory"

    # 1. Permite editar archivo dentro del repo activo externo incluso si proc_cwd = HOME (~/)
    ok_proc = _run_hook(
        "PreToolUse",
        {
            "cwd": str(proj),
            "tool_name": "Write",
            "tool_input": {"file_path": str(proj / "main.py"), "content": "print('ok')\n"},
        },
        proc_cwd=Path.home(),
        state_root=state_root,
        memory_root=memory_root,
    )
    assert ok_proc.returncode == 0, ok_proc.stderr

    # 2. Permite editar test válido en ese proyecto
    test_proc = _run_hook(
        "PreToolUse",
        {
            "cwd": str(proj),
            "tool_name": "Edit",
            "tool_input": {
                "file_path": str(proj / "test_main.py"),
                "old_string": "assert 1 == 1",
                "new_string": "assert 1 == 1 and True",
            },
        },
        proc_cwd=Path.home(),
        state_root=state_root,
        memory_root=memory_root,
    )
    assert test_proc.returncode == 0, test_proc.stderr

    # 3. Bloquea escritura fuera del proyecto activo (sibling outside repo)
    esc_proc = _run_hook(
        "PreToolUse",
        {
            "cwd": str(proj),
            "tool_name": "Write",
            "tool_input": {"file_path": str(tmp_path / "outside.py"), "content": "x = 1\n"},
        },
        proc_cwd=Path.home(),
        state_root=state_root,
        memory_root=memory_root,
    )
    assert esc_proc.returncode == 2
    assert "deny" in esc_proc.stdout

    # 4. Bloquea lectura de .env
    env_proc = _run_hook(
        "PreToolUse",
        {
            "cwd": str(proj),
            "tool_name": "Read",
            "tool_input": {"file_path": str(proj / ".env")},
        },
        proc_cwd=Path.home(),
        state_root=state_root,
        memory_root=memory_root,
    )
    assert env_proc.returncode == 2

    # 5. Bloquea edición de copia desplegada ~/AGENTS.md
    dep_proc = _run_hook(
        "PreToolUse",
        {
            "cwd": str(proj),
            "tool_name": "Write",
            "tool_input": {"file_path": str(Path.home() / "AGENTS.md"), "content": "# hack"},
        },
        proc_cwd=Path.home(),
        state_root=state_root,
        memory_root=memory_root,
    )
    assert dep_proc.returncode == 2


def test_hook_entry_user_prompt_no_longer_injects_memory(tmp_path: Path) -> None:
    # U11 / §7.9 (i): el recuerdo automático de harness-memory está apagado; el hook real no mete fichas.
    state_root = tmp_path / "state"
    memory_root = tmp_path / "memory"
    mem = MemoryStore(memory_root / "facts")
    mem.save(
        MemoryFact(
            id="res-orquestacion-ram",
            title="Tope de RAM paralelo",
            domain="lifecycle",
            body="Exigir >= 4.0 GB libres para paralelismo.",
            tags=("ram", "paralelo"),
        )
    )

    proc = _run_hook(
        "UserPromptSubmit",
        {"cwd": str(tmp_path), "prompt": "cual es el limite de ram paralelo"},
        proc_cwd=Path.home(),
        state_root=state_root,
        memory_root=memory_root,
    )
    assert proc.returncode == 0, proc.stderr
    # Sin nada que inyectar (DEC-084: desglosar ya no avisa en una pregunta así) el hook no escribe JSON.
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    ctx = (out.get("hookSpecificOutput") or {}).get("additionalContext", "")
    assert "[memory]" not in ctx
    assert "res-orquestacion-ram" not in ctx
