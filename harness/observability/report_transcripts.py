"""Lector en streaming de los transcripts de Claude Code y rollup diario SIN texto de mensajes (A2).

Solo lectura sobre `~/.claude/projects`. Se guardan números, ids de modelo y nombres de herramienta; nunca
contenido de mensajes, prompts, rutas ni argumentos. El rollup se cachea por fichero (tamaño + mtime) en
`<state>/reports/files/` y se funde por día en `<state>/reports/daily/AAAA-MM-DD.json`.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Mapping

from harness.observability.report_prices import model_key

ROLLUP_VERSION = 7  # se sube cuando cambia lo que se guarda por día; 7: la noche es la de la máquina
Groups = Mapping[str, tuple[str, ...]]
# Ventanas de permiso (la definición, en `report_weekly.permission_figures`)
ASKED_SOURCES = ("user_temporary", "user_permanent", "user_reject")
INSTANT_S = 3.0  # por debajo, la respuesta no es de una persona


def repo_kind(cwd: str, groups: Groups = {}) -> str:
    """Clase del cwd de una sesión: `harness`, un grupo de `[report.groups]` u `other`. La ruta no se guarda."""
    parts = [p.lower() for p in cwd.replace("\\", "/").split("/") if p]
    for kind, names in {"harness": ("harness",), **groups}.items():
        if any(p.startswith(tuple(n.lower() for n in names)) for p in parts):
            return kind
    return "other"


def _local_day(ts: str) -> str | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return None
    return dt.strftime("%Y-%m-%d")


def _is_prompt(d: dict) -> bool:
    """Turno real del dueño: user sin tool_result ni marca de meta."""
    if d.get("isMeta") or d.get("toolUseResult") is not None:
        return False
    c = (d.get("message") or {}).get("content")
    if isinstance(c, str):
        return bool(c.strip())
    if isinstance(c, list):
        types = {b.get("type") for b in c if isinstance(b, dict)}
        return "tool_result" not in types and bool(types & {"text", "image"})
    return False


def _permission_event(d: dict, tool_times: dict[str, str], perms: list) -> None:
    """Un resultado de herramienta con `permissionDecision` -> (día de la llamada, [espera_s, de_noche, código]).
    Códigos: `a` aprobado por una persona, `r` rechazado por una persona, `i` resuelto en < 3 s (no es persona),
    `x` rechazo automático (`source: config` + `reject`). Sin texto, sin ruta, sin argumentos."""
    pd = d["permissionDecision"]
    ids = [b.get("tool_use_id") for b in ((d.get("message") or {}).get("content") or [])
           if isinstance(b, dict) and b.get("type") == "tool_result"]
    t0s = tool_times.get(ids[0], "") if ids else ""
    if not t0s:
        return
    try:
        t0 = datetime.fromisoformat(t0s.replace("Z", "+00:00"))
        t1 = datetime.fromisoformat(str(d.get("timestamp", "")).replace("Z", "+00:00"))
    except ValueError:
        return
    day = _local_day(t0s)
    if day is None:
        return
    wait = round((t1 - t0).total_seconds(), 3)
    rejected = pd.get("decision") == "reject" or d.get("toolDenialKind") == "user-rejected"
    if pd.get("source") in ASKED_SOURCES or d.get("toolDenialKind") == "user-rejected":
        code = "i" if wait < INSTANT_S else ("r" if rejected else "a")
    elif rejected and pd.get("source") == "config":
        code, wait = "x", 0.0
    else:
        return
    hour = t0.astimezone().hour
    perms.append((day, [wait, int(hour >= 22 or hour < 7), code]))


def _api_block(api: dict[str, list], d: dict, sent: str) -> None:
    """Un bloque de respuesta de una petición: primer y último bloque en segundos desde la salida (T7, 4 dic)."""
    day = _local_day(sent)
    m = d.get("message") or {}
    try:
        t0 = datetime.fromisoformat(sent.replace("Z", "+00:00"))
        dt = round((datetime.fromisoformat(str(d.get("timestamp", "")).replace("Z", "+00:00")) - t0).total_seconds(), 3)
    except ValueError:
        return
    if not day or dt < 0:
        return
    u = m.get("usage") if isinstance(m.get("usage"), dict) else {}
    rec = api.get(d["requestRef"])
    if rec is None:
        rec = api[d["requestRef"]] = [day, model_key(str(m.get("model") or "?"), 0), dt, dt, 0, 0]
    rec[2], rec[3] = min(rec[2], dt), max(rec[3], dt)
    rec[4] = max(rec[4], int(u.get("output_tokens") or 0))
    rec[5] += int(d.get("thinkingDurationMs") or 0)


def parse_transcript(path: Path, *, sidechain_file: bool, groups: Groups = {}) -> dict[str, dict]:
    """Un fichero -> parciales por día local. No retiene texto."""
    turns: dict[str, dict] = {}  # id de mensaje -> datos numéricos (el último uso del id gana)
    tool_names: dict[str, str] = {}
    tool_times: dict[str, str] = {}
    perms: list[tuple[str, list]] = []  # (día, [espera_s|None, de_noche, código a|r|i|x])
    tool_out: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])  # (día, herramienta) -> [n, chars]
    tasks: list[dict] = []
    cur: dict | None = None
    first_seen: set[str] = set()
    first_turns: list[dict] = []
    req_ts: dict[str, str] = {}  # id de api-request -> hora de salida
    api: dict[str, list] = {}  # id -> [día, modelo, primer bloque, último bloque, tokens de salida, ms de pensar]
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            is_asst = '"type":"assistant"' in line
            is_user = '"type":"user"' in line
            is_req = '"type":"api-request"' in line
            if not (is_asst or is_user or is_req):
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            t = d.get("type")
            if t == "api-request":
                if d.get("id") and d.get("timestamp"):
                    req_ts[str(d["id"])] = str(d["timestamp"])
                continue
            if t == "assistant" and d.get("requestRef") in req_ts:
                _api_block(api, d, req_ts[d["requestRef"]])
            side = bool(d.get("isSidechain")) or sidechain_file
            if t == "assistant":
                m = d.get("message") or {}
                u = m.get("usage")
                mid = m.get("id") or d.get("uuid")
                day = _local_day(d.get("timestamp", ""))
                if not isinstance(u, dict) or not mid or not day or m.get("model") in (None, "<synthetic>"):
                    continue
                cc = u.get("cache_creation") or {}
                cc5 = int(cc.get("ephemeral_5m_input_tokens") or 0)
                cc1 = int(cc.get("ephemeral_1h_input_tokens") or 0)
                total_cc = int(u.get("cache_creation_input_tokens") or 0)
                if cc5 + cc1 != total_cc:  # sin desglose o desglose parcial: lo no desglosado va a 5m (tarifa baja)
                    cc5 = max(total_cc - cc1, 0)
                inp = int(u.get("input_tokens") or 0)
                cr = int(u.get("cache_read_input_tokens") or 0)
                rec = {
                    "day": day, "side": side, "kind": repo_kind(d.get("cwd", ""), groups),
                    "mk": model_key(str(m["model"]), inp + cr + cc5 + cc1),
                    "u": [inp, cr, cc5, cc1, int(u.get("output_tokens") or 0)],
                }
                turns[mid] = rec
                for b in m.get("content") or []:
                    if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("id"):
                        tool_names[b["id"]] = str(b.get("name", "?"))
                        tool_times[b["id"]] = d.get("timestamp", "")
                if not side:
                    if cur is not None:
                        cur["ids"].add(mid)
                    sid = d.get("sessionId", "")
                    if sid not in first_seen:
                        first_seen.add(sid)
                        first_turns.append({"id": mid})
            elif t == "user":
                day = _local_day(d.get("timestamp", ""))
                if isinstance(d.get("permissionDecision"), dict):
                    _permission_event(d, tool_times, perms)
                if d.get("toolUseResult") is not None and day:
                    ids = [b.get("tool_use_id") for b in ((d.get("message") or {}).get("content") or [])
                           if isinstance(b, dict) and b.get("type") == "tool_result"]
                    name = tool_names.get(ids[0], "?") if ids else "?"
                    try:
                        chars = len(json.dumps(d["toolUseResult"], ensure_ascii=False))
                    except (TypeError, ValueError):
                        chars = 0
                    cell = tool_out[(day, name)]
                    cell[0] += 1
                    cell[1] += chars
                elif not side and day and _is_prompt(d):
                    cur = {"day": day, "ids": set()}
                    tasks.append(cur)
    out: dict[str, dict] = {}

    def bucket(day: str) -> dict:
        return out.setdefault(day, {"buckets": {}, "first_turns": [], "tasks": [], "tools": {}, "perm": [], "api": []})

    for day, mk, first_s, last_s, out_tok, think_ms in api.values():
        bucket(day)["api"].append([mk, first_s, last_s, out_tok, think_ms])

    for rec in turns.values():
        b = bucket(rec["day"])["buckets"].setdefault(
            f'{rec["mk"]}|{int(rec["side"])}|{rec["kind"]}', {"turns": 0, "u": [0, 0, 0, 0, 0]})
        b["turns"] += 1
        for i, v in enumerate(rec["u"]):
            b["u"][i] += v
    for ft in first_turns:
        rec = turns.get(ft["id"])
        if rec:
            bucket(rec["day"])["first_turns"].append([rec["mk"], *rec["u"][:4]])
    for tk in tasks:
        recs = [turns[i] for i in tk["ids"] if i in turns]
        if not recs:
            continue
        per_model: dict[str, list[int]] = {}
        for r in recs:
            acc = per_model.setdefault(r["mk"], [0, 0, 0, 0, 0])
            for i, v in enumerate(r["u"]):
                acc[i] += v
        bucket(tk["day"])["tasks"].append([len(recs), [[k, *v] for k, v in per_model.items()]])
    for day, ev in perms:
        bucket(day)["perm"].append(ev)
    for (day, name), (n, chars) in tool_out.items():
        cell = bucket(day)["tools"].setdefault(name, [0, 0])
        cell[0] += n
        cell[1] += chars
    return out


def merge_day(parts: list[dict]) -> dict:
    merged = {"buckets": {}, "first_turns": [], "tasks": [], "tools": {}, "perm": [], "api": []}
    for p in parts:
        merged["perm"] += p.get("perm", [])
        merged["api"] += p.get("api", [])
        for k, b in p["buckets"].items():
            m = merged["buckets"].setdefault(k, {"turns": 0, "u": [0, 0, 0, 0, 0]})
            m["turns"] += b["turns"]
            for i, v in enumerate(b["u"]):
                m["u"][i] += v
        merged["first_turns"] += p["first_turns"]
        merged["tasks"] += p["tasks"]
        for k, (n, c) in p["tools"].items():
            cell = merged["tools"].setdefault(k, [0, 0])
            cell[0] += n
            cell[1] += c
    return merged


def candidate_files(projects_dir: Path, since_mtime: float) -> list[tuple[Path, bool]]:
    """Transcripts con mtime >= since (filtra antes de abrir). Incluye los de subagentes (`subagents/`)."""
    found: list[tuple[Path, bool]] = []
    if not projects_dir.is_dir():
        return found
    with os.scandir(projects_dir) as proj:
        for pe in proj:
            if not pe.is_dir():
                continue
            with os.scandir(pe.path) as items:
                for it in items:
                    if it.is_file() and it.name.endswith(".jsonl"):
                        if it.stat().st_mtime >= since_mtime:
                            found.append((Path(it.path), False))
                    elif it.is_dir():
                        sub = os.path.join(it.path, "subagents")
                        if os.path.isdir(sub):
                            with os.scandir(sub) as subs:
                                for s in subs:
                                    if s.name.endswith(".jsonl") and s.stat().st_mtime >= since_mtime:
                                        found.append((Path(s.path), True))
    return found


def _cache_path(files_dir: Path, path: Path) -> Path:
    return files_dir / (hashlib.sha1(str(path).lower().encode()).hexdigest()[:20] + ".json")


def load_rollups(projects_dir: Path, reports_dir: Path, first_day: date, last_day: date, *, parser=None,
                 groups: Groups = {}) -> dict:
    """Devuelve {día: rollup} para la ventana y estadísticas de la corrida (ficheros leídos vs de caché)."""
    parser = parser or partial(parse_transcript, groups=groups)
    version = [ROLLUP_VERSION, {k: list(v) for k, v in groups.items()}]  # la clase de cada sesión va en la caché
    files_dir = reports_dir / "files"
    daily_dir = reports_dir / "daily"
    files_dir.mkdir(parents=True, exist_ok=True)
    daily_dir.mkdir(parents=True, exist_ok=True)
    since = datetime.combine(first_day, datetime.min.time()).timestamp()
    cands = candidate_files(projects_dir, since)
    per_day: dict[str, list[dict]] = defaultdict(list)
    stats = {"candidatos": len(cands), "leidos": 0, "de_cache": 0, "bytes_leidos": 0}
    t0 = time.time()
    for path, side in cands:
        st = path.stat()
        cp = _cache_path(files_dir, path)
        cached = None
        if cp.is_file():
            try:
                cached = json.loads(cp.read_text(encoding="utf-8"))
            except ValueError:
                cached = None
        if cached and cached.get("v") == version and cached.get("size") == st.st_size \
                and cached.get("mtime") == st.st_mtime:
            days = cached["days"]
            stats["de_cache"] += 1
        else:
            days = parser(path, sidechain_file=side)
            cp.write_text(json.dumps({"v": version, "size": st.st_size, "mtime": st.st_mtime, "days": days}),
                          encoding="utf-8")
            stats["leidos"] += 1
            stats["bytes_leidos"] += st.st_size
        for day, part in days.items():
            per_day[day].append(part)
    stats["segundos"] = round(time.time() - t0, 1)
    out = {}
    d = first_day
    while d <= last_day:
        key = d.strftime("%Y-%m-%d")
        out[key] = merge_day(per_day.get(key, []))
        (daily_dir / f"{key}.json").write_text(json.dumps({"v": ROLLUP_VERSION, "day": key, **out[key]}),
                                               encoding="utf-8")
        d += timedelta(days=1)
    return {"days": out, "stats": stats}
