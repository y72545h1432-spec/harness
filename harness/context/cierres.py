"""El registro de cierres: una línea por fin de turno con la rama y el «siguiente» que dejó la sesión.

Lo escribe el gancho Stop (y SessionEnd) en `<state_root>/cierres.jsonl` (o `TABLERO_CIERRES`) cuando la capa tiene
`[board]`; lo leen el brief de SessionStart (`tablero_brief.py`) y el generador de la foto del tablero, que es un
programa aparte. Formato, versión 1 (contrato con ese generador; ejemplo en `tests/fixtures/cierres_v1.jsonl`):

    {"v": 1, "t": "<ISO con zona>", "carpeta": "<carpeta del checkout principal>", "rama": "<rama>",
     "sesion": "<session_id>", "siguiente": "<texto>" | null, "espera": ["<id de pedido>", ...]}

`siguiente` es la última línea «Next:» o «Next step:» del turno (también «Siguiente:» y «Siguiente paso:»); `espera`,
los ids que casan con `board.waiting_pattern`. Stop no lanza ningún proceso: la rama y la carpeta salen de leer `.git`
(`donde`), y la rama por defecto de la foto o de los ficheros de refs (`rama_por_defecto`).
"""
from __future__ import annotations

import gzip
import json
import os
import re
import shutil
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

from harness.context.continuity import FileLock, _redact_secrets
from harness.execution.paths import default_data_root, default_state_root

VERSION = 1
COLA_TRANSCRIPT = 256 * 1024     # bytes del final del transcript que se leen
COLA_CIERRES = 64 * 1024         # bytes del final del registro que se leen para no repetir
ROTAR_BYTES = 2 * 1024 * 1024    # pasado esto, el registro se comprime entero al archivo y se vacía
ESPERA_CERROJO_S = 1.0           # Stop no espera más; el turno siguiente lo vuelve a intentar
MAX_ESPERA = 5
MIN_SIGUIENTE, MAX_SIGUIENTE = 8, 120
_PLANTILLAS = ("no response requested", "continue with the next task", "review the uncommitted changes",
               "continuar siguiente tarea", "revisar cambios sin commit")  # en español, las que ya están en disco
_ADORNOS = " \t*_>#-"


# ------------------------------------------------------------------ rutas

# Sin leer la config: las llama cada gancho, y el generador usa las mismas tres variables.

def ruta_cierres() -> Path:
    return Path(os.environ.get("TABLERO_CIERRES") or default_state_root() / "cierres.jsonl")


def ruta_archivo() -> Path:
    return Path(os.environ.get("TABLERO_ARCHIVO") or default_data_root())


def ruta_foto() -> Path:
    return Path(os.environ.get("TABLERO_DIR") or default_state_root() / "tablero") / "foto.json"


def _normalizar(ruta: str) -> str:
    """La forma en que la foto escribe sus carpetas: minúsculas, `\\` y sin barra final."""
    return (ruta or "").replace("/", "\\").rstrip("\\").lower()


# ------------------------------------------------------------------ dónde está el cwd, sin git

def _leer(p: Path) -> str | None:
    try:
        return p.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None


def donde(cwd: str) -> dict[str, Any] | None:
    """`{"carpeta", "rama", "comun"}` del checkout que contiene `cwd`, leyendo `.git` a mano; `None` sin `.git`.

    `rama` es `None` con HEAD separado. `comun` es el directorio común de git (el `.git` del checkout principal) y
    `carpeta` el nombre de la carpeta que lo contiene.
    """
    try:
        d = Path(cwd).resolve()
    except (OSError, ValueError):
        return None
    for actual in (d, *d.parents):
        g = actual / ".git"
        if g.is_dir():
            gitdir = comun = g
            break
        if g.is_file():
            txt = _leer(g) or ""
            if not txt.startswith("gitdir:"):
                return None
            gitdir = Path(txt[len("gitdir:"):].strip())
            if not gitdir.is_absolute():
                gitdir = (actual / gitdir)
            cd = _leer(gitdir / "commondir")
            comun = (gitdir / cd) if cd else gitdir.parent.parent
            comun = Path(os.path.normpath(comun))
            break
    else:
        return None
    head = _leer(gitdir / "HEAD") or ""
    rama = head[len("ref: refs/heads/"):].strip() if head.startswith("ref: refs/heads/") else None
    return {"carpeta": comun.parent.name, "rama": rama or None, "comun": str(comun)}


