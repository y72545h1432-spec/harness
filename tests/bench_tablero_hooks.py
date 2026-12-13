"""Banco de los ganchos del tablero (SIM-030): latencia del brief de SessionStart y del cierre de Stop.

    py -X utf8 tests/bench_tablero_hooks.py --corridas 200 --salida <ruta.json>

Arma todo en una carpeta temporal: una foto sintética de 4 repos y 150 filas (estados repartidos como en
`tests/fixtures/foto_v1.json`), un `cierres.jsonl` de 1 MB de líneas válidas y dos repos falsos (checkout principal y
worktree, sin git). El brief se mide con la foto vieja, así que lanza de verdad un `py -c pass` desacoplado en cada
llamada (se borra el sello `lanzado` antes de cada una, o el freno de 15 min solo dejaría lanzar a la primera). Tras
cada llamada, y fuera del cronómetro, se espera a que ese hijo termine: el freno impide en la realidad más de un
lanzamiento cada 15 min, y sin la espera los 200 Pythons arrancando a la vez se roban la CPU y lo medido es esa
ráfaga, no el lanzamiento (2026-12-10: p90 52-105 ms en ráfaga frente a 12 ms espaciado). La ráfaga se mide igual y
va al JSON como `session_start_brief_rafaga`, sin tope. Stop se mide con `subprocess.Popen` envuelto en un contador:
tiene que quedar en 0. Sale con código 1 si un p90 con tope pasa de 50 ms o si Stop lanzó algún proceso. No es una
prueba de pytest (no empieza por `test_`).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

TOPE_P90_MS = 50.0
REPOS = (("app", "my-app", "master"), ("web", "web", "master"), ("api", "api", "main"), ("docs", "docs", "master"))
# Reparto de estados de la foto de contrato (2 paradas por cada roja, lista, en curso, unida y encargo).
ESTADOS = ("parada", "parada", "roja", "lista", "en-curso", "unida", "encargo-idea")


def _percentil(xs: list[float], q: float) -> float:
    s = sorted(xs)
    return s[min(len(s) - 1, int(round(q * (len(s) - 1))))]


def _resumen(xs: list[float]) -> dict:
    return {"p50_ms": round(statistics.median(xs), 3), "p90_ms": round(_percentil(xs, 0.90), 3),
            "max_ms": round(max(xs), 3), "n": len(xs)}


def _repos_falsos(raiz: Path) -> tuple[Path, Path]:
    """`my-app` (checkout en `master`, rama por defecto por `origin/HEAD`) y su worktree en `claude/x`,
    con un AGENTS.md de 268 líneas que no es el de la foto (así el brief calcula el aviso)."""
    repo = raiz / "my-app"
    (repo / ".git" / "refs" / "remotes" / "origin").mkdir(parents=True)
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/master\n", encoding="utf-8")
    (repo / ".git" / "refs" / "remotes" / "origin" / "HEAD").write_text("ref: refs/remotes/origin/master\n",
                                                                         encoding="utf-8")
    gd = repo / ".git" / "worktrees" / "curso"
    gd.mkdir(parents=True)
    (gd / "HEAD").write_text("ref: refs/heads/claude/x\n", encoding="utf-8")
    (gd / "commondir").write_text("../..\n", encoding="utf-8")
    wt = repo / ".claude" / "worktrees" / "curso"
    wt.mkdir(parents=True)
    (wt / ".git").write_text("gitdir: %s\n" % gd, encoding="utf-8")
    (wt / "AGENTS.md").write_text("".join("- regla %d de un plan superado\n" % i for i in range(268)),
                                  encoding="utf-8")
    return repo, wt


def _foto(raiz: Path, generado: datetime) -> dict:
    repos, filas = {}, []
    for nombre, carpeta, defecto in REPOS:
        base = str(raiz / carpeta).replace("/", "\\").lower()
        repos[nombre] = {"carpetas": [base, base + "\\.claude\\worktrees\\curso"], "defecto": defecto,
                         "agents_md": {"ref": "origin/" + defecto,
                                       "sha256": hashlib.sha256(b"el de la rama por defecto\n").hexdigest(),
                                       "lineas": 132}}
    for i in range(150):
        nombre = REPOS[i % len(REPOS)][0]
        estado = ESTADOS[i % len(ESTADOS)]
        if estado.startswith("encargo"):
            filas.append({"clave": "encargo:E%03d" % i, "repo": None, "rama": None, "titulo": "encargo %d" % i,
                          "estado": estado, "edad_dias": i % 9, "encargos": [
                              {"id": "E%03d" % i, "frase": "una idea número %d" % i, "estado": "idea",
                               "creado": (generado - timedelta(hours=i)).isoformat(timespec="seconds")}]})
            continue
        rama = "claude/x" if i == 0 else "claude/r%03d" % i
        pr = ({"numero": 100 + i, "estado": "abierto", "checks": "rojo" if estado == "roja" else "verde"}
              if estado in ("roja", "lista", "unida") else None)
        filas.append({"clave": "%s@%s" % (nombre, rama), "repo": nombre, "rama": rama, "titulo": rama,
                      "estado": estado, "sesion": None if pr else {"nombre": "sesión %d" % i}, "pr": pr,
                      "edad_dias": i % 12, "quieta_dias": i % 20, "siguiente": "seguir con la pieza %d" % i
                      if estado == "en-curso" else None, "siguiente_en": None, "espera": [], "encargos": [],
                      "archivos": ["app/ui/m%d.py" % (i % 7), "tests/test_m%d.py" % (i % 5)],
                      "archivos_total": 2})
    return {"version": 1, "generado": generado.isoformat(timespec="seconds"), "fuentes": {}, "repos": repos,
            "filas": filas, "cajas": {"dueno": {"total": 19, "visibles": [], "mas": 16}}}


def _cierres_de_1mb(ruta: Path) -> None:
    linea = {"v": 1, "t": "2026-12-10T10:00:00-05:00", "carpeta": "my-app", "rama": "claude/otra",
             "sesion": "", "siguiente": "abrir el PR cuando pase la suite", "espera": []}
    with open(ruta, "w", encoding="utf-8", newline="\n") as f:
        i = 0
        while f.tell() < 1024 * 1024:
            linea["sesion"] = "sesion-%06d" % i
            f.write(json.dumps(linea, ensure_ascii=False) + "\n")
            i += 1


def _lanzar_de_verdad() -> subprocess.Popen:
    """Lo mismo que `tablero_brief.lanzar_generar` (desacoplado, sin ventana, sin esperar), con `py -c pass`."""
    flags = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW) if os.name == "nt" else 0
    return subprocess.Popen([sys.executable, "-c", "pass"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True)


def medir(corridas: int, d: Path) -> dict:
    raiz = d / "u"
    _repo, wt = _repos_falsos(raiz)
    foto_dir = d / "tablero"
    foto_dir.mkdir()
    ahora = datetime.now().astimezone()
    (foto_dir / "foto.json").write_text(json.dumps(_foto(raiz, ahora - timedelta(minutes=40)), ensure_ascii=False),
                                        encoding="utf-8")
    cierres_ruta = d / "cierres.jsonl"
    _cierres_de_1mb(cierres_ruta)
    os.environ["TABLERO_DIR"] = str(foto_dir)
    os.environ["TABLERO_CIERRES"] = str(cierres_ruta)
    os.environ["TABLERO_ARCHIVO"] = str(d / "archivo")

    from harness.context import cierres, tablero_brief

    hijos: list[subprocess.Popen] = []

    def _lanzar() -> None:
        hijos.append(_lanzar_de_verdad())

    def _brief(esperar: bool) -> tuple[list[float], str]:
        ts, txt = [], ""
        for _ in range(corridas):
            (foto_dir / "lanzado").unlink(missing_ok=True)
            t0 = time.perf_counter()
            txt = tablero_brief.brief(str(wt), "s-banco", lanzar=_lanzar)
            ts.append((time.perf_counter() - t0) * 1000.0)
            if esperar and hijos:
                hijos[-1].wait(timeout=30)
        return ts, txt

    t_brief, texto = _brief(esperar=True)
    t_rafaga, _ = _brief(esperar=False)
    for h in hijos:
        h.wait(timeout=60)

    procesos = {"n": 0}
    popen_real = subprocess.Popen

    class _Contador(popen_real):  # type: ignore[misc, valid-type]
        def __init__(self, *a, **kw):
            procesos["n"] += 1
            super().__init__(*a, **kw)

    t_stop: list[float] = []
    escritos = 0
    subprocess.Popen = _Contador  # type: ignore[misc]
    try:
        for i in range(corridas):
            payload = {"last_assistant_message": "Hecho.\nSiguiente: seguir con el paso %d del banco" % (i // 2)}
            t0 = time.perf_counter()
            escritos += bool(cierres.registrar(str(wt), "s-banco", payload))
            t_stop.append((time.perf_counter() - t0) * 1000.0)
    finally:
        subprocess.Popen = popen_real  # type: ignore[misc]

    return {
        "fecha": datetime.now().astimezone().isoformat(timespec="seconds"),
        "maquina": {"nodo": platform.node(), "sistema": platform.platform(), "python": platform.python_version(),
                    "cpu": platform.processor()},
        "corridas": corridas,
        "session_start_brief": {**_resumen(t_brief), "lanzados": corridas,
                                "lineas_del_brief": len(texto.splitlines()),
                                "aviso_agents_md": "AGENTS.md" in texto},
        "session_start_brief_rafaga": {**_resumen(t_rafaga), "sin_tope": True,
                                       "nota": "200 lanzamientos seguidos sin esperar a los hijos; el freno de "
                                               "15 min lo impide en la realidad"},
        "lanzados_en_total": len(hijos),
        "stop_registrar": {**_resumen(t_stop), "escritos": escritos, "repetidos": corridas - escritos},
        "procesos_desde_stop": procesos["n"],
        "datos": {"repos": len(REPOS), "filas": 150, "cierres_bytes_al_empezar": 1024 * 1024},
        "tope_p90_ms": TOPE_P90_MS,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--corridas", type=int, default=200)
    ap.add_argument("--salida", default=None, help="JSON con las cifras (p. ej. ~/harness-data/bench/...)")
    args = ap.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="bench_tablero_") as tmp:
        res = medir(args.corridas, Path(tmp))
    fallos = []
    for k in ("session_start_brief", "stop_registrar"):
        if res[k]["p90_ms"] >= TOPE_P90_MS:
            fallos.append("%s: p90 %.1f ms >= %.0f ms" % (k, res[k]["p90_ms"], TOPE_P90_MS))
    if res["procesos_desde_stop"] != 0:
        fallos.append("Stop lanzó %d procesos" % res["procesos_desde_stop"])
    res["veredicto"] = "rojo: " + "; ".join(fallos) if fallos else "verde"
    texto = json.dumps(res, ensure_ascii=False, indent=2)
    print(texto)
    if args.salida:
        p = Path(args.salida).expanduser()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(texto + "\n", encoding="utf-8")
    return 1 if fallos else 0


if __name__ == "__main__":
    sys.exit(main())
