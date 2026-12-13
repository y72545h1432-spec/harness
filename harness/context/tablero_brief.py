"""El brief del tablero: lo que SessionStart inyecta a cada sesión, armado de la foto que deja el generador.

La foto (`<TABLERO_DIR>/foto.json`, versión 1; ejemplo en `tests/fixtures/foto_v1.json`) la escribe un programa aparte,
el de `board.refresh` en `overlay.toml`; este módulo solo la lee y no llama a la red. Si falta o tiene más de 15 minutos,
lanza ese comando desacoplado sin esperarlo, como mucho una vez cada 15 minutos (sello `<TABLERO_DIR>/lanzado`). Sin
`[board]` en la capa, el gancho ni importa este módulo.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Sequence

from harness.context import cierres
from harness.context.sim import SimEntry

VERSION = 1
MAX_LINEAS = 15
MAX_CHARS = 160
MAX_ENCARGOS = 2
MAX_CARPETAS = 3           # carpetas que se nombran por fila («toca app/ui, tests»)
VIEJA_S = 15 * 60          # foto vieja: se lanza la regeneración
FRENO_S = 15 * 60          # el sello `lanzado` impide relanzar antes de esto
REINTENTOS = 3             # lecturas de la foto si está ocupada (Windows), cada 5 ms
_PRIORIDAD = ("roja", "lista", "espera-dueno", "en-curso", "parada", "abierta")
_ETIQUETA = {"roja": "red", "lista": "ready", "espera-dueno": "waiting for the owner", "en-curso": "in progress",
             "parada": "stalled", "abierta": "open", "unida": "merged", "descartada": "discarded", "idea": "idea"}

# No es una guarda (no niega nada, así que no hay falsos positivos que medir), pero añade trabajo a dos ganchos que
# corren en cada sesión: se mide con la vara de las guardas. Banco: `tests/bench_tablero_hooks.py`.
TABLERO_SIM_ENTRIES: tuple[SimEntry, ...] = (
    SimEntry(
        id="SIM-030",
        layer="context",
        component="tablero_hooks",
        problem="The state of the work was written by hand in a board file, and it went stale",
        change_summary="With `[board]` in the layer, SessionStart injects the brief of the snapshot and Stop writes one "
                       "line in cierres.jsonl, instead of the continuity diary",
        prediction="p90 < 50 ms in SessionStart (with the AGENTS.md notice and the folders) and in Stop, and 0 "
                   "processes started by Stop",
        observed_outcome="2026-12-10, 200 calls of each (synthetic snapshot of 4 repositories and 150 rows, "
                         "cierres.jsonl of 1 MB, a different AGENTS.md of 268 lines): brief with a stale snapshot and "
                         "one real Popen per call p50 8.7 ms, p90 10.2 ms, max 21 ms; Stop p50 4.0 ms, p90 5.0 ms, max "
                         "7 ms, 0 processes. The bench waits for each child outside the timer, because the 15 min "
                         "brake prevents a burst; in a burst the brief gives p90 52-105 ms in 7 runs, with no cap. "
                         "False positives: not applicable, it denies nothing",
        model_version="claude-opus-5-5",
        retire_when="Claude Code injects the state of the work by itself",
    ),
)


def ruta_dir() -> Path:
    return cierres.ruta_foto().parent  # una sola definición de la carpeta (Stop la lee para la rama por defecto)


def lanzar_generar(comando: Sequence[str], cwd: Path | None = None) -> bool:
    """Arranca `board.refresh` desacoplado y no espera. `{python}` es el intérprete que corre el gancho."""
    if not comando:
        return False
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    subprocess.Popen([sys.executable if a == "{python}" else a for a in comando], cwd=str(cwd or Path.home()),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=flags, close_fds=True)
    return True


def _quizas_lanzar(d: Path, lanzar: Callable[[], Any], ahora: datetime) -> None:
    sello = d / "lanzado"
    try:
        if sello.exists() and ahora.timestamp() - sello.stat().st_mtime < FRENO_S:
            return
        d.mkdir(parents=True, exist_ok=True)
        sello.touch()
        os.utime(sello, (ahora.timestamp(), ahora.timestamp()))
        lanzar()
    except Exception:  # noqa: BLE001 - el brief nunca falla por no poder lanzar
        pass


def _abrir_foto(ruta: Path) -> dict:
    with open(ruta, encoding="utf-8") as f:
        return json.load(f)


def _leer_foto(ruta: Path) -> tuple[str, dict | None]:
    """`("ok", foto)`, `("falta", None)` u `("ocupada", None)` tras 3 intentos."""
    for i in range(REINTENTOS):
        try:
            return "ok", _abrir_foto(ruta)
        except FileNotFoundError:
            return "falta", None
        except (OSError, ValueError):
            if i < REINTENTOS - 1:
                time.sleep(0.005)
    return "ocupada", None


def _repo_de(cwd: str, foto: dict) -> tuple[str, str] | None:
    """`(repo, carpeta)`: la carpeta más larga de la foto que contiene `cwd` (la raíz de su checkout o worktree)."""
    c = cierres._normalizar(os.path.abspath(cwd))
    mejor, largo = None, -1
    for nombre, r in (foto.get("repos") or {}).items():
        for carpeta in (r or {}).get("carpetas") or []:
            k = cierres._normalizar(carpeta)
            if (c == k or c.startswith(k + "\\")) and len(k) > largo:
                mejor, largo = (nombre, carpeta), len(k)
    return mejor


def _raiz_git(cwd: str) -> str | None:
    """La carpeta con `.git` más cercana subiendo desde `cwd` (checkout o worktree): vale también para un worktree
    creado después de la foto, que la foto aún no conoce."""
    d = os.path.abspath(cwd)
    while True:
        if os.path.exists(os.path.join(d, ".git")):
            return d
        padre = os.path.dirname(d)
        if padre == d:
            return None
        d = padre


def _linea_agents(raiz: str, huella: dict | None, archivos_propios: list) -> str | None:
    """Aviso si el AGENTS.md raíz de esta carpeta no es el de la rama por defecto. Sin git: compara contra la huella
    que dejó el generador (sha256 con CRLF pasado a LF). Sin huella o sin fichero local, nada."""
    if not isinstance(huella, dict) or not huella.get("sha256"):
        return None
    try:
        with open(os.path.join(raiz, "AGENTS.md"), "rb") as f:
            datos = f.read().replace(b"\r\n", b"\n")
    except OSError:
        return None
    if hashlib.sha256(datos).hexdigest() == huella["sha256"]:
        return None
    n = datos.count(b"\n") + (1 if datos and not datos.endswith(b"\n") else 0)
    ref, m = huella.get("ref") or "the default branch", huella.get("lineas")
    if "AGENTS.md" in archivos_propios:
        return "AGENTS.md: your branch changes it (%d lines; %s has %s)" % (n, ref, m)
    return ("AGENTS.md in this folder is not the one in %s (%d lines; that one has %s): it may be old, follow the one in %s"
            % (ref, n, m, ref.split("/")[-1]))


def _carpetas(archivos) -> list[str]:
    """Carpetas de dos niveles como mucho, en orden y sin repetir; un fichero de la raíz se nombra tal cual."""
    res: list[str] = []
    for a in archivos or []:
        if a == "AGENTS.md":          # ya tiene su propia línea
            continue
        partes = str(a).replace("\\", "/").split("/")
        c = "/".join(partes[:-1][:2]) or partes[-1]
        if c not in res:
            res.append(c)
    return res


def _fecha(s: Any) -> datetime | None:
    """Fecha con zona horaria o `None`: una sin zona no se puede restar de `ahora` y tumbaría el brief entero."""
    try:
        d = datetime.fromisoformat(str(s))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo is not None else None


def _hace(segundos: float) -> str:
    m = max(0, int(segundos // 60))
    if m < 120:
        return "%d min ago" % m
    if m < 48 * 60:
        return "%d h ago" % (m // 60)
    return "%d d ago" % (m // (24 * 60))


def _corta(s: str) -> str:
    return s if len(s) <= MAX_CHARS else s[:MAX_CHARS - 1] + "…"


def _fila(f: dict, propias: list[str] | None = None) -> str:
    partes = [_ETIQUETA.get(f.get("estado"), str(f.get("estado"))), str(f.get("rama"))]
    pr, ses = f.get("pr"), f.get("sesion")
    if pr:
        txt = "PR #%s" % pr.get("numero")
        if pr.get("checks") == "rojo":
            txt += " checks failing"
        elif pr.get("checks") == "pendiente":
            txt += " checks running"
        partes.append(txt)
    elif ses and ses.get("nombre"):
        partes.append('"%s"' % ses["nombre"])
    if f.get("siguiente"):
        partes.append("next: " + str(f["siguiente"]))
    elif f.get("estado") == "parada" and f.get("quieta_dias") is not None:
        partes.append("quiet for %s d" % f["quieta_dias"])
    cs = _carpetas(f.get("archivos"))
    if cs:
        propias = propias or []
        cs = [c for c in cs if c in propias] + [c for c in cs if c not in propias]
        partes.append("touches " + ", ".join(c + (" (your branch too)" if c in propias else "")
                                          for c in cs[:MAX_CARPETAS]))
    return _corta("- " + " · ".join(partes))


def _siguiente_propio(fila: dict | None, carpeta: str, rama: str, cierres_ruta: Path) -> tuple[str | None, Any]:
    sig, cuando = (fila or {}).get("siguiente"), (fila or {}).get("siguiente_en")
    for c in reversed(cierres.leer(cierres_ruta, cierres.COLA_CIERRES)):
        if c.get("carpeta") == carpeta and c.get("rama") == rama and c.get("siguiente"):
            fc, ff = _fecha(c.get("t")), _fecha(cuando)
            if sig is None or (fc and (ff is None or fc > ff)):
                sig, cuando = c["siguiente"], c.get("t")
            break
    return sig, cuando


def brief(cwd: str, session_id: str, *, foto_dir: str | None = None, cierres_ruta: str | None = None,
          lanzar: Callable[[], Any] | None = None, ver: str | None = None, ahora: datetime | None = None) -> str:
    """El texto del brief para una sesión que arranca en `cwd` (vacío si `cwd` no está en ninguno de los repos).

    `lanzar` regenera la foto (sin él nunca se lanza nada); `ver`, el comando que enseña el tablero entero."""
    d = Path(foto_dir) if foto_dir else ruta_dir()
    cr = Path(cierres_ruta) if cierres_ruta else cierres.ruta_cierres()
    mira = "; see `%s`" % ver if ver else ""
    ahora = ahora or datetime.now().astimezone()

    estado, foto = _leer_foto(d / "foto.json")
    if estado == "falta":
        if lanzar is not None:
            _quizas_lanzar(d, lanzar, ahora)
        return "[board] no snapshot yet%s%s" % (": it is being generated" if lanzar is not None else "", mira)
    if estado == "ocupada" or not isinstance(foto, dict):
        return "[board] the snapshot is busy" + mira
    if foto.get("version") != VERSION:
        return "[board] the snapshot has a format this harness does not read (version %s)%s" % (foto.get("version"), mira)
    donde_foto = _repo_de(cwd, foto)
    if donde_foto is None:
        return ""
    repo, raiz = donde_foto
    gen = _fecha(foto.get("generado"))
    edad = (ahora - gen).total_seconds() if gen else VIEJA_S + 1
    if edad > VIEJA_S and lanzar is not None:
        _quizas_lanzar(d, lanzar, ahora)

    filas = foto.get("filas") or []
    lineas = ["[board %s · snapshot %s (%s)]" % (repo, gen.strftime("%H:%M") if gen else "?", _hace(edad))]

    donde = cierres.donde(cwd)
    propia = (donde or {}).get("rama")
    fila = next((f for f in filas if propia and f.get("clave") == "%s@%s" % (repo, propia)), None)
    aviso = _linea_agents(_raiz_git(cwd) or raiz, ((foto.get("repos") or {}).get(repo) or {}).get("agents_md"),
                          (fila or {}).get("archivos") or [])
    if aviso:
        lineas.append(_corta(aviso))
    if propia:
        sig, cuando = _siguiente_propio(fila, donde["carpeta"], propia, cr)
        if fila or sig:
            txt = "Your branch %s: " % propia
            partes = [_ETIQUETA.get(fila.get("estado"), str(fila.get("estado")))] if fila else []
            if sig:
                fc = _fecha(cuando)
                partes.append("next: %s%s" % (sig, " (%s)" % fc.strftime("%H:%M") if fc else ""))
            lineas.append(_corta(txt + " · ".join(partes) if fila else txt + partes[0]))

    encargos = [f for f in filas if str(f.get("clave", "")).startswith("encargo:")]
    encargos.sort(key=lambda f: str(((f.get("encargos") or [{}])[0]).get("creado") or ""), reverse=True)
    for f in encargos[:MAX_ENCARGOS]:
        e = (f.get("encargos") or [{}])[0]
        frase = str(e.get("frase") or f.get("titulo") or "")
        frase = frase if len(frase) <= 40 else frase[:39] + "…"
        e_estado = str(f.get("estado", "")).replace("encargo-", "")
        lineas.append(_corta('Request without a branch: %s "%s" (%s, %s d)' % (
            e.get("id") or f["clave"].split(":", 1)[1], frase, _ETIQUETA.get(e_estado, e_estado),
            f.get("edad_dias") if f.get("edad_dias") is not None else "?")))

    dueno = (foto.get("cajas") or {}).get("dueno")
    total = dueno.get("total") if isinstance(dueno, dict) else None
    if dueno is None:
        pass                          # foto sin esa caja: nada que decir
    elif not isinstance(total, int) or isinstance(total, bool):
        lineas.append("Waiting for the owner: the inbox could not be read" + mira)
    elif total > 0:
        lineas.append("Waiting for the owner: %d request%s%s" % (total, "" if total == 1 else "s", mira))

    candidatas = [f for f in filas if f.get("repo") == repo and f.get("rama") != propia
                  and f.get("estado") in _PRIORIDAD]
    candidatas.sort(key=lambda f: _PRIORIDAD.index(f["estado"]))
    hueco = MAX_LINEAS - len(lineas)
    propias = _carpetas((fila or {}).get("archivos"))
    if len(candidatas) <= hueco:
        lineas += [_fila(f, propias) for f in candidatas]
    elif hueco > 0:
        lineas += [_fila(f, propias) for f in candidatas[:hueco - 1]]
        lineas.append("… and %d more rows%s" % (len(candidatas) - (hueco - 1), mira))
    return "\n".join(lineas)
