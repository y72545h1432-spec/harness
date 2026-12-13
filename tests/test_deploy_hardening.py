"""Ronda 1 sobre las Tareas 12 y 13: manifiestos mal escritos, runtimes sin instalar, escapes de plantilla,
validar antes de escribir, `rendered/` por checkout y atómico, sombra normalizada y skills del núcleo.

Toda prueba usa un home y una capa de juguete en `tmp_path`: nunca el home real.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest

from harness.__main__ import main as cli_main
from harness.execution.paths import HarnessPaths, code_root_of_package
from harness.observability import doctor as doc
from harness.tools import deploy as dp
from harness.tools.deploy import (
    DeployError,
    TemplateError,
    deploy_code_root,
    deploy_targets_for,
    load_deploy_targets,
    load_skill_plan,
    overlay_shadow_problems,
    render_file,
    render_str,
    template_files,
    template_values,
)

REPO = Path(__file__).resolve().parents[1]
CORE = REPO / "adapters"
VALUES = template_values(home=Path("C:/h"), namespace="toy-ns", python="P", code_root=Path("C:/code"))


@pytest.fixture()
def toy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Home y capa de juguete (sin runtimes instalados); `HARNESS_OVERLAY` y raíces apuntan aquí."""
    home = tmp_path / "home"
    home.mkdir()
    overlay = tmp_path / "overlay"
    (overlay / "adapters").mkdir(parents=True)
    (overlay / "compiled").mkdir()
    (overlay / "compiled" / "AGENTS.md").write_text("compilado\n", encoding="utf-8")
    (overlay / "overlay.toml").write_text('[deploy]\nnamespace = "toy-ns"\n', encoding="utf-8")
    state = tmp_path / "state"
    for var, val in (("HARNESS_OVERLAY", overlay), ("HARNESS_STATE_ROOT", state), ("HARNESS_MEMORY_ROOT", tmp_path / "m"),
                     ("HARNESS_DATA_ROOT", tmp_path / "d"), ("USERPROFILE", home), ("HOME", home)):
        monkeypatch.setenv(var, str(val))
    monkeypatch.delenv("HARNESS_ANTIGRAVITY_HOOKS", raising=False)
    return home, overlay.resolve(), state


def _paths(tmp_path: Path, overlay: Path | None) -> HarnessPaths:
    return HarnessPaths(REPO, tmp_path / "state", tmp_path / "m", tmp_path / "d", overlay_root=overlay)


def _files(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()) if root.exists() else []


# --- 2. manifiesto mal escrito: DeployError con fichero y motivo; el doctor no revienta ---------------------------

BAD_MANIFESTS = {
    "coma_final": '[{"name": "x", "source": "x.md", "destination_rel_home": ".x/x.md"},]',
    "sin_destino": '[{"name": "x", "source": "x.md"}]',
    "no_es_lista": '{"name": "x"}',
    "tipo_malo": '[{"name": "x", "source": 3, "destination_rel_home": ".x/x.md"}]',
    "template_no_bool": '[{"name": "x", "source": "x.md", "destination_rel_home": ".x/x.md", "template": "yes"}]',
}


@pytest.mark.parametrize("kind", sorted(BAD_MANIFESTS))
def test_un_manifiesto_mal_escrito_es_deploy_error_con_fichero(toy, tmp_path, capsys, kind):
    home, overlay, state = toy
    (overlay / "adapters" / "manifest.json").write_text(BAD_MANIFESTS[kind], encoding="utf-8")
    with pytest.raises(DeployError, match="manifest.json"):
        load_deploy_targets(overlay / "adapters", home, namespace="toy-ns")
    paths = _paths(tmp_path, overlay)
    for name in ("deployed_adapters_hash", "overlay_no_shadow"):
        r = doc.CHECKS[name].run(paths)
        assert not r.ok and "manifest.json" in r.detail, (name, r.detail)
    rep = doc.run_doctor(paths, ci=True)  # el doctor entero corre: ningún chequeo tumba a los demás
    assert {c.name for c in rep.checks} >= {"overlay_no_shadow", "plugins_loaded", "layers_present"}
    assert cli_main(["deploy", "--dry-run", "--home", str(home)]) == 1
    err = capsys.readouterr().err
    assert err.startswith("ERROR deploy: ") and "manifest.json" in err
    assert _files(home) == [] and _files(state / "rendered") == []


