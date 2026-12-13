"""package_install_guard: instalar un paquete que el proyecto no declara pregunta a la persona (o se niega, si la capa lo dice)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.execution.config import ConfigError, load_overlay
from harness.governance.package_guard import make_package_install_guard
from harness.tools.events import DecisionKind, EventType, GuardDecision, HarnessEvent

ALLOW, ASK, DENY = DecisionKind.ALLOW, DecisionKind.ASK, DecisionKind.DENY


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / ".git").mkdir(parents=True)
    (root / "src" / "deep" / "er").mkdir(parents=True)
    (root / "web").mkdir()
    (root / "pyproject.toml").write_text(
        '[project]\nname = "demo"\ndependencies = ["httpx>=0.27", "Zope.Interface[test]~=6.0"]\n'
        '[project.optional-dependencies]\ndev = ["pytest"]\n[tool.poetry.dependencies]\nrich = "^13"\n'
        '[tool.poetry.group.dev.dependencies]\nblack = "*"\n', encoding="utf-8")
    (root / "requirements-dev.txt").write_text("# x\nruff==0.5  # lint\n-r other.txt\n", encoding="utf-8")
    (root / "web" / "package.json").write_text(
        json.dumps({"dependencies": {"left-pad": "1"}, "devDependencies": {"@acme/ui": "2"}}), encoding="utf-8")
    return root


def _decide(cmd: str, cwd: Path, tool: str = "Bash", undeclared: str = "ask") -> GuardDecision:
    return make_package_install_guard(undeclared)(
        HarnessEvent(EventType.PRE_TOOL, "claude-code", cwd=str(cwd), tool_name=tool, tool_input={"command": cmd}))


@pytest.mark.parametrize("cmd", [
    "pip install fake-kit", "py -X utf8 -m pip install fake-kit", "python3.12 -m pip install -U fake-kit", "pip3 install fake-kit",
    "sudo pip install fake-kit", "sudo -H pip install fake-kit", "uv pip install fake-kit", "uv add fake-kit",
    "uv tool install fake-kit", "pipx install fake-kit", "pipx inject app fake-kit", "poetry add fake-kit",
    "poetry add --group dev fake-kit@^1", "npm install fake-kit", "npm i -g fake-kit", "npm.cmd i fake-kit", "pnpm add fake-kit",
    "pnpm --filter web add fake-kit", "yarn add fake-kit", "yarn global add fake-kit", "bun add fake-kit", "bun i fake-kit",
    "cd src && pip install fake-kit", "bash -c 'pip install fake-kit'", "P=fake-kit; pip install $P",
    "pip install httpx fake-kit", "pip install --index-url https://pypi.org/simple fake-kit", "pip install 'fake-kit[x]>=1,<2'",
    "pip install -r requirements-dev.txt fake-kit", "if true; then pip install fake-kit; fi", "(pip install fake-kit)",
    ".venv/Scripts/python.exe -I -m pip install fake-kit", "./.venv/bin/pip install fake-kit",
    "pip install fake-kit > log.txt 2>&1", "pip \\\n  install fake-kit",
])
def test_un_paquete_sin_declarar_pregunta(repo, cmd):
    got = _decide(cmd, repo)
    assert got.decision is ASK
    assert "fake-kit" in got.reason and "app," not in got.reason


@pytest.mark.parametrize("cmd", [
    "pip install https://example.com/fake-1.0.whl", "pip install git+https://example.com/x/y", "npm i someone/fake-kit",
    "pip install -e git+https://example.com/x/y#egg=z", "pip install $UNKNOWN_PACKAGE_NAME", "pip install $(cat list.txt)",
])
def test_lo_que_viene_de_fuera_o_no_se_puede_leer_pregunta(repo, cmd):
    assert _decide(cmd, repo).decision is ASK


@pytest.mark.parametrize("cmd", [
    "pip install httpx", "pip install 'httpx>=0.28'", "pip install zope-interface", "pip install zope_interface", "uv add rich",
    "poetry add black", "pip install pytest ruff", "pip install -e .", "pip install -e '.[dev]'", "pip install .[dev]",
    "pip install ../other", "pip install dist/demo-1.0-py3-none-any.whl", "pip install -r requirements.txt", "pip install",
    "pip install -U pip setuptools wheel", "py -m pip install --upgrade pip", "pip install --target out httpx",
    "pip install --index-url https://pypi.org/simple httpx", "pip install -t out -i https://x.example/simple httpx",
    "pip install --timeout 5 httpx 2>&1 | tail -3", "pip install httpx > log.txt", "pip install httpx # fake-kit",
    "cd web && npm install left-pad @acme/ui@2", "npm --prefix web install left-pad", "pnpm -C web add -w left-pad", "npm ci",
    "npm install", "npm run install fake-kit", "yarn install", "pip download fake-kit", "pip uninstall fake-kit", "pip list",
    "echo 'pip install fake-kit'", "git commit -m 'pip install fake-kit'", "grep 'npm i fake-kit' README.md",
    "cat > notes.md <<'A'\npip install fake-kit\nA\n", "docker run x pip install fake-kit", "ssh host 'pip install fake-kit'",
    "cd src/deep/er && pip install httpx",
])
def test_lo_declarado_lo_local_y_lo_que_no_instala_pasa(repo, cmd):
    got = _decide(cmd, repo)
    assert got.decision is ALLOW, got.reason


@pytest.mark.parametrize("cmd", [
    "pip install --new-option value httpx", "npm install --some-option value", "uv add --new-option value rich",
    "poetry add --new-option=value black", "npm --new-option value install", "pnpm --new-option value add -C web left-pad",
])
def test_el_valor_de_una_opcion_desconocida_no_es_un_paquete(repo, cmd):
    got = _decide(cmd, repo)
    assert got.decision is ALLOW, got.reason


@pytest.mark.parametrize("cmd", [
    "pip install --upgrade --no-deps --pre fake-kit", "pip install -qU fake-kit", "pip install -vvv --user fake-kit",
    "pip install --break-system-packages fake-kit", "pip install --no-something-new fake-kit", "pip install --new-option value fake-kit",
    "pip install --new-option=1 fake-kit", "pip install -rrequirements.txt fake-kit", "uv add --dev fake-kit", "uv pip install --system fake-kit", "poetry add -D fake-kit",
    "poetry add --editable fake-kit", "npm i -D fake-kit", "npm install --save-dev --save-exact fake-kit", "npm i --legacy-peer-deps fake-kit",
    "pnpm add -w fake-kit", "pnpm add -Dw fake-kit", "yarn add -W --dev fake-kit", "bun add -d fake-kit", "npm --new-option install fake-kit",
])
def test_tras_una_opcion_sin_valor_el_paquete_se_sigue_viendo(repo, cmd):
    got = _decide(cmd, repo)
    assert got.decision is ASK and "fake-kit" in got.reason


def test_de_pyproject_solo_cuentan_las_listas_de_dependencias(repo):
    """El nombre, las palabras clave, un grupo o una opción de una herramienta no declaran ningún paquete."""
    (repo / "pyproject.toml").write_text(
        '[build-system]\nrequires = ["hatchling"]\n[project]\nname = "demo"\nkeywords = ["fake-kit", "zork"]\n'
        'dependencies = [\n  "httpx>=0.27", # "fake-comment"\n]\n[project.optional-dependencies]\nfake-extra = ["pytest"]\n'
        '[dependency-groups]\nfake-group = ["ruff", {include-group = "dev"}]\ndev = ["black==1"]\n'
        '[tool.uv]\ndev-dependencies = ["mypy"]\n[tool.pdm.dev-dependencies]\nfake-pdm = ["tox"]\n'
        '[tool.hatch.envs.test]\ndependencies = ["nox"]\nextra-dependencies = ["coverage"]\n'
        '[tool.poetry.dependencies]\nrich = "^13"\nattrs = [{version = "1", python = "<3"}]\n'
        '[tool.ruff]\nselect = ["fake-rule"]\n', encoding="utf-8")
    for name in ("hatchling", "httpx", "pytest", "ruff", "black", "mypy", "tox", "nox", "coverage", "rich", "attrs"):
        assert _decide(f"pip install {name}", repo).decision is ALLOW, name
    for name in ("demo", "fake-kit", "zork", "fake-comment", "fake-extra", "fake-group", "dev", "fake-pdm", "fake-rule", "test", "version"):
        assert _decide(f"pip install {name}", repo).decision is ASK, name
    (repo / "pyproject.toml").write_text('[project]\ndependencies = ["httpx"\n', encoding="utf-8")
    assert _decide("pip install httpx", repo).decision is ASK  # un TOML roto no declara nada


def test_en_powershell(repo):
    assert _decide("$p = 'fake-kit'; pip install $p", repo, "PowerShell").decision is ASK
    assert _decide("foreach ($p in 'httpx','ruff') { pip install $p }", repo, "PowerShell").decision is ALLOW
    assert _decide("if ($x) { npm.cmd install fake-kit }", repo, "PowerShell").decision is ASK
    assert _decide("py -m pip install httpx 2>$null", repo, "PowerShell").decision is ALLOW


def test_el_manifiesto_se_busca_hasta_la_raiz_del_repo_y_no_mas_alla(repo, tmp_path):
    (tmp_path / "requirements.txt").write_text("outside\n", encoding="utf-8")
    assert _decide("pip install httpx", repo / "src" / "deep" / "er").decision is ALLOW
    assert _decide("pip install outside", repo / "src").decision is ASK


def test_cada_gestor_mira_sus_manifiestos(repo):
    assert _decide("npm install httpx", repo / "web").decision is ASK
    assert _decide("pip install left-pad", repo / "web").decision is ASK
    assert _decide("npm install pip", repo / "web").decision is ASK


def test_el_mensaje_explica_el_porque_sin_reglas_de_nadie(repo):
    reason = _decide("pip install fake-kit", repo).reason
    assert "make up package names" in reason
    assert "#" not in reason


def test_la_capa_puede_negar(repo, tmp_path):
    got = _decide("pip install fake-kit", repo, undeclared="deny")
    assert got.decision is DENY and "fake-kit" in got.reason
    layer = tmp_path / "layer"
    layer.mkdir()
    toml = layer / "overlay.toml"
    toml.write_text("", encoding="utf-8")
    assert load_overlay(layer).undeclared_packages == "ask"
    toml.write_text('[packages]\nundeclared = "deny"\n', encoding="utf-8")
    assert load_overlay(layer).undeclared_packages == "deny"
    toml.write_text('[packages]\nundeclared = "allow"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="packages.undeclared"):
        load_overlay(layer)


def test_el_hook_usa_lo_que_dice_la_capa(repo, tmp_path, monkeypatch):
    from harness.execution.paths import resolve_paths
    from harness.governance.owner import OwnerStore
    from harness.hook_cli import _registry_for_payload

    layer = tmp_path / "layer"
    layer.mkdir()
    (layer / "overlay.toml").write_text('[packages]\nundeclared = "deny"\n', encoding="utf-8")
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    event = HarnessEvent(EventType.PRE_TOOL, "claude-code", cwd=str(repo), tool_name="Bash",
                         tool_input={"command": "pip install fake-kit"})
    for overlay, expected in (("none", ASK), (str(layer), DENY)):
        monkeypatch.setenv("HARNESS_OVERLAY", overlay)
        reg = _registry_for_payload({"cwd": str(repo)}, resolve_paths(), OwnerStore(tmp_path / "owner"),
                                    vetos_path=tmp_path / "v.json")
        spec = next(g for g in reg.list_guards() if g.id == "package_install_guard")
        assert spec.fn(event).decision is expected


def test_una_orden_enredada_que_instala_tambien_pregunta(repo):
    assert _decide("if a; then b; fi; " * 3000 + "pip install fake-kit", repo).decision is ASK
    assert _decide("if a; then b; fi; " * 3000 + "pip list", repo).decision is ALLOW
