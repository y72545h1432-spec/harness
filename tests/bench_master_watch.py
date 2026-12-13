"""Banco del aviso de la rama principal (SIM-031): latencia del gancho y procesos que lanza.

    py -X utf8 tests/bench_master_watch.py --corridas 200 --salida <ruta.json>

Cuatro repos de git de verdad en una carpeta temporal y una foto de 150 filas. Tres medidas: `sin_cambios` (lo que pasa en
casi toda herramienta), `con_cambio` (la principal se movió: lanza git) y `al_abrir`. `lanzar_refrescar` se sustituye por un
contador. Sale con 1 si un p90 pasa de 50 ms en `sin_cambios`, o si ahí se lanzó algún git. `con_cambio` y `al_abrir` se
informan sin tope: pasan una vez por cambio y una por sesión, no en cada herramienta. No es una prueba de pytest.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from harness.context import master_watch as mw  # noqa: E402
from harness.execution.config import WatchConfig  # noqa: E402

TOPE_P90_MS = 50.0
ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
       "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def _git(d: Path, *a: str) -> str:
    return subprocess.run(["git", "-C", str(d), *a], check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()


def _repo(d: Path, n: int) -> list[str]:
    """Un checkout en `master` con `n` commits; `origin/master` se mueve a mano escribiendo el ref."""
    d.mkdir(parents=True)
    _git(d, "init", "-q", "-b", "master")
    shas = []
    for i in range(n):
        _git(d, "commit", "-q", "--allow-empty", "-m", f"cambio {i}")
        shas.append(_git(d, "rev-parse", "HEAD"))
    _git(d, "reset", "-q", "--soft", shas[0])
    (d / ".git" / "refs" / "remotes" / "origin").mkdir(parents=True)
    return shas


def _resumen(xs: list[float]) -> dict:
    s = sorted(xs)
    return {"p50_ms": round(statistics.median(s), 3), "p90_ms": round(s[int(0.9 * (len(s) - 1))], 3),
            "max_ms": round(s[-1], 3), "n": len(s)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--corridas", type=int, default=200)
    ap.add_argument("--salida")
    a = ap.parse_args()
    os.environ.update(ENV)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        raiz = Path(tmp)
        repos = {n: _repo(raiz / n, 3) for n in ("app", "web", "api", "docs")}
        foto = {"version": 1, "repos": {n: {"carpetas": [str(raiz / n)], "defecto": "master"} for n in repos},
                "filas": [{"clave": f"app@claude/{i}", "repo": "app", "rama": f"claude/{i}", "titulo": "x" * 80,
                           "estado": "parada", "archivos": ["src/a.py"] * 30} for i in range(150)]}
        (raiz / "tab").mkdir()
        (raiz / "tab" / "foto.json").write_text(json.dumps(foto), encoding="utf-8")
        os.environ["TABLERO_DIR"] = str(raiz / "tab")
        cwd, state = str(raiz / "app"), raiz / "state"
        watch = WatchConfig(repos=tuple(raiz / n for n in repos))

        def poner(i: int) -> None:
            for n, shas in repos.items():
                (raiz / n / ".git" / "refs" / "remotes" / "origin" / "master").write_text(shas[i] + "\n", encoding="utf-8")

        gits = [0]
        real = mw._git
        mw._git = lambda *x, **k: (gits.__setitem__(0, gits[0] + 1), real(*x, **k))[1]

        def medir(evento: str, sesion: str) -> float:
            t = time.perf_counter()
            mw.aviso(evento, cwd, sesion, "git status", state_root=state, watch=watch, lanzar=lambda: None)
            return (time.perf_counter() - t) * 1000

        poner(1)
        medir("inicio", "s")
        gits[0] = 0
        sin = [medir("herramienta", "s") for _ in range(a.corridas)]
        git_sin = gits[0]
        con = []
        for i in range(min(a.corridas, 40)):
            poner(2 - i % 2)
            con.append(medir("herramienta", "s"))
        abrir = [medir("inicio", f"n{i}") for i in range(min(a.corridas, 40))]
    res = {"maquina": platform.platform(), "python": platform.python_version(), "sin_cambios": _resumen(sin),
           "git_sin_cambios": git_sin, "con_cambio_en_los_4_repos": _resumen(con), "al_abrir": _resumen(abrir)}
    texto = json.dumps(res, ensure_ascii=False, indent=1)
    print(texto)
    if a.salida:
        Path(a.salida).write_text(texto, encoding="utf-8")
    return 1 if res["sin_cambios"]["p90_ms"] > TOPE_P90_MS or git_sin else 0


if __name__ == "__main__":
    sys.exit(main())