def test_run_doctor_aisla_un_chequeo_que_revienta(tmp_path, monkeypatch):
    from dataclasses import replace

    def boom(_p):
        raise KeyError("destination_rel_home")

    stub = {n: replace(s, run=lambda _p, _n=n: doc.CheckResult(_n, True, "stub")) for n, s in doc.CHECKS.items()}
    stub["layers_present"] = replace(stub["layers_present"], run=boom)
    monkeypatch.setattr(doc, "CHECKS", stub)
    rep = doc.run_doctor(_paths(tmp_path, None))
    by = {c.name: c for c in rep.checks}
    assert len(rep.checks) == len(doc.select_checks()) and rep.ok is False
    assert not by["layers_present"].ok and "KeyError" in by["layers_present"].detail
    assert all(c.ok for n, c in by.items() if n != "layers_present")


def test_skills_manifest_roto_es_deploy_error(tmp_path):
    ov = tmp_path / "skills"
    ov.mkdir()
    (ov / "manifest.json").write_text('{"keep_core": ["a",]}', encoding="utf-8")
    with pytest.raises(DeployError, match="manifest.json"):
        load_skill_plan(REPO / "skills", ov)


def test_settings_patch_roto_es_deploy_error(tmp_path):
    from harness.tools.settings_patch import settings_target

    adapters, home = tmp_path / "a", tmp_path / "h"
    adapters.mkdir()
    (adapters / "claude-code-settings.json").write_text("{,}", encoding="utf-8")
    with pytest.raises(DeployError, match="claude-code-settings.json"):
        settings_target(adapters, home, tmp_path / "w", python="P", code_root=tmp_path)


# --- 3. runtime sin instalar: Antigravity por su señal propia -------------------------------------------------------

def test_el_driver_de_antigravity_declara_su_senal_de_instalacion():
    raw = json.loads((CORE / "drivers" / "antigravity.json").read_text(encoding="utf-8"))
    assert raw["install_marker"] == ".gemini/antigravity"
    assert dp.runtime_markers(CORE / "drivers")["antigravity"] == ".gemini/antigravity"
    assert dp.runtime_markers(CORE / "drivers").get("claude-code", "") == ""  # sin señal: siempre instalado


def _layout(home: Path, case: str) -> None:
    if case in ("gemini_cli", "antigravity"):
        (home / ".gemini").mkdir()
        (home / ".gemini" / "settings.json").write_text("{}", encoding="utf-8")  # lo que deja Gemini CLI
    if case == "antigravity":
        (home / ".gemini" / "antigravity").mkdir()


@pytest.mark.parametrize("case", ["sin_runtime", "gemini_cli", "antigravity"])
def test_deploy_y_doctor_segun_el_runtime_instalado(toy, tmp_path, capsys, case):
    home, overlay, _ = toy
    (overlay / "adapters" / "agy.md").write_text("regla agy\n", encoding="utf-8")
    (overlay / "adapters" / "manifest.json").write_text(json.dumps([
        {"name": "agy.md", "source": "agy.md", "destination_rel_home": ".gemini/config/plugins/{namespace}/rules/agy.md",
         "runtime": "antigravity"},
    ]), encoding="utf-8")
    _layout(home, case)
    installed = case == "antigravity"
    agy_dest = home / ".gemini" / "config" / "plugins" / "toy-ns" / "rules"

    assert cli_main(["deploy", "--home", str(home)]) == 0
    out = capsys.readouterr().out
    assert (agy_dest / "AGENTS.md").is_file() is installed
    assert (agy_dest / "agy.md").is_file() is installed
    assert (home / "AGENTS.md").is_file() and (home / ".claude" / "agents" / "worker-worktree.md").is_file()
    if not installed:
        assert "antigravity-AGENTS.md: skipped (runtime not installed: antigravity)" in out
        assert "agy.md: skipped (runtime not installed: antigravity)" in out
        assert not (home / ".gemini" / "config").exists()

    paths = _paths(tmp_path, overlay)
    dah = doc._check_deployed_adapters_hash(paths.adapter_dirs()[0], home, agents_md=paths.agents_md_out(), paths=paths)
    agy = doc._check_antigravity_hooks_hash(paths)
    if installed:
        assert dah.ok and not dah.warn, dah.detail
        assert not agy.ok and "no hooks.json deployed" in agy.detail  # instalado y sin hooks: rojo, como hoy
    else:
        assert dah.ok and dah.warn, dah.detail
        assert "runtime not installed" in dah.detail and "antigravity-AGENTS.md" in dah.detail
        assert agy.ok and agy.warn and "runtime not installed" in agy.detail
    # después de un `deploy` la señal no cambia: el núcleo no crea `~/.gemini/antigravity`
    assert (home / ".gemini" / "antigravity").is_dir() is installed


def test_deployed_adapters_hash_sigue_en_rojo_si_un_instalado_difiere(toy, tmp_path, capsys):
    home, overlay, _ = toy
    assert cli_main(["deploy", "--home", str(home)]) == 0
    capsys.readouterr()
    (home / "AGENTS.md").write_text("editado a mano\n", encoding="utf-8")
    paths = _paths(tmp_path, overlay)
    r = doc._check_deployed_adapters_hash(paths.adapter_dirs()[0], home, agents_md=paths.agents_md_out(), paths=paths)
    assert not r.ok and "AGENTS.md: drifted" in r.detail


