"""Guardas de contenido (Ola 4.3, T4): lo que se escribe en skills y en la memoria durable.

Portadas de v1 sin el puente: conservan lo que protegían, no sus líneas. Las tres fallan abiertas (como en v1: no
son fronteras de seguridad del sistema, y una guarda que revienta y bloquea se acaba apagando entera) y miran solo
el texto que entra, nunca el resto del fichero.

- `skill_coupling_guard`: una `SKILL.md` no nombra a otra skill (`skills/<otra>`); esa relación va en `FRONTERA.md`.
- `memory_index_budget_guard`: el `MEMORY.md` autocargado no pasa de 19 000 B creciendo, ni gana una entrada de un
  solo enlace de más de 300 B. Mide el fichero como quedaría, en bytes de disco (CRLF incluidos).
- `memory_quote_guard`: lo que se guarda en memoria durable no copia 40 caracteres seguidos de algo que la sesión
  leyó fuera (web, navegador). Ata la intervención a la causa: se salta reformulando, y eso se acepta.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Callable

from harness.context.sim import SimEntry
from harness.tools.events import DecisionKind, GuardDecision, HarnessEvent

SKILL_GUARD_ID = "skill_coupling_guard"
INDEX_GUARD_ID = "memory_index_budget_guard"
QUOTE_GUARD_ID = "memory_quote_guard"

CONTENT_SIM_ENTRIES: tuple[SimEntry, ...] = (
    SimEntry(
        id="SIM-024",
        layer="governance",
        component=SKILL_GUARD_ID,
        problem="The skills were decoupled once (35 of 44 named each other) and coupled again without anybody noticing",
        change_summary=(
            "Deny saving a SKILL.md (Write, Edit, MultiEdit or a shell segment that writes it) whose new text cites "
            "skills/<another> (in the shell, only the bare mention, not a path); its own folder, FRONTERA.md and removing "
            "a citation pass"
        ),
        prediction="0 new citations between skills, p90 < 1 ms and fires on < 0.1% of real calls",
        observed_outcome=(
            "4 Dec, real transcripts of Claude Code (raw data outside the repository): on 25,324 "
            "Bash/PowerShell/Write/Edit calls, p90 0.0095 ms and 0 fires; on the 3,320 that touched a SKILL.md since "
            "1 Nov, p90 0.11 ms and 0 fires. The rule of v1 as it was denied 25 of those 3,320 (0.75%), all of them "
            "paths in the shell (`cd .../skills/x`, variables, a `cp` to deploy): in the shell only the bare mention "
            "counts now"
        ),
        model_version="claude-opus-5-5",
        retire_when="The skill catalog is checked in CI and refuses a SKILL.md that cites another one",
    ),
    SimEntry(
        id="SIM-025",
        layer="governance",
        component=INDEX_GUARD_ID,
        problem="MEMORY.md enters every session and grows back: a cut of 4,173 B came back in two days (2026-09-06)",
        change_summary=(
            "Deny a Write/Edit that leaves MEMORY.md over 19,000 B and growing, or that adds an entry with a single link "
            "and more than 300 B; measured as it would be on disk (CRLF included)"
        ),
        prediction="MEMORY.md does not grow over the limit through Write/Edit; p90 < 5 ms; fires < 1%",
        observed_outcome=(
            "4 Dec: on 25,324 real calls, p90 0.0027 ms and 0 fires; on the 159 real writes of a MEMORY.md since 1 "
            "Nov, p90 0.69 ms and 14 denials (7 edits, repeated in subagent transcripts), all true by the rule: "
            "measured against the index of today, already over the limit, each one made it grow. 0 false positives; "
            "the state of that moment cannot be rebuilt"
        ),
        model_version="claude-opus-5-5",
        retire_when="Claude Code sets its own limit for the memory index it loads by itself",
    ),
    SimEntry(
        id="SIM-026",
        layer="governance",
        component=QUOTE_GUARD_ID,
        problem="An injection read on the web can stay in durable memory and come back in every session",
        change_summary=(
            "Deny writing durable memory (Write/Edit to memory/, and the paths and commands of [memory] in the overlay) "
            "if the text shares >= 40 characters in a row with 3 spaces or more (prose, not paths or URLs; case and extra "
            "spaces ignored) with what an external tool returned in the last 16 MB of the transcript"
        ),
        prediction="0 word-for-word copies of external content in durable memory; p90 < 5 ms; fires < 1%",
        observed_outcome=(
            "4 Dec: on 25,324 real calls, p90 0.0064 ms and 0 fires; on the 1,596 memory writes since 1 Nov, p90 35 ms, "
            "p99 50 ms, max 133 ms (16 MB tail of the transcript) and 2 denials (0.13%, one write repeated): it copied "
            "word for word the title of a video. The rule of v1 as it was gave 10 (8 were paths, URLs or ids) and, "
            "reading the whole transcript, p90 0.46 s"
        ),
        model_version="claude-opus-5-5",
        retire_when="Durable memory records where each fact comes from, and recall filters what came from outside",
    ),
)


def _allow(gid: str) -> GuardDecision:
    return GuardDecision(gid, DecisionKind.ALLOW)


def _text_parts(tool: str, ti: dict) -> list[str]:
    """El texto que una escritura de fichero introduce (no lo que quita)."""
    if tool == "Write":
        parts = [ti.get("content")]
    elif tool == "Edit":
        parts = [ti.get("new_string")]
    elif tool == "MultiEdit":
        parts = [e.get("new_string") for e in (ti.get("edits") or []) if isinstance(e, dict)]
    elif tool == "NotebookEdit":
        parts = [ti.get("new_source")]
    else:
        parts = []
    return [p for p in parts if isinstance(p, str) and p]


# --- skill_coupling_guard ---------------------------------------------------------------------------------------

_SKILL_CITE = re.compile(r"skills[\\/]+([A-Za-z0-9_-][A-Za-z0-9_.-]*)", re.IGNORECASE)
# En un comando, `.../skills/<x>` es una ruta (un `cd`, una variable, un `cp` de despliegue), no una cita: sobre 3 318
# comandos reales que tocaban una SKILL.md, los 25 que v1 negaba eran todos así. En el shell solo cuenta la mención
# suelta, la que va en el texto que se escribe.
_SKILL_CITE_BARE = re.compile(r"(?<![\w\\/.~$-])skills[\\/]+([A-Za-z0-9_-][A-Za-z0-9_.-]*)", re.IGNORECASE)
_SKILL_PATH = re.compile(r"skills[\\/]+([A-Za-z0-9_-][A-Za-z0-9_.-]*)[\\/]+SKILL\.md", re.IGNORECASE)
_NOT_A_FOLDER = (".md", ".json", ".txt", ".py", ".yaml", ".yml", ".toml", ".ps1")
# El verbo es la orden, no un trozo de ruta: `harness/tools/install.py` no instala nada (falso positivo real, 2026-12-12).
_SHELL_WRITES = re.compile(
    r"(?<![\d&])>>?(?!&)|(?<![\w./\\-])(?:tee|set-content|add-content|out-file|new-item|copy-item|move-item|cp|mv|copy|"
    r"move|sed\s+-i|install)\b(?![./\\-])",
    re.IGNORECASE,
)
_SHELL_SEGMENTS = re.compile(r"&&|\|\||;|\||\n")
_HEREDOC_OPEN = re.compile(r"(?<!<)<<-?\s*(['\"]?)([A-Za-z_]\w*)\1")


def _without_foreign_heredocs(cmd: str) -> str:
    """Quita el cuerpo de cada heredoc cuya línea de apertura no nombra una SKILL.md: es texto que va a otro sitio (un
    mensaje de commit, un guion, otro fichero), no lo que se escribe en la skill."""
    out: list[str] = []
    closing: str | None = None
    for line in cmd.split("\n"):
        if closing is not None:
            if line.strip() == closing:
                out.append(line)
                closing = None
            continue
        out.append(line)
        m = _HEREDOC_OPEN.search(line)
        if m and "skill.md" not in line.lower():
            closing = m.group(2)
    return "\n".join(out)


def _skill_citations(text: str, own: str, pattern: re.Pattern[str] = _SKILL_CITE) -> list[str]:
    seen: list[str] = []
    for m in pattern.finditer(text or ""):
        name = m.group(1).rstrip(".").lower()
        if name.endswith(_NOT_A_FOLDER) or name == own or name in seen:
            continue
        seen.append(name)
    return seen


def _is_skill_md(path: str) -> bool:
    return re.split(r"[\\/]+", path.strip())[-1].lower() == "skill.md"


def _skill_folder(path: str) -> str:
    parts = [p for p in re.split(r"[\\/]+", path) if p]
    return parts[-2].lower() if len(parts) >= 2 else ""


def skill_coupling_guard(event: HarnessEvent) -> GuardDecision:
    tool = event.tool_name or ""
    ti = event.tool_input if isinstance(event.tool_input, dict) else {}
    if tool in ("Bash", "PowerShell"):
        cmd = str(ti.get("command") or "")
        if "skill.md" not in cmd.lower():
            return _allow(SKILL_GUARD_ID)
        cmd = _without_foreign_heredocs(cmd)
        # Un tramo tiene que traer a la vez la escritura y la SKILL.md: mirar el comando entero juntaba la escritura
        # de un tramo con la SKILL.md que otro solo leía (caso real de v1, 2026-11-04).
        if not any("skill.md" in seg.lower() and _SHELL_WRITES.search(seg) for seg in _SHELL_SEGMENTS.split(cmd)):
            return _allow(SKILL_GUARD_ID)
        own = {m.group(1).lower() for m in _SKILL_PATH.finditer(cmd)}
        others = [n for n in _skill_citations(cmd, "", _SKILL_CITE_BARE) if n not in own]
        where = "(shell command)"
    elif tool in ("Write", "Edit", "MultiEdit"):
        path = str(ti.get("file_path") or "")
        if not path or not _is_skill_md(path):
            return _allow(SKILL_GUARD_ID)
        others = _skill_citations("\n".join(_text_parts(tool, ti)), _skill_folder(path))
        where = path
    else:
        return _allow(SKILL_GUARD_ID)
    if not others:
        return _allow(SKILL_GUARD_ID)
    cited = ", ".join("skills/" + o for o in others[:5])
    return GuardDecision(
        SKILL_GUARD_ID,
        DecisionKind.DENY,
        f"[skill_coupling] {where} cites another skill ({cited}). A SKILL.md does not name its neighbors: the relation "
        "between skills goes in FRONTERA.md (capabilities). Remove the citation or move it there.",
    )


# --- memory_index_budget_guard ----------------------------------------------------------------------------------

INDEX_BUDGET_BYTES = 19000
INDEX_LINE_GUIDE_BYTES = 300
_INDEX_PATH = re.compile(r"[\\/]\.claude[\\/]projects[\\/][^\\/]+[\\/]memory[\\/]MEMORY\.md$", re.IGNORECASE)


def _measure_index(raw: bytes) -> tuple[int, list[str]]:
    """(bytes en disco, entradas de un solo enlace por encima de la guía)."""
    text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n")
    long_single = [
        ln for ln in text.split("\n")
        if ln.startswith("- ") and len(ln.encode("utf-8")) > INDEX_LINE_GUIDE_BYTES and ln.count("](") == 1
    ]
    return len(raw), long_single


def _index_after(tool: str, ti: dict, current: str) -> str | None:
    if tool == "Write":
        return str(ti.get("content") or "")
    if tool == "Edit":
        old, new = str(ti.get("old_string") or ""), str(ti.get("new_string") or "")
        return current.replace(old, new) if ti.get("replace_all") else current.replace(old, new, 1)
    return None


def make_memory_index_budget_guard(
    budget_bytes: int = INDEX_BUDGET_BYTES,
) -> Callable[[HarnessEvent], GuardDecision]:
    def memory_index_budget_guard(event: HarnessEvent) -> GuardDecision:
        tool = event.tool_name or ""
        ti = event.tool_input if isinstance(event.tool_input, dict) else {}
        path = str(ti.get("file_path") or "")
        if tool not in ("Write", "Edit") or not _INDEX_PATH.search(path.replace("/", "\\")):
            return _allow(INDEX_GUARD_ID)
        p = Path(path)
        raw = p.read_bytes() if p.is_file() else b""
        crlf = b"\r\n" in raw
        current = raw.decode("utf-8", errors="replace").replace("\r\n", "\n")
        after = _index_after(tool, ti, current)
        if after is None:
            return _allow(INDEX_GUARD_ID)
        # El texto del Edit llega sin CRLF: se compara en LF y se vuelve a la forma del disco para contar bytes.
        after_raw = after.replace("\r\n", "\n").encode("utf-8")
        if crlf:
            after_raw = after_raw.replace(b"\n", b"\r\n")
        before_b, before_long = _measure_index(raw)
        after_b, after_long = _measure_index(after_raw)
        if after_b > budget_bytes and after_b > before_b:
            return GuardDecision(
                INDEX_GUARD_ID,
                DecisionKind.DENY,
                f"[memory_index_budget] MEMORY.md would be {after_b} B (limit {budget_bytes} B, now {before_b} B). "
                "Removing links does not fix it: move the detail of the entry to its own file and leave one short line.",
            )
        new_long = [ln for ln in after_long if ln not in set(before_long)]
        if new_long:
            ln = new_long[0]
            return GuardDecision(
                INDEX_GUARD_ID,
                DecisionKind.DENY,
                f"[memory_index_budget] new entry with a single link and {len(ln.encode('utf-8'))} B (guide "
                f"{INDEX_LINE_GUIDE_BYTES} B): '{ln[:70]}…'. The detail goes in its own file, not in the index.",
            )
        return _allow(INDEX_GUARD_ID)

    return memory_index_budget_guard


# --- memory_quote_guard -----------------------------------------------------------------------------------------

QUOTE_MIN_CHARS = 40
_EXTERNAL_TOOLS = ("webfetch", "websearch", "browser", "fetch", "puppeteer", "playwright", "chrome")
_MEMORY_PATH = re.compile(
    r"[\\/]\.claude[\\/]projects[\\/][^\\/]+[\\/]memory[\\/]|memory[\\/]facts[\\/]",
    re.IGNORECASE,
)
_MAX_SOURCES = 40
# Una cita es prosa: una ruta, una URL o un id de 40 caracteres que salió en una página no son una inyección (8 de
# los 10 disparos sobre llamadas reales eran eso).
QUOTE_MIN_SPACES = 3
# Solo la cola del transcript: leer uno de 360 MB entero costaba 0,55 s por escritura de memoria (p90 0,46 s sobre
# 1 596 escrituras reales; con 24 MB, 60 ms). Lo leído antes de los últimos 16 MB de la sesión no se compara.
TRANSCRIPT_TAIL_BYTES = 16 << 20


def _norm_text(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip().lower()


def _is_external(name: object) -> bool:
    n = str(name or "").lower()
    return any(x in n for x in _EXTERNAL_TOOLS)


_EXTERNAL_NAME = re.compile(
    rb'"name"\s*:\s*"[^"]*(?:' + b"|".join(t.encode() for t in _EXTERNAL_TOOLS) + rb')', re.IGNORECASE
)
_TOOL_USE_ID = re.compile(rb'"tool_use_id"\s*:\s*"([^"]+)"')


def _collect_from_line(line: bytes, ids: set[str], out: list[str]) -> None:
    try:
        row = json.loads(line)
    except ValueError:
        return
    msg = row.get("message") if isinstance(row, dict) else None
    content = msg.get("content") if isinstance(msg, dict) else None
    if not isinstance(content, list):
        return
    for b in content:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "tool_use" and _is_external(b.get("name")):
            ids.add(str(b.get("id")))
        elif b.get("type") == "tool_result" and str(b.get("tool_use_id")) in ids:
            c = b.get("content")
            if isinstance(c, list):
                c = " ".join(str(x.get("text", "")) for x in c if isinstance(x, dict))
            if isinstance(c, str) and c.strip():
                out.append(c)


def _external_results(transcript_path: str) -> list[str]:
    """Lo que devolvieron las herramientas externas de esta sesión (las últimas 40), leyendo el transcript una vez.

    Un transcript largo pesa cientos de MB. Medido el 4 dic sobre uno de 360 MB: leerlo como texto y parsear cada
    línea con llamada o resultado costaba 1,8 s; en binario, parseando solo la línea que llama a una herramienta
    externa o trae el resultado de una, 0,55 s (y bloques de 16 MB con `find` costaban más, 1,4 s). Por eso además
    se lee solo la cola (`TRANSCRIPT_TAIL_BYTES`). Solo se paga al escribir memoria durable."""
    if not transcript_path or not os.path.isfile(transcript_path):
        return []
    ids: set[str] = set()
    out: list[str] = []
    with open(transcript_path, "rb") as fh:
        size = os.fstat(fh.fileno()).st_size
        if size > TRANSCRIPT_TAIL_BYTES:
            fh.seek(size - TRANSCRIPT_TAIL_BYTES)
            fh.readline()  # la primera línea de la cola llega partida
        for line in fh:
            if b'"tool_use"' in line and _EXTERNAL_NAME.search(line):
                _collect_from_line(line, ids, out)
            elif ids and b'"tool_result"' in line and any(
                m.decode("utf-8", "replace") in ids for m in _TOOL_USE_ID.findall(line)
            ):
                _collect_from_line(line, ids, out)
    return out[-_MAX_SOURCES:]


def _longest_quote(written: str, sources: list[str], minimum: int = QUOTE_MIN_CHARS) -> str | None:
    """El tramo común más largo (>= `minimum`, con al menos `QUOTE_MIN_SPACES` espacios) entre lo escrito y alguna
    fuente, o None.

    Toda coincidencia de `minimum` caracteres contiene una ventana de `minimum // 2` de lo escrito que empieza en un
    múltiplo de esa mitad; se buscan solo esas ventanas (`str.find`, en C) y se extiende cada acierto. Es exacto para
    decidir si hay cita (salvo una ventana repetida más de 50 veces en una fuente) y lineal en la práctica; `difflib`
    costaba 0,8 s con 60 000 caracteres de fuentes."""
    a = _norm_text(written)
    if len(a) < minimum:
        return None
    step = max(1, minimum // 2)
    anchors = [(q, a[q:q + step]) for q in range(0, len(a) - step + 1, step)]
    best = ""
    for src in sources:
        b = _norm_text(src)
        if len(b) < minimum:
            continue
        for q, anchor in anchors:
            j = b.find(anchor)
            hits = 0
            while j != -1 and hits < 50:
                left = 0
                while q - left > 0 and j - left > 0 and a[q - left - 1] == b[j - left - 1]:
                    left += 1
                right = step
                while q + right < len(a) and j + right < len(b) and a[q + right] == b[j + right]:
                    right += 1
                if left + right >= minimum and left + right > len(best):
                    cand = a[q - left:q + right]
                    if cand.count(" ") >= QUOTE_MIN_SPACES:
                        best = cand
                hits += 1
                j = b.find(anchor, j + 1)
    return best or None


def make_memory_quote_guard(paths: str | None = None, commands: str | None = None) -> Callable[[HarnessEvent], GuardDecision]:
    """La guarda; `paths` y `commands` son las rutas y las órdenes del shell que guardan memoria además de las del núcleo
    (`[memory]` de la capa). Sin `commands` no mira el shell."""
    more_paths, writes = (re.compile(p) if p else None for p in (paths, commands))

    def memory_quote_guard(event: HarnessEvent) -> GuardDecision:
        tool = event.tool_name or ""
        ti = event.tool_input if isinstance(event.tool_input, dict) else {}
        if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
            target = str(ti.get("file_path") or ti.get("notebook_path") or "")
            if not (_MEMORY_PATH.search(target) or more_paths is not None and more_paths.search(target)):
                return _allow(QUOTE_GUARD_ID)
            text = "\n".join(_text_parts(tool, ti))
        elif tool in ("Bash", "PowerShell"):
            cmd = str(ti.get("command") or "")
            if writes is None or not writes.search(cmd):
                return _allow(QUOTE_GUARD_ID)
            text, target = cmd, "(shell)"
        else:
            return _allow(QUOTE_GUARD_ID)
        if not text.strip():
            return _allow(QUOTE_GUARD_ID)
        raw = event.raw if isinstance(event.raw, dict) else {}
        quote = _longest_quote(text, _external_results(str(raw.get("transcript_path") or "")))
        if not quote:
            return _allow(QUOTE_GUARD_ID)
        return GuardDecision(
            QUOTE_GUARD_ID,
            DecisionKind.DENY,
            f"[memory_quote] what you want to save in durable memory ({target}) has {len(quote)} characters copied word "
            f"for word from something this session read OUTSIDE: '{quote[:200]}'. If the fact is yours, write it in your "
            "own words and say where it comes from; if the quote has to be saved, ask the owner for a yes in the chat.",
        )

    return memory_quote_guard


memory_quote_guard = make_memory_quote_guard()
