"""C8 (Tarea 13): el doctor es un registro de chequeos con opcionales que declara la capa (`doctor.extra_checks`).

Cada prueba arma una capa y un home de juguete en `tmp_path`; nunca usa la capa real del dueño ni su home.
"""
from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from harness import __main__ as cli
from harness.execution.config import VALID_EXTRA_CHECKS, ConfigError
from harness.execution.paths import HarnessPaths
from harness.observability import doctor as doc
from harness.tools.deploy import deploy_namespace, overlay_shadow_problems

REPO = Path(__file__).resolve().parents[1]

CORE = (
    "layers_present", "layer_boundaries", "agents_md_budget", "no_broken_doc_refs", "no_legacy_refs",
    "clean_boundaries", "overlay_no_shadow", "plugins_loaded", "plugin_cache", "disk_free", "conduct_probes",
    "antigravity_hooks_hash", "deployed_adapters_hash", "claude_code_version", "profile_consistent",
    "hook_import_target", "prepush_hook_active",
)
OPTIONAL = ("owner_vetos_compiled", "veto_patterns_compile", "mirror_fresh")
MACHINE = ("disk_free", "plugin_cache", "claude_code_version", "deployed_adapters_hash", "antigravity_hooks_hash",
           "profile_consistent", "hook_import_target", "prepush_hook_active")


@pytest.fixture()
def toy_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Home, raíces y caché de plugins de juguete; sin capa hasta que la prueba ponga una."""
    home = tmp_path / "home"
    home.mkdir()
    for var in ("USERPROFILE", "HOME"):
        monkeypatch.setenv(var, str(home))
    for var, sub in (("HARNESS_STATE_ROOT", "state"), ("HARNESS_MEMORY_ROOT", "memory"), ("HARNESS_DATA_ROOT", "data")):
        monkeypatch.setenv(var, str(tmp_path / sub))
    monkeypatch.setenv("HARNESS_PLUGIN_CACHE_DIR", str(tmp_path / "plugin_cache"))
    monkeypatch.setenv("HARNESS_OVERLAY", "none")
    monkeypatch.delenv("HARNESS_ANTIGRAVITY_HOOKS", raising=False)
    monkeypatch.delenv("HARNESS_OWNER_VETOS", raising=False)
    return home


@pytest.fixture()
def clean_imports():
    """Deshace lo que el cargador de plugins mete en `sys.path` y `sys.modules`."""
    path_before = list(sys.path)
    mods_before = set(sys.modules)
    yield
    sys.path[:] = path_before
    for name in set(sys.modules) - mods_before:
        sys.modules.pop(name, None)


def _overlay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, body: str = "", manifest: list | None = None,
             plugin_src: dict[str, str] | None = None) -> Path:
    """Capa de juguete: `overlay.toml` con `body`, `adapters/manifest.json` si hay `manifest`, y un paquete por
    plugin de `plugin_src` (`{paquete: código de plugin.py}`), cada uno declarado en `[[plugins]]`."""
    ov = tmp_path / "overlay"
    ov.mkdir()
    text = body
    for pkg, src in (plugin_src or {}).items():
        pkg_dir = ov / "plugins" / pkg
        pkg_dir.mkdir(parents=True)
        (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
        (pkg_dir / "plugin.py").write_text(src, encoding="utf-8")
        text += f'\n[[plugins]]\nname = "{pkg}"\nentry = "plugins/{pkg}/plugin.py:register"\nworkspaces = ["*{pkg}*"]\n'
    (ov / "overlay.toml").write_text(text, encoding="utf-8")
    if manifest is not None:
        (ov / "adapters").mkdir()
        (ov / "adapters" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setenv("HARNESS_OVERLAY", str(ov))
    return ov.resolve()


def _paths(tmp_path: Path, overlay: Path | None = None) -> HarnessPaths:
    return HarnessPaths(REPO, tmp_path / "state", tmp_path / "memory", tmp_path / "data", overlay_root=overlay)


def _stub_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cada chequeo del registro devuelve verde al instante: las pruebas de selección no corren sondas reales."""
    stubbed = {n: replace(s, run=lambda _p, _n=n: doc.CheckResult(_n, True, "stub")) for n, s in doc.CHECKS.items()}
    monkeypatch.setattr(doc, "CHECKS", stubbed)


# --- registro --------------------------------------------------------------------------------------------------------

