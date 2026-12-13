"""Cada rol de la decisión `model.roles` llega tal cual a `models.json` al compilar; el núcleo sin capa no trae roles.

Con el router quitado nadie resuelve un rol en código: el modelo de cada rol es dato de la capa y se lee de `models.json`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def toy_models(toy_compiled: Path) -> dict:
    return json.loads((toy_compiled / "models.json").read_text(encoding="utf-8"))


# rol -> (modelo, tope de lectura, tope de salida); None si el rol no lo declara
@pytest.mark.parametrize("role, expected", [
    ("builder", ("toy-medium", 20000, 3000)),
    ("clerk", ("toy-small", 9000, 1000)),
    ("architect", ("toy-large", 40000, None)),
    ("bare", ("toy-medium", None, None)),
])
def test_each_role_points_to_its_declared_model(role: str, expected: tuple, toy_models: dict) -> None:
    entry = toy_models["model.roles"][role]
    assert entry["provider"] == "toy-cloud"
    assert (entry["model_id"], entry.get("max_read_tokens"), entry.get("max_output_tokens")) == expected


def test_core_policy_alone_has_no_roles(tmp_path: Path) -> None:
    from harness.execution.paths import resolve_paths
    from harness.governance.policy import compile_policy

    out = tmp_path / "compiled"
    compile_policy(resolve_paths(_REPO).decision_layers()[:1], out, agents_md_path=out / "AGENTS.md")
    assert "model.roles" not in json.loads((out / "models.json").read_text(encoding="utf-8"))