def _foto() -> dict | None:
    try:
        with open(ruta_foto(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def rama_por_defecto(comun: str, foto: dict | None) -> str:
    """De la foto (`repos[*].carpetas` contiene el checkout principal); si no, de `origin/HEAD`, de
    `origin/main` (fichero o `packed-refs`) o, por último, `master`."""
    principal = _normalizar(str(Path(comun).parent))
    for r in ((foto or {}).get("repos") or {}).values():
        if isinstance(r, dict) and r.get("defecto") and principal in [_normalizar(c) for c in r.get("carpetas") or []]:
            return str(r["defecto"])
    c = Path(comun)
    head = _leer(c / "refs" / "remotes" / "origin" / "HEAD") or ""
    if head.startswith("ref: refs/remotes/origin/"):
        return head[len("ref: refs/remotes/origin/"):].strip()
    if (c / "refs" / "remotes" / "origin" / "main").is_file():
        return "main"
    if any(l.split()[-1:] == ["refs/remotes/origin/main"] for l in (_leer(c / "packed-refs") or "").splitlines()):
        return "main"
    return "master"


# ------------------------------------------------------------------ el final del turno

def _cola(ruta: str | os.PathLike, n: int) -> list[str]:
    try:
        with open(ruta, "rb") as f:
            f.seek(0, os.SEEK_END)
            tam = f.tell()
            f.seek(max(0, tam - n))
            datos = f.read()
    except OSError:
        return []
    lineas = datos.decode("utf-8", errors="replace").splitlines()
    return lineas[1:] if tam > n else lineas   # la primera puede venir cortada


def _sin_tildes(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn").lower()


_RE_SIGUIENTE = re.compile(r"(next step|next|siguiente paso|siguiente)[*_\s]*:[*_\s]*")


def _linea_siguiente(texto: str) -> str | None:
    """El texto de la ÚLTIMA línea que empieza por «Next:» o «Siguiente:» (con o sin «step»/«paso»), sin Markdown."""
    hallada = None
    for linea in texto.splitlines():
        limpia = linea.lstrip(_ADORNOS)
        # el prefijo no lleva tildes, así que su largo es el mismo en `limpia` y en su versión sin tildes
        m = _RE_SIGUIENTE.match(_sin_tildes(limpia[:40]))
        if m:
            hallada = limpia[m.end():].strip().rstrip("*_").strip()
    return hallada


def ultimo_turno(payload: dict[str, Any], patron_espera: str | None = None) -> dict[str, Any]:
    """`{"siguiente", "espera"}` del último turno, sin validar. Sin `patron_espera`, `espera` queda vacía."""
    texto = payload.get("last_assistant_message")
    texto = texto if isinstance(texto, str) and texto.strip() else None
    ask = None
    ruta = payload.get("transcript_path")
    if ruta:
        for linea in reversed(_cola(ruta, COLA_TRANSCRIPT)):
            try:
                m = json.loads(linea)
            except ValueError:
                continue
            if not isinstance(m, dict) or m.get("type") != "assistant":
                continue
            bloques = (m.get("message") or {}).get("content")
            if not isinstance(bloques, list):
                continue
            if ask is None:
                for b in bloques:
                    if (isinstance(b, dict) and b.get("type") == "tool_use"
                            and b.get("name") == "mcp__ccd_turn__wrap_up"):
                        a = (b.get("input") or {}).get("ask")
                        if isinstance(a, str) and a.strip():
                            ask = a.strip()
            if texto is None:
                partes = [b.get("text") for b in bloques
                          if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)]
                if partes:
                    texto = "\n".join(partes)
            if texto is not None and ask is not None:
                break
    texto = texto or ""
    espera: list[str] = []
    for m in re.finditer(patron_espera, texto) if patron_espera else ():
        if m.group(0) and m.group(0) not in espera:
            espera.append(m.group(0))
    return {"siguiente": _linea_siguiente(texto) or ask, "espera": espera[:MAX_ESPERA]}


def validar(texto: str | None) -> str | None:
    """El `siguiente` limpio y sin secretos, o `None` si es muy corto, una etiqueta o una frase de plantilla."""
    s = " ".join(_redact_secrets(texto or "").split())
    if len(s) < MIN_SIGUIENTE or s.startswith("<"):
        return None
    if any(p in s.lower() for p in _PLANTILLAS):
        return None
    return s[:MAX_SIGUIENTE - 1] + "…" if len(s) > MAX_SIGUIENTE else s


# ------------------------------------------------------------------ leer y escribir

def leer(ruta: str | os.PathLike | None = None, max_bytes: int | None = None) -> list[dict]:
    """Las líneas legibles del registro (o de su cola), en orden; salta las rotas y la última a medias."""
    p = Path(ruta) if ruta else ruta_cierres()
    if max_bytes:
        lineas = _cola(p, max_bytes)
    else:
        try:
            lineas = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
    salida = []
    for l in lineas:
        try:
            d = json.loads(l)
        except ValueError:
            continue
        if isinstance(d, dict):
            salida.append(d)
    return salida


def _rotar(p: Path) -> None:
    destino = ruta_archivo() / "cierres"
    destino.mkdir(parents=True, exist_ok=True)
    gz = destino / ("cierres-%s.jsonl.gz" % datetime.now().strftime("%Y-%m-%d-%H%M%S"))
    with open(p, "rb") as src, gzip.open(gz, "wb") as dst:
        shutil.copyfileobj(src, dst)
    with open(p, "wb"):
        pass


def registrar(cwd: str, session_id: str, payload: dict[str, Any], *, patron_espera: str | None = None) -> bool:
    """Escribe el cierre del turno si toca; devuelve si escribió. Nunca lanza procesos."""
    d = donde(cwd) if cwd else None
    if not d or not d["rama"]:
        return False
    if d["rama"] == rama_por_defecto(d["comun"], _foto()):
        return False
    t = ultimo_turno(payload, patron_espera)
    fila = {"v": VERSION, "t": datetime.now().astimezone().isoformat(timespec="seconds"), "carpeta": d["carpeta"],
            "rama": d["rama"], "sesion": str(session_id or ""), "siguiente": validar(t["siguiente"]),
            "espera": t["espera"]}
    p = ruta_cierres()
    p.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(p.with_name(p.name + ".lock"), wait=ESPERA_CERROJO_S) as tengo:
        if not tengo:
            return False
        for c in reversed(leer(p, COLA_CIERRES)):
            if c.get("sesion") == fila["sesion"]:
                if (c.get("rama"), c.get("siguiente"), c.get("espera")) == (fila["rama"], fila["siguiente"],
                                                                            fila["espera"]):
                    return False
                break
        try:
            if p.stat().st_size >= ROTAR_BYTES:
                _rotar(p)
        except OSError:
            pass
        with open(p, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(fila, ensure_ascii=False) + "\n")
    return True
