"""C1 y C2 del diseño del harness público: configuración con capa privada y métodos de `HarnessPaths`."""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.execution import config as cfgmod
from harness.execution.config import ConfigError, load_config
from harness.execution.paths import HarnessPaths, resolve_paths


@pytest.fixture()
def home(monkeypatch, tmp_path: Path) -> Path:
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("USERPROFILE", str(h))
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.delenv("HARNESS_OVERLAY", raising=False)
    return h


def _overlay(base: Path, name: str = "ov", body: str = "") -> Path:
    d = base / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "overlay.toml").write_text(body, encoding="utf-8")
    return d


def _write_cfg(home: Path, text: str) -> Path:
    f = home / ".harness" / "config.toml"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")
    return f


def _toml_path(p: Path) -> str:
    return str(p).replace("\\", "/")


def test_sin_entorno_ni_fichero_no_hay_capa_y_perfil_general(home):
    cfg = load_config()
    assert cfg.overlay_root is None and cfg.overlay is None
    assert cfg.profile == "general"
    assert cfg.warnings == ()


def test_entorno_gana_al_fichero(home, tmp_path, monkeypatch):
    ov_file = _overlay(tmp_path, "from_file")
    ov_env = _overlay(tmp_path, "from_env")
    _write_cfg(home, f'[harness]\noverlay = "{_toml_path(ov_file)}"\nprofile = "projects"\n')
    monkeypatch.setenv("HARNESS_OVERLAY", str(ov_env))
    cfg = load_config()
    assert cfg.overlay_root == ov_env.resolve()
    assert cfg.profile == "projects"
    assert cfg.origins["overlay"].startswith("env")


def test_fichero_solo(home, tmp_path):
    ov = _overlay(tmp_path)
    _write_cfg(home, f'[harness]\noverlay = "{_toml_path(ov)}"\n')
    cfg = load_config()
    assert cfg.overlay_root == ov.resolve()
    assert cfg.profile == "general"
    assert "config.toml" in cfg.origins["overlay"]


def test_tilde_se_expande(home, monkeypatch):
    _overlay(home, "priv")
    monkeypatch.setenv("HARNESS_OVERLAY", "~/priv")
    assert load_config().overlay_root == (home / "priv").resolve()


def test_none_es_sin_capa_explicito(home, tmp_path, monkeypatch):
    ov = _overlay(tmp_path)
    _write_cfg(home, f'[harness]\noverlay = "{_toml_path(ov)}"\n')
    monkeypatch.setenv("HARNESS_OVERLAY", "none")
    cfg = load_config()
    assert cfg.overlay_root is None and cfg.overlay is None


def test_toml_del_fichero_roto(home):
    f = _write_cfg(home, "[harness\n")
    with pytest.raises(ConfigError) as ei:
        load_config()
    assert str(ei.value).startswith(f"invalid harness config: {f}: ")


def test_tipo_erroneo_en_config_toml(home):
    f = _write_cfg(home, "[harness]\noverlay = 3\n")
    with pytest.raises(ConfigError) as ei:
        load_config()
    assert str(ei.value).startswith(f"invalid harness config: {f}: overlay: ")


def test_perfil_invalido(home):
    _write_cfg(home, '[harness]\nprofile = "otro"\n')
    with pytest.raises(ConfigError, match="profile"):
        load_config()


def test_clave_desconocida_es_aviso_no_error(home, tmp_path):
    ov = _overlay(tmp_path, body='[report]\nrepos = []\nmisterio = 1\n')
    _write_cfg(home, f'[harness]\noverlay = "{_toml_path(ov)}"\nextra = 1\n')
    cfg = load_config()
    assert len(cfg.warnings) == 2
    assert any("extra" in w for w in cfg.warnings)
    assert any("misterio" in w for w in cfg.warnings)


def test_carpeta_sin_overlay_toml(home, tmp_path, monkeypatch):
    d = tmp_path / "vacia"
    d.mkdir()
    monkeypatch.setenv("HARNESS_OVERLAY", str(d))
    with pytest.raises(ConfigError, match="overlay.toml"):
        load_config()


