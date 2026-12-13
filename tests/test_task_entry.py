"""T5 de la Ola 4.3: el lanzador de tareas del v2 pasa el comando tal cual, devuelve su código y lo registra."""
from __future__ import annotations

import json
import sys

import pytest

from harness import _task_entry as te


def test_separa_nombre_y_comando_sin_reentrecomillar():
    line = r'"C:\py\pyw.exe" -X utf8 "C:\h\harness\_task_entry.py" --name Demo-respaldo cmd.exe /d /c ""C:\x.cmd" >> "C:\l.log" 2>&1"'
    assert te.split_command_line(line) == ("Demo-respaldo", r'cmd.exe /d /c ""C:\x.cmd" >> "C:\l.log" 2>&1"')
    assert te.split_command_line(r'pyw C:\h\_task_entry.py --name "Con espacio" prog a') == ("Con espacio", "prog a")
    assert te.split_command_line(r'pyw C:\h\_task_entry.py prog a b') == ("", "prog a b")
    assert te.split_command_line("pyw otro.py prog") == ("", "")


@pytest.mark.skipif(sys.platform != "win32", reason="CREATE_NO_WINDOW es de Windows")
def test_devuelve_el_codigo_y_deja_una_fila(tmp_path, monkeypatch):
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path))
    code = te.run("prueba", f'"{sys.executable}" -c "raise SystemExit(3)"')
    assert code == 3
    (row,) = [json.loads(x) for x in (tmp_path / "logs" / "tasks.jsonl").read_text(encoding="utf-8").splitlines()]
    assert row["task"] == "prueba" and row["code"] == 3 and row["seconds"] >= 0 and row["program"].endswith(".exe")
