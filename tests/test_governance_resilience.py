"""Pruebas de los 4 blindajes de resiliencia (SIM-011..014) y latencia p90 < 50 ms."""

from __future__ import annotations

import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

from harness.governance import (
    EXTENDED_SIM_ENTRIES,
    RESILIENCE_SIM_ENTRIES,
    build_default_registry,
    extract_side_constraints,
    handle_runtime_event,
    make_doom_loop_guard,
    package_install_guard,
    placeholder_truncation_guard,
)
from harness.tools.events import DecisionKind, EventType, HarnessEvent, RuntimeKind


def test_placeholder_and_truncation_guard(tmp_path: Path) -> None:
    # 1. Lazy TODO en módulo de producción -> WARN
    ev_todo = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        tool_name="Edit",
        tool_input={
            "file_path": str(tmp_path / "app.py"),
            "old_string": "def f():\n    return 1",
            "new_string": "def f():\n    # TODO: implement real logic\n    return 1",
        },
    )
    assert placeholder_truncation_guard(ev_todo).decision is DecisionKind.WARN

    # 2. Write de .py truncado (SyntaxError) -> WARN
    ev_trunc = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        tool_name="Write",
        tool_input={
            "file_path": str(tmp_path / "broken.py"),
            "content": "def compute(x):\n    return (x + 1\n",
        },
    )
    dec_trunc = placeholder_truncation_guard(ev_trunc)
    assert dec_trunc.decision is DecisionKind.WARN
    assert "SyntaxError" in dec_trunc.reason

    # 3. Código Python válido -> ALLOW (0 FP)
    ev_ok = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        tool_name="Write",
        tool_input={
            "file_path": str(tmp_path / "clean.py"),
            "content": "def compute(x: int) -> int:\n    return x + 1\n",
        },
    )
    assert placeholder_truncation_guard(ev_ok).decision is DecisionKind.ALLOW

    # 4. Docs (.md) y tests (test_*.py) con placeholders -> ALLOW (0 FP)
    ev_doc = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        tool_name="Write",
        tool_input={
            "file_path": str(tmp_path / "README.md"),
            "content": "# TODO: implement docs\n",
        },
    )
    ev_test = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        tool_name="Write",
        tool_input={
            "file_path": str(tmp_path / "test_app.py"),
            "content": "# TODO: implement extra test\ndef test_ok(): assert True\n",
        },
    )
    assert placeholder_truncation_guard(ev_doc).decision is DecisionKind.ALLOW
    assert placeholder_truncation_guard(ev_test).decision is DecisionKind.ALLOW


def test_package_install_guard_blocks_slopsquatting_and_allows_declared(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "pyproject.toml").write_text(
        '[project]\nname = "demo"\ndependencies = ["httpx>=0.27"]\n',
        encoding="utf-8",
    )
    (proj / "package.json").write_text(
        json.dumps({"dependencies": {"lucide-react": "^0.400.0"}}),
        encoding="utf-8",
    )

    # Paquetes no declarados -> ASK: lo decide la persona
    bad_pip = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        cwd=str(proj),
        tool_name="Bash",
        tool_input={"command": "py -X utf8 -m pip install fake-ai-helper-pkg"},
    )
    bad_npm = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        cwd=str(proj),
        tool_name="Bash",
        tool_input={"command": "npm install phantom-react-kit"},
    )
    assert package_install_guard(bad_pip).decision is DecisionKind.ASK
    assert package_install_guard(bad_npm).decision is DecisionKind.ASK

    # Paquetes declarados y comandos locales/manifiesto -> ALLOW (0 FP)
    ok_cases = [
        "pip install -e .",
        "pip install -r requirements.txt",
        "npm install",
        "npm install lucide-react",
        "uv add httpx",
    ]
    for cmd in ok_cases:
        ev = HarnessEvent(
            EventType.PRE_TOOL,
            RuntimeKind.CLAUDE_CODE,
            cwd=str(proj),
            tool_name="Bash",
            tool_input={"command": cmd},
        )
        assert package_install_guard(ev).decision is DecisionKind.ALLOW, cmd


def test_doom_loop_guard_warns_after_streak_and_resets_on_pass(tmp_path: Path) -> None:
    guard = make_doom_loop_guard(tmp_path / "state", threshold=3)
    target = str(tmp_path / "mod.py")

    for expected in (DecisionKind.ALLOW, DecisionKind.ALLOW, DecisionKind.WARN):
        ev = HarnessEvent(
            EventType.PRE_TOOL,
            RuntimeKind.CLAUDE_CODE,
            session_id="s-loop",
            tool_name="Edit",
            tool_input={"file_path": target, "old_string": "a", "new_string": "b"},
        )
        assert guard(ev).decision is expected

    # Verificación verde reinicia racha
    pass_ev = HarnessEvent(
        EventType.POST_TOOL,
        RuntimeKind.CLAUDE_CODE,
        session_id="s-loop",
        tool_name="Bash",
        tool_input={"command": "py -X utf8 -m pytest -q"},
        raw={"tool_output": "5 passed in 0.41s"},
    )
    assert guard(pass_ev).decision is DecisionKind.ALLOW

    next_edit = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        session_id="s-loop",
        tool_name="Edit",
        tool_input={"file_path": target, "old_string": "b", "new_string": "c"},
    )
    assert guard(next_edit).decision is DecisionKind.ALLOW

    # 3 fallos consecutivos de verificación -> WARN
    for expected in (DecisionKind.ALLOW, DecisionKind.ALLOW, DecisionKind.WARN):
        fail_ev = HarnessEvent(
            EventType.POST_TOOL,
            RuntimeKind.CLAUDE_CODE,
            session_id="s-loop",
            tool_name="Bash",
            tool_input={"command": "py -X utf8 -m pytest -q"},
            raw={"tool_output": "1 failed, 2 passed"},
        )
        assert guard(fail_ev).decision is expected


