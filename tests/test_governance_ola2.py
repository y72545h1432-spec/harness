from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from harness.governance.guards import (
    ALL_SIM_ENTRIES,
    build_default_registry,
    credentials_guard,
    unfold_prompt_guard,
    make_confirm_guard,
    make_permissions_guard,
    secrets_scan_guard,
)
from harness.governance.policy import DecisionStore, compile_policy
from harness.governance.secrets_scan import ConfirmTokenStore
from harness.tools.events import DecisionKind, EventType, HarnessEvent, RuntimeKind


def test_env_dump_and_inline_secrets_guards(tmp_path: Path) -> None:
    # Env: dump bloqueado en credentials_guard
    ev_env = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        tool_name="PowerShell",
        tool_input={"command": "Get-ChildItem Env:"},
    )
    assert credentials_guard(ev_env).decision is DecisionKind.DENY

    ev_printenv = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        tool_name="Bash",
        tool_input={"command": "printenv"},
    )
    assert credentials_guard(ev_printenv).decision is DecisionKind.DENY

    # echo inocuo sigue permitido
    ev_echo = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        tool_name="Bash",
        tool_input={"command": 'git commit -m "nota sobre env y tokens"'},
    )
    assert credentials_guard(ev_echo).decision is DecisionKind.ALLOW
    assert secrets_scan_guard(ev_echo).decision is DecisionKind.ALLOW

    # Token inline al escribir código -> DENY
    fake_tok = "sk-ant-" + "api03-1234567890abcdef"
    ev_secret_write = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        tool_name="Write",
        tool_input={"file_path": str(tmp_path / "cfg.py"), "content": f"KEY = '{fake_tok}'\n"},
    )
    assert secrets_scan_guard(ev_secret_write).decision is DecisionKind.DENY


@pytest.mark.parametrize(("tool", "tool_input"), [
    ("Edit", lambda t: {"old_string": "a", "new_string": t}),
    ("MultiEdit", lambda t: {"edits": [{"old_string": "a", "new_string": "b"}, {"old_string": "c", "new_string": t}]}),
    ("NotebookEdit", lambda t: {"notebook_path": "n.ipynb", "new_source": t}),
    ("NotebookEdit", lambda t: {"notebook_path": "n.ipynb", "new_source": t, "content": "x"}),
])
def test_secrets_scan_reads_every_text_a_file_tool_writes(tool: str, tool_input) -> None:
    def decide(text: str) -> DecisionKind:
        return secrets_scan_guard(HarnessEvent(
            EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, tool_name=tool, tool_input=tool_input(text))).decision

    assert decide("KEY = '" + "gh" + "p_" + "a" * 36 + "'") is DecisionKind.DENY
    assert decide("KEY = os.environ['GITHUB_TOKEN']") is DecisionKind.ALLOW


def test_secrets_scan_ignores_the_text_being_replaced() -> None:
    """Quitar una clave de un fichero no se frena: solo cuenta lo que queda escrito."""
    tok = "gh" + "p_" + "a" * 36
    for tool, ti in (("Edit", {"old_string": tok, "new_string": ""}),
                     ("MultiEdit", {"edits": [{"old_string": tok, "new_string": "x"}]})):
        ev = HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, tool_name=tool, tool_input=ti)
        assert secrets_scan_guard(ev).decision is DecisionKind.ALLOW


def test_permissions_guard_scope_and_none_repo_root(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    dec = repo / "policy" / "decisions.json"
    comp = repo / "policy" / "compiled"
    store = DecisionStore(dec)
    store.set_decision(
        "perm.write_scope",
        "permission",
        "Frontera",
        {"workspace": "allow", "temp": "allow", "outside_repo": "deny"},
        "Test",
    )
    compile_policy(dec, comp)

    # Sin repo_root siempre ALLOW
    g_none = make_permissions_guard(repo_root=None, compiled_permissions_path=comp / "permissions.json")
    outside_ev = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        tool_name="Write",
        tool_input={"file_path": str(tmp_path / "fuera.txt"), "content": "x"},
    )
    assert g_none(outside_ev).decision is DecisionKind.ALLOW

    g = make_permissions_guard(repo_root=repo, compiled_permissions_path=comp / "permissions.json")
    inside_ev = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        tool_name="Write",
        tool_input={"file_path": str(repo / "src.py"), "content": "x"},
    )
    temp_ev = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        tool_name="Write",
        tool_input={"file_path": str(tmp_path / "temp" / "scratch.py"), "content": "x"},
    )
    assert g(inside_ev).decision is DecisionKind.ALLOW
    assert g(temp_ev).decision is DecisionKind.ALLOW
    assert g(outside_ev).decision is DecisionKind.DENY