def test_un_runtime_desconocido_en_el_manifiesto_es_error(toy):
    home, overlay, _ = toy
    (overlay / "adapters" / "manifest.json").write_text(json.dumps([
        {"name": "x", "source": "x.md", "destination_rel_home": ".x/x.md", "runtime": "nope"}]), encoding="utf-8")
    with pytest.raises(DeployError, match="nope"):
        deploy_targets_for(_paths(home.parent, overlay), home)


# --- 4. llaves literales ----------------------------------------------------------------------------------------------

def test_dobles_llaves_escapan_una_llave_literal():
    assert render_str("${{CLAUDE_PROJECT_DIR}} en {home}", {"home": "H"}, strict=True) == "${CLAUDE_PROJECT_DIR} en H"
    assert render_str("{{namespace}}", {"namespace": "N"}, strict=True) == "{namespace}"
    with pytest.raises(TemplateError):
        render_str("${CLAUDE_PROJECT_DIR}", {}, strict=True)


def test_json_con_escape_se_rellena_sin_error(tmp_path):
    f = tmp_path / "h.json"
    f.write_text(json.dumps({"cmd": "${{CLAUDE_PROJECT_DIR}}/x {python}"}), encoding="utf-8")
    assert json.loads(render_file(f, VALUES)) == {"cmd": "${CLAUDE_PROJECT_DIR}/x P"}


def test_template_false_gana_a_la_regla_de_los_json(toy, capsys):
    home, overlay, _ = toy
    raw = '{"cmd": "${CLAUDE_PROJECT_DIR}/hook.py"}\n'
    (overlay / "adapters" / "hooks.json").write_text(raw, encoding="utf-8")
    (overlay / "adapters" / "manifest.json").write_text(json.dumps([
        {"name": "hooks.json", "source": "hooks.json", "destination_rel_home": ".toy/hooks.json", "template": False}]),
        encoding="utf-8")
    assert overlay / "adapters" / "hooks.json" not in template_files(overlay / "adapters")
    assert cli_main(["deploy", "--home", str(home)]) == 0
    capsys.readouterr()
    assert (home / ".toy" / "hooks.json").read_text(encoding="utf-8") == raw


# --- 5. validar todas las plantillas antes de escribir nada -----------------------------------------------------------

def test_una_plantilla_rota_que_no_se_despliega_tambien_para_antes_de_escribir(toy, capsys):
    home, overlay, state = toy
    (overlay / "adapters" / "suelta.json").write_text('{"a": "{identificador}"}', encoding="utf-8")
    (overlay / "adapters" / "tpl.md").write_text("{namespace}\n", encoding="utf-8")
    (overlay / "adapters" / "manifest.json").write_text(json.dumps([
        {"name": "tpl.md", "source": "tpl.md", "destination_rel_home": ".toy/tpl.md", "template": True}]), encoding="utf-8")
    assert cli_main(["deploy", "--home", str(home)]) == 1
    assert "identificador" in capsys.readouterr().err
    assert _files(home) == [] and _files(state / "rendered") == []


def test_settings_roto_se_valida_antes_de_escribir_rendered(toy, monkeypatch, capsys):
    home, overlay, state = toy
    (overlay / "adapters" / "tpl.md").write_text("{namespace}\n", encoding="utf-8")
    (overlay / "adapters" / "manifest.json").write_text(json.dumps([
        {"name": "tpl.md", "source": "tpl.md", "destination_rel_home": ".toy/tpl.md", "template": True}]), encoding="utf-8")
    (home / ".claude").mkdir()
    (home / ".claude" / "settings.json").write_text("{roto", encoding="utf-8")  # el vivo no parsea
    import harness.__main__ as cli

    monkeypatch.setattr(cli, "_is_main_checkout", lambda _p: True)  # la rama de settings solo corre en el principal
    assert cli_main(["deploy", "--home", str(home)]) == 1
    assert "settings.json" in capsys.readouterr().err
    assert _files(state / "rendered") == [] and not (home / ".toy").exists()


# --- 6. el hook no relee la config para el namespace --------------------------------------------------------------------

def test_deployed_paths_del_hook_no_relee_la_config(toy, tmp_path, monkeypatch):
    from harness import hook_cli

    home, overlay, _ = toy

    def no_config():
        raise AssertionError("releyó la config")

    monkeypatch.setattr(dp, "_config_namespace", no_config)
    dests = hook_cli._deployed_paths(_paths(tmp_path, overlay), home)
    assert (home / ".gemini" / "config" / "plugins" / "toy-ns" / "rules" / "AGENTS.md").resolve() in dests


