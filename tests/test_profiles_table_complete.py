"""La tabla de C12 (`knowledge/profiles.md`) cubre cada pieza de la base con su marca real (Tarea 15A).

Falla si una guarda, decisión o skill del núcleo falta en la tabla, si la tabla nombra una que ya no existe o si
la marca no coincide. Solo cuenta piezas de la base: las de la capa no marcan perfil."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

from harness.governance.guards import build_default_registry
from harness import hook_cli
from harness.hook_cli import HOOK_DENIALS
from harness.tools.deploy import load_skill_plan

REPO = Path(__file__).resolve().parents[1]
TABLE = REPO / "knowledge" / "profiles.md"
ALWAYS = "always-on"
# Funciones de `hook_cli` que arman la respuesta `deny` por dentro: se cuentan sus llamadores, no ellas.
_DENY_HELPERS = {"_deny_response", "_emit_deny"}
_ROW = re.compile(r"^\|\s*(guard|hook|decision|skill)\s*\|\s*`([^`]+)`\s*\|\s*([^|]+?)\s*\|\s*(.+?)\s*\|\s*$")


def _mark(profiles) -> str:
    return ALWAYS if profiles is None else ", ".join(profiles)


def _table() -> dict[str, dict[str, str]]:
    rows: dict[str, dict[str, str]] = {"guard": {}, "hook": {}, "decision": {}, "skill": {}}
    for line in TABLE.read_text(encoding="utf-8").splitlines():
        m = _ROW.match(line)
        if m:
            kind, piece, mark, why = m.groups()
            assert piece not in rows[kind], f"{kind} {piece} repetida en la tabla"
            assert why.strip(), f"{kind} {piece}: falta la línea de por qué"
            rows[kind][piece] = mark
    return rows


def _base_guards(tmp_path: Path) -> dict[str, str]:
    reg = build_default_registry(
        compiled_policy_dir=tmp_path / "compiled", state_root=tmp_path / "state",
        enable_ola2_guards=True, enable_resilience_guards=True, owner_vetos_path=tmp_path / "vetos.json",
    )
    return {g.id: _mark(None if g.always_on else g.profiles) for g in reg.list_guards() if reg.is_base(g.id)}


def test_profiles_table_complete(tmp_path: Path) -> None:
    table = _table()
    assert "approved by the maintainer" in TABLE.read_text(encoding="utf-8")

    assert table["guard"] == _base_guards(tmp_path)
    assert table["hook"] == {gid: ALWAYS for gid in HOOK_DENIALS}

    ledger = json.loads((REPO / "policy" / "decisions.json").read_text(encoding="utf-8"))
    decisions = {d["topic_key"]: _mark(d["spec"]["profiles"]) for d in ledger if d["status"] == "active"}
    assert table["decision"] == decisions

    plan = load_skill_plan(REPO / "skills")
    assert table["skill"] == {name: _mark(profiles) for name, profiles in plan.keep_core}


def _denying_functions() -> set[str]:
    """Funciones de `hook_cli` que niegan sin pasar por el registro: leen la plantilla `deny` del driver
    (`.get("deny")`) o llaman a un ayudante que la arma."""
    tree = ast.parse(Path(hook_cli.__file__).read_text(encoding="utf-8"))
    found: set[str] = set()
    for fn in tree.body:
        if not isinstance(fn, ast.FunctionDef) or fn.name in _DENY_HELPERS:
            continue
        for node in ast.walk(fn):
            if not isinstance(node, ast.Call):
                continue
            callee = node.func
            name = callee.id if isinstance(callee, ast.Name) else getattr(callee, "attr", "")
            reads_deny = name == "get" and any(isinstance(a, ast.Constant) and a.value == "deny" for a in node.args)
            if name in _DENY_HELPERS or reads_deny:
                found.add(fn.name)
    return found


def test_every_hook_denial_is_declared() -> None:
    # Una negativa nueva en el hook (fuera del registro) tiene que declararse en `HOOK_DENIALS` y en la tabla.
    assert _denying_functions() == set(HOOK_DENIALS.values())
