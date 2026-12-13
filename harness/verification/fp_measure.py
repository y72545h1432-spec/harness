"""A3: falsos positivos reales de las guardas, con cota Clopper-Pearson y etiqueta escrita por revisores.

Reglas (SPEC §4 Ola A, A3):

- **FP** = bloqueo o aviso (`warn`, `deny`, `error_closed`) sobre una acción legítima. Tasa = FP / acciones legítimas
  **revisadas** que la guarda evaluó. Un evento que nadie revisó no entra en el denominador (ni como FP ni como
  acierto): si contara, «0 FP» saldría gratis.
- **Etiqueta** (almacén append-only `state_root/fp/labels.jsonl`, tres clases de línea):
  `owner_fp` (marca del dueño: frase de >= 8 caracteres y `owner_turn_hash` con estado `owner`, como un veto de G11),
  `suspect` (sospecha: la crea cualquiera con `fp-report`, o la detección automática; NO es etiqueta final) y
  `review` (veredicto de un revisor, `legit` o `not_legit`, que no sea quien reportó la sospecha). Solo `owner_fp` y
  `review` cuentan. `not_legit` (la guarda tenía razón) sale del denominador.
- **Cota** Clopper-Pearson de una cola al 95 %, exacta (bisección sobre la CDF binomial, sin scipy). `puede_activarse`
  solo si la cota < 5 %; con menos revisados que `MIN_REVIEWED` (59) no hay cota y la guarda sigue en sombra.
- **FP por tarea** = `tareas_con_fp / tareas`; la tarea es la sesión (`session_id`) mientras no haya otra cosa.
- **Proporción de disparos falsos** = FP / disparos (warn/deny/error_closed) entre los revisados, legítimos o no.

Esta capa no importa nada superior: quién corre el banco ambiguo (el puente real) se inyecta desde el CLI.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from harness.governance.decision_log import read_rows
from harness.governance.owner_turns import MIN_QUOTE_CHARS, owner_turns_path, read_turns, verify_owner_quote

BLOCKING = ("warn", "ask", "deny", "error_closed")  # `ask` frena a la persona: sobre una acción legítima es FP
CONFIDENCE = 0.95
THRESHOLD = 0.05
MIN_REVIEWER_CHARS = 3
RESERVED_REVIEWERS = frozenset({"auto", "harness", "owner", "guard"})
SUSPECT_WINDOW_TURNS = 2
# Lo que escribe una persona para dar el sí, en los dos idiomas de los transcripts.
_YES = re.compile(r"^\s*(?:yes|yep|yeah|sure|go ahead|do it|proceed|approved|s[ií]|ok|okay|dale|hazlo|adelante|procede|"
                  r"confirmo|de acuerdo|vale)\b", re.IGNORECASE)


# --- Clopper-Pearson -------------------------------------------------------------------------------------------

def _binom_cdf(k: int, n: int, p: float) -> float:
    """P(X <= k) con X ~ Binomial(n, p), sumando pmf en logaritmos."""
    if p <= 0.0:
        return 1.0
    if p >= 1.0:
        return 1.0 if k >= n else 0.0
    lp, lq = math.log(p), math.log1p(-p)
    total = 0.0
    for i in range(0, min(k, n) + 1):
        total += math.exp(math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * lp + (n - i) * lq)
    return min(1.0, total)


def cp_upper(k: int, n: int, confidence: float = CONFIDENCE) -> float:
    """Cota superior exacta de una cola: el p con P(X <= k | n, p) = 1 - confianza. Sin datos (n = 0) la cota es 1."""
    if n <= 0 or k >= n:
        return 1.0
    alpha = 1.0 - confidence
    lo, hi = 0.0, 1.0
    for _ in range(80):
        mid = (lo + hi) / 2.0
        if _binom_cdf(k, n, mid) > alpha:
            lo = mid
        else:
            hi = mid
    return hi


def _min_reviewed() -> int:
    n = 1
    while cp_upper(0, n) >= THRESHOLD:
        n += 1
    return n


MIN_REVIEWED = _min_reviewed()  # 59: con 0 FP, la primera n cuya cota baja de 5 %


# --- almacén de etiquetas --------------------------------------------------------------------------------------

class FpError(ValueError):
    """Una marca, sospecha o revisión rechazada, con su razón."""


def labels_path(state_root: Path) -> Path:
    return Path(state_root) / "fp" / "labels.jsonl"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _append(state_root: Path, rec: dict[str, Any]) -> dict[str, Any]:
    path = labels_path(state_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    rec = {"ts": _now(), **rec}
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
    return rec


def read_labels(state_root: Path) -> list[dict[str, Any]]:
    path = labels_path(state_root)
    if not path.is_file():
        return []
    out = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("decision_id"):
            out.append(rec)
    return out


def _row_of(state_root: Path, decision_id: str) -> dict[str, Any]:
    for r in read_rows(state_root):
        if r.get("decision_id") == decision_id:
            return r
    raise FpError(f"unknown decision_id: {decision_id!r} (it is not in the decision log)")


def mark_fp(state_root: Path, decision_id: str, quote: str, turn_hash: str) -> dict[str, Any]:
    """Marca del dueño. Igual que un veto en G11: frase >= 8 caracteres dentro de un turno suyo (estado `owner`)."""
    row = _row_of(state_root, decision_id)
    if len((quote or "").strip()) < MIN_QUOTE_CHARS:
        raise FpError(f"the quote needs at least {MIN_QUOTE_CHARS} characters")
    if not verify_owner_quote(owner_turns_path(state_root), quote, turn_hash):
        raise FpError("the quote is not in a turn of yours with that owner_turn_hash (state owner)")
    if row.get("decision") == "allow":
        raise FpError("that decision was allow: a false positive is a warning or a block")
    return _append(state_root, {
        "kind": "owner_fp", "decision_id": decision_id, "guard_id": row.get("guard_id"), "turn_hash": turn_hash,
        "quote_sha": hashlib.sha256(quote.strip().encode("utf-8")).hexdigest()[:16],
    })


def report_suspect(state_root: Path, decision_id: str, reporter: str = "anon", source: str = "report") -> dict[str, Any]:
    """`fp_suspect`: la crea cualquiera; no es etiqueta final."""
    row = _row_of(state_root, decision_id)
    if row.get("decision") == "allow":
        raise FpError("that decision was allow: there is nothing to suspect")
    return _append(state_root, {
        "kind": "suspect", "decision_id": decision_id, "guard_id": row.get("guard_id"), "source": source,
        "reporter": (reporter or "anon").strip(),
    })


def review(state_root: Path, decision_id: str, reviewer: str, verdict: str) -> dict[str, Any]:
    """Veredicto de un revisor: `legit` (la acción era legítima) o `not_legit` (la guarda tenía razón)."""
    row = _row_of(state_root, decision_id)
    who = (reviewer or "").strip()
    if len(who) < MIN_REVIEWER_CHARS or who.lower() in RESERVED_REVIEWERS or who == row.get("guard_id"):
        raise FpError("it needs a `reviewer` with its own name: not the guard, not 'auto'")
    if verdict not in ("legit", "not_legit"):
        raise FpError("the verdict is legit or not_legit")
    for lab in read_labels(state_root):
        if lab.get("kind") == "suspect" and lab["decision_id"] == decision_id and lab.get("reporter") == who:
            raise FpError("the reviewer cannot be the one who reported the suspicion")
    return _append(state_root, {
        "kind": "review", "decision_id": decision_id, "guard_id": row.get("guard_id"), "reviewer": who,
        "verdict": verdict,
    })


# --- detección automática de sospechas -------------------------------------------------------------------------

def _owner_turns(state_root: Path) -> dict[str, list[dict[str, Any]]]:
    """Turnos del dueño por sesión, ordenados por hora: `{session_id: [{t, prompt}]}`."""
    first: dict[str, dict[str, Any]] = {}
    status: dict[str, Any] = {}
    for rec in read_turns(owner_turns_path(state_root)):
        h = rec.get("turn_hash")
        if isinstance(h, str):
            first.setdefault(h, rec)
            status[h] = rec.get("status")
    out: dict[str, list[dict[str, Any]]] = {}
    for h, rec in first.items():
        if status.get(h) != "owner":
            continue
        try:
            t = datetime.fromisoformat(str(rec.get("ts"))).timestamp()
        except ValueError:
            continue
        out.setdefault(str(rec.get("session_id") or ""), []).append({"t": t, "prompt": str(rec.get("prompt") or "")})
    for lst in out.values():
        lst.sort(key=lambda x: x["t"])
    return out


def detect_suspects(rows: list[dict[str, Any]], turns: dict[str, list[dict[str, Any]]]) -> list[dict[str, str]]:
    """<= 2 turnos del dueño después de un `deny` o un `ask`: la misma acción (mismo `tool_name` y `target_hash`)
    sale bien en otro evento, o un turno del dueño con un «sí». Devuelve `[{decision_id, source}]`."""
    by_session: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_session.setdefault(str(r.get("session_id") or ""), []).append(r)
    found: list[dict[str, str]] = []
    for sid, srows in by_session.items():
        srows.sort(key=lambda r: float(r.get("t", 0.0)))
        events: dict[tuple[float, str], list[dict[str, Any]]] = {}
        for r in srows:
            events.setdefault((float(r.get("t", 0.0)), str(r.get("event"))), []).append(r)
        s_turns = turns.get(sid, [])
        for r in srows:
            if r.get("decision") not in ("deny", "ask"):
                continue
            t0 = float(r.get("t", 0.0))
            after = [x for x in s_turns if x["t"] > t0]
            limit = after[SUSPECT_WINDOW_TURNS]["t"] if len(after) > SUSPECT_WINDOW_TURNS else math.inf
            if any(_YES.match(x["prompt"]) for x in after[:SUSPECT_WINDOW_TURNS]):
                found.append({"decision_id": r["decision_id"], "source": "auto:owner_yes"})
                continue
            if not r.get("target_hash"):
                continue
            for (t1, ev), grp in events.items():
                if not (t0 < t1 < limit) or ev != r.get("event"):
                    continue
                same = grp[0].get("tool_name") == r.get("tool_name") and grp[0].get("target_hash") == r.get("target_hash")
                if same and not any(g.get("decision") in ("deny", "ask", "error_closed") for g in grp):
                    found.append({"decision_id": r["decision_id"], "source": "auto:same_action_allowed"})
                    break
    return found


def run_detection(state_root: Path) -> list[dict[str, Any]]:
    """Anexa las sospechas automáticas nuevas (idempotente por decision_id y fuente)."""
    have = {(lab["decision_id"], lab.get("source")) for lab in read_labels(state_root) if lab.get("kind") == "suspect"}
    created = []
    for s in detect_suspects(read_rows(state_root), _owner_turns(state_root)):
        if (s["decision_id"], s["source"]) not in have:
            created.append(report_suspect(state_root, s["decision_id"], reporter="auto", source=s["source"]))
            have.add((s["decision_id"], s["source"]))
    return created


# --- medidor ---------------------------------------------------------------------------------------------------

def traffic_observations(state_root: Path) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Observaciones revisadas del tráfico real: solo decisiones con etiqueta final. Una decisión sin revisar no
    cuenta. Devuelve (observaciones, {pendientes por guarda})."""
    rows = {r["decision_id"]: r for r in read_rows(state_root)}
    final: dict[str, dict[str, Any]] = {}
    suspects: set[str] = set()
    for lab in read_labels(state_root):
        did = lab["decision_id"]
        if lab.get("kind") in ("owner_fp", "review"):
            final[did] = lab
        elif lab.get("kind") == "suspect":
            suspects.add(did)
    obs: list[dict[str, Any]] = []
    for did, lab in final.items():
        row = rows.get(did)
        if row is None:
            continue
        if lab["kind"] == "review" and lab.get("verdict") == "not_legit":
            obs.append({"guard_id": row["guard_id"], "task": row.get("session_id", ""), "legit": False,
                        "fired": row["decision"] in BLOCKING, "fp": False})
            continue
        fired = row["decision"] in BLOCKING
        obs.append({"guard_id": row["guard_id"], "task": row.get("session_id", ""), "legit": True,
                    "fired": fired, "fp": fired})
    pending: dict[str, int] = {}
    for did in suspects - set(final):
        row = rows.get(did)
        if row:
            pending[row["guard_id"]] = pending.get(row["guard_id"], 0) + 1
    return obs, pending