# --- 7. deploy_code_root sin adivinar --------------------------------------------------------------------------------

def _git(*args: str) -> None:
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", *args],
                   check=True, capture_output=True)


def test_deploy_code_root_con_separate_git_dir_usa_el_paquete(tmp_path):
    main, gitdir = tmp_path / "main", tmp_path / "store.git"
    _git("init", "-q", "--separate-git-dir", str(gitdir), str(main))
    (main / "f").write_text("x", encoding="utf-8")
    _git("-C", str(main), "add", "f")
    _git("-C", str(main), "commit", "-qm", "x")
    wt = tmp_path / "wt"
    _git("-C", str(main), "worktree", "add", "-q", str(wt))
    assert deploy_code_root(wt).resolve() == code_root_of_package().resolve()


def test_deploy_code_root_con_repo_bare_usa_el_paquete(tmp_path):
    seed, bare = tmp_path / "seed", tmp_path / "bare.git"
    _git("init", "-q", str(seed))
    (seed / "f").write_text("x", encoding="utf-8")
    _git("-C", str(seed), "add", "f")
    _git("-C", str(seed), "commit", "-qm", "x")
    _git("clone", "-q", "--bare", str(seed), str(bare))
    wt = tmp_path / "wt"
    _git("-C", str(bare), "worktree", "add", "-q", str(wt))
    assert deploy_code_root(wt).resolve() == code_root_of_package().resolve()


# --- 8. rendered/ por checkout y atómico ------------------------------------------------------------------------------

def test_rendered_va_por_checkout(toy, capsys):
    home, overlay, state = toy
    (overlay / "adapters" / "tpl.md").write_text("{namespace}\n", encoding="utf-8")
    (overlay / "adapters" / "manifest.json").write_text(json.dumps([
        {"name": "tpl.md", "source": "tpl.md", "destination_rel_home": ".toy/tpl.md", "template": True}]), encoding="utf-8")
    assert cli_main(["deploy", "--home", str(home)]) == 0
    capsys.readouterr()
    key = hashlib.sha256(os.path.normcase(str(REPO.resolve())).encode("utf-8")).hexdigest()[:12]
    assert dp.rendered_key(REPO) == key
    assert _files(state / "rendered") == [f"{key}/overlay/tpl.md"]
    assert (state / "rendered" / key / "overlay" / "tpl.md").read_text(encoding="utf-8") == "toy-ns\n"
    assert dp.rendered_key(REPO) != dp.rendered_key(REPO.parent)


def test_la_escritura_de_rendered_es_atomica(tmp_path, monkeypatch):
    calls: list[tuple[str, str]] = []
    real = os.replace
    monkeypatch.setattr(dp.os, "replace", lambda a, b: (calls.append((str(a), str(b))), real(a, b))[1])
    out = tmp_path / "r" / "x.md"
    dp.write_atomic(out, b"hola")
    assert out.read_bytes() == b"hola" and len(calls) == 1 and calls[0][1] == str(out)
    assert sorted(p.name for p in out.parent.iterdir()) == ["x.md"]  # no queda el temporal


# --- 9. sombra con name y source normalizados -------------------------------------------------------------------------

@pytest.mark.parametrize("entry", [
    {"name": "Worker-Worktree.MD", "source": "mine.md", "destination_rel_home": ".x/a.md"},
    {"name": "mine", "source": "Agents\\Worker-Worktree.md", "destination_rel_home": ".x/a.md"},
    {"name": "mine", "source": "./agents/worker-worktree.md", "destination_rel_home": ".x/a.md"},
], ids=["name_mayusculas", "source_barras_y_mayusculas", "source_con_punto"])
def test_la_sombra_normaliza_name_y_source(tmp_path, entry):
    ov = tmp_path / "ov"
    ov.mkdir()
    (ov / "manifest.json").write_text(json.dumps([entry]), encoding="utf-8")
    problems = overlay_shadow_problems(CORE, ov, namespace="harness")
    assert len(problems) == 1 and "is already in the core" in problems[0]


# --- 10. la capa no retira ni convierte en stub skills del núcleo -------------------------------------------------------

@pytest.mark.parametrize("key", ["retire_from_skills_dir", "stub_skills"])
def test_la_capa_no_retira_ni_stubea_skills_del_nucleo(tmp_path, key):
    ov = tmp_path / "skills"
    ov.mkdir()
    (ov / "manifest.json").write_text(json.dumps({key: ["verify-change"]}), encoding="utf-8")
    with pytest.raises(DeployError, match="verify-change"):
        load_skill_plan(REPO / "skills", ov)