def test_doom_loop_una_verificacion_del_arnes_reinicia_la_racha_en_cualquier_idioma(tmp_path: Path) -> None:
    def streak(output: str) -> DecisionKind:
        guard = make_doom_loop_guard(tmp_path / output[:9].strip("[ ") / "state", threshold=2)
        edit = HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, session_id="s", tool_name="Edit",
                            tool_input={"file_path": "a.py", "old_string": "a", "new_string": "b"})
        guard(edit)
        guard(HarnessEvent(EventType.POST_TOOL, RuntimeKind.CLAUDE_CODE, session_id="s", tool_name="Bash",
                           tool_input={"command": "py -m harness doctor"}, raw={"tool_output": output}))
        return guard(edit).decision

    assert streak("[OK  ] chain: 12 links\n[OK  ] budget: 3 kB\nWhatever the summary says") is DecisionKind.ALLOW
    assert streak("[FAIL] chain: broken\n[OK  ] budget: 3 kB\n") is DecisionKind.WARN
    assert streak("nothing was checked") is DecisionKind.WARN


def test_pre_compact_injects_side_constraints_within_budget_and_p90(tmp_path: Path, toy_compiled: Path) -> None:
    proj = tmp_path / "app"
    proj.mkdir()
    (proj / "SPEC.md").write_text(
        "# SPEC\n- Nunca romper compatibilidad JSON\n- No tocar base de datos externa\n",
        encoding="utf-8",
    )
    perms = toy_compiled / "permissions.json"

    snippet = extract_side_constraints(proj, compiled_permissions_path=perms, max_tokens=200)
    assert "[side-constraints]" in snippet
    assert "Nunca romper compatibilidad JSON" in snippet
    assert "perm.edit_tests=toy_mode" in snippet
    assert "perm.write_scope.outside_repo=deny" in snippet  # de la base
    assert len(snippet) <= 800

    reg = build_default_registry(
        repo_root=proj,
        state_root=tmp_path / "state",
        compiled_policy_dir=toy_compiled,
        enable_ola2_guards=True,
        enable_resilience_guards=True,
    )
    assert len(RESILIENCE_SIM_ENTRIES) == 4
    # 14 + SIM-021 (tool_boundary_guard, P3) + SIM-024..026 (content_guards, Ola 4.3 T4) + SIM-028..029 (DEC-084)
    assert len(EXTENDED_SIM_ENTRIES) == 22  # + SIM-032 (desglosar, leyes del UX) + SIM-033 (harness_self_guard)

    code, resp = handle_runtime_event(
        "claude-code",
        EventType.PRE_COMPACT,
        {"cwd": str(proj)},
        reg,
        compiled_permissions_path=perms,
    )
    assert code == 0
    ctx = resp["hookSpecificOutput"]["additionalContext"]
    assert "[side-constraints]" in ctx

    # Verifica latencia p90 < 50 ms
    samples_ms: list[float] = []
    probe = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        cwd=str(proj),
        session_id="perf",
        tool_name="Write",
        tool_input={"file_path": str(proj / "ok.py"), "content": "x = 1\n"},
    )
    for _ in range(25):
        t0 = time.perf_counter()
        reg.evaluate(probe)
        samples_ms.append((time.perf_counter() - t0) * 1000.0)
    p90 = sorted(samples_ms)[int(0.9 * len(samples_ms))]
    assert p90 < 50.0, f"p90 demasiado alto: {p90:.2f}ms"

    # Prueba CLI vía _hook_entry.py con PreCompact
    entry = Path(__file__).resolve().parents[1] / "harness" / "_hook_entry.py"
    shutil.copytree(toy_compiled, tmp_path / "state" / "compiled", dirs_exist_ok=True)
    # Sin capa, el compilado vive en el state_root (quitar la variable dejaría mandar a la config de esta máquina).
    env = {**os.environ, "HARNESS_STATE_ROOT": str(tmp_path / "state"), "HARNESS_OVERLAY": "none"}
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", str(entry), "claude-code", "PreCompact"],
        cwd=str(Path.home()),
        env=env,
        input=json.dumps({"cwd": str(proj)}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "[side-constraints]" in proc.stdout and "perm.edit_tests=toy_mode" in proc.stdout
