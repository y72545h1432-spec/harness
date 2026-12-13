"""U21: confirm_guard no acepta ningún nonce hasta G11 + SIM owner_turn_interactive."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from harness.governance import guards
from harness.governance.guards import make_confirm_guard
from harness.governance.secrets_scan import ConfirmTokenStore
from harness.tools.events import DecisionKind, EventType, HarnessEvent, RuntimeKind

REPO_ROOT = Path(__file__).resolve().parents[1]
IRREVERSIBLE = {"command": "git reset " + "--hard"}


def _ev(cwd: Path, tool_input: dict) -> HarnessEvent:
    return HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, cwd=str(cwd), tool_name="Bash", tool_input=tool_input)


def test_nonce_emitido_con_py_c_directo_no_abre_la_puerta(tmp_path: Path) -> None:
    state = tmp_path / "state"
    issued = ConfirmTokenStore(state).issue_token(tmp_path, "Bash", IRREVERSIBLE, ttl_seconds=120.0)
    guard = make_confirm_guard(state_root=state)
    d = guard(_ev(tmp_path, {**IRREVERSIBLE, "confirm_nonce": issued["nonce"]}))
    assert d.decision is DecisionKind.DENY
    assert "no approval given here counts" in d.reason and "terminal" in d.reason


def test_nonce_valido_por_entorno_tambien_deniega(tmp_path: Path, monkeypatch) -> None:
    state = tmp_path / "state"
    issued = ConfirmTokenStore(state).issue_token(tmp_path, "Bash", IRREVERSIBLE, ttl_seconds=120.0)
    monkeypatch.setenv("HARNESS_CONFIRM_NONCE", issued["nonce"])
    guard = make_confirm_guard(state_root=state)
    assert guard(_ev(tmp_path, IRREVERSIBLE)).decision is DecisionKind.DENY


def test_el_subcomando_confirm_issue_ya_no_existe() -> None:
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "harness", "confirm", "issue", "--cwd", ".", "--tool", "Bash"],
        cwd=str(REPO_ROOT), capture_output=True, text=True,
    )
    assert proc.returncode != 0


def test_accion_no_irreversible_sigue_permitida(tmp_path: Path) -> None:
    guard = make_confirm_guard(state_root=tmp_path / "state")
    assert guard(_ev(tmp_path, {"command": "git status"})).decision is DecisionKind.ALLOW


def test_la_constante_esta_apagada() -> None:
    assert guards.NONCES_ACCEPTED is False