def test_permissions_guard_named_exceptions_outside_repo(tmp_path: Path, monkeypatch) -> None:
    """DEC-049 con excepciones con nombre: la memoria y el buzón del dueño se escriben desde
    cualquier carpeta; lo demás fuera del repo sigue negado (dueño, 2026-12-09)."""
    home = tmp_path / "home"
    memory = home / ".claude" / "projects" / "C--" / "memory"
    buzon = home / "inbox"
    memory.mkdir(parents=True)
    buzon.mkdir(parents=True)
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    repo = tmp_path / "repo"
    repo.mkdir()
    dec = repo / "policy" / "decisions.json"
    comp = repo / "policy" / "compiled"
    DecisionStore(dec).set_decision(
        "perm.write_scope",
        "permission",
        "Frontera",
        {
            "workspace": "allow",
            "temp": "allow",
            "outside_repo": "deny",
            "outside_repo_allow": ["~/.claude/projects/C--/memory/", "~/inbox/owner.md"],
        },
        "Test",
    )
    compile_policy(dec, comp)
    g = make_permissions_guard(repo_root=repo, compiled_permissions_path=comp / "permissions.json")

    def decide(path: Path | str, tool: str = "Write"):
        ev = HarnessEvent(
            EventType.PRE_TOOL,
            RuntimeKind.CLAUDE_CODE,
            tool_name=tool,
            tool_input={"file_path": str(path), "content": "x"},
        )
        return g(ev).decision

    # Lo nombrado pasa: una ficha y el índice de la memoria, y el buzón del dueño.
    assert decide(memory / "una-ficha.md") is DecisionKind.ALLOW
    assert decide(memory / "hubs" / "INDICE.md", "Edit") is DecisionKind.ALLOW
    assert decide(buzon / "owner.md", "Edit") is DecisionKind.ALLOW
    # Lo de al lado no: otro archivo del buzón, la carpeta de arriba, un prefijo parecido.
    assert decide(buzon / "OTRO.md") is DecisionKind.DENY
    assert decide(home / ".claude" / "projects" / "C--" / "otra.md") is DecisionKind.DENY
    assert decide(home / ".claude" / "projects" / "C--" / "memory-falsa" / "x.md") is DecisionKind.DENY
    assert decide(str(memory) + "-x/y.md") is DecisionKind.DENY
    # Salir con «..» desde la carpeta nombrada no vale.
    assert decide(str(memory / ".." / ".." / "settings.json")) is DecisionKind.DENY
    assert decide(home / ".claude" / "settings.json") is DecisionKind.DENY
    # El buzón nombrado es un archivo, no una carpeta.
    assert decide(buzon / "owner.md" / "x") is DecisionKind.DENY


def test_permissions_guard_exception_list_malformed_fails_closed(tmp_path: Path) -> None:
    """Si la lista de excepciones no es una lista de textos, no abre nada."""
    repo = tmp_path / "repo"
    repo.mkdir()
    dec = repo / "policy" / "decisions.json"
    comp = repo / "policy" / "compiled"
    DecisionStore(dec).set_decision(
        "perm.write_scope",
        "permission",
        "Frontera",
        {"workspace": "allow", "temp": "allow", "outside_repo": "deny", "outside_repo_allow": str(tmp_path)},
        "Test",
    )
    compile_policy(dec, comp)
    g = make_permissions_guard(repo_root=repo, compiled_permissions_path=comp / "permissions.json")
    ev = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        tool_name="Write",
        tool_input={"file_path": str(tmp_path / "fuera.txt"), "content": "x"},
    )
    assert g(ev).decision is DecisionKind.DENY


def test_unfold_prompt_guard_selective() -> None:
    short_ev = HarnessEvent(EventType.PRE_PROMPT, RuntimeKind.CLAUDE_CODE, prompt="hazlo")
    open_ev = HarnessEvent(
        EventType.PRE_PROMPT,
        RuntimeKind.CLAUDE_CODE,
        prompt="Arregla este fallo en el modulo y revisa todos los archivos relacionados",
    )
    assert unfold_prompt_guard(short_ev).decision is DecisionKind.ALLOW
    assert unfold_prompt_guard(open_ev).decision is DecisionKind.WARN


def test_confirm_guard_anti_loopjacking_replay_and_ttl(tmp_path: Path) -> None:
    repo = tmp_path / "gitrepo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(repo), check=True, capture_output=True)
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), check=True, capture_output=True)

    state = tmp_path / "state"
    tokens = ConfirmTokenStore(state)
    guard = make_confirm_guard(state_root=state)

    tool_input = {"command": "git reset --hard"}
    no_nonce = HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, cwd=str(repo), tool_name="Bash", tool_input=tool_input)
    assert guard(no_nonce).decision is DecisionKind.DENY

    # U21: con un nonce valido emitido directamente la puerta sigue cerrada, y no se consume
    issued = tokens.issue_token(repo, "Bash", tool_input, ttl_seconds=120.0)
    with_nonce = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        cwd=str(repo),
        tool_name="Bash",
        tool_input={"command": "git reset --hard", "confirm_nonce": issued["nonce"]},
    )
    assert guard(with_nonce).decision is DecisionKind.DENY
    assert guard(with_nonce).decision is DecisionKind.DENY
    ok_direct, _ = tokens.verify_and_consume(issued["nonce"], repo, "Bash", tool_input)
    assert ok_direct is True  # el almacen sigue funcionando como clase; ya no es una puerta

    # Mutacion TOCTOU del repo tras emitir -> DENY
    issued2 = tokens.issue_token(repo, "Bash", tool_input, ttl_seconds=120.0)
    (repo / "app.py").write_text("x = 999" + chr(10), encoding="utf-8")
    mutated_ev = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        cwd=str(repo),
        tool_name="Bash",
        tool_input={"command": "git reset --hard", "confirm_nonce": issued2["nonce"]},
    )
    assert guard(mutated_ev).decision is DecisionKind.DENY

    # TTL expirado -> DENY
    expired = tokens.issue_token(repo, "Bash", tool_input, ttl_seconds=10.0, now=1000.0)
    ok_exp, msg_exp = tokens.verify_and_consume(expired["nonce"], repo, "Bash", tool_input, now=1020.0)
    assert ok_exp is False and "expired" in msg_exp.lower()

    # Registro completo Ola 2 contiene 10 guardas y 10 fichas SIM
    reg_ola2 = build_default_registry(repo_root=repo, state_root=state, enable_ola2_guards=True)
    assert len(ALL_SIM_ENTRIES) == 10
    assert {g.id for g in reg_ola2.list_guards()} >= {
        "permissions_guard",
        "unfold_prompt_guard",
        "confirm_guard",
        "secrets_scan_guard",
    }