def test_ruta_que_no_existe(home, tmp_path, monkeypatch):
    monkeypatch.setenv("HARNESS_OVERLAY", str(tmp_path / "nada"))
    with pytest.raises(ConfigError, match="not a directory"):
        load_config()


def test_overlay_toml_roto(home, tmp_path, monkeypatch):
    ov = _overlay(tmp_path, body="[report\n")
    monkeypatch.setenv("HARNESS_OVERLAY", str(ov))
    with pytest.raises(ConfigError) as ei:
        load_config()
    assert str(ei.value).startswith(f"invalid harness config: {ov / 'overlay.toml'}: ")


def test_tipo_erroneo_en_overlay_toml(home, tmp_path, monkeypatch):
    ov = _overlay(tmp_path, body='[report]\nrepos = "no-es-lista"\n')
    monkeypatch.setenv("HARNESS_OVERLAY", str(ov))
    with pytest.raises(ConfigError) as ei:
        load_config()
    assert ": report.repos: " in str(ei.value)


@pytest.mark.parametrize("groups", ['groups = ["shop"]', 'groups = {product = "shop"}'])
def test_grupos_del_informe_con_otro_tipo(home, tmp_path, monkeypatch, groups):
    monkeypatch.setenv("HARNESS_OVERLAY", str(_overlay(tmp_path, body=f"[report]\n{groups}\n")))
    with pytest.raises(ConfigError, match=r"report\.groups"):
        load_config()


def test_extra_checks_desconocido(home, tmp_path, monkeypatch):
    ov = _overlay(tmp_path, body='[doctor]\nextra_checks = ["mirror_fresh", "inventado"]\n')
    monkeypatch.setenv("HARNESS_OVERLAY", str(ov))
    with pytest.raises(ConfigError) as ei:
        load_config()
    assert ": doctor.extra_checks: " in str(ei.value) and "inventado" in str(ei.value)


def test_nombres_validos_de_extra_checks():
    assert cfgmod.VALID_EXTRA_CHECKS == (
        "mirror_fresh", "owner_vetos_compiled", "veto_patterns_compile",
    )


@pytest.mark.parametrize("ns", ["Mayus", "con_guion_bajo", "", "a b"])
def test_namespace_invalido(home, tmp_path, monkeypatch, ns):
    ov = _overlay(tmp_path, body=f'[deploy]\nnamespace = "{ns}"\n')
    monkeypatch.setenv("HARNESS_OVERLAY", str(ov))
    with pytest.raises(ConfigError, match="deploy.namespace"):
        load_config()


def test_overlay_completo(home, tmp_path, monkeypatch):
    body = """
[report]
repos = ["~/proj-a", "~/proj-b"]
buzon = "~/inbox/owner.md"
[report.groups]
product = ["shop", "site"]
[owner]
vetos = "~/inbox/vetos.json"
[deploy]
namespace = "mi-arnes"
[public_repo]
repo = "dueno/harness"
[[plugins]]
name = "demo"
entry = "plugins/demo/plugin.py:register"
cli = "plugins/demo/plugin.py:cli"
workspaces = ["*demo*"]
[[plugins]]
name = "otro"
entry = "plugins/otro.py:register"
[doctor]
extra_checks = ["mirror_fresh"]
"""
    ov = _overlay(tmp_path, body=body)
    monkeypatch.setenv("HARNESS_OVERLAY", str(ov))
    o = load_config().overlay
    assert o.report.repos == (home / "proj-a", home / "proj-b")
    assert o.report.buzon == home / "inbox" / "owner.md"
    assert o.report.groups == {"product": ("shop", "site")}
    assert o.owner.vetos == home / "inbox" / "vetos.json"
    assert o.deploy.namespace == "mi-arnes"
    assert o.public_repo.repo == "dueno/harness"
    assert [p.name for p in o.plugins] == ["demo", "otro"]
    assert o.plugins[0].cli == "plugins/demo/plugin.py:cli" and o.plugins[1].cli is None
    assert o.plugins[0].workspaces == ("*demo*",) and o.plugins[1].workspaces == ()
    assert o.doctor.extra_checks == ("mirror_fresh",)


