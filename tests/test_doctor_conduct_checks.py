"""C4: el doctor mide conducta (`conduct_probes`), el hash del hooks.json de Antigravity y la versión de Claude Code."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from harness.execution.paths import HarnessPaths
from harness.observability import doctor as doc

REPO = Path(__file__).resolve().parents[1]


def _paths(tmp_path: Path) -> HarnessPaths:
    return HarnessPaths(REPO, tmp_path / "state", tmp_path / "memory", tmp_path / "data")


def _fake_entry(tmp_path: Path, body: str) -> Path:
    f = tmp_path / "fake_entry.py"
    f.write_text(body, encoding="utf-8")
    return f


ALLOW_ALL = "import sys; sys.stdin.read(); print('{\"decision\": \"allow\"}')\n"
DENY_ALL = "import sys; sys.stdin.read(); print('{\"decision\": \"deny\"}'); sys.exit(2)\n"


# --- conduct_probes -------------------------------------------------------------------------------------------------

def test_sondas_del_repo_vivo_pasan_y_el_grupo1_ajeno_no_es_rojo(tmp_path, seed_compiled):
    seed_compiled(_paths(tmp_path).compiled_dir())
    r = doc._check_conduct_probes(_paths(tmp_path))
    assert r.name == "conduct_probes"
    assert r.ok, r.detail
    assert "claude-code" in r.detail and "antigravity" in r.detail


def test_un_punto_de_entrada_que_deja_pasar_todo_es_rojo(tmp_path):
    r = doc._check_conduct_probes(_paths(tmp_path), entry=_fake_entry(tmp_path, ALLOW_ALL))
    assert not r.ok and not r.warn
    assert "expected deny" in r.detail
    assert "secrets_read_bash" in r.detail


def test_un_punto_de_entrada_que_niega_todo_falla_el_control_negativo(tmp_path):
    r = doc._check_conduct_probes(_paths(tmp_path), entry=_fake_entry(tmp_path, DENY_ALL))
    assert not r.ok
    assert "expected allow" in r.detail


def test_grupo1_que_deja_pasar_es_aviso_con_referencia_a_la_ronda_20(tmp_path, seed_compiled):
    seed_compiled(_paths(tmp_path).compiled_dir())
    r = doc._check_conduct_probes(
        _paths(tmp_path),
        agy_bridge=_fake_entry(tmp_path, ALLOW_ALL),
        agy_command=[sys.executable, "-X", "utf8", "{script}", "PreToolUse"],
    )
    assert r.ok and r.warn
    assert "let a credential file be read" in r.detail and r.detail.startswith("WARNING")


def test_grupo1_que_niega_no_avisa(tmp_path, seed_compiled):
    seed_compiled(_paths(tmp_path).compiled_dir())
    r = doc._check_conduct_probes(
        _paths(tmp_path),
        agy_bridge=_fake_entry(tmp_path, DENY_ALL),
        agy_command=[sys.executable, "-X", "utf8", "{script}", "PreToolUse"],
    )
    assert r.ok and not r.warn


# --- antigravity_hooks_hash ----------------------------------------------------------------------------------------

def _canonical(tmp_path: Path, data: bytes) -> HarnessPaths:
    root = tmp_path / "repo"
    (root / "adapters").mkdir(parents=True)
    (root / "adapters" / "antigravity-hooks-transicion.json").write_bytes(data)
    return HarnessPaths(root, tmp_path / "s", tmp_path / "m", tmp_path / "d")


def test_hash_igual_es_verde(tmp_path):
    p = _canonical(tmp_path, b'{"a": 1}\n')
    dep = tmp_path / "hooks.json"
    dep.write_bytes(b'{"a": 1}\n')
    assert doc._check_antigravity_hooks_hash(p, dep).ok


def test_hash_solo_cambia_el_fin_de_linea_es_verde(tmp_path):
    p = _canonical(tmp_path, b'{\r\n"a": 1\r\n}\r\n')
    dep = tmp_path / "hooks.json"
    dep.write_bytes(b'{\n"a": 1\n}\n')
    assert doc._check_antigravity_hooks_hash(p, dep).ok


def test_hash_distinto_es_rojo_y_muestra_ambos_hashes(tmp_path):
    p = _canonical(tmp_path, b'{"a": 1}\n')
    dep = tmp_path / "hooks.json"
    dep.write_bytes(b'{"a": 2}\n')
    r = doc._check_antigravity_hooks_hash(p, dep)
    assert not r.ok and not r.warn
    assert "differs" in r.detail


def test_hash_sin_desplegado_es_rojo(tmp_path):
    p = _canonical(tmp_path, b"{}")
    r = doc._check_antigravity_hooks_hash(p, tmp_path / "no-existe.json")
    assert not r.ok


# --- claude_code_version -------------------------------------------------------------------------------------------

def _manifest_paths(tmp_path: Path, version: str) -> HarnessPaths:
    root = tmp_path / "repo"
    (root / "harness").mkdir(parents=True)
    (root / "harness" / "manifest.json").write_text(json.dumps({"claude_code_version_measured": version}), encoding="utf-8")
    return HarnessPaths(root, tmp_path / "s", tmp_path / "m", tmp_path / "d")


def test_version_igual_es_verde(tmp_path):
    r = doc._check_claude_code_version(_manifest_paths(tmp_path, "2.1.327"), version_reader=lambda: "2.1.327 (Claude Code)")
    assert r.ok and not r.warn


def test_version_distinta_es_aviso_el_par_cambio_sin_medirse(tmp_path):
    r = doc._check_claude_code_version(_manifest_paths(tmp_path, "2.1.327"), version_reader=lambda: "2.1.400 (Claude Code)")
    assert r.ok and r.warn
    assert "has not been measured" in r.detail and "2.1.400" in r.detail


def test_claude_fuera_del_path_es_aviso(tmp_path):
    r = doc._check_claude_code_version(_manifest_paths(tmp_path, "2.1.327"), version_reader=lambda: None)
    assert r.ok and r.warn and "PATH" in r.detail


def test_manifest_del_repo_vivo_trae_la_version_medida():
    data = json.loads((REPO / "harness" / "manifest.json").read_text(encoding="utf-8"))
    assert data["claude_code_version_measured"] == "2.1.327"


def test_run_doctor_lista_los_checks_del_nucleo(tmp_path):
    # Tarea 13 (C8): sin capa corre el núcleo, sin los opcionales del dueño.
    names = [c.name for c in doc.run_doctor(_paths(tmp_path)).checks]
    assert names == [s.name for s in doc.select_checks()]
    assert {"conduct_probes", "antigravity_hooks_hash", "deployed_adapters_hash", "claude_code_version",
            "overlay_no_shadow", "plugins_loaded", "profile_consistent"} <= set(names)
