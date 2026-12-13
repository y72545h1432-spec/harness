"""Tarea 20, arreglo B: el presupuesto del `AGENTS.md` no depende del fin de línea.

Con `core.autocrlf=true`, Windows suma 1 B por línea al sacar el fichero: 2559 B en el repo medían 2580 en la carpeta
y `constitution_budget` daba ROJO falso. `constitution_budget` (policy) y `agents_md_budget` (doctor) miden los bytes
con los fines de línea normalizados a LF: el mismo texto con LF y con CRLF da el mismo veredicto."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.execution.paths import HarnessPaths
from harness.governance.policy import DecisionStore, compile_policy, lf_size, verify_policy
from harness.observability.doctor import MAX_AGENTS_MD_BYTES, _check_agents_md_budget


def _text(n_bytes: int) -> str:
    """Texto de `n_bytes` en LF con muchas líneas (cada una suma 1 B al pasar a CRLF)."""
    line = "regla corta\n"
    body = line * (n_bytes // len(line))
    return body + "x" * (n_bytes - len(body.encode("utf-8")))


def test_lf_size_ignora_los_cr(tmp_path):
    lf, crlf = tmp_path / "lf.md", tmp_path / "crlf.md"
    lf.write_bytes(b"a\nb\n")
    crlf.write_bytes(b"a\r\nb\r\n")
    assert lf_size(lf) == lf_size(crlf) == 4


def _paths(root: Path, tmp_path: Path) -> HarnessPaths:
    return HarnessPaths(code_root=root, state_root=tmp_path / "state", memory_root=tmp_path / "m",
                        data_root=tmp_path / "d")


@pytest.mark.parametrize("eol", [b"\n", b"\r\n"])
def test_doctor_agents_md_budget_igual_con_lf_y_crlf(tmp_path, eol):
    root = tmp_path / "repo"
    root.mkdir()
    agents = root / "AGENTS.md"
    text = _text(MAX_AGENTS_MD_BYTES).encode("utf-8")
    agents.write_bytes(text.replace(b"\n", eol))
    assert agents.stat().st_size > MAX_AGENTS_MD_BYTES or eol == b"\n"
    assert _check_agents_md_budget(_paths(root, tmp_path)).ok is True
    agents.write_bytes((text + b"y").replace(b"\n", eol))
    assert _check_agents_md_budget(_paths(root, tmp_path)).ok is False


def _compiled(tmp_path: Path) -> tuple[HarnessPaths, Path]:
    root = tmp_path / "repo"
    (root / "skills").mkdir(parents=True)
    (root / "skills" / "manifest.json").write_text(json.dumps({"keep_core": []}), encoding="utf-8")
    paths = _paths(root, tmp_path)
    store = DecisionStore(paths.base_ledger())
    for i in range(12):
        store.set_decision(f"rule.r{i}", "rule", f"Regla {i}",
                           {"order": i, "label": f"Regla {i}", "directive": f"Haz la cosa número {i} bien.",
                            "profiles": ["general", "projects"]}, "prueba")
    agents = paths.agents_md_out()
    compile_policy(paths.decision_layers(), paths.compiled_dir(), profile=paths.profile, agents_md_path=agents)
    return paths, agents


@pytest.mark.parametrize("eol", [b"\n", b"\r\n"])
def test_constitution_budget_igual_con_lf_y_crlf(tmp_path, eol):
    paths, agents = _compiled(tmp_path)
    lf = agents.read_bytes().replace(b"\r\n", b"\n")
    assert lf.count(b"\n") > 10
    agents.write_bytes(lf.replace(b"\n", eol))  # lo que deja `core.autocrlf=true` en la carpeta
    budget = {c.name: c for c in verify_policy(paths, max_agents_bytes=len(lf)).checks}["constitution_budget"]
    assert budget.ok is True, budget.detail
    assert {c.name: c for c in verify_policy(paths).checks}["compiled_sync"].ok is True
    tight = {c.name: c for c in verify_policy(paths, max_agents_bytes=len(lf) - 1).checks}["constitution_budget"]
    assert tight.ok is False
