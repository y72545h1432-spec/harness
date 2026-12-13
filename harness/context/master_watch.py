"""Aviso, a toda sesión abierta, de que entró algo a la rama principal de los repos que se vigilan (SIM-031).

El gancho (`aviso`) solo lee ficheros de `.git`; lanza git únicamente cuando la rama principal se movió. Mirar el remoto
lo hace `refrescar`, en un proceso suelto y corto, uno a la vez. Los repos son el del `cwd` más los de `[watch] repos` en
`overlay.toml`; sin esa tabla el gancho ni importa este módulo.

Estado, en `<state_root>/master_watch/`:
  `vistos/<sesion>.json`  `{<.git común>: <sha de la principal que esa sesión ya conoce>, "fallos": [<repo>, ...]}`
  `estado.json`           `{"copias": {<repo>: {faltan, rama}}, "fallos": {<repo>: <por qué no se pudo mirar>}}`
  `mirado`, `cerrojo`     cuándo se lanzó `refrescar` y el que impide dos a la vez
  `pedidos/<id>`          la carpeta de cada sesión que pidió mirar; quien corre los atiende todos

Aquí nada une ni cambia archivos de una copia de trabajo, ni siquiera un avance simple: en Windows, con un archivo abierto
por otro proceso, git lo deja a medias, y en esas copias hay trabajo sin guardar de otras sesiones (reproducido 2026-12-11).
Lo único que escribe en un repo es `refs/remotes/origin/<principal>`.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Sequence

from harness.context import cierres
from harness.context.continuity import FileLock
from harness.context.sim import SimEntry
from harness.execution.config import WatchConfig

CADA_S = 10 * 60            # sin eventos de unión, cada cuánto se vuelve a mirar el remoto
CERROJO_VIEJO_S = 15 * 60   # un `refrescar` muerto no lo deja puesto para siempre; uno vivo puede tardar más con el remoto caído, y Windows no deja borrárselo
TIEMPO_FETCH_S = 30
REINTENTO_S = 3             # otra sesión haciendo fetch a la vez tiene el ref cogido un instante
TIEMPO_GIT_S = 5            # dentro del gancho
ESPERA_CERROJO_S = 0.2      # dos herramientas en paralelo de la misma sesión
MAX_VUELTAS = 3             # de un mismo `refrescar`, si mientras corre alguien vuelve a unir
TITULOS, LARGO = 5, 110
TITULOS_AJENO = 2
APAGADO = "HARNESS_MASTER_WATCH"   # "0": el gancho no lanza `refrescar` (las pruebas no tocan la red)
_UNE = re.compile(r"\bgh(?:\.exe)?\s+pr\s+merge\b|\bgit(?:\.exe)?\b[^\n;&|]*\bpush\b")

MASTER_WATCH_SIM_ENTRIES: tuple[SimEntry, ...] = (
    SimEntry(
        id="SIM-031",
        layer="context",
        component="master_watch",
        problem="What was merged on the remote reached neither the other checkouts of the machine nor the sessions "
                "already open: one checkout was 17 changes behind and the feature everybody thought live was not",
        change_summary="PostToolUse, UserPromptSubmit and SessionStart compare the main branch with the one the session "
                       "knows and tell it once; a separate process looks at the remote and notes which checkouts are behind",
        prediction="p90 < 50 ms per call with and without changes, and 0 processes started when nothing moved",
        observed_outcome="No changes: p90 1.3 ms (n=300) and 0 git started, met. With 4 repositories moved at once: p90 "
                         "308 ms, and 87 ms when a session opens (n=40): NOT met there; it happens once per change and "
                         "once per session, not in each tool call (tests/bench_master_watch.py, 2026-12-11)",
        model_version="claude-opus-5-5",
        retire_when="Claude Code tells its sessions about changes in the main branch by itself",
    ),
)


# ------------------------------------------------------------------ leer .git sin procesos

def punta(comun: str | Path, ref: str) -> str | None:
    """El sha de `ref` (suelto o en `packed-refs`); el suelto manda."""
    c = Path(comun)
    suelto = cierres._leer(c / Path(*ref.split("/")))
    if suelto:
        return suelto if re.fullmatch(r"[0-9a-f]{40,64}", suelto) else None
    for linea in (cierres._leer(c / "packed-refs") or "").splitlines():
        sha, _, nombre = linea.partition(" ")
        if nombre == ref:
            return sha
    return None


def _repos(vigilados: Sequence[Path], foto: dict | None) -> list[dict[str, str]]:
    """`{"nombre", "carpeta", "comun", "defecto"}` de cada copia principal de `[watch] repos` que existe en esta máquina."""
    res: list[dict[str, str]] = []
    for carpeta in vigilados:
        git = Path(carpeta) / ".git"
        if not git.is_dir() or any(_clave(r["comun"]) == _clave(str(git)) for r in res):
            continue
        res.append({"nombre": _nombre(Path(carpeta), res), "carpeta": str(carpeta), "comun": str(git),
                    "defecto": cierres.rama_por_defecto(str(git), foto)})
    return res


def _nombre(carpeta: Path, otros: list[dict[str, str]]) -> str:
    """El nombre de la carpeta; si otro repo ya lo usa, con la de encima: el estado se guarda por nombre."""
    usados = {r["nombre"] for r in otros}
    return carpeta.name if carpeta.name not in usados else "%s/%s" % (carpeta.parent.name, carpeta.name)


def _clave(comun: str) -> str:
    return cierres._normalizar(str(comun))


# ------------------------------------------------------------------ estado

def _dir(state_root: Path) -> Path:
    return Path(state_root) / "master_watch"


def _leer_json(p: Path) -> dict:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _parte(estado: dict, clave: str) -> dict:
    v = estado.get(clave)
    return dict(v) if isinstance(v, dict) else {}


def _escribir_json(p: Path, d: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name("%s.%d.tmp" % (p.name, os.getpid()))
    tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    for i in range(10):                       # en Windows falla mientras otro lo tiene abierto
        try:
            os.replace(tmp, p)
            return
        except PermissionError:
            time.sleep(0.005)
    tmp.unlink(missing_ok=True)


def _ruta_vistos(state_root: Path, sesion: str) -> Path:
    limpio = re.sub(r"[^A-Za-z0-9_-]", "_", sesion)[:80]
    return _dir(state_root) / "vistos" / ("%s.json" % (limpio or "sin-sesion"))


# ------------------------------------------------------------------ git

def _git(carpeta: str | Path, *args: str, tiempo: float = 60) -> subprocess.CompletedProcess:
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    orden = ["git", "-C", str(carpeta), "-c", "core.quotepath=off", *args]
    proc = subprocess.Popen(orden, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            encoding="utf-8", errors="replace", env=env, creationflags=flags)
    try:
        out, err = proc.communicate(timeout=tiempo)
    except subprocess.TimeoutExpired:
        if os.name == "nt":                   # matar solo a git.exe deja vivo a git-remote-https con las tuberías abiertas
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, creationflags=flags)
        proc.kill()
        proc.communicate()
        return subprocess.CompletedProcess(orden, 124, "", "it took too long")
    return subprocess.CompletedProcess(orden, proc.returncode, out, err)


def _titulos(carpeta: str | Path, rango: str, tope: int) -> tuple[int, list[str]]:
    r = _git(carpeta, "log", "--first-parent", "--format=%s", rango, tiempo=TIEMPO_GIT_S)
    lineas = [x.strip() for x in r.stdout.splitlines() if x.strip()] if r.returncode == 0 else []
    return len(lineas), [x if len(x) <= LARGO else x[:LARGO - 1] + "…" for x in lineas[:tope]]


def _atraso(repo: dict, tiempo: float = 60) -> int:
    """Cuántos cambios de la rama principal no tiene la copia principal del repo."""
    r = _git(repo["carpeta"], "rev-list", "--first-parent", "--count",
             "HEAD..refs/remotes/origin/%s" % repo["defecto"], tiempo=tiempo)
    return int(r.stdout) if r.returncode == 0 and r.stdout.strip().isdigit() else 0


def _n(n: int) -> str:
    return "1 change" if n == 1 else "%d changes" % n


# ------------------------------------------------------------------ el gancho

def _aviso_propio(cwd: str, defecto: str, antes: str | None, ahora: str, reglas_: Sequence[str]) -> str:
    """`antes` es `None` al abrir la sesión: entonces solo dice cuánto falta, y nada si no falta nada."""
    ref = "origin/%s" % defecto
    la_tiene = _git(cwd, "merge-base", "--is-ancestor", ahora, "HEAD", tiempo=TIEMPO_GIT_S).returncode == 0
    faltan = 0
    if not la_tiene:
        r = _git(cwd, "rev-list", "--first-parent", "--count", "HEAD..%s" % ahora, tiempo=TIEMPO_GIT_S)
        faltan = int(r.stdout) if r.returncode == 0 and r.stdout.strip().isdigit() else 0
    if antes is None:
        if not faltan:
            return ""
        return ("[main] Your branch is %s behind %s. Bring them in before you start, with your work committed: "
                "`git merge %s`." % (_n(faltan), ref, ref))
    n, titulos = _titulos(cwd, "%s..%s" % (antes, ahora), TITULOS)
    lineas = ["[main] %s landed in %s since you last looked:" % (_n(n), ref) if n else "[main] %s moved." % ref]
    lineas += ["- " + t for t in titulos]
    if n > len(titulos):
        lineas.append("- … and %d more" % (n - len(titulos)))
    r = _git(cwd, "diff", "--name-only", antes, ahora, "--", *reglas_, ":(glob)**/AGENTS.md", tiempo=TIEMPO_GIT_S)
    reglas = [x for x in r.stdout.split("\n") if x] if r.returncode == 0 else []
    if reglas:
        lineas.append("Rules changed, read them: " + ", ".join(
            "`git show %s:%s`" % (ref, x) for x in reglas[:3])
            + (" and %d more" % (len(reglas) - 3) if len(reglas) > 3 else ""))
    if la_tiene:
        # Pasa cuando los trajo esta sesión u otra que trabaja en la misma carpeta: los archivos pudieron cambiar debajo.
        lineas.append("This folder already has them: if you read any of it before, read it again.")
    else:
        lineas.append("Your branch is %s behind. When you finish the step you are on: commit, then `git merge %s`."
                      % (_n(faltan), ref))
    return "\n".join(lineas)


def _aviso_ajeno(repo: dict, antes: str, ahora: str) -> str:
    n, titulos = _titulos(repo["carpeta"], "%s..%s" % (antes, ahora), TITULOS_AJENO)
    if not n:
        return ""
    mas = " (and %d more)" % (n - len(titulos)) if n > len(titulos) else ""
    return "[%s] %s landed: %s%s" % (repo["nombre"], _n(n), " · ".join(titulos), mas)


def _aviso_copias(estado: dict, repos: list[dict]) -> str:
    """Qué copias principales van atrasadas. Solo se vuelven a contar las que lo iban en el último `refrescar`."""
    partes, copias = [], _parte(estado, "copias")
    for r in repos:
        c = copias.get(r["nombre"])
        faltan = _atraso(r, TIEMPO_GIT_S) if isinstance(c, dict) else 0
        if faltan:
            partes.append("%s (%s%s)" % (r["nombre"], _n(faltan),
                                         "" if c.get("rama") == r["defecto"] else "; it is on %s" % c.get("rama")))
    return ("[checkouts] Behind: %s. If you work in one, bring in what is new first; nothing does it on its own."
            % " · ".join(partes)) if partes else ""


def _repos_de(cwd: str, vigilados: Sequence[Path]) -> tuple[list[dict[str, str]], str]:
    """Los repos vigilados más el del `cwd`, y la clave del repo del `cwd` (vacía si no está en ninguno)."""
    foto = cierres._foto()                    # con tablero, su rama por defecto manda sobre la de `origin/HEAD`
    repos = _repos(vigilados, foto)
    aqui = cierres.donde(cwd) if cwd else None
    propio = _clave(aqui["comun"]) if aqui else ""
    if aqui and all(_clave(r["comun"]) != propio for r in repos):
        principal = Path(aqui["comun"]).parent
        repos.append({"nombre": _nombre(principal, repos), "carpeta": str(principal), "comun": aqui["comun"],
                      "defecto": cierres.rama_por_defecto(aqui["comun"], foto)})
    return repos, propio


def aviso(evento: str, cwd: str, sesion: str, orden: str = "", *, state_root: Path, watch: WatchConfig,
          lanzar: Callable[[], Any] | None = None, ahora: float | None = None) -> str:
    """Texto para la sesión, o vacío. `evento`: `inicio`, `mensaje` o `herramienta`; `orden`, lo que corrió en la consola."""
    ahora = time.time() if ahora is None else ahora
    repos, propio = _repos_de(cwd, watch.repos)
    puntas = {_clave(r["comun"]): punta(r["comun"], "refs/remotes/origin/%s" % r["defecto"]) for r in repos}
    puntas = {k: v for k, v in puntas.items() if v}
    estado = _leer_json(_dir(state_root) / "estado.json")
    nombres = {r["nombre"] for r in repos}
    fallos = {k: v for k, v in _parte(estado, "fallos").items() if k in nombres}
    nuevos = {**puntas, "fallos": sorted(fallos)}
    ruta = _ruta_vistos(state_root, sesion)
    vistos, textos = _leer_json(ruta), []
    if evento == "inicio" or any(vistos.get(k) != v for k, v in nuevos.items()):
        # Se anota antes de redactar y bajo cerrojo: dos herramientas en paralelo de la misma sesión dan un solo aviso.
        ruta.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(ruta.with_name(ruta.name + ".lock"), wait=ESPERA_CERROJO_S) as tengo:
            if tengo:
                vistos = _leer_json(ruta)
                _escribir_json(ruta, {**vistos, **nuevos})
        if not tengo:
            vistos = nuevos                   # otro gancho de esta sesión lo está avisando
        for r in repos:
            k = _clave(r["comun"])
            actual, previo = puntas.get(k), vistos.get(k)
            if not actual or (previo == actual and evento != "inicio"):
                continue
            if k == propio:
                # Al abrir, o en una sesión que ya estaba abierta cuando se instaló esto: solo cuánto le falta.
                textos.insert(0, _aviso_propio(cwd, r["defecto"], None if evento == "inicio" else previo, actual,
                                               watch.rule_files))
            elif previo and previo != actual:
                textos.append(_aviso_ajeno(r, previo, actual))
        if evento == "inicio":
            textos.append(_aviso_copias(estado, repos))
        if fallos and (evento == "inicio" or vistos.get("fallos") != sorted(fallos)):
            textos.append("[main] Could not look at the remote of %s (%s): there may be changes you do not see."
                          % (", ".join(sorted(fallos)), next(iter(fallos.values()))))
    if repos:
        _quizas_lanzar(_dir(state_root), lanzar or (lambda: lanzar_refrescar(cwd)), ahora,
                       ya=evento == "inicio" or bool(orden and _UNE.search(orden)))
    return "\n".join(t for t in textos if t)


# ------------------------------------------------------------------ mirar el remoto, aparte

def _quizas_lanzar(d: Path, lanzar: Callable[[], Any], ahora: float, *, ya: bool) -> None:
    sello = d / "mirado"
    try:
        if not ya and sello.exists() and ahora - sello.stat().st_mtime < CADA_S:
            return
        d.mkdir(parents=True, exist_ok=True)
        sello.touch()
        os.utime(sello, (ahora, ahora))
        lanzar()
    except Exception:  # noqa: BLE001 - el aviso nunca falla por no poder lanzar
        pass


def lanzar_refrescar(cwd: str) -> bool:
    if os.environ.get(APAGADO) == "0":
        return False
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    subprocess.Popen([sys.executable, "-X", "utf8", "-m", "harness.context.master_watch", "refrescar", cwd or ""],
                     cwd=str(Path(__file__).resolve().parents[2]), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True)
    return True


def _traer_ref(repo: dict, ref: str) -> str:
    """Deja `ref` como está en el remoto. Vacío si quedó; si no, por qué. Pregunta antes: sin cambios no toca el ref."""
    motivo = ""
    for intento in range(2):
        if intento:
            time.sleep(REINTENTO_S)
        p = _git(repo["carpeta"], "ls-remote", "origin", "refs/heads/%s" % repo["defecto"], tiempo=TIEMPO_FETCH_S)
        if p.returncode == 0:
            remoto = p.stdout.split("\t")[0].strip()
            if remoto and remoto == punta(repo["comun"], ref):
                return ""
            if not remoto:
                return "its branch %s is not on the remote" % repo["defecto"]
            p = _git(repo["carpeta"], "fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "--no-auto-maintenance",
                     "origin", "+refs/heads/%s:%s" % (repo["defecto"], ref), tiempo=TIEMPO_FETCH_S)
            if p.returncode == 0:
                return ""
        motivo = (" ".join(p.stderr.split()) or "git did not say why")[:120]
    return motivo


def _mirar(repos: list[dict], estado: dict) -> dict:
    copias, fallos = _parte(estado, "copias"), _parte(estado, "fallos")
    for r in repos:
        nombre, ref = r["nombre"], "refs/remotes/origin/%s" % r["defecto"]
        if not punta(r["comun"], ref):
            continue
        motivo = _traer_ref(r, ref)
        fallos.pop(nombre, None)
        if motivo:
            fallos[nombre] = motivo
        copias.pop(nombre, None)
        faltan = _atraso(r)
        if faltan:
            copias[nombre] = {"faltan": faltan, "rama": (cierres.donde(r["carpeta"]) or {}).get("rama") or "a detached commit"}
    return {"copias": copias, "fallos": fallos}


def _atender(pedidos: Path, vigilados: Sequence[Path]) -> list[dict]:
    """Los repos de todos los pedidos pendientes, que quedan atendidos. Vacío si no hay ninguno."""
    repos: dict[str, dict] = {}
    for p in sorted(pedidos.glob("*")):
        try:
            carpeta = p.read_text(encoding="utf-8")
            p.unlink()
        except OSError:
            continue
        repos.update((_clave(r["comun"]), r) for r in _repos_de(carpeta, vigilados)[0])
    return list(repos.values())


def refrescar(state_root: Path, cwd: str = "", *, vigilados: Sequence[Path] = (), ahora: float | None = None) -> dict:
    """Mira el remoto de todos los repos y anota qué copias principales van atrasadas. No toca ningún archivo de ellas."""
    d = _dir(state_root)
    cerrojo, pedidos = d / "cerrojo", d / "pedidos"
    pedidos.mkdir(parents=True, exist_ok=True)
    ahora = time.time() if ahora is None else ahora
    # Si ya hay uno corriendo, ese atiende este pedido en otra vuelta: lo recién unido no espera 10 min.
    (pedidos / ("%d-%d" % (os.getpid(), time.time_ns()))).write_text(cwd, encoding="utf-8")
    try:
        if cerrojo.exists() and ahora - cerrojo.stat().st_mtime > CERROJO_VIEJO_S:
            cerrojo.unlink(missing_ok=True)
        fd = os.open(cerrojo, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except OSError:
        return {}
    try:
        estado = _leer_json(d / "estado.json")
        for _vuelta in range(MAX_VUELTAS):
            repos = _atender(pedidos, vigilados)
            if not repos:
                break
            estado = _mirar(repos, estado)
            _escribir_json(d / "estado.json", estado)
        _limpiar_vistos(d / "vistos", ahora)
        return estado
    finally:
        os.close(fd)
        cerrojo.unlink(missing_ok=True)


def _limpiar_vistos(d: Path, ahora: float) -> None:
    for p in d.glob("*") if d.is_dir() else ():
        try:
            if ahora - p.stat().st_mtime > 14 * 86400:
                p.unlink()
        except OSError:
            pass


def main(argv: list[str]) -> int:
    from harness.execution.config import load_overlay
    from harness.execution.paths import resolve_paths

    if argv[:1] != ["refrescar"]:
        print("usage: py -X utf8 -m harness.context.master_watch refrescar [folder]", file=sys.stderr)
        return 2
    paths = resolve_paths()
    watch = load_overlay(paths.overlay_root).watch if paths.overlay_root is not None else None
    if watch is None:
        print("master_watch: there is no [watch] table in overlay.toml", file=sys.stderr)
        return 2
    estado = refrescar(paths.state_root, argv[1] if len(argv) > 1 else "", vigilados=watch.repos)
    print(json.dumps(estado, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
