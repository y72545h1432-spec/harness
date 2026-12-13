"""U2 (SPEC §0.5, §7.1 a2): el punto de entrada del hook no puede fallar abierto.

Si el `import` del arnés revienta antes de decidir, `_hook_entry.py` moría con un traceback (rc=1) que
Claude Code trata como «no bloqueante»: la herramienta pasaba. Ahora PreToolUse deniega con el formato del
driver y los demás eventos dejan pasar con aviso.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
ENTRY = REPO / "harness" / "_hook_entry.py"


def _broken_tree(tmp_path: Path, *, with_driver: bool) -> Path:
    """Copia `_hook_entry.py` junto a un paquete `harness` cuyo `hook_cli` revienta al importarse."""
    root = tmp_path / "repo"
    pkg = root / "harness"
    pkg.mkdir(parents=True)
    shutil.copy2(ENTRY, pkg / "_hook_entry.py")
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "hook_cli.py").write_text("raise ImportError('modulo roto a proposito')\n", encoding="utf-8")
    if with_driver:
        drivers = root / "adapters" / "drivers"
        drivers.mkdir(parents=True)
        shutil.copy2(REPO / "adapters" / "drivers" / "claude-code.json", drivers / "claude-code.json")
    return pkg / "_hook_entry.py"


def _run(entry: Path, event: str, payload: dict, tmp_path: Path) -> subprocess.CompletedProcess:
    """Lanza el hook como lo despliega `adapters/` (C5): `-X utf8 -P -m harness._hook_entry`.

    `PYTHONPATH` apunta a la raíz del árbol de `entry`: `harness` está instalado en modo editable desde otro checkout
    y, sin él, `-m harness._hook_entry` importaría ese paquete y no el de la prueba (`-P` no ignora `PYTHONPATH`; solo
    quita la carpeta del script y el `cwd`)."""
    env = dict(os.environ)
    env["HARNESS_STATE_ROOT"] = str(tmp_path / "state")
    env["PYTHONPATH"] = str(entry.parents[1])
    env["PYTHONNOUSERSITE"] = "1"
    return subprocess.run(
        [sys.executable, "-X", "utf8", "-P", "-m", "harness._hook_entry", "claude-code", event],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=str(tmp_path),
        timeout=60,
        check=False,
    )


@pytest.mark.parametrize("with_driver", [True, False])
def test_import_roto_en_pretool_deniega(tmp_path, with_driver):
    entry = _broken_tree(tmp_path, with_driver=with_driver)
    proc = _run(entry, "PreToolUse", {"tool_name": "Bash", "tool_input": {"command": "ls"}}, tmp_path)
    assert proc.returncode == 2, proc.stderr
    data = json.loads(proc.stdout)
    hso = data["hookSpecificOutput"]
    assert hso["permissionDecision"] == "deny"
    assert hso["hookEventName"] == "PreToolUse"
    assert "ImportError" in hso["permissionDecisionReason"]
    assert "ImportError" in proc.stderr  # con rc=2 Claude Code solo lee stderr


def test_import_roto_en_posttool_no_bloquea_y_queda_registrado(tmp_path):
    entry = _broken_tree(tmp_path, with_driver=True)
    proc = _run(entry, "PostToolUse", {"tool_name": "Bash"}, tmp_path)
    assert proc.returncode == 0
    assert "ImportError" in proc.stderr
    log = tmp_path / "state" / "logs" / "hook_entry_failures.jsonl"
    rec = json.loads(log.read_text(encoding="utf-8").strip().splitlines()[-1])
    assert rec["event"] == "PostToolUse" and rec["blocked"] is False and "ImportError" in rec["reason"]


def test_import_roto_sin_driver_en_stop_no_bloquea(tmp_path):
    # Sin driver legible no se puede saber el mapa de eventos: solo PreToolUse se trata como bloqueable,
    # un Stop denegado dejaría al agente sin poder parar.
    entry = _broken_tree(tmp_path, with_driver=False)
    proc = _run(entry, "Stop", {}, tmp_path)
    assert proc.returncode == 0


def test_entrada_sana_sigue_igual(tmp_path):
    payload = {"hook_event_name": "PreToolUse", "cwd": str(REPO), "tool_name": "Read",
               "tool_input": {"file_path": str(REPO / "README.md")}}
    proc = _run(ENTRY, "PreToolUse", payload, tmp_path)
    assert proc.returncode == 0, proc.stderr
