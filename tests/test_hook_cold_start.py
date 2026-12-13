"""G: el camino del hook (`_hook_entry.py`) no importa `harness.__main__` ni el CLI entero.

Cada llamada a herramienta arranca un proceso nuevo; `harness.__main__` importaba todo el arnés (verificacion,
benchmarks, dashboard...) y costaba ~0,6 s en frio. El camino del hook vive en `harness.hook_cli`. Un plugin de la capa
solo se importa dentro de sus workspaces (C4): la sonda corre con una capa de juguete que declara uno.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

_PROBE = r"""
import io, json, sys
sys.path.insert(0, sys.argv[1])
sys.stdin = io.StringIO(json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}, "cwd": sys.argv[2]}))
from harness import _hook_entry
rc = _hook_entry._run(["hook", "claude-code", "PreToolUse"])
heavy = [m for m in ("harness.__main__", "harness.verification.fp_measure", "harness.verification.conformance",
                      "harness.observability.dashboard", "harness.observability.doctor", "harness.lifecycle.skills",
                      *json.loads(sys.argv[3]))
         if m in sys.modules]
sys.stderr.write("PROBE " + json.dumps({"rc": rc, "heavy": heavy, "hook_cli": "harness.hook_cli" in sys.modules}))
"""


_PLUGIN_MODULES = ["coldplug.plugin", "coldplug.heavy"]


def _toy_overlay(tmp_path: Path) -> tuple[Path, Path]:
    """Capa con el plugin `coldplug` (su `plugin.py` importa `coldplug.heavy`) y su workspace `tmp_path/ws`."""
    ws = tmp_path / "ws"
    ws.mkdir()
    ov = tmp_path / "overlay"
    pkg = ov / "plugins" / "coldplug"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "heavy.py").write_text("VALOR = 1\n", encoding="utf-8")
    (pkg / "plugin.py").write_text("from coldplug import heavy\n\n\ndef register(registry, ctx):\n    pass\n",
                                   encoding="utf-8")
    (ov / "overlay.toml").write_text(
        '[[plugins]]\nname = "coldplug"\nentry = "plugins/coldplug/plugin.py:register"\n'
        f"workspaces = [{json.dumps(str(ws))}]\n",
        encoding="utf-8",
    )
    return ov, ws


def _probe(tmp_path: Path, overlay: Path, cwd: Path) -> dict:
    env = dict(os.environ, HARNESS_STATE_ROOT=str(tmp_path / "st"), LOCALAPPDATA=str(tmp_path / "lad"),
               HARNESS_OVERLAY=str(overlay))
    env.pop("PYTHONPATH", None)
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", _PROBE, str(REPO), str(cwd), json.dumps(_PLUGIN_MODULES)],
        capture_output=True, text=True, encoding="utf-8", env=env, timeout=120, check=False,
    )
    line = [l for l in proc.stderr.splitlines() if l.startswith("PROBE ")]
    assert line, proc.stderr
    info = json.loads(line[-1][len("PROBE "):])
    assert info["rc"] == 0, proc.stderr
    assert info["hook_cli"] is True
    return info


def test_pretool_no_importa_main_ni_verificacion(tmp_path):
    overlay, _ = _toy_overlay(tmp_path)
    info = _probe(tmp_path, overlay, tmp_path)  # fuera del workspace del plugin
    assert info["heavy"] == [], f"el camino del hook volvio a importar {info['heavy']}"


def test_pretool_importa_el_plugin_solo_dentro_de_su_workspace(tmp_path):
    overlay, ws = _toy_overlay(tmp_path)
    info = _probe(tmp_path, overlay, ws)  # control: dentro sí carga, así el caso de fuera no pasa por vacío
    assert info["heavy"] == _PLUGIN_MODULES


def test_main_reexporta_los_nombres_del_hook():
    import harness.__main__ as cli
    import harness.hook_cli as hc

    for name in ("_cmd_hook", "_cmd_hook_safe", "_hook_failure", "_hook_reason", "_load_adapter_targets",
                 "_registry_for_payload", "_render_hook_template", "_resolve_active_repo_root",
                 "hook_response_decision"):
        assert getattr(cli, name) is getattr(hc, name), name


def test_hook_cli_main_acepta_opciones_del_subcomando(tmp_path, monkeypatch, capsys):
    import io

    import harness.hook_cli as hc

    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "st"))
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}})))
    assert hc.main(["hook", "claude-code", "PreToolUse", "--trust-tier", "trusted_local"]) == 0
