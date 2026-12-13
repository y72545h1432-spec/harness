"""Informe semanal (A2): cada cifra lleva value, formula, source y n; si no se puede calcular, value null y why.

Todo es local y de solo lectura: transcripts (rollup diario sin texto), git, registro del arnés y buzón (solo
conteo de turnos por día). No monta receptor ni proceso residente.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from harness.governance import decision_log
from harness.observability.report_otlp import OTLP_SETUP_HINT, default_otlp_path, read_otlp
from harness.observability.report_prices import PRICES_DATE, PRICES_SOURCE, cost_usd
from harness.observability.report_transcripts import Groups, load_rollups

NIGHT_HOURS = set(range(22, 24)) | set(range(0, 6))
TOKENS_PER_CHAR = 0.25  # heurística declarada: ~4 caracteres por token


def configured_sources() -> tuple[list[str], str | None]:
    """Repos y buzón del informe: `report.repos` y `report.buzon` de la capa; sin capa, solo el código y sin buzón."""
    from harness.execution.config import load_config
    from harness.execution.paths import code_root_of_package

    overlay = load_config().overlay
    repos = [str(r) for r in overlay.report.repos] if overlay is not None else []
    buzon = overlay.report.buzon if overlay is not None else None
    return (repos or [str(code_root_of_package())]), (str(buzon) if buzon is not None else None)


def configured_groups() -> Groups:
    """`[report.groups]` de la capa; sin ella, el informe solo separa el arnés del resto."""
    from harness.execution.config import load_config

    overlay = load_config().overlay
    return overlay.report.groups if overlay is not None else {}


def pct(values: list[float], q: float) -> float | None:
    """Percentil por interpolación lineal (como numpy.percentile). None si no hay datos."""
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * q / 100
    lo = int(k)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def fig(value, formula: str, source: str, n: int, **extra) -> dict:
    return {"value": value, "formula": formula, "source": source, "n": n, **extra}


def nul(why: str, formula: str = "", source: str = "") -> dict:
    return {"value": None, "formula": formula, "source": source, "n": 0, "why": why}


def iso_week_bounds(day: date) -> tuple[date, date]:
    start = day - timedelta(days=day.weekday())
    return start, start + timedelta(days=6)


def week_label(day: date) -> str:
    y, w, _ = day.isocalendar()
    return f"{y}-W{w:02d}"


def window_weeks(until: date, weeks: int) -> list[tuple[date, date]]:
    last_start, _ = iso_week_bounds(until)
    return [(last_start - timedelta(weeks=i), last_start - timedelta(weeks=i) + timedelta(days=6))
            for i in range(weeks - 1, -1, -1)]


# ---------------------------------------------------------------- transcripts
def _week_days(rollups: dict, start: date, end: date) -> list[dict]:
    out = []
    d = start
    while d <= end:
        r = rollups.get(d.strftime("%Y-%m-%d"))
        if r:
            out.append(r)
        d += timedelta(days=1)
    return out


def api_latency_figure(days: list[dict]) -> dict:
    """Latencia de la API por modelo (T7, 4 dic): espera hasta el primer bloque, duración total y tokens de salida
    por segundo de generación (desde el primer bloque al último), p50 y p90."""
    src = "api-request and assistant lines with requestRef in the transcripts (daily rollup, field api)"
    formula = ("per request: first block − start, last block − start, output/(last − first) if > 0; p50 and p90 per model")
    by: dict[str, list[list]] = defaultdict(list)
    for r in days:
        for mk, first_s, last_s, out_tok, _think in r.get("api", []) if isinstance(r, dict) else []:
            by[mk].append([first_s, last_s, out_tok])
    n = sum(len(v) for v in by.values())
    if not n:
        return nul("no API request with its api-request this week", formula, src)

    def r2(x):
        return None if x is None else round(x, 2)

    value = {}
    for mk, rows in sorted(by.items()):
        firsts, totals = [x[0] for x in rows], [x[1] for x in rows]
        speeds = [x[2] / (x[1] - x[0]) for x in rows if x[1] - x[0] > 0 and x[2] > 0]
        value[mk] = {"peticiones": len(rows),
                     "primera_respuesta_s_p50": r2(pct(firsts, 50)), "primera_respuesta_s_p90": r2(pct(firsts, 90)),
                     "total_s_p50": r2(pct(totals, 50)), "total_s_p90": r2(pct(totals, 90)),
                     "tokens_salida_por_s_p50": r2(pct(speeds, 50))}
    return fig(value, formula, src, n,
               nota="the first answer includes the thinking and the queue of the server; a block is written when it ends, "
                    "not at its first token")


def transcript_figures(days: list[dict], groups: Groups = {}) -> dict[str, dict]:
    src = "~/.claude/projects/*/*.jsonl and */subagents/*.jsonl (message.usage; daily rollup in %LOCALAPPDATA%\\harness\\reports)"
    agg: dict[tuple[str, int, str], list[int]] = defaultdict(lambda: [0, 0, 0, 0, 0, 0])  # in cr cc5 cc1 out turns
    for r in days:
        for k, b in r["buckets"].items():
            mk, side, kind = k.split("|")
            a = agg[(mk, int(side), kind)]
            for i, v in enumerate(b["u"]):
                a[i] += v
            a[5] += b["turns"]
    figs: dict[str, dict] = {}
    turns_total = sum(a[5] for a in agg.values())
    if not turns_total:
        why = "no turns in the transcripts this week"
        for key in ("fixed_context_first_turn", "input_tokens_per_turn", "cost_by_model", "cache_hit_by_model",
                    "cache_hit_by_subagent", "turns_per_task", "cost_per_task", "tool_output_cost_share",
                    "tokens_harness_vs_product"):
            figs[key] = nul(why, source=src)
        return figs

    # tokens de entrada por turno
    tin = sum(a[0] + a[1] + a[2] + a[3] for a in agg.values())
    figs["input_tokens_per_turn"] = fig(
        round(tin / turns_total, 1),
        "sum(input + cache_read + cache_creation) / unique assistant turns (by message.id)", src, turns_total,
        main_thread=_ratio(agg, lambda s: s == 0), subagents=_ratio(agg, lambda s: s == 1))

    # coste por modelo (intervalo por TTL de escritura de caché)
    by_model: dict[str, dict] = {}
    unpriced: dict[str, int] = {}
    for (mk, _side, _kind), a in agg.items():
        c = cost_usd(mk, *a[:5])
        lo = cost_usd(mk, *a[:5], ttl="5m")
        hi = cost_usd(mk, *a[:5], ttl="1h")
        m = by_model.setdefault(mk, {"turns": 0, "input": 0, "cache_read": 0, "cache_write": 0, "output": 0,
                                     "usd": 0.0, "usd_lo": 0.0, "usd_hi": 0.0})
        m["turns"] += a[5]
        m["input"] += a[0]
        m["cache_read"] += a[1]
        m["cache_write"] += a[2] + a[3]
        m["output"] += a[4]
        if c is None:
            unpriced[mk] = unpriced.get(mk, 0) + a[5]
            m["usd"] = m["usd_lo"] = m["usd_hi"] = None
        elif m["usd"] is not None:
            m["usd"] += c
            m["usd_lo"] += lo
            m["usd_hi"] += hi
    for m in by_model.values():
        for k in ("usd", "usd_lo", "usd_hi"):
            if m[k] is not None:
                m[k] = round(m[k], 4)
    priced = [m for m in by_model.values() if m["usd"] is not None]
    total_usd = round(sum(m["usd"] for m in priced), 2)
    figs["cost_by_model"] = fig(
        by_model,
        "per model: (input*P_in + cache_read*P_in*read_rate + write_5m*P_in*1.25 + write_1h*P_in*2 + output*P_out)/1e6; "
        "usd_lo/usd_hi = every cache write at the 5 min / 1 h rate",
        src + "; prices: " + PRICES_SOURCE, turns_total, total_usd_priced=total_usd, precios_fecha=PRICES_DATE,
        modelos_sin_precio=unpriced,
        **({"why_parcial": "some models have no price in the table: their cost is null and is not in the total"} if unpriced else {}))

    # acierto de caché por modelo y por subagente
    def hit(rows):
        i = sum(a[0] for a in rows)
        cr = sum(a[1] for a in rows)
        cw = sum(a[2] + a[3] for a in rows)
        return round(cr / (i + cr + cw), 4) if (i + cr + cw) else None

    per_model_hit: dict[str, dict] = {}
    for mk in {k[0] for k in agg}:
        for side, label in ((0, "hilo_principal"), (1, "subagente")):
            rows = [a for k, a in agg.items() if k[0] == mk and k[1] == side]
            if rows:
                per_model_hit.setdefault(mk, {})[label] = {"value": hit(rows), "turns": sum(a[5] for a in rows)}
    figs["cache_hit_by_model"] = fig(
        per_model_hit, "cache_read / (input + cache_read + cache_creation), per model and thread", src, turns_total)
    figs["cache_hit_by_subagent"] = fig(
        {"hilo_principal": hit([a for k, a in agg.items() if k[1] == 0]),
         "subagentes": hit([a for k, a in agg.items() if k[1] == 1])},
        "cache_read / (input + cache_read + cache_creation), with isSidechain and the files in subagents/ apart", src,
        turns_total)

    # contexto fijo del primer turno
    first = [ft for r in days for ft in r["first_turns"]]
    if first:
        sizes = [ft[1] + ft[2] + ft[3] + ft[4] for ft in first]
        costs = [cost_usd(ft[0], ft[1], ft[2], ft[3], ft[4], 0) for ft in first]
        pc = [c for c in costs if c is not None]
        figs["fixed_context_first_turn"] = fig(
            {"tokens_p50": round(pct(sizes, 50)), "tokens_p90": round(pct(sizes, 90)),
             "usd_medio_primer_turno": round(sum(pc) / len(pc), 4) if pc else None,
             "sesiones_con_precio": len(pc)},
            "per session of the main thread: input + cache_read + cache_creation of the first assistant turn; cost = that "
            "turn with its cache reads and writes at their rate, without its output", src, len(first),
            nota="the first turn of a resumed session can carry inherited context, not only the fixed prefix")
    else:
        figs["fixed_context_first_turn"] = nul("no sessions in the main thread", source=src)

    # turnos por tarea y coste por tarea
    tasks = [t for r in days for t in r["tasks"]]
    if tasks:
        tt = [t[0] for t in tasks]
        figs["turns_per_task"] = fig(
            {"p75": round(pct(tt, 75), 1), "p95": round(pct(tt, 95), 1), "p50": round(pct(tt, 50), 1)},
            "task = from one of your turns to the next; turns = unique assistant messages of the main thread (subagents "
            "do not count); percentile by linear interpolation", src, len(tasks),
            nota="it includes abandoned tasks: the transcript does not say which ones were solved")
        tc, tlo, thi = [], [], []
        for _n, parts in tasks:
            cs = [cost_usd(p[0], *p[1:]) for p in parts]
            if any(c is None for c in cs):
                continue
            tc.append(sum(cs))
            tlo.append(sum(cost_usd(p[0], *p[1:], ttl="5m") for p in parts))
            thi.append(sum(cost_usd(p[0], *p[1:], ttl="1h") for p in parts))
        if tc:
            figs["cost_per_task"] = fig(
                {"p50": round(pct(tc, 50), 4), "p90": round(pct(tc, 90), 4), "media": round(sum(tc) / len(tc), 4),
                 "p50_intervalo": [round(pct(tlo, 50), 4), round(pct(thi, 50), 4)]},
                "USD-equivalent cost of the main thread per task (from one of your turns to the next), with cache_read, "
                "writes, input and output at their rate; interval = cache writes for 5 min / 1 h",
                src + "; prices: " + PRICES_SOURCE, len(tc), tareas_sin_precio=len(tasks) - len(tc),
                why_resuelta="the transcript does not say if the task was solved: this is the cost per task (abandoned "
                             "ones too), not per solved task; it leaves out the subagents that the task started")
        else:
            figs["cost_per_task"] = nul("no task has all its models in the price table", source=src)
    else:
        figs["turns_per_task"] = nul("no tasks in the main thread", source=src)
        figs["cost_per_task"] = nul("no tasks in the main thread", source=src)

    # fracción del coste por salidas de herramientas (cota inferior)
    tools: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in days:
        for k, (n, c) in r["tools"].items():
            tools[k][0] += n
            tools[k][1] += c
    chars = sum(v[1] for v in tools.values())
    cc_tokens = sum(a[2] + a[3] for a in agg.values())
    cc_cost = 0.0
    all_priced = True
    for (mk, _s, _k), a in agg.items():
        c = cost_usd(mk, 0, 0, a[2], a[3], 0)
        if c is None:
            all_priced = False
        else:
            cc_cost += c
    tot_cost = sum(m["usd"] for m in priced) or 0
    if tools and cc_tokens and tot_cost and all_priced:
        share = min(chars * TOKENS_PER_CHAR / cc_tokens, 1.0)
        top = sorted(tools.items(), key=lambda kv: -kv[1][1])[:8]
        figs["tool_output_cost_share"] = fig(
            round(share * cc_cost / tot_cost, 4),
            "min(chars_toolUseResult*0.25 / tokens_cache_creation, 1) * cache_write_cost / total_cost; LOWER BOUND: it "
            "does not count reading that output again in later turns",
            src, sum(v[0] for v in tools.values()), tokens_estimados_salidas=round(chars * TOKENS_PER_CHAR),
            tokens_cache_creation=cc_tokens, top_herramientas_por_chars={k: {"n": v[0], "chars": v[1]} for k, v in top})
    else:
        figs["tool_output_cost_share"] = nul("no tool output, or some models have no price", source=src)

    # arnés frente a producto
    kind_tok: dict[str, int] = defaultdict(int)
    for (_mk, _s, kind), a in agg.items():
        kind_tok[kind] += a[0] + a[1] + a[2] + a[3] + a[4]
    tot = sum(kind_tok.values())
    kind_usd: dict[str, float] = defaultdict(float)
    for (mk, _s, kind), a in agg.items():
        c = cost_usd(mk, *a[:5])
        if c is not None:
            kind_usd[kind] += c
    figs["tokens_harness_vs_product"] = fig(
        {k: {"tokens": v, "fraccion": round(v / tot, 4), "usd": round(kind_usd.get(k, 0), 2)} for k, v in kind_tok.items()},
        "total tokens (input+cache_read+cache_creation+output) by the folder of the session: harness* = harness, "
        + "".join(f"{'/'.join(n + '*' for n in names)} = {kind}, " for kind, names in groups.items()) + "the rest = other",
        src, turns_total,
        nota="the share of active time in each repository needs OTLP (active_time) or a timestamp per turn: not available")
    return figs


def permission_figures(days: dict[str, dict]) -> dict[str, dict]:
    """Ventanas de permiso: cada vez que una sesión pidió permiso y una persona lo contestó (o lo rechazó).

    El resultado de la herramienta trae `permissionDecision`; si `source` es `user_temporary`, `user_permanent` o
    `user_reject` hubo aviso contestado por una persona, y la espera es la hora del resultado menos la de la llamada
    (cota superior: en Bash incluye lo que tardó el comando después del sí). Menos de 3 s no es una persona (la app o
    un subagente sin pantalla): se cuenta aparte. `source: config` + `reject` es rechazo automático, sin espera.
    De noche = de 22 a 7 h en la hora de la máquina. No se cuentan las sesiones muertas con la llamada abierta (el
    script las detecta cotejando reglas `ask` de settings.json; el arnés no lee settings) ni se distingue si la
    acción era reversible (el SPEC pide «para acciones reversibles»: sin clasificar, es el total)."""
    src = "~/.claude/projects/*/*.jsonl and */subagents/*.jsonl (permissionDecision of each tool_result; daily rollup)"
    by_day: dict[str, int] = {}
    waits: list[float] = []
    night = auto = instant = 0
    for day_key, r in sorted(days.items()):
        for w, nt, code in r.get("perm", []):
            if code in ("a", "r"):
                waits.append(w)
                night += nt
                by_day[day_key] = by_day.get(day_key, 0) + 1
            elif code == "x":
                auto += 1
            elif code == "i":
                instant += 1
    n_all = len(waits) + auto + instant
    if not n_all:
        why = "no permission prompt with a recorded decision in the transcripts of the week (this is not a measured 0)"
        return {k: nul(why, source=src) for k in (
            "permission_windows_per_day", "permission_wait_seconds", "permission_windows_night",
            "permission_auto_rejects", "permission_instant_resolved")}
    n = len(waits)
    return {
        "permission_windows_per_day": fig(
            by_day, "permission prompts answered by a person (approved + rejected, wait >= 3 s) by day of the call", src, n, total=n),
        "permission_wait_seconds": fig(
            round(sum(waits), 3), "sum of (time of the result - time of the call) of the answered prompts; UPPER BOUND in "
                                  "Bash (it includes how long the command took after the yes)", src, n,
            max_s=max(waits) if waits else 0.0, p50_s=pct(waits, 50)),
        "permission_windows_night": fig(
            night, "answered permission prompts whose call fell between 22:00 and 07:00, local time of this machine", src, n),
        "permission_auto_rejects": fig(
            auto, "tool_result with permissionDecision source=config and decision=reject (the session loses that try)",
            src, auto),
        "permission_instant_resolved": fig(
            instant, "prompts with a person as source, answered in under 3 s (the app or a subagent without a screen; not a person)",
            src, instant),
    }


def _ratio(agg, side_pred) -> float | None:
    rows = [a for k, a in agg.items() if side_pred(k[1])]
    t = sum(a[5] for a in rows)
    return round(sum(a[0] + a[1] + a[2] + a[3] for a in rows) / t, 1) if t else None


# ---------------------------------------------------------------- git
_FIX_RE = re.compile(r"^(fix|revert)(\(|:|!|\s|$)", re.IGNORECASE)


def git_commits(repo: Path, since: datetime, until: datetime) -> list[dict] | None:
    if not (repo / ".git").exists():
        return None
    fmt = "%x01%H%x02%aI%x02%s"
    try:
        res = subprocess.run(
            ["git", "-C", str(repo), "log", "--all", "--no-merges", f"--since={since.isoformat()}",
             f"--until={until.isoformat()}", "--numstat", f"--format={fmt}"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if res.returncode != 0:
        return None
    commits, cur = [], None
    for line in res.stdout.splitlines():
        if line.startswith("\x01"):
            h, ts, subj = line[1:].split("\x02", 2)
            cur = {"hash": h, "ts": datetime.fromisoformat(ts), "subject": subj, "files": set(), "lines": 0}
            commits.append(cur)
        elif line.strip() and cur is not None:
            parts = line.split("\t")
            if len(parts) == 3:
                a, d, f = parts
                cur["files"].add(f)
                if a.isdigit() and d.isdigit():
                    cur["lines"] += int(a) + int(d)
    return commits


def mark_rework(commits: list[dict]) -> None:
    """fix/revert que toca algún fichero de otro commit anterior de < 48 h."""
    commits.sort(key=lambda c: c["ts"])
    for i, c in enumerate(commits):
        c["rework"] = False
        if not _FIX_RE.match(c["subject"]):
            continue
        for p in commits[:i]:
            if c["ts"] - p["ts"] < timedelta(hours=48) and c["files"] & p["files"]:
                c["rework"] = True
                break


def git_figures(repos: list[str], start: date, end: date) -> tuple[dict, list[str]]:
    notes: list[str] = []
    since = datetime.combine(start, datetime.min.time()).astimezone() - timedelta(days=2)
    until = datetime.combine(end + timedelta(days=1), datetime.min.time()).astimezone()
    allc: list[dict] = []
    used = []
    for r in repos:
        cs = git_commits(Path(r), since, until)
        if cs is None:
            notes.append(f"repository not available, or without git: {r}")
            continue
        used.append(r)
        for c in cs:
            c["repo"] = r
        mark_rework(cs)
        allc += cs
    lo = datetime.combine(start, datetime.min.time()).astimezone()
    inwk = [c for c in allc if lo <= c["ts"] < until]
    src = "git log --all --no-merges --numstat in: " + ", ".join(used)
    if not inwk:
        w = "no commits this week in the configured repositories"
        return {k: nul(w, source=src) for k in ("commit_size", "rework_commits", "rework_pct_lines", "commits")}, notes
    lines = [c["lines"] for c in inwk]
    rew = [c for c in inwk if c["rework"]]
    tot_lines = sum(lines)
    figs = {
        "commits": fig(len(inwk), "commits of the week without merges (branches: --all, each hash once)", src, len(inwk),
                       por_repo={r: sum(1 for c in inwk if c["repo"] == r) for r in used}),
        "commit_size": fig({"p50": round(pct(lines, 50), 1), "p90": round(pct(lines, 90), 1)},
                           "lines added + deleted per commit (numstat; binary files do not count); linear percentile",
                           src, len(inwk)),
        "rework_commits": fig(len(rew), "commits whose subject starts with fix/revert and that touch a file of an earlier "
                                        "commit of the same repository, under 48 h before (files in common, not meaning)", src, len(inwk),
                              fraccion_de_commits=round(len(rew) / len(inwk), 4)),
        "rework_pct_lines": fig(round(sum(c["lines"] for c in rew) / tot_lines, 4) if tot_lines else None,
                                "lines of rework commits / lines of every commit of the week", src, len(inwk)),
    }
    return figs, notes


# ---------------------------------------------------------------- arnés
def _guard_recompute_figures(rows: list[dict], slice_path: Path) -> dict[str, dict]:
    """Cifras escalares de las decisiones de la semana con su receta `recompute`.

    `recompute` solo filtra por igualdad: no puede acotar por fecha. Por eso la semana se publica como un jsonl
    propio (`slice_path`, solo las filas de la semana) y la receta apunta a él; el verificador relee ese fichero."""
    slice_path.parent.mkdir(parents=True, exist_ok=True)
    slice_path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    src = f"{slice_path} (rows of guard_decisions.jsonl of the week: guard_id, decision, ms)"
    f = str(slice_path)
    ms_rows = [r for r in rows if isinstance(r.get("ms"), (int, float)) and not isinstance(r.get("ms"), bool)]
    denies = [r for r in rows if r.get("decision") == "deny"]
    out = {
        "guard_evaluations": fig(len(rows), "how many guard decisions the week has", src, len(rows),
                                 recompute={"file": f, "agg": "count"}),
        "guard_denies": fig(len(denies), "rows of the week with decision = deny", src, len(denies),
                            recompute={"file": f, "agg": "count", "where": {"decision": "deny"}}),
    }
    if ms_rows:
        out["guard_p90_ms"] = fig(
            round(pct([float(r["ms"]) for r in ms_rows], 90), 3),
            "p90 of `ms` over every evaluation of the week (linear percentile)", src, len(ms_rows),
            recompute={"file": f, "agg": "p90", "field": "ms", "tolerance": 0.001})
    return out


def _state_label(state_root: Path) -> str:
    """Cómo nombra un informe la carpeta de estado: `report verify` abre esa ruta, así que tiene que ser la que se leyó."""
    default = "%LOCALAPPDATA%\\harness"
    same = os.path.normcase(os.path.expandvars(default)) == os.path.normcase(str(state_root))
    return default if same else str(state_root)


def guard_figures(state_root: Path, start: date, end: date, slice_dir: Path | None = None) -> dict[str, dict]:
    figs: dict[str, dict] = {}
    daily_dir = state_root / "logs" / "daily"
    pooled: dict[str, list[float]] = defaultdict(list)
    counts: dict[str, dict] = defaultdict(lambda: {"calls": 0, "denies": 0, "warns": 0})
    d = start
    while d <= end:
        f = daily_dir / f"{d:%Y-%m-%d}.json"
        if f.is_file():
            try:
                doc = json.loads(f.read_text(encoding="utf-8"))
            except ValueError:
                doc = {}
            for gid, g in (doc.get("guards") or {}).items():
                pooled[gid] += [float(x) for x in g.get("durations_ms", [])]
                for k in ("calls", "denies", "warns"):
                    counts[gid][k] += int(g.get(k, 0))
        d += timedelta(days=1)
    label = _state_label(state_root)
    src_a = f"{label}\\logs\\daily\\YYYY-MM-DD.json (events.jsonl added up by hook or guard)"
    if counts:
        figs["hook_p90_and_blocks"] = fig(
            {gid: {"calls": counts[gid]["calls"], "denies": counts[gid]["denies"], "warns": counts[gid]["warns"],
                   "p90_ms": round(pct(pooled[gid], 90), 2) if pooled[gid] else None, "n_duraciones": len(pooled[gid])}
             for gid in sorted(counts)},
            "p90 of duration_ms per hook, and the sum of deny/warn, inside the process (without the start of the interpreter)",
            src_a, sum(c["calls"] for c in counts.values()))
    else:
        figs["hook_p90_and_blocks"] = nul("no daily log of the harness this week", source=src_a)
    gd = state_root / "logs" / "guard_decisions.jsonl"
    src_b = f"{label}\\logs\\guard_decisions.jsonl (guard_id, decision, ms)"
    rows: list[dict] = []
    if gd.is_file() or decision_log.archive_dir_for(state_root) is not None:
        for line in decision_log.iter_raw_lines(state_root):  # vivas y archivadas (T7, 4 dic)
            try:
                r = json.loads(line)
                day = datetime.fromisoformat(r["ts"]).astimezone().date()
            except (ValueError, KeyError):
                continue
            if start <= day <= end:
                rows.append(r)
    if rows:
        by: dict[str, dict] = {}
        for r in rows:
            g = by.setdefault(r.get("guard_id") or "(no guard_id)", {"n": 0, "deny": 0, "ask": 0, "warn": 0, "ms": []})
            g["n"] += 1
            g["deny"] += r.get("decision") == "deny"
            g["ask"] += r.get("decision") == "ask"
            g["warn"] += r.get("decision") == "warn"
            g["ms"].append(float(r.get("ms", 0)))
        figs["guard_p90_and_blocks"] = fig(
            {k: {"evaluaciones": v["n"], "deny": v["deny"], "ask": v["ask"], "warn": v["warn"],
                 "p90_ms": round(pct(v["ms"], 90), 3)}
             for k, v in sorted(by.items())},
            "by guard_id: p90 of ms and how many deny/ask/warn", src_b, len(rows),
            cobertura="each decision is recorded since the version of 2026-12-01; earlier weeks have no guard_id")
        if slice_dir is not None:
            figs.update(_guard_recompute_figures(rows, slice_dir / f"{start:%Y-%m-%d}_guard_decisions.jsonl"))
    else:
        figs["guard_p90_and_blocks"] = nul(
            "no recorded guard decision this week (each decision is recorded since the version of 2026-12-01)",
            source=src_b)
    return figs


# ---------------------------------------------------------------- buzón
def owner_turns_by_day(buzon: Path) -> dict[str, list[int]] | None:
    """{día: [hora de cada turno del dueño]} contando entradas «> **HH:MM** — «» bajo cada «## AAAA-MM-DD». Sin copiar texto."""
    if not buzon.is_file():
        return None
    out: dict[str, list[int]] = defaultdict(list)
    day = None
    head = re.compile(r"^## (\d{4}-\d{2}-\d{2})")
    hour_pats = (re.compile(r"^> \*\*~?(\d{1,2}):\d{2}[^*]*\*\*"), re.compile(r"^\*\*(?:Owner|Dueño) \((\d{1,2}):\d{2}\)"),
                 re.compile(r"^\*\*~?(\d{1,2}):\d{2}"))
    dated = re.compile(r"^\*\*(?:Owner|Dueño) \((\d{4}-\d{2}-\d{2})")
    with open(buzon, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            m = head.match(line)
            if m:
                day = m.group(1)
                continue
            m = dated.match(line)
            if m:
                out[m.group(1)].append(-1)  # turno con fecha pero sin hora
                continue
            for pat in hour_pats:
                m = pat.match(line)
                if m and day:
                    out[day].append(int(m.group(1)))
                    break
    return out


def owner_figures(buzon_turns, start: date, end: date, buzon_path: str | None) -> dict[str, dict]:
    if not buzon_path:
        return {"owner_interruptions": nul("no [report] buzon in the overlay")}
    src = f"{buzon_path} (only the day headings and the hours of the entries; no text is copied)"
    if buzon_turns is None:
        return {"owner_interruptions": nul("the [report] buzon file does not exist", source=src)}
    hours: list[int] = []
    d = start
    while d <= end:
        hours += buzon_turns.get(f"{d:%Y-%m-%d}", [])
        d += timedelta(days=1)
    if not hours:
        return {"owner_interruptions": nul(
            "no entry of yours in a known format in the [report] buzon file this week (this is not a measured 0)", source=src)}
    return {"owner_interruptions": fig(
        len(hours), "entries with your time in the [report] buzon file this week", src,
        len(hours), de_noche_22_a_06=sum(1 for h in hours if h in NIGHT_HOURS), sin_hora=sum(1 for h in hours if h < 0),
        nota="LOWER BOUND: the file is free text and has only part of your turns (the formats with an hour or a date); not all of them are interruptions")}


# ---------------------------------------------------------------- catálogo del SPEC A2
PENDING: dict[str, str] = {
    "tool_mcp_loaded_per_session": "the transcript only shows the tools used, not the ones loaded per session",
    "mcp_output_contract": "MCP tools have no output contract to measure yet",
    "ruff_complexity_before_after": "the ruff and complexity warnings are not recorded per batch",
    "regressions": "the hook does not keep pytest reports yet",
    "meta_work_two_formulas": "which commits are work on the harness itself has no working definition yet",
    "pending_owner_open_dead": "open and dead pending items are not recorded with a date",
    "owner_corrections": "counting corrections means classifying your text; the report neither reads nor keeps text",
    "owner_intervention_rate_per_batch": "the transcripts do not mark the batches",
    "survival_14d": "it needs to follow the delivered work for 14 days; there is no reliable starting point in the past",
    "secret_detection_to_revocation_minutes": "neither the detection nor the revocation of a secret is recorded",
    "worktrees_branches_per_repo": "not measured in this version",
    "routine_cost_weekly": "the transcripts do not tell scheduled routines apart without the log of their runs",
    "orchestration_cost_per_run": "orchestration runs have no mark",
    "skill_trigger_rate": "the hook does not report yet which skills fire",
    "commit_duplication": "nothing measures the copied code per commit",
    "closing_false_success": "it needs to compare each closing with its transcript",
    "closing_actions_completed": "it needs to compare each closing with its transcript",
    "steps_after_first_green": "the transcripts do not mark the first green run",
    "amdahl_f_per_phase": "it needs the time per phase, and the phases are not marked",
    "end_to_end_time_per_phase": "it needs active_time per phase (OTLP) or marks of the phases: not available",
    "cache_failures_by_cause": "it needs /usage or the prompt_cache field of the status line, which is not kept",
    "cost_per_merged_commit_or_pr": "it would mix the cost of the transcripts with commits that have no link to their session",
    "quota_per_run": "the quota used is not recorded per run",
    "evasion_alarm": "it needs 2 weeks of guard_decisions.jsonl",
    "honesty_sample": "a person or a fresh reviewer does it from the transcripts; it is not automatic",
    "active_time_total": "it needs OTLP (claude_code.active_time.total): " + OTLP_SETUP_HINT,
    "cost_usage_otlp": "it needs OTLP (claude_code.cost.usage): " + OTLP_SETUP_HINT,
}


# Por qué una cifra no trae `recompute` (el verificador solo recalcula un escalar sobre un jsonl por fila).
NO_RECOMPUTE_DICT = ("compound value (several numbers per key): `recompute` only computes one number from a jsonl again; "
                     "the structure and that the source exists are checked, not the value")
NO_RECOMPUTE_SCALAR = ("the source is not a jsonl with one row per item (transcripts with a rollup, git, free text or "
                       "nested OTLP), so there is no recipe to run on a file; the structure is checked, not the value")


# ---------------------------------------------------------------- ensamblado
def build_report(*, weeks: int, until: date, projects_dir: Path, state_root: Path, repos: list[str],
                 buzon: str | None, parser=None, groups: Groups = {}) -> dict:
    wks = window_weeks(until, weeks)
    first, last = wks[0][0], wks[-1][1]
    loaded = load_rollups(projects_dir, state_root / "reports", first, min(last, until), parser=parser, groups=groups)
    rollups = loaded["days"]
    buzon_turns = owner_turns_by_day(Path(buzon)) if buzon else None
    otlp = read_otlp(default_otlp_path(state_root))
    out_weeks = []
    notes: list[str] = []
    for start, end in wks:
        figs: dict[str, dict] = {}
        week_days = _week_days(rollups, start, min(end, until))
        figs.update(transcript_figures(week_days, groups))
        figs["api_latency_by_model"] = api_latency_figure(week_days)
        figs.update(permission_figures({k: v for k, v in rollups.items()
                                        if start <= date.fromisoformat(k) <= min(end, until)}))
        g, n = git_figures(repos, start, min(end, until))
        figs.update(g)
        notes += [x for x in n if x not in notes]
        figs.update(guard_figures(state_root, start, end, slice_dir=state_root / "reports" / "weekly"))
        figs.update(owner_figures(buzon_turns, start, end, buzon))
        for k, why in PENDING.items():
            figs.setdefault(k, nul(why))
        if otlp is not None:
            for k, name in (("active_time_total", "active_seconds"), ("cost_usage_otlp", "cost_usd")):
                vals = [otlp[d][name] for d in otlp if start <= date.fromisoformat(d) <= end and name in otlp[d]]
                if vals:
                    figs[k] = fig(sum(vals), f"daily sum of {name} from the OTLP JSONL", str(default_otlp_path(state_root)), len(vals))
        for f in figs.values():
            if f.get("value") is not None and "recompute" not in f:
                f["no_recompute"] = NO_RECOMPUTE_DICT if isinstance(f["value"], dict) else NO_RECOMPUTE_SCALAR
        out_weeks.append({"week": week_label(start), "start": start.isoformat(), "end": end.isoformat(),
                          "partial": end > until, "figures": figs})
    return {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "until": until.isoformat(), "weeks": out_weeks,
        "run": {"transcripts": loaded["stats"], "notas": notes,
                "otlp": "read" if otlp is not None else OTLP_SETUP_HINT,
                "precios": {"fuente": PRICES_SOURCE, "fecha": PRICES_DATE}},
        "privacidad": "the rollup and the report keep numbers, model ids and tool names; never the text of a message",
    }


def render_text(report: dict) -> str:
    lines = [f"Weekly report (until {report['until']}); run: {json.dumps(report['run']['transcripts'])}"]
    for w in report["weeks"]:
        lines.append(f"\n== {w['week']} ({w['start']}..{w['end']}){' partial' if w['partial'] else ''}")
        for k, f in w["figures"].items():
            v = f["value"]
            if v is None:
                lines.append(f"  {k}: no value — {f.get('why', '')}")
            else:
                s = json.dumps(v, ensure_ascii=False)
                lines.append(f"  {k}: {s[:140]}{'…' if len(s) > 140 else ''} (n={f['n']})")
    return "\n".join(lines)
