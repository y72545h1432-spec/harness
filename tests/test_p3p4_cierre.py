"""Cierre de P3+P4 (ronda 7): los huecos que la segunda sonda de Claude encontró tras la ronda 6.

- Una clave dentro de una LISTA de rutas de una herramienta MCP pasaba (`paths: [...]`).
- `git switch --discard-changes` / `--force` tira cambios sin pedir confirmación.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.governance.guards import _match_irreversible_command, build_default_registry
from harness.tools.events import DecisionKind, DriverSpec, EventType, normalize_event

_ROOT = Path(__file__).resolve().parents[1]
_DRV = DriverSpec.from_dict(json.loads((_ROOT / "adapters" / "drivers" / "antigravity.json").read_text(encoding="utf-8")))
_SSH = "~/.ssh/id_" + "rsa"


def _decide(tmp: Path, name: str, args: dict) -> DecisionKind:
    reg = build_default_registry(repo_root=tmp, state_root=tmp / "s", enable_ola2_guards=True, enable_resilience_guards=True)
    ev = normalize_event(_DRV, EventType.PRE_TOOL, {"toolCall": {"name": name, "args": args}, "cwd": str(tmp)})
    return reg.evaluate(ev).final_decision


@pytest.mark.parametrize("arguments", [
    {"paths": ["README.md", _SSH]},
    {"input_files": [{"name": "a", "location": _SSH}]},
    {"sources": [_SSH]},
])
def test_mcp_con_clave_en_una_lista_se_niega(arguments, tmp_path):
    assert _decide(tmp_path, "call_mcp_tool", {"ServerName": "fs", "ToolName": "read_many", "Arguments": arguments}) is DecisionKind.DENY


def test_mcp_con_lista_benigna_pasa(tmp_path):
    args = {"ServerName": "fs", "ToolName": "read_many", "Arguments": {"paths": ["README.md", "docs/a.md"]}}
    assert _decide(tmp_path, "call_mcp_tool", args) is DecisionKind.ALLOW


@pytest.mark.parametrize(("cmd", "expected"), [
    ("git switch --discard-changes main", "git_switch_discard"),
    ("git switch -f main", "git_switch_discard"),
    ("git switch --force main", "git_switch_discard"),
    ("git switch main", None),
    ("git switch -c nueva", None),
])
def test_git_switch_que_tira_cambios_es_irreversible(cmd, expected):
    assert _match_irreversible_command(cmd) == expected