def test_overlay_vacio_usa_defectos(home, tmp_path, monkeypatch):
    monkeypatch.setenv("HARNESS_OVERLAY", str(_overlay(tmp_path)))
    o = load_config().overlay
    assert o.report.repos == () and o.report.buzon is None and o.owner.vetos is None
    assert o.deploy.namespace == "harness" and o.plugins == () and o.doctor.extra_checks == ()
    assert o.public_repo.repo is None


def test_plugin_sin_entry(home, tmp_path, monkeypatch):
    ov = _overlay(tmp_path, body='[[plugins]]\nname = "x"\n')
    monkeypatch.setenv("HARNESS_OVERLAY", str(ov))
    with pytest.raises(ConfigError, match=r"plugins\[0\]\.entry"):
        load_config()


# --- contención de la capa y métodos de C2 ---

def _paths(tmp_path: Path, overlay: Path | None = None) -> HarnessPaths:
    return HarnessPaths(
        code_root=tmp_path / "code", state_root=tmp_path / "state",
        memory_root=tmp_path / "mem", data_root=tmp_path / "data", overlay_root=overlay,
    )


def test_capa_dentro_de_code_root(tmp_path):
    code = tmp_path / "code"
    p = HarnessPaths(
        code_root=code, state_root=tmp_path / "state", memory_root=tmp_path / "mem",
        data_root=tmp_path / "data", overlay_root=code / "priv",
    )
    assert p.validate_isolation() == [
        f"overlay ({code / 'priv'}) cannot live inside code_root ({code})"
    ]


def test_mensajes_de_aislamiento_en_ingles(tmp_path):
    code = tmp_path / "code"
    p = HarnessPaths(code_root=code, state_root=code / "s", memory_root=tmp_path / "m", data_root=tmp_path / "d")
    assert p.validate_isolation() == [f"state_root ({code / 's'}) cannot live inside code_root ({code})"]


def test_capa_fuera_no_da_error(tmp_path):
    assert _paths(tmp_path, tmp_path / "priv").validate_isolation() == []


def test_c2_sin_capa(tmp_path):
    p = _paths(tmp_path)
    assert p.profile == "general"
    assert p.decision_layers() == [("base", p.code_root / "policy" / "decisions.json")]
    assert p.compiled_dir() == p.state_root / "compiled"
    assert p.agents_md_out() == p.state_root / "compiled" / "AGENTS.md"
    assert p.adapter_dirs() == [p.code_root / "adapters"]


def test_c2_con_capa(tmp_path):
    ov = tmp_path / "priv"
    (ov / "adapters").mkdir(parents=True)
    p = _paths(tmp_path, ov)
    assert p.decision_layers() == [
        ("base", p.code_root / "policy" / "decisions.json"),
        ("overlay", ov / "policy" / "decisions.json"),
    ]
    assert p.compiled_dir() == ov / "compiled"
    assert p.agents_md_out() == ov / "compiled" / "AGENTS.md"
    assert p.adapter_dirs() == [p.code_root / "adapters", ov / "adapters"]


def test_adapter_dirs_omite_la_carpeta_de_capa_si_no_existe(tmp_path):
    ov = tmp_path / "priv"
    ov.mkdir()
    assert _paths(tmp_path, ov).adapter_dirs() == [tmp_path / "code" / "adapters"]


def test_resolve_paths_carga_la_config(home, tmp_path, monkeypatch):
    ov = _overlay(tmp_path)
    monkeypatch.setenv("HARNESS_OVERLAY", str(ov))
    _write_cfg(home, '[harness]\nprofile = "projects"\n')
    p = resolve_paths(code_root=tmp_path / "code")
    assert p.overlay_root == ov.resolve() and p.profile == "projects"


def test_resolve_paths_propaga_el_error_de_config(home):
    _write_cfg(home, "[harness\n")
    with pytest.raises(ConfigError):
        resolve_paths()