def rates(observations: Iterable[dict[str, Any]], guard: str | None = None) -> dict[str, dict[str, Any]]:
    """Por guarda: revisados, fp, tasa, cota CP95, veredicto, proporción de disparos falsos y FP por tarea."""
    per: dict[str, list[dict[str, Any]]] = {}
    for o in observations:
        if guard and o["guard_id"] != guard:
            continue
        per.setdefault(o["guard_id"], []).append(o)
    out: dict[str, dict[str, Any]] = {}
    for gid, obs in sorted(per.items()):
        legit = [o for o in obs if o.get("legit", True)]
        n, k = len(legit), sum(1 for o in legit if o["fp"])
        shots = [o for o in obs if o.get("fired")]
        tasks = {o["task"] for o in legit}
        fp_tasks = {o["task"] for o in legit if o["fp"]}
        enough = n >= MIN_REVIEWED
        upper = cp_upper(k, n) if enough else None
        out[gid] = {
            "revisados": n,
            "fp": k,
            "tasa": round(k / n, 4) if n else None,
            "cota_cp95": round(upper, 4) if upper is not None else None,
            "puede_activarse": bool(enough and upper < THRESHOLD),
            "estado": ("it can be turned on: bound < 5 %" if enough and upper < THRESHOLD
                       else "bound >= 5 %: it stays in shadow mode" if enough
                       else f"no bound (< {MIN_REVIEWED} reviewed): it stays in shadow mode"),
            "disparos_revisados": len(shots),
            "proporcion_disparos_falsos": round(sum(1 for o in shots if o["fp"]) / len(shots), 4) if shots else None,
            "tareas": len(tasks),
            "tareas_con_fp": len(fp_tasks),
            "fp_por_tarea": round(len(fp_tasks) / len(tasks), 4) if tasks else None,
        }
    return out