def test_registro_y_valid_extra_checks_coinciden():
    optional = {n for n, s in doc.CHECKS.items() if s.optional}
    assert optional == set(VALID_EXTRA_CHECKS) == set(OPTIONAL)
    assert {n for n, s in doc.CHECKS.items() if not s.optional} == set(CORE)
    assert {n for n, s in doc.CHECKS.items() if s.machine} == set(MACHINE) == set(doc.MACHINE_CHECKS)
    assert all(s.name == n for n, s in doc.CHECKS.items())


def test_sin_capa_corren_los_del_nucleo_y_ningun_opcional(tmp_path, toy_home):
    rep = doc.run_doctor(_paths(tmp_path))
    names = [c.name for c in rep.checks]
    assert len(names) == len(CORE)
    assert set(names) == set(CORE)
    assert not set(names) & set(OPTIONAL)


def test_con_extra_checks_corren_los_declarados(tmp_path, toy_home, monkeypatch):
    _stub_checks(monkeypatch)
    ov = _overlay(tmp_path, monkeypatch, body='[doctor]\nextra_checks = ["mirror_fresh", "owner_vetos_compiled"]\n')
    names = [c.name for c in doc.run_doctor(_paths(tmp_path, ov)).checks]
    assert len(names) == len(CORE) + 2
    assert set(names) == set(CORE) | {"mirror_fresh", "owner_vetos_compiled"}

    every = ", ".join(f'"{n}"' for n in OPTIONAL)
    (ov / "overlay.toml").write_text(f"[doctor]\nextra_checks = [{every}]\n", encoding="utf-8")
    names = [c.name for c in doc.run_doctor(_paths(tmp_path, ov)).checks]
    assert len(names) == len(CORE) + len(OPTIONAL) and set(names) == set(CORE) | set(OPTIONAL)


def test_un_nombre_desconocido_en_extra_checks_da_error(tmp_path, toy_home, monkeypatch, capsys):
    ov = _overlay(tmp_path, monkeypatch, body='[doctor]\nextra_checks = ["mirror_fresh", "no_such_check"]\n')
    with pytest.raises(ConfigError, match="doctor.extra_checks.*no_such_check"):
        doc.run_doctor(_paths(tmp_path, ov))
    assert cli.main(["doctor"]) == 2
    assert "no_such_check" in capsys.readouterr().err
    with pytest.raises(ValueError, match="no_such_check"):
        doc.select_checks(("no_such_check",))
    with pytest.raises(ValueError, match="disk_free"):
        doc.select_checks(("disk_free",))  # un chequeo del núcleo no es opcional


