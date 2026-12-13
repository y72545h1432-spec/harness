"""El hook decide solo antes de que el runtime lo corte: si caduca, la llamada puede correr sin que nadie la haya revisado."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from harness import _hook_entry

REPO = Path(__file__).resolve().parents[1]
BUDGET_S = 1.0
# Las cuatro maneras de no acabar: las dos primeras no sueltan el intérprete, y la segunda ni siquiera mira señales.
STUCK = {
    "patron_exponencial": 'import re\nre.search(r"(a+)+$", "a" * 60 + "b")',
    "patron_cuadratico": 'import re\nre.search(r"a[^b]*c", "a" * 3_000_000)',
    "bucle": "while True:\n    pass",
    "proceso_hijo": 'import subprocess, sys\nsubprocess.run([sys.executable, "-c", "import time; time.sleep(30)"], capture_output=True)',
}
ANSWERS = 'print(\'{"decision": "allow"}\')\nreturn 0'


def _entry_root(tmp_path: Path, body: str, budget: float = BUDGET_S) -> Path:
    """El `_hook_entry.py` de verdad con un tope corto, junto a un `hook_cli.main` que hace `body`."""
    pkg = tmp_path / "repo" / "harness"
    pkg.mkdir(parents=True)
    text, n = re.subn(r"(?m)^BUDGET_S = .*$", f"BUDGET_S = {budget}",
                      (REPO / "harness" / "_hook_entry.py").read_text(encoding="utf-8"))
    assert n == 1
    (pkg / "_hook_entry.py").write_text(text, encoding="utf-8")
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "hook_cli.py").write_text("def main(argv):\n" + "".join(f"    {ln}\n" for ln in body.splitlines()), encoding="utf-8")
    shutil.copytree(REPO / "adapters" / "drivers", tmp_path / "repo" / "adapters" / "drivers")
    return tmp_path / "repo"


def _run(root: Path, runtime: str, event: str) -> tuple[subprocess.CompletedProcess, float]:
    env = dict(os.environ, HARNESS_STATE_ROOT=str(root / "state"), PYTHONPATH=str(root), PYTHONNOUSERSITE="1")
    t = time.monotonic()
    proc = subprocess.run([sys.executable, "-X", "utf8", "-P", "-m", "harness._hook_entry", runtime, event], input="{}",
                          capture_output=True, text=True, encoding="utf-8", env=env, cwd=str(root), timeout=25, check=False)
    return proc, time.monotonic() - t


def _run_to_files(root: Path, runtime: str, event: str) -> tuple[subprocess.CompletedProcess, float]:
    """`_run` con la salida a un fichero: un nieto que la hereda no retrasa la lectura."""
    env = dict(os.environ, HARNESS_STATE_ROOT=str(root / "state"), PYTHONPATH=str(root), PYTHONNOUSERSITE="1")
    t = time.monotonic()
    with open(root / "out.txt", "w+", encoding="utf-8") as out:
        proc = subprocess.run([sys.executable, "-X", "utf8", "-P", "-m", "harness._hook_entry", runtime, event], input="{}",
                              stdout=out, stderr=subprocess.DEVNULL, text=True, env=env, cwd=str(root), timeout=25, check=False)
        elapsed = time.monotonic() - t
    proc.stdout = (root / "out.txt").read_text(encoding="utf-8")
    return proc, elapsed


@pytest.mark.parametrize("how", STUCK)
@pytest.mark.parametrize("runtime, code", [("claude-code", 2), ("antigravity", 0)])
def test_lo_que_no_acaba_a_tiempo_se_niega_con_su_motivo(tmp_path, how, runtime, code):
    proc, elapsed = _run(_entry_root(tmp_path, STUCK[how]), runtime, "PreToolUse")
    data = json.loads(proc.stdout)  # una sola respuesta, en el formato del driver
    decision = data.get("decision") or data["hookSpecificOutput"]["permissionDecision"]
    assert (proc.returncode, decision) == (code, "deny")
    assert "did not finish" in proc.stdout and "did not finish" in proc.stderr
    assert BUDGET_S <= elapsed < BUDGET_S + 8


def test_lo_que_acaba_a_tiempo_sale_tal_cual(tmp_path):
    proc, _ = _run(_entry_root(tmp_path, ANSWERS, budget=5), "claude-code", "PreToolUse")
    assert (proc.returncode, proc.stdout, proc.stderr) == (0, '{"decision": "allow"}\n', "")


def test_acabar_justo_en_el_tope_no_da_dos_respuestas(tmp_path):
    for n, wait in enumerate((0.9, 0.95, 1.0, 1.05, 1.2)):
        root = _entry_root(tmp_path / str(n), f"import time\ntime.sleep({wait})\n{ANSWERS}")
        proc, _ = _run(root, "antigravity", "PreToolUse")
        assert json.loads(proc.stdout)["decision"] in ("allow", "deny")


@pytest.mark.skipif(sys.platform == "win32", reason="el padre y el hijo solo existen donde hay fork")
@pytest.mark.parametrize("how, decision", [("sleep(4)", "deny"), ("sleep(0)", "allow")])
def test_solo_contesta_uno_aunque_el_hijo_ya_haya_escrito(tmp_path, how, decision):
    """El hijo escribe su respuesta y no acaba de salir; o sale, y un proceso suyo se queda con la salida abierta."""
    body = ("import subprocess, sys, time\nprint('{\"decision\": \"allow\"}', flush=True)\n"
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(6)'])\n"
            f"time.{how}\nreturn 0")
    proc, elapsed = _run_to_files(_entry_root(tmp_path, body), "antigravity", "PreToolUse")
    assert json.loads(proc.stdout)["decision"] == decision
    assert proc.returncode == 0 and elapsed < BUDGET_S + 3


def test_el_resto_de_eventos_no_paga_ni_bloquea(tmp_path):
    """Negar un Stop dejaría al agente sin poder parar."""
    body = 'import sys, time\ntime.sleep(2.5)\nprint("ctypes" in sys.modules)\nreturn 0'
    proc, _ = _run(_entry_root(tmp_path, body), "claude-code", "Stop")
    assert (proc.returncode, proc.stdout) == (0, "False\n")


def test_sin_temporizador_las_guardas_deciden_igual_y_queda_registrado(tmp_path, monkeypatch, capsys):
    def broken(*_args):
        raise OSError("no timers")

    monkeypatch.setattr(_hook_entry, "_arm_windows", broken)
    monkeypatch.setattr(_hook_entry, "_fork_posix", broken)
    monkeypatch.setattr(_hook_entry, "_run", lambda argv: 7)
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path))
    assert _hook_entry._run_with_budget(["hook", "claude-code", "PreToolUse"]) == 7
    log = (tmp_path / "logs" / "hook_entry_failures.jsonl").read_text(encoding="utf-8")
    assert "hook budget not armed" in log and "no timers" in log


def _pre_tool_timeouts() -> dict[str, list[float]]:
    out: dict[str, list[float]] = {}
    for path in sorted((REPO / "adapters").glob("*.json")):
        found: list[float] = []

        def walk(node, inside: bool) -> None:
            if isinstance(node, dict):
                if inside and "command" in node:
                    found.append(node["timeout"])
                for key, value in node.items():
                    walk(value, inside or key == "PreToolUse")
            elif isinstance(node, list):
                for value in node:
                    walk(value, inside)

        walk(json.loads(path.read_text(encoding="utf-8")), False)
        if found:
            out[path.name] = found
    return out


def test_el_tope_propio_cabe_de_sobra_en_el_de_cada_runtime():
    timeouts = _pre_tool_timeouts()
    assert {"claude-code-settings.json", "antigravity-hooks.json"} <= set(timeouts)
    assert all(_hook_entry.BUDGET_S <= 0.7 * t for found in timeouts.values() for t in found), timeouts