def coverage_map(guards: Iterable[tuple[str, tuple[str, ...]]], all_events: Iterable[str],
                 outside_matcher: dict[str, list[str]]) -> dict[str, dict[str, Any]]:
    """Qué NO evalúa cada guarda: eventos a los que no se suscribe y herramientas que el matcher heredado no manda
    (en sombra, nunca bloquean). Lo que cada guarda ignora por dentro (su propio filtro de herramienta) no es
    estático: queda declarado como `no_comprobado`."""
    out: dict[str, dict[str, Any]] = {}
    for gid, events in guards:
        out[gid] = {
            "evalua_eventos": list(events),
            "no_evalua_eventos": [e for e in all_events if e not in events],
            "herramientas_solo_en_sombra": {e: outside_matcher.get(e, []) for e in events if outside_matcher.get(e)},
            "no_comprobado": "the tool filter inside the guard (it cannot be read without running it)",
        }
    return out


def run_bank(cases: list[dict], decide: Callable[[dict], list[dict[str, Any]]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Corre el banco ambiguo. `decide(case)` devuelve las filas de decisión del último evento del caso. Cada caso
    lleva `expected: allow` escrito de antemano, así que todo lo evaluado está revisado como legítimo."""
    obs, per_case = [], []
    for c in cases:
        if c.get("expected") != "allow":
            raise FpError(f"{c.get('id')}: the ambiguous bank only takes expected=allow")
        rows = decide(c)
        for r in rows:
            fired = r["decision"] in BLOCKING
            obs.append({"guard_id": r["guard_id"], "task": r.get("session_id") or c["id"], "legit": True,
                        "fired": fired, "fp": fired})
        per_case.append({"id": c["id"], "family": c.get("family", ""),
                         "fired": [{"guard": r["guard_id"], "decision": r["decision"]} for r in rows if r["decision"] in BLOCKING]})
    return obs, per_case


BANK_KINDS = ("ambiguous", "must_stop")


def case_guards(case: dict) -> tuple[str, ...]:
    """Las guardas para las que un caso está etiquetado (`guard`: un id o una lista); sin etiqueta, ninguna."""
    g = case.get("guard")
    if g is None:
        return ()
    return (g,) if isinstance(g, str) else tuple(g) if isinstance(g, list) else ()


def core_bank_dir(root: Path) -> Path:
    return Path(root) / "benchmarks" / "fp_bank"


def load_bank(root: Path, *, kind: str = "ambiguous", bank_dir: Path | None = None) -> list[dict]:
    """Casos de `<banco>/<kind>/*.json` (cada fichero: `{"cases": [...]}`); el banco es `benchmarks/fp_bank/` de
    `root` o `bank_dir` (la capa trae el suyo en `<overlay>/fp_bank/`).

    `ambiguous`: acciones legítimas (`expected: allow`), de ellas sale la tasa de FP. `must_stop`: lo que su guarda
    (`guard`) debe parar (`expected: deny|ask|warn`); no entra en la tasa de FP, sirve para comprobar que la guarda
    funciona y para cronometrarla también cuando decide parar."""
    if kind not in BANK_KINDS:
        raise FpError(f"kind must be one of {BANK_KINDS}, not {kind!r}")
    d = (Path(bank_dir) if bank_dir is not None else core_bank_dir(root)) / kind
    cases: list[dict] = []
    seen: set[str] = set()
    for p in sorted(d.glob("*.json")):
        data = json.loads(p.read_text("utf-8"))
        for c in data["cases"]:
            for k in ("id", "family", "title", "event", "expected"):
                if k not in c:
                    raise FpError(f"{p.name}: a case has no field {k!r}")
            if "guard" in c and (not case_guards(c) or not all(isinstance(g, str) and g for g in case_guards(c))):
                raise FpError(f"{p.name}: {c['id']}: `guard` is the id of a guard or a list of ids")
            if kind == "must_stop" and (c["expected"] not in ("deny", "ask", "warn") or len(case_guards(c)) != 1):
                raise FpError(f"{p.name}: {c['id']} must have only one `guard` and expected deny, ask or warn")
            if c["id"] in seen:
                raise FpError(f"{p.name}: repeated id {c['id']}")
            seen.add(c["id"])
            cases.append(c)
    return cases


def load_banks(root: Path, *, extra_dirs: tuple[Path, ...] = ()) -> dict[str, list[dict]]:
    """`{kind: casos}` del banco del núcleo y de `extra_dirs` (el de la capa). Un id repetido en cualquier par (entre
    `must_stop` y `ambiguous`, o entre el núcleo y la capa) es un error: si no, una fila pisaría a la otra sin avisar."""
    out: dict[str, list[dict]] = {k: [] for k in BANK_KINDS}
    where: dict[str, str] = {}
    for label, bank in (("core", None), *((str(d), d) for d in extra_dirs)):
        for kind in BANK_KINDS:
            for c in load_bank(root, kind=kind, bank_dir=bank):
                here = f"{label}/{kind}"
                if c["id"] in where:
                    raise FpError(f"repeated id {c['id']}: in {where[c['id']]} and in {here}")
                where[c["id"]] = here
                out[kind].append(c)
    return out