def test_ci_excluye_los_de_maquina(tmp_path, toy_home, monkeypatch, capsys):
    _stub_checks(monkeypatch)
    every = ", ".join(f'"{n}"' for n in OPTIONAL)
    _overlay(tmp_path, monkeypatch, body=f"[doctor]\nextra_checks = [{every}]\n")
    assert cli.main(["doctor", "--ci", "--json"]) == 0
    names = [c["name"] for c in json.loads(capsys.readouterr().out)["checks"]]
    assert len(names) == len(set(CORE) | set(OPTIONAL)) - len(MACHINE)
    assert set(names) == (set(CORE) | set(OPTIONAL)) - set(MACHINE)
    assert cli.main(["doctor", "--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)["checks"]) == len(CORE) + len(OPTIONAL)


# --- overlay_no_shadow -----------------------------------------------------------------------------------------------

def test_overlay_no_shadow_verde_sin_capa_y_con_capa_limpia(tmp_path, toy_home, monkeypatch):
    r = doc._check_overlay_no_shadow(_paths(tmp_path))
    assert r.ok and not r.warn and r.name == "overlay_no_shadow"
    ov = _overlay(tmp_path, monkeypatch, manifest=[
        {"name": "mine.md", "source": "mine.md", "destination_rel_home": ".claude/rules/mine.md"}])
    assert doc._check_overlay_no_shadow(_paths(tmp_path, ov)).ok


def test_una_sombra_pone_en_rojo_overlay_no_shadow_con_el_motivo_de_deploy(tmp_path, toy_home, monkeypatch, capsys):
    ov = _overlay(tmp_path, monkeypatch, manifest=[
        {"name": "worker-worktree.md", "source": "otro.md", "destination_rel_home": ".claude/agents/worker-worktree.md"}])
    (ov / "adapters" / "otro.md").write_text("x\n", encoding="utf-8")
    paths = _paths(tmp_path, ov)
    r = doc._check_overlay_no_shadow(paths)
    assert not r.ok
    expected = "; ".join(overlay_shadow_problems(REPO / "adapters", ov / "adapters", namespace="harness",
                                                 drivers_dir=REPO / "adapters" / "drivers"))
    assert expected and r.detail == expected
    assert "worker-worktree.md" in r.detail

    assert cli.main(["deploy", "--dry-run", "--home", str(toy_home)]) == 1
    assert f"ERROR deploy: {expected}" in capsys.readouterr().err
    assert not any(toy_home.iterdir())  # nada desplegado en el home de juguete


# --- plugins_loaded --------------------------------------------------------------------------------------------------

def test_plugins_loaded_verde_sin_capa_sin_plugins_y_con_plugin_sano(tmp_path, toy_home, monkeypatch, clean_imports):
    assert doc._check_plugins_loaded(_paths(tmp_path)).ok
    ov = _overlay(tmp_path, monkeypatch, plugin_src={"t13ok_pkg": "def register(registry, ctx):\n    pass\n"})
    r = doc._check_plugins_loaded(_paths(tmp_path, ov))
    assert r.ok and "1" in r.detail, r.detail


def test_plugins_loaded_avisa_de_un_plugin_que_dice_que_no_actua(tmp_path, toy_home, monkeypatch, clean_imports):
    """Una guarda apagada por falta de config no puede parecer puesta: es un aviso, no un rojo."""
    idle = ("def register(registry, ctx):\n    pass\n\n\n"
            "def idle_reason(overlay):\n    return None if overlay.public_repo.repo else 'the guard is off: no repo'\n")
    ov = _overlay(tmp_path, monkeypatch, plugin_src={"t28idle_pkg": idle})
    r = doc._check_plugins_loaded(_paths(tmp_path, ov))
    assert r.ok and r.warn and "the guard is off: no repo" in r.detail
    toml = ov / "overlay.toml"
    toml.write_text("[public_repo]\nrepo = 'acme/widget'\n" + toml.read_text(encoding="utf-8"), encoding="utf-8")
    r = doc._check_plugins_loaded(_paths(tmp_path, ov))
    assert r.ok and not r.warn


def test_un_idle_reason_que_revienta_es_un_plugin_roto(tmp_path, toy_home, monkeypatch, clean_imports):
    broken = "def register(registry, ctx):\n    pass\n\n\ndef idle_reason(overlay):\n    raise ValueError('idle')\n"
    r = doc._check_plugins_loaded(_paths(tmp_path, _overlay(tmp_path, monkeypatch, plugin_src={"t28bad_pkg": broken})))
    assert not r.ok and "ValueError: idle" in r.detail


def test_plugins_loaded_verde_con_capa_sin_plugins(tmp_path, toy_home, monkeypatch):
    ov = _overlay(tmp_path, monkeypatch)
    assert doc._check_plugins_loaded(_paths(tmp_path, ov)).ok


@pytest.mark.parametrize(
    ("src", "error"),
    [
        ("raise RuntimeError('boom')\n", "RuntimeError: boom"),
        ("import sys\nsys.exit(3)\n", "SystemExit: 3"),
        ("def register(registry, ctx):\n    raise ValueError('en register')\n", "ValueError: en register"),
        ("def register(registry, ctx):\n    import sys\n    sys.exit(4)\n", "SystemExit: 4"),
        ("x = 1\n", "has no callable 'register'"),
    ],
    ids=["excepcion_al_importar", "sys_exit_al_importar", "excepcion_en_register", "sys_exit_en_register", "sin_register"],
)
def test_un_plugin_roto_pone_en_rojo_plugins_loaded(tmp_path, toy_home, monkeypatch, clean_imports, src, error):
    pkg = f"t13broken_{abs(hash(src)) % 10**8}"
    ov = _overlay(tmp_path, monkeypatch, plugin_src={pkg: src})
    r = doc._check_plugins_loaded(_paths(tmp_path, ov))
    assert not r.ok
    assert f"plugin {pkg} failed to load" in r.detail and error in r.detail


# --- runtime no instalado --------------------------------------------------------------------------------------------

def test_antigravity_sin_gemini_es_aviso_runtime_not_installed(tmp_path, toy_home):
    assert not (toy_home / ".gemini").exists()
    r = doc._check_antigravity_hooks_hash(_paths(tmp_path))
    assert r.ok and r.warn
    assert "runtime not installed" in r.detail


def test_antigravity_instalado_sin_hooks_sigue_en_rojo(tmp_path, toy_home):
    (toy_home / ".gemini" / "antigravity").mkdir(parents=True)  # ronda 1: la señal propia de Antigravity
    r = doc._check_antigravity_hooks_hash(_paths(tmp_path))
    assert not r.ok and not r.warn


def test_claude_ausente_es_aviso_runtime_not_installed(tmp_path):
    r = doc._check_claude_code_version(_paths(tmp_path), version_reader=lambda: None)
    assert r.ok and r.warn and "runtime not installed" in r.detail


def test_un_aviso_no_cuenta_como_rojo(tmp_path, toy_home, monkeypatch):
    _stub_checks(monkeypatch)
    real = doc.CHECKS["antigravity_hooks_hash"]
    monkeypatch.setitem(doc.CHECKS, "antigravity_hooks_hash",
                        replace(real, run=lambda p: doc._check_antigravity_hooks_hash(p)))
    rep = doc.run_doctor(_paths(tmp_path))
    agy = {c.name: c for c in rep.checks}["antigravity_hooks_hash"]
    assert agy.warn and "runtime not installed" in agy.detail
    assert rep.ok is True


# --- namespace -------------------------------------------------------------------------------------------------------

def test_el_namespace_de_antigravity_sale_de_la_config(tmp_path, toy_home, monkeypatch):
    assert doc.antigravity_hooks_path(deploy_namespace(None)) == (
        toy_home / ".gemini" / "config" / "plugins" / "harness" / "hooks.json")
    ov = _overlay(tmp_path, monkeypatch, body='[deploy]\nnamespace = "acme-ns"\n')
    paths = _paths(tmp_path, ov)
    (toy_home / ".gemini" / "antigravity").mkdir(parents=True)  # Antigravity instalado
    dest = toy_home / ".gemini" / "config" / "plugins" / "acme-ns" / "hooks.json"
    assert doc.antigravity_hooks_path(deploy_namespace(ov)) == dest

    from harness.tools.deploy import deploy_code_root, render_file, template_values

    values = template_values(home=toy_home, namespace="acme-ns", python=sys.executable,
                             code_root=deploy_code_root(REPO))
    rendered = render_file(REPO / "adapters" / "antigravity-hooks-transicion.json", values)
    dest.parent.mkdir(parents=True)
    dest.write_bytes(rendered)
    r = doc._check_antigravity_hooks_hash(paths)
    assert r.ok and not r.warn, r.detail
    assert "acme-ns" in json.loads(rendered)  # la clave del hooks.json es el namespace
    found = doc._agy_group1_command(dest, "acme-ns")
    assert found is not None and any("agy_bridge.py" in tok for tok in found[0])
    assert doc._agy_group1_command(dest, "otro-ns") is None


def test_no_queda_namespace_del_dueno_escrito_a_mano():
    assert not hasattr(doc, "AGY_PLUGIN_NAME")


# --- fix_doctor ------------------------------------------------------------------------------------------------------

def test_fix_doctor_usa_el_registro_y_no_corre_opcionales_no_declarados(tmp_path, toy_home, monkeypatch):
    _stub_checks(monkeypatch)
    calls: list[str] = []
    red = {n: replace(s, run=lambda _p, _n=n: (calls.append(_n), doc.CheckResult(_n, False, "rojo"))[1])
           for n, s in doc.CHECKS.items() if s.optional}
    monkeypatch.setattr(doc, "CHECKS", {**doc.CHECKS, **red})
    ov = _overlay(tmp_path, monkeypatch)
    rep = doc.fix_doctor(_paths(tmp_path, ov))
    assert rep.doctor_ok is True and calls == []  # los opcionales en rojo no se declararon: ni corren ni cuentan

    (ov / "overlay.toml").write_text('[doctor]\nextra_checks = ["mirror_fresh"]\n', encoding="utf-8")
    rep = doc.fix_doctor(_paths(tmp_path, ov))
    assert rep.doctor_ok is False and calls == ["mirror_fresh"]
    assert doc.fix_doctor(_paths(tmp_path, ov), ci=True).doctor_ok is False
