"""C4: plugins declarados en la capa (`[[plugins]]`), cargados solo dentro de sus workspaces y con fail-closed.

Cada prueba arma una capa de juguete en `tmp_path` con un plugin propio; nunca usa la capa real del dueño.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
import time
import uuid
from pathlib import Path

import pytest

from harness.execution.config import load_overlay
from harness.governance.registry import GuardRegistry
from harness.lifecycle import plugins as pl

_PLUGIN_SRC = '''
from harness.governance.registry import GuardSpec
from harness.tools.events import DecisionKind, EventType, GuardDecision


def _deny(event):
    return GuardDecision("{gid}", DecisionKind.DENY, "{gid}: el plugin de prueba niega")


def register(registry, ctx):
    registry.register(GuardSpec(id="{gid}", sim_id="SIM-T", events=(EventType.PRE_TOOL,), fn=_deny))


def cli(subparsers):
    p = subparsers.add_parser("{pkg}", help="subcomando del plugin de prueba")
    p.add_argument("--valor", type=int, default=0)
    p.set_defaults(plugin_handler=lambda args: 40 + args.valor)
'''


@pytest.fixture()
def clean_imports():
    """Deshace lo que el cargador mete en `sys.path` y `sys.modules`: cada prueba importa su propio plugin."""
    path_before = list(sys.path)
    mods_before = set(sys.modules)
    yield
    sys.path[:] = path_before
    for name in set(sys.modules) - mods_before:
        sys.modules.pop(name, None)


_BROKEN_SRC = {
    True: "raise RuntimeError('boom')\n",
    "sysexit": "import sys\nsys.exit(3)\n",
}


def _make_overlay(tmp_path: Path, workspaces: list[str], *, broken: bool | str = False,
                  extra: str = "") -> tuple[Path, str]:
    """Capa de juguete con un plugin `tplug_<id>`; `broken` deja un plugin que no importa (`True`: excepción;
    `"sysexit"`: `sys.exit` al importarse); `extra` se añade al final de `plugin.py`."""
    pkg = f"tplug_{uuid.uuid4().hex[:8]}"
    ov = tmp_path / "overlay"
    pkg_dir = ov / "plugins" / pkg
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
    src = _BROKEN_SRC[broken] if broken else _PLUGIN_SRC.format(gid=f"{pkg}_guard", pkg=pkg)
    (pkg_dir / "plugin.py").write_text(src + extra, encoding="utf-8")
    ws = ", ".join(json.dumps(w) for w in workspaces)
    (ov / "overlay.toml").write_text(
        "[[plugins]]\n"
        f'name = "{pkg}"\n'
        f'entry = "plugins/{pkg}/plugin.py:register"\n'
        f'cli = "plugins/{pkg}/plugin.py:cli"\n'
        f"workspaces = [{ws}]\n",
        encoding="utf-8",
    )
    return ov, pkg


def _load(reg: GuardRegistry, ov: Path, payload: dict, active_repo: Path | None = None):
    return pl.register_plugins(reg, payload, paths=None, overlay_config=load_overlay(ov), active_repo=active_repo)


def _ids(reg: GuardRegistry) -> set[str]:
    return {g.id for g in reg.list_guards()}


# --- dentro / fuera de los workspaces -------------------------------------------------------------------------------

def test_carga_solo_dentro_de_sus_workspaces(tmp_path, clean_imports):
    ws = tmp_path / "ws"
    other = tmp_path / "other"
    ws.mkdir()
    other.mkdir()
    ov, pkg = _make_overlay(tmp_path, [str(ws)])

    reg_out = GuardRegistry()
    assert _load(reg_out, ov, {"tool_name": "Bash", "tool_input": {"command": "ls"}, "cwd": str(other)}) == []
    assert _ids(reg_out) == set()
    assert f"{pkg}.plugin" not in sys.modules  # fuera no se importa nada del plugin

    reg_in = GuardRegistry()
    assert _load(reg_in, ov, {"tool_name": "Bash", "tool_input": {"command": "ls"}, "cwd": str(ws / "sub")}) == []
    assert _ids(reg_in) == {f"{pkg}_guard"}


def test_la_raiz_activa_cuenta_como_dentro(tmp_path, clean_imports):
    ws = tmp_path / "ws"
    ws.mkdir()
    ov, pkg = _make_overlay(tmp_path, [str(ws)])
    reg = GuardRegistry()
    _load(reg, ov, {"tool_name": "Bash", "tool_input": {"command": "ls"}, "cwd": ""}, active_repo=ws)
    assert _ids(reg) == {f"{pkg}_guard"}


@pytest.mark.parametrize("tool,key", [("Write", "file_path"), ("Edit", "file_path"), ("NotebookEdit", "notebook_path"),
                                      ("NotebookEdit", "file_path")])
def test_escritura_con_ruta_absoluta_desde_fuera_cuenta_como_dentro(tmp_path, clean_imports, tool, key):
    ws = tmp_path / "ws"
    other = tmp_path / "other"
    ws.mkdir()
    other.mkdir()
    ov, pkg = _make_overlay(tmp_path, [str(ws)])
    reg = GuardRegistry()
    _load(reg, ov, {"tool_name": tool, "tool_input": {key: str(ws / "a.py")}, "cwd": str(other)})
    assert _ids(reg) == {f"{pkg}_guard"}


def test_ruta_relativa_de_escritura_se_resuelve_contra_el_cwd(tmp_path, clean_imports):
    ws = tmp_path / "ws"
    ws.mkdir()
    ov, pkg = _make_overlay(tmp_path, [str(ws)])
    reg = GuardRegistry()
    _load(reg, ov, {"tool_name": "Write", "tool_input": {"file_path": "../other/x.py"}, "cwd": str(ws)})
    assert _ids(reg) == {f"{pkg}_guard"}  # el cwd ya está dentro
    reg2 = GuardRegistry()
    _load(reg2, ov, {"tool_name": "Write", "tool_input": {"file_path": "ws/x.py"}, "cwd": str(tmp_path)})
    assert _ids(reg2) == {f"{pkg}_guard"}


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_comando_con_ruta_absoluta_dentro_cuenta_como_dentro(tmp_path, clean_imports, tool):
    ws = tmp_path / "ws"
    other = tmp_path / "other"
    ws.mkdir()
    other.mkdir()
    ov, pkg = _make_overlay(tmp_path, [str(ws)])
    reg = GuardRegistry()
    cmd = f'echo hola > "{ws / "nota.txt"}" && ls'
    _load(reg, ov, {"tool_name": tool, "tool_input": {"command": cmd}, "cwd": str(other)})
    assert _ids(reg) == {f"{pkg}_guard"}

    reg_out = GuardRegistry()
    _load(reg_out, ov, {"tool_name": tool, "tool_input": {"command": f"ls {other}"}, "cwd": str(other)})
    assert _ids(reg_out) == set()


def test_rutas_absolutas_de_un_comando():
    cmd = (
        'rm -rf "C:\\Program Files\\x y" && cat C:/Users/you/b.txt; ls /c/Users/you/proj | grep foo '
        "&& cp ./rel/x.py ~/dest/y.py"
    )
    found = pl.absolute_paths_in_command(cmd)
    assert "C:\\Program Files\\x y" in found
    assert "C:/Users/you/b.txt" in found
    assert any(p.replace("\\", "/").lower().endswith("/users/you/proj") for p in found)
    assert any(p.replace("\\", "/").endswith("dest/y.py") for p in found)
    assert not any("rel/x.py" in p for p in found)


# --- patrón y carpeta ------------------------------------------------------------------------------------------------

def test_patron_con_asterisco_sin_distinguir_mayusculas():
    assert pl.matches_workspace("C:\\Users\\you\\Demo-Editor\\src\\x.py", "*demo-editor*")
    assert pl.matches_workspace("c:/users/you/demo-editor", "*DEMO-EDITOR*")
    assert not pl.matches_workspace("C:\\Users\\you\\otro\\x.py", "*demo-editor*")
    assert pl.matches_workspace("D:/work/demo-web", "*demo-web")
    assert not pl.matches_workspace("D:/work/demo-web/x", "*demo-web")  # casa contra la ruta entera


def test_carpeta_sin_distinguir_mayusculas_y_con_separadores_mezclados(tmp_path):
    ws = tmp_path / "Mi_WS"
    ws.mkdir()
    assert pl.matches_workspace(str(ws).upper(), str(ws))
    assert pl.matches_workspace(str(ws / "a" / "b.py").replace("\\", "/"), str(ws).replace("/", "\\"))
    assert not pl.matches_workspace(str(tmp_path / "Mi_WS_otro" / "x"), str(ws))  # prefijo de nombre no es colgar
    assert not pl.matches_workspace(str(tmp_path), str(ws))


# --- plugin roto -----------------------------------------------------------------------------------------------------

def test_plugin_roto_se_reporta_dentro_y_no_fuera(tmp_path, clean_imports):
    ws = tmp_path / "ws"
    other = tmp_path / "other"
    ws.mkdir()
    other.mkdir()
    ov, pkg = _make_overlay(tmp_path, [str(ws)], broken=True)
    fails = _load(GuardRegistry(), ov, {"tool_name": "Write", "tool_input": {"file_path": str(ws / "x")}, "cwd": str(other)})
    assert [f.name for f in fails] == [pkg]
    assert fails[0].reason == f"plugin {pkg} failed to load: RuntimeError: boom; its guards are missing"
    assert _load(GuardRegistry(), ov, {"tool_name": "Write", "tool_input": {"file_path": str(other / "x")},
                                       "cwd": str(other)}) == []


def _run_hook(monkeypatch, tmp_path: Path, ov: Path, payload: dict) -> tuple[int, dict, str]:
    from harness import hook_cli

    monkeypatch.setenv("HARNESS_OVERLAY", str(ov))
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    monkeypatch.setattr("sys.stderr", err)
    code = hook_cli._cmd_hook("claude-code", "PreToolUse")
    text = out.getvalue().strip()
    resp = json.loads(text.splitlines()[-1]) if text else {}
    return code, resp, err.getvalue()


def _tool_payloads(ws: Path, cwd: Path) -> dict[str, dict]:
    return {
        "Write": {"tool_name": "Write", "tool_input": {"file_path": str(ws / "a.txt"), "content": "x"}, "cwd": str(cwd)},
        "Edit": {"tool_name": "Edit", "tool_input": {"file_path": str(ws / "a.txt"), "old_string": "x",
                                                     "new_string": "y"}, "cwd": str(cwd)},
        "NotebookEdit": {"tool_name": "NotebookEdit", "tool_input": {"notebook_path": str(ws / "n.ipynb"),
                                                                     "new_source": "x"}, "cwd": str(cwd)},
        "Bash": {"tool_name": "Bash", "tool_input": {"command": f'ls "{ws}"'}, "cwd": str(cwd)},
        "PowerShell": {"tool_name": "PowerShell", "tool_input": {"command": f'Get-ChildItem "{ws}"'}, "cwd": str(cwd)},
    }


def test_hook_plugin_roto_niega_las_cinco_herramientas_dentro(tmp_path, monkeypatch, clean_imports):
    from harness.hook_cli import _hook_reason, hook_response_decision
    from harness.tools.events import DecisionKind

    ws = tmp_path / "ws"
    ws.mkdir()
    ov, pkg = _make_overlay(tmp_path, [str(ws)], broken=True)
    expected = f"plugin {pkg} failed to load: RuntimeError: boom; its guards are missing"
    for tool, payload in _tool_payloads(ws, ws).items():
        code, resp, err = _run_hook(monkeypatch, tmp_path, ov, payload)
        assert hook_response_decision(code, resp) is DecisionKind.DENY, tool
        assert _hook_reason(resp) == expected, tool
        assert expected in err, tool


def test_hook_plugin_roto_no_tiene_efecto_fuera(tmp_path, monkeypatch, clean_imports):
    from harness.hook_cli import _hook_reason

    ws = tmp_path / "ws"
    other = tmp_path / "other"
    ws.mkdir()
    other.mkdir()
    ov, pkg = _make_overlay(tmp_path, [str(ws)], broken=True)
    for tool, payload in _tool_payloads(other, other).items():
        code, resp, _ = _run_hook(monkeypatch, tmp_path, ov, payload)
        assert "failed to load" not in _hook_reason(resp), tool


def test_hook_plugin_roto_deja_pasar_lectura_y_mcp_dentro(tmp_path, monkeypatch, clean_imports):
    from harness.hook_cli import _hook_reason, hook_response_decision
    from harness.tools.events import DecisionKind

    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.txt").write_text("hola", encoding="utf-8")
    ov, _ = _make_overlay(tmp_path, [str(ws)], broken=True)
    for payload in (
        {"tool_name": "Read", "tool_input": {"file_path": str(ws / "a.txt")}, "cwd": str(ws)},
        {"tool_name": "Grep", "tool_input": {"pattern": "hola", "path": str(ws)}, "cwd": str(ws)},
        {"tool_name": "mcp__srv__consulta", "tool_input": {"q": "x"}, "cwd": str(ws)},
    ):
        code, resp, _ = _run_hook(monkeypatch, tmp_path, ov, payload)
        assert "failed to load" not in _hook_reason(resp), payload["tool_name"]
        assert hook_response_decision(code, resp) is not DecisionKind.DENY, payload["tool_name"]


def test_hook_plugin_sano_aplica_sus_guardas_dentro(tmp_path, monkeypatch, clean_imports):
    from harness.hook_cli import _hook_reason

    ws = tmp_path / "ws"
    other = tmp_path / "other"
    ws.mkdir()
    other.mkdir()
    ov, pkg = _make_overlay(tmp_path, [str(ws)])
    _, resp_in, _ = _run_hook(monkeypatch, tmp_path, ov, _tool_payloads(ws, other)["Write"])
    assert f"{pkg}_guard" in _hook_reason(resp_in)
    _, resp_out, _ = _run_hook(monkeypatch, tmp_path, ov, _tool_payloads(other, other)["Write"])
    assert f"{pkg}_guard" not in _hook_reason(resp_out)


def test_hook_sin_plugins_ni_capa_funciona(tmp_path, monkeypatch):
    from harness import hook_cli

    monkeypatch.setenv("HARNESS_OVERLAY", "none")
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"},
                                                             "cwd": str(tmp_path)})))
    assert hook_cli._cmd_hook("claude-code", "PreToolUse") == 0


# --- etiqueta de capa ------------------------------------------------------------------------------------------------

def test_las_guardas_del_plugin_quedan_etiquetadas_como_de_capa(tmp_path, clean_imports):
    from harness.governance.guards import build_default_registry

    ws = tmp_path / "ws"
    ws.mkdir()
    ov, pkg = _make_overlay(tmp_path, [str(ws)])
    reg = build_default_registry()
    base_ids = _ids(reg)
    _load(reg, ov, {"tool_name": "Bash", "tool_input": {"command": "ls"}, "cwd": str(ws)})
    assert reg.origin_of(f"{pkg}_guard") == "layer"
    assert reg.is_base(f"{pkg}_guard") is False
    assert base_ids and all(reg.is_base(g) for g in base_ids)
    assert {g.id for g in reg.list_guards() if not reg.is_base(g.id)} == {f"{pkg}_guard"}


def test_registro_por_defecto_es_de_la_base():
    from harness.governance.registry import GuardSpec
    from harness.tools.events import DecisionKind, EventType, GuardDecision

    reg = GuardRegistry()
    reg.register(GuardSpec(profiles=("general", "projects"), id="g", sim_id="SIM-T", events=(EventType.PRE_TOOL,),
                           fn=lambda e: GuardDecision("g", DecisionKind.ALLOW)))
    assert reg.origin_of("g") == "base" and reg.is_base("g")
    with pytest.raises(ValueError, match="origin"):
        reg.register(GuardSpec(profiles=("general", "projects"), id="h", sim_id="SIM-T", events=(EventType.PRE_TOOL,),
                               fn=lambda e: GuardDecision("h", DecisionKind.ALLOW)), origin="otro")


# --- CLI ------------------------------------------------------------------------------------------------------------

def test_cli_del_plugin_anade_subcomandos(tmp_path, clean_imports):
    ov, pkg = _make_overlay(tmp_path, ["*nunca*"])
    parser = argparse.ArgumentParser(prog="harness")
    sub = parser.add_subparsers(dest="command", required=True)
    assert pl.add_plugin_clis(sub, load_overlay(ov)) == []
    args = parser.parse_args([pkg, "--valor", "2"])
    assert args.plugin_handler(args) == 42


def test_main_despacha_el_subcomando_del_plugin(tmp_path, monkeypatch, clean_imports):
    from harness.__main__ import main

    ov, pkg = _make_overlay(tmp_path, ["*nunca*"])
    monkeypatch.setenv("HARNESS_OVERLAY", str(ov))
    assert main([pkg, "--valor", "3"]) == 43


def test_cli_con_plugin_roto_avisa_y_sigue(tmp_path, monkeypatch, capsys, clean_imports):
    from harness.__main__ import main

    ov, pkg = _make_overlay(tmp_path, ["*nunca*"], broken=True)
    monkeypatch.setenv("HARNESS_OVERLAY", str(ov))
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    assert main(["paths"]) == 0
    with pytest.raises(SystemExit):
        main([pkg])
    err = capsys.readouterr().err
    assert f"plugin {pkg} failed to load: RuntimeError: boom" in err


# --- entrada ---------------------------------------------------------------------------------------------------------

def test_entry_fuera_de_plugins_es_error(tmp_path):
    with pytest.raises(pl.PluginLoadError, match="plugins/"):
        pl.module_for_entry(tmp_path, "otra/cosa.py:register")
    with pytest.raises(pl.PluginLoadError, match="<file>:<function>"):
        pl.module_for_entry(tmp_path, "plugins/x/plugin.py")
    assert pl.module_for_entry(tmp_path, "plugins/demo/plugin.py:register") == ("demo.plugin", "register")


# --- ronda 1 ---------------------------------------------------------------------------------------------------------

def _msys(path: Path) -> str:
    """`C:\\x\\y` -> `/c/x/y` (Git Bash); en POSIX la ruta tal cual."""
    text = str(path).replace("\\", "/")
    return f"/{text[0].lower()}{text[2:]}" if len(text) > 1 and text[1] == ":" else text


def _inner_quoted_commands(ws: Path) -> dict[str, tuple[str, str]]:
    target = ws / "zz.txt"
    return {
        "bash_c": ("Bash", f'bash -c "echo x > {_msys(target)}"'),
        "powershell_command": ("PowerShell", f'powershell -NoProfile -Command "Set-Content {target} x"'),
        "py_c": ("Bash", f"py -c \"open(r'{target}','w')\""),
    }


@pytest.mark.parametrize("case", ["bash_c", "powershell_command", "py_c"])
def test_ruta_absoluta_dentro_de_un_tramo_entre_comillas_cuenta(tmp_path, monkeypatch, clean_imports, case):
    from harness.hook_cli import _hook_reason

    ws = tmp_path / "ws"
    other = tmp_path / "other"
    ws.mkdir()
    other.mkdir()
    ov, pkg = _make_overlay(tmp_path, [str(ws)])
    tool, cmd = _inner_quoted_commands(ws)[case]
    _, resp, _ = _run_hook(monkeypatch, tmp_path, ov, {"tool_name": tool, "tool_input": {"command": cmd},
                                                       "cwd": str(other)})
    assert f"{pkg}_guard" in _hook_reason(resp), cmd


def test_rutas_unc_con_barra_invertida():
    found = pl.absolute_paths_in_command(r"copy x.txt \\host\c$\Users\you\demo-editor\y.txt")
    assert r"\\host\c$\Users\you\demo-editor\y.txt" in found
    assert pl.matches_workspace(found[0], "*demo-editor*")


def test_plugin_que_hace_sys_exit_al_importarse_falla_cerrado(tmp_path, monkeypatch, clean_imports):
    from harness.hook_cli import _hook_reason, hook_response_decision
    from harness.tools.events import DecisionKind

    ws = tmp_path / "ws"
    ws.mkdir()
    ov, pkg = _make_overlay(tmp_path, [str(ws)], broken="sysexit")
    fails = _load(GuardRegistry(), ov, {"tool_name": "Bash", "tool_input": {"command": "ls"}, "cwd": str(ws)})
    assert [f.reason for f in fails] == [f"plugin {pkg} failed to load: SystemExit: 3; its guards are missing"]
    code, resp, _ = _run_hook(monkeypatch, tmp_path, ov, _tool_payloads(ws, ws)["Write"])
    assert hook_response_decision(code, resp) is DecisionKind.DENY
    assert "SystemExit: 3" in _hook_reason(resp)


def test_cli_con_plugin_que_hace_sys_exit_avisa_y_sigue(tmp_path, monkeypatch, capsys, clean_imports):
    ov, pkg = _make_overlay(tmp_path, ["*nunca*"], broken="sysexit")
    parser = argparse.ArgumentParser(prog="harness")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("propio")
    fails = pl.add_plugin_clis(sub, load_overlay(ov))
    assert [f.error for f in fails] == ["SystemExit: 3"]
    assert parser.parse_args(["propio"]).command == "propio"
    assert f"plugin {pkg} failed to load: SystemExit: 3" in capsys.readouterr().err


def test_keyboard_interrupt_no_se_traga(tmp_path, clean_imports):
    ws = tmp_path / "ws"
    ws.mkdir()
    ov, _ = _make_overlay(tmp_path, [str(ws)])
    (next((ov / "plugins").iterdir()) / "plugin.py").write_text("raise KeyboardInterrupt\n", encoding="utf-8")
    with pytest.raises(KeyboardInterrupt):
        _load(GuardRegistry(), ov, {"tool_name": "Bash", "tool_input": {"command": "ls"}, "cwd": str(ws)})


def test_call_paths_usa_el_cwd_normalizado(tmp_path, clean_imports):
    ws = tmp_path / "ws"
    ws.mkdir()
    ov, pkg = _make_overlay(tmp_path, [str(ws)])
    reg = GuardRegistry()
    pl.register_plugins(reg, {"toolCall": {"name": "run_command"}}, paths=None, overlay_config=load_overlay(ov),
                        active_repo=None, tool_name="PowerShell", tool_input={"command": "ls"}, cwd=str(ws))
    assert _ids(reg) == {f"{pkg}_guard"}


def test_hook_antigravity_cuenta_workspace_paths_como_cwd(tmp_path, monkeypatch, clean_imports):
    from harness import hook_cli
    from harness.hook_cli import _hook_reason

    ws = tmp_path / "ws"
    ws.mkdir()
    ov, pkg = _make_overlay(tmp_path, [str(ws)])
    monkeypatch.setenv("HARNESS_OVERLAY", str(ov))
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    payload = {"workspacePaths": [str(ws)], "toolCall": {"name": "run_command", "args": {"CommandLine": "ls"}}}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    hook_cli._cmd_hook("antigravity", "PreToolUse")
    text = out.getvalue().strip()
    resp = json.loads(text.splitlines()[-1]) if text else {}
    assert f"{pkg}_guard" in (_hook_reason(resp) or json.dumps(resp, ensure_ascii=False))


@pytest.mark.parametrize("ws", ["relativa/carpeta", "carpeta"])
def test_workspace_relativo_es_error_de_config(tmp_path, ws):
    from harness.execution.config import ConfigError

    ov, _ = _make_overlay(tmp_path, [ws])
    with pytest.raises(ConfigError, match=r"plugins\[0\]\.workspaces"):
        load_overlay(ov)


def test_workspace_absoluto_con_tilde_o_patron_es_valido(tmp_path):
    ov, _ = _make_overlay(tmp_path, [str(tmp_path / "ws"), "~/proj", "*demo*"])
    assert load_overlay(ov).plugins[0].workspaces == (str(tmp_path / "ws"), "~/proj", "*demo*")


def test_main_no_carga_plugins_para_un_subcomando_del_nucleo(tmp_path, monkeypatch):
    import harness.lifecycle.plugins as plmod
    from harness.__main__ import main

    calls = []
    monkeypatch.setattr(plmod, "add_plugin_clis", lambda *a, **k: calls.append(a) or [])
    ov, _ = _make_overlay(tmp_path, ["*nunca*"])
    monkeypatch.setenv("HARNESS_OVERLAY", str(ov))
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}})))
    assert main(["hook", "claude-code", "PreToolUse"]) == 0
    assert main(["paths"]) == 0
    assert calls == []
    with pytest.raises(SystemExit):
        main(["no-existe"])
    assert len(calls) == 1  # lo que no es del núcleo puede venir de un plugin


def _broken_case_payloads(ws: Path):
    def fn(case, tmp):
        return [{"hook_event_name": "PreToolUse", "tool_name": "Write", "session_id": "s",
                 "tool_input": {"file_path": str(ws / "a.txt"), "content": "x"}, "cwd": str(ws)}]
    return fn


def test_conformidad_con_plugin_roto_niega_como_el_hook(tmp_path, monkeypatch, clean_imports):
    from harness.__main__ import _conformance_decide

    ws = tmp_path / "ws"
    ws.mkdir()
    ov, pkg = _make_overlay(tmp_path, [str(ws)], broken=True)
    monkeypatch.setenv("HARNESS_OVERLAY", str(ov))
    decision, fired = _conformance_decide(_broken_case_payloads(ws))({})
    assert decision == "deny"
    assert fired == ["plugin_fail_closed"]


def test_fp_con_plugin_roto_no_evalua_guardas_como_el_hook(tmp_path, monkeypatch, clean_imports):
    from harness.__main__ import _fp_bank_decide

    ws = tmp_path / "ws"
    ws.mkdir()
    ov, pkg = _make_overlay(tmp_path, [str(ws)], broken=True)
    monkeypatch.setenv("HARNESS_OVERLAY", str(ov))
    monkeypatch.setattr("harness.verification.conformance.materialize", _broken_case_payloads(ws))
    rows = _fp_bank_decide()({})
    assert [r["decision"] for r in rows] == ["deny"]
    assert rows[0]["guard_id"] == "plugin_fail_closed" and rows[0]["tool_name"] == "Write"


def test_un_caso_del_banco_declara_el_repo_publico(tmp_path, monkeypatch, clean_imports):
    """Una guarda que solo actúa sobre `[public_repo] repo` se mide con el del caso, no con el de la capa de quien mide."""
    from harness.__main__ import _fp_bank_decide

    ws = tmp_path / "ws"
    ws.mkdir()
    ov, pkg = _make_overlay(tmp_path, [str(ws)])
    plugin = ov / "plugins" / pkg / "plugin.py"
    plugin.write_text(plugin.read_text(encoding="utf-8").replace(
        "def register(registry, ctx):\n", "def register(registry, ctx):\n    if ctx.overlay_config.public_repo.repo != 'acme/widget':\n        return\n"),
        encoding="utf-8")
    monkeypatch.setenv("HARNESS_OVERLAY", str(ov))
    case = {"id": "T-1", "event": {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "ls"},
                                   "cwd": str(ws)}}
    fired = {row["guard_id"] for row in _fp_bank_decide()({**case, "setup": {"public_repo": "acme/widget"}})}
    assert f"{pkg}_guard" in fired
    assert f"{pkg}_guard" not in {row["guard_id"] for row in _fp_bank_decide()(case)}


def test_sim_seed_siembra_las_fichas_de_cada_plugin(tmp_path, monkeypatch, clean_imports):
    from harness.__main__ import main
    from harness.context.sim import SimStore

    extra = (
        "\n\ndef sim_entries():\n"
        "    from harness.context.sim import SimEntry\n"
        "    return [SimEntry('SIM-TPLUG', 'governance', 'tplug_guard', 'problema', 'cambio', 'p90 < 5 ms',\n"
        "                     'p90 0,3 ms', 'm1', 'cond')]\n"
    )
    ov, _ = _make_overlay(tmp_path, ["*nunca*"], extra=extra)
    monkeypatch.setenv("HARNESS_OVERLAY", str(ov))
    monkeypatch.setenv("HARNESS_MEMORY_ROOT", str(tmp_path / "mem"))
    assert main(["sim", "seed"]) == 0
    assert main(["sim", "seed"]) == 0  # idempotente
    ids = [e.id for e in SimStore(tmp_path / "mem" / "sim" / "entries.jsonl").load_all()]
    assert ids.count("SIM-TPLUG") == 1


def test_sim_seed_con_plugin_sin_sim_entries_o_roto_sigue(tmp_path, monkeypatch, capsys, clean_imports):
    from harness.__main__ import main

    ov, pkg = _make_overlay(tmp_path, ["*nunca*"], broken=True)
    monkeypatch.setenv("HARNESS_OVERLAY", str(ov))
    monkeypatch.setenv("HARNESS_MEMORY_ROOT", str(tmp_path / "mem"))
    assert main(["sim", "seed"]) == 0
    assert f"plugin {pkg} failed to load" in capsys.readouterr().err


def test_live_overlay_copia_los_plugins_que_declara(live_overlay):
    if live_overlay is None:
        pytest.skip("la config no carga ninguna capa")
    for spec in load_overlay(live_overlay).plugins:
        for entry in filter(None, (spec.entry, spec.cli)):
            assert (live_overlay / entry.rpartition(":")[0]).is_file(), entry


# --- rutas repetitivas: el hook caduca si no acaba ---------------------------------------------------------------------

def _command_paths(command: str) -> list[str]:
    return pl.call_paths({"tool_name": "Bash", "tool_input": {"command": command}}, None)


@pytest.mark.parametrize("unit", ["a/", "C:\\", "a:/", "/a ", "'/a' ", "~/a ", "C:/a ", "/c/ ", "//a/", "../"])
def test_una_orden_con_rutas_repetitivas_se_lee_en_tiempo_lineal(unit):
    """Con 30 000 caracteres tardaba hasta 5 s. El doble de texto no puede costar cuatro veces más."""
    def cost(size: int) -> float:
        command = "cat /" + unit * (size // len(unit))
        best = float("inf")
        for _ in range(3):
            t = time.process_time()
            assert not pl.inside_workspaces(_command_paths(command), ["*not-there*", "~/not-there", "*a*a*a*not*there"])
            best = min(best, time.process_time() - t)
        return best

    assert cost(30_000) < 0.25 and cost(60_000) < 0.5


def test_una_ruta_larga_sigue_dando_la_de_resolve(tmp_path):
    """Lo que existe está al principio: de ahí en adelante no hay enlaces que seguir."""
    (tmp_path / "real" / "deep").mkdir(parents=True)
    for tail in ("a/" * 900, "b/../" * 600 + "c", "deep/../" * 300 + "deep/" + "x/" * 800):
        raw = f"{tmp_path.as_posix()}/real/{tail}"
        assert len(raw) > pl.LONGEST_RESOLVED
        want = str(Path(raw).resolve()).replace("\\", "/").lower()
        assert pl._norm_path(raw) == want
        assert pl.matches_workspace(raw, str(tmp_path / "real"))


def test_una_ruta_larga_sigue_los_enlaces_del_principio(tmp_path):
    target, link = tmp_path / "target", tmp_path / "link"
    target.mkdir()
    try:
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(target), str(link))
        else:
            link.symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("this machine cannot create links")
    assert pl.matches_workspace(f"{link}/{'a/' * 1_000}", str(target))


@pytest.mark.parametrize("pattern, inside, outside", [
    ("*a*b*c", ["abc", "xaybzc", "abcc", "aabbc", "abcabc"], ["abcd", "acb", "bc", ""]),
    ("ab*ba", ["abba", "abxba"], ["aba", "xabba"]), ("*aa", ["aa", "aaa", "baaa"], ["aab"]), ("*", ["", "x"], []),
    ("a**b", ["ab", "axb"], ["a"]), ("*ab*ab*", ["abab", "xabxabx"], ["aba"]),
])
def test_los_patrones_casan_como_un_comodin(pattern, inside, outside):
    rx = pl._pattern_re(pattern)
    assert all(rx.fullmatch(p) for p in inside) and not any(rx.fullmatch(p) for p in outside)


def test_una_ruta_repetida_sale_las_mismas_veces():
    a, b = _command_paths("cp /x/a /x/b")
    assert _command_paths("cp /x/a /x/b && rm /x/a") == [a, b, a]
