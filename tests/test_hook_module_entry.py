"""Tarea 17 (C5): los hooks desplegados se invocan como módulo, `"{python}" -X utf8 -P -m harness._hook_entry`.

`-P` evita que `-m` ponga la carpeta actual primera en `sys.path`: sin él, un repo con su propio `harness/_hook_entry.py`
se ejecutaría en lugar del paquete. PreToolUse falla cerrado: lleva `"onFailure": "block"`, porque sin esa clave Claude
Code deja pasar la herramienta si el hook sale con un código distinto de 0 y 2, tarda o no arranca
(https://code.claude.com/docs/en/hooks.md, desde la v2.1.295). Con el paquete ausente la orden sale con error y la
herramienta se bloquea; la recuperación es de la persona (`harness uninstall` o editar `settings.json`)."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

from harness.tools.deploy import render_file, template_values

REPO = Path(__file__).resolve().parents[1]
FAKE_MARK = "FAKE_HOOK_ENTRY_RAN"


def _deployed_argv(tmp_path: Path, event: str = "PreToolUse") -> list[str]:
    """La orden de `event` tal como la despliega `adapters/claude-code-settings.json`, ya rellenada."""
    values = template_values(home=tmp_path / "home", namespace="harness", python=sys.executable,
                             code_root=tmp_path / "gone")
    data = json.loads(render_file(REPO / "adapters" / "claude-code-settings.json", values))
    cmd = data["hooks"][event][0]["hooks"][0]["command"]
    return [tok.strip('"') for tok in shlex.split(cmd, posix=False)]


def _run(argv: list[str], *, cwd: Path, pythonpath: Path | None, state: Path, payload: dict | None = None
         ) -> subprocess.CompletedProcess:
    """Lanza un hook como subproceso con el `PYTHONPATH` fijado por la prueba.

    En esta máquina `harness` está instalado en modo editable desde otro checkout (el vivo del dueño): con
    `-P -m harness...` Python importaría ese paquete y la prueba mediría otro código. `-P` no ignora `PYTHONPATH`
    (solo quita la carpeta del script y el `cwd`), así que `PYTHONPATH=<code_root de la prueba>` fija qué paquete
    corre. `pythonpath=None` lo quita del todo, y `PYTHONNOUSERSITE` deja fuera el site del usuario."""
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    if pythonpath is not None:
        env["PYTHONPATH"] = str(pythonpath)
    env["PYTHONNOUSERSITE"] = "1"
    env["HARNESS_STATE_ROOT"] = str(state)
    return subprocess.run(argv, input=json.dumps(payload or {}), capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env, cwd=str(cwd), timeout=60, check=False)


def test_las_plantillas_invocan_el_modulo_con_P():
    for name in ("claude-code-settings.json", "antigravity-hooks.json", "antigravity-hooks-transicion.json"):
        text = (REPO / "adapters" / name).read_text(encoding="utf-8")
        assert "_hook_entry.py" not in text and "_aux_entry.py" not in text, name
        assert '\\"{python}\\" -X utf8 -P -m harness._hook_entry ' in text, name
    cc = json.loads((REPO / "adapters" / "claude-code-settings.json").read_text(encoding="utf-8"))
    assert cc["set"]["statusLine"]["command"] == '"{python}" -X utf8 -P -m harness._aux_entry statusline'
    hooks = [h for groups in cc["hooks"].values() for g in groups for h in g["hooks"]]
    assert hooks and all(" -X utf8 -P -m harness._" in h["command"] for h in hooks)


def _pretool_hooks() -> list[dict]:
    cc = json.loads((REPO / "adapters" / "claude-code-settings.json").read_text(encoding="utf-8"))
    return [h for g in cc["hooks"]["PreToolUse"] for h in g["hooks"]]


def test_pretooluse_nunca_pierde_onfailure_block():
    # Sin `onFailure: "block"`, un hook caído, lento o sin paquete deja pasar la herramienta: la guarda falla abierta.
    hooks = _pretool_hooks()
    assert hooks and all(h.get("onFailure") == "block" for h in hooks), hooks


def test_hook_missing_package_fails_closed(tmp_path):
    argv = _deployed_argv(tmp_path)
    assert argv[1:6] == ["-X", "utf8", "-P", "-m", "harness._hook_entry"]
    empty = tmp_path / "cwd"
    empty.mkdir()
    # `-S` deja fuera site-packages, donde vive el paquete instalado (`-I` no lo oculta): así falta de verdad.
    proc = _run([argv[0], "-S", *argv[1:]], cwd=empty, pythonpath=None, state=tmp_path / "state",
                payload={"tool_name": "Bash", "tool_input": {"command": "ls"}})
    assert proc.returncode != 0 and "No module named 'harness'" in proc.stderr, proc.stderr
    # Un código distinto de 0 y 2 solo bloquea con `onFailure: "block"` en la entrada (Claude Code >= 2.1.295).
    assert all(h.get("onFailure") == "block" for h in _pretool_hooks())


def test_hook_ignores_cwd_package(tmp_path):
    clone = tmp_path / "clone"
    (clone / "harness").mkdir(parents=True)
    (clone / "harness" / "__init__.py").write_text("", encoding="utf-8")
    (clone / "harness" / "_hook_entry.py").write_text(f"print({FAKE_MARK!r})\nraise SystemExit(3)\n", encoding="utf-8")
    argv = _deployed_argv(tmp_path)
    payload = {"hook_event_name": "PreToolUse", "cwd": str(REPO), "tool_name": "Read",
               "tool_input": {"file_path": str(REPO / "README.md")}}
    proc = _run(argv, cwd=clone, pythonpath=REPO, state=tmp_path / "state", payload=payload)
    assert FAKE_MARK not in proc.stdout + proc.stderr
    assert proc.returncode == 0, proc.stderr  # el paquete real deja leer el README
    # Control: sin `-P`, la carpeta actual va primera en `sys.path` y corre el falso.
    no_p = [tok for tok in argv if tok != "-P"]
    shadowed = _run(no_p, cwd=clone, pythonpath=REPO, state=tmp_path / "state", payload=payload)
    assert shadowed.returncode == 3 and FAKE_MARK in shadowed.stdout


def test_solo_pretooluse_lleva_onfailure():
    """Un Stop o un SessionStart que bloquean al fallar dejan a la persona sin sesión, y no protegen nada."""
    template = json.loads((REPO / "adapters" / "claude-code-settings.json").read_text(encoding="utf-8"))
    with_key = {event for event, groups in template["hooks"].items() for g in groups for h in g["hooks"] if "onFailure" in h}
    assert with_key == {"PreToolUse"} and len(template["hooks"]) > 1
