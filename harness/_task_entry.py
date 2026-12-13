"""Lanzador de tareas programadas del v2 (Ola 4.3, T5).

    pyw.exe -X utf8 _task_entry.py [--name <tarea>] <programa> [argumentos...]

Corre el comando sin abrir ventanas (el hijo recibe una consola oculta que heredan sus descendientes; con Windows
Terminal por defecto, cada `git` de un proceso sin consola abría una ventana y robaba el foco) y devuelve su código
de salida: el panel tiene que ver los fallos. Además deja una fila por corrida en
`<state_root>/logs/tasks.jsonl` (tarea, programa, huella del comando, inicio, duración, código), parte del
«registro de todo». Solo biblioteca estándar: no depende de que el paquete del arnés importe.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

_TAIL = re.compile(r'_task_entry\.py"?\s+', re.I)
_NAME = re.compile(r'--name\s+("([^"]*)"|(\S+))\s+')


def split_command_line(line: str) -> tuple[str, str]:
    """(nombre, comando) de lo que sigue a este script, tal cual: re-entrecomillar rompe `cmd /c ""..." >>"`."""
    m = _TAIL.search(line)
    rest = line[m.end():].strip() if m else ""
    name = ""
    n = _NAME.match(rest + " ")
    if n:
        name = n.group(2) if n.group(2) is not None else n.group(3)
        rest = (rest + " ")[n.end():].strip()
    return name, rest


def _state_root() -> Path:
    env = os.environ.get("HARNESS_STATE_ROOT")
    if env:
        return Path(env)
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "harness"


def log_run(name: str, command: str, started: float, seconds: float, code: int, state_root: Path | None = None) -> None:
    try:
        prog = command.strip().strip('"').split('"')[0].split(" ")[0] if command else ""
        row = {
            "ts": datetime.fromtimestamp(started, timezone.utc).isoformat(timespec="seconds"),
            "task": name, "program": Path(prog).name, "command_sha": hashlib.sha256(command.encode()).hexdigest()[:16],
            "seconds": round(seconds, 3), "code": code,
        }
        path = (state_root or _state_root()) / "logs" / "tasks.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001 — registrar nunca cambia el resultado de la tarea
        pass


def run(name: str, command: str) -> int:
    t0 = time.time()
    try:
        code = subprocess.run(command, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode
    except OSError:
        code = 127
    log_run(name, command, t0, time.time() - t0, code)
    return code


if __name__ == "__main__":
    get = __import__("ctypes").windll.kernel32.GetCommandLineW
    get.restype = __import__("ctypes").c_wchar_p
    task, cmd = split_command_line(get())
    if not cmd:
        sys.exit(2)
    sys.exit(run(task, cmd))
