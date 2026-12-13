"""Tarea 20, ronda 1 (12): lo que mide el banco no depende de desde dónde se lance.

`harness_self_guard` pregunta solo con un entrypoint con persona conocido; el banco (`sim measure`, `fp-rate`,
`test_every_guard_has_sim`) decide cada caso con el entrypoint del caso (`setup.entrypoint`, por defecto `cli`) y
deja el entorno como estaba. `permission_mode` no vive en el entorno: lo trae el payload de cada caso."""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path

import pytest

CASE = {
    "id": "T-ENTRY",
    "event": {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "py -m harness install"},
              "cwd": "C:\\work\\repo", "permission_mode": "default"},
}


def _decide(tmp_path: Path):
    from harness.__main__ import _fp_bank_decide
    from harness.execution.paths import resolve_paths
    from harness.governance.policy import compile_policy

    compiled = tmp_path / "compiled"
    if not compiled.is_dir():
        core = dataclasses.replace(resolve_paths(), overlay_root=None)
        compile_policy(core.decision_layers(), compiled, profile="projects", agents_md_path=compiled / "AGENTS.md")
    return _fp_bank_decide(core_only=True, compiled_src=compiled)


def _self_decisions(rows: list[dict]) -> list[str]:
    return sorted({r["decision"] for r in rows if r.get("guard_id") == "harness_self_guard"})


@pytest.mark.parametrize("entry", ["sdk-cli", "claude-desktop", None])
def test_el_entrypoint_de_quien_mide_no_cambia_la_decision(tmp_path, monkeypatch, entry):
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    if entry is None:
        monkeypatch.delenv("CLAUDE_CODE_ENTRYPOINT", raising=False)
    else:
        monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", entry)
    assert _self_decisions(_decide(tmp_path)(CASE)) == ["ask"]
    assert os.environ.get("CLAUDE_CODE_ENTRYPOINT") == entry  # el entorno vuelve a como estaba


def test_un_caso_puede_declarar_su_entrypoint(tmp_path, monkeypatch):
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")
    case = {**CASE, "setup": {"entrypoint": "sdk-cli"}}
    assert _self_decisions(_decide(tmp_path)(case)) == ["deny"]
