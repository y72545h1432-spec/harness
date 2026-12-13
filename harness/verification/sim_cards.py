"""Fichas SIM de las guardas en el repo (Q15, Tarea 15): la regla para aportar una guarda.

Cada guarda registrada tiene una línea en `knowledge/guards/sim.jsonl` (las del núcleo) o en `<overlay>/sim.jsonl`
(las que registran los plugins de la capa): los campos de `SimEntry` más `p90_ms`, `fp_rate`, `cases` y
`measured_with`. Las cifras salen del banco (`benchmarks/fp_bank/` o `<overlay>/fp_bank/`), nunca del tráfico del
dueño, para que un runner de CI las pueda reproducir:

- `fp_rate`: `fp_measure.run_bank` sobre todos los eventos `allow` que la guarda evaluó (lo mismo que
  `harness fp-rate --source bank`); es el umbral. Al lado, `fp_upper_95` (cota Clopper-Pearson, `None` con menos de
  59 revisados), `fp_reviewed` y `fp_relevant`, la tasa sobre los casos legítimos etiquetados para esa guarda.
- `p90_ms`: el tiempo de la guarda dentro de `registry.evaluate` (el campo `ms` de cada fila de decisión) sobre todos
  los eventos del banco que evalúa (su tipo de evento y herramienta, casos que paran y ambiguos); con varias
  repeticiones, la mediana de las p90 de cada una. Es el umbral de 50 ms: el uso normal.
- `max_ms` y `max_case`: el caso más lento de la guarda (por caso, la mediana entre repeticiones de su peor fila, para
  que un pico suelto no cuente como camino) y su id. Tope de cola `RULE_MAX_TAIL_MS` (250 ms), que sale de la
  decisión `rule.unfold_and_sim`, como los 50 ms y el 5 %.

Quién decide cada caso (el puente real) se inyecta: esta capa no importa nada superior.
"""

from __future__ import annotations

import json
import statistics
from dataclasses import asdict, fields
from pathlib import Path
from typing import Any, Callable, Iterable

from harness.context.sim import SimEntry
from harness.governance.registry import RULE_MAX_FP_RATE, RULE_MAX_P90_MS, RULE_MAX_TAIL_MS
from harness.verification import fp_measure
from harness.verification.fp_measure import case_guards

CARD_EXTRA = ("p90_ms", "max_ms", "max_case", "fp_rate", "fp_upper_95", "fp_reviewed", "fp_relevant", "cases",
              "measured_with")
# Cifras que la ficha ya no lleva: al remedir se quitan, no se arrastran como si fueran prosa.
_RETIRED_EXTRA = ("p90_all_ms",)
_ENTRY_FIELDS = tuple(f.name for f in fields(SimEntry))


def core_cards_path(code_root: Path) -> Path:
    return Path(code_root) / "knowledge" / "guards" / "sim.jsonl"


def layer_cards_path(overlay_root: Path) -> Path:
    return Path(overlay_root) / "sim.jsonl"


def layer_bank_dir(overlay_root: Path) -> Path:
    return Path(overlay_root) / "fp_bank"


def load_cards(path: Path) -> dict[str, dict[str, Any]]:
    """Fichas por `id` (una línea por guarda; si un id se repite, gana la última). Sin fichero, ninguna."""
    p = Path(path)
    if not p.is_file():
        return {}
    cards: dict[str, dict[str, Any]] = {}
    for n, raw in enumerate(p.read_text(encoding="utf-8").splitlines(), start=1):
        if not raw.strip():
            continue
        card = json.loads(raw)
        if not isinstance(card, dict) or not str(card.get("id") or "").strip():
            raise ValueError(f"{p.name}:{n}: each line is an object with an `id`")
        cards[card["id"]] = card
    return cards


def write_cards(path: Path, cards: Iterable[dict[str, Any]]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(cards, key=lambda c: c["id"])
    p.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in ordered), encoding="utf-8")


def card_to_entry(card: dict[str, Any]) -> SimEntry:
    return SimEntry(**{k: card[k] for k in _ENTRY_FIELDS if k in card})


def p90(values: list[float]) -> float:
    """El valor que deja por debajo al `pct` % de la lista ordenada."""
    ordered = sorted(values)
    return float(ordered[min(len(ordered) - 1, int(0.90 * len(ordered)))])


def measure(
    stop_cases: list[dict],
    pass_cases: list[dict],
    decide: Callable[[dict], list[dict[str, Any]]],
    *,
    reps: int = 1,
) -> dict[str, dict[str, Any]]:
    """Por guarda: `p90_ms` (todo lo que evalúa), `max_ms`/`max_case`, las cifras de falsos positivos y `cases`.
    `decide(case)` devuelve las filas de decisión del caso (una por guarda y evento, con `guard_id`, `decision` y `ms`)."""
    if reps < 1:
        raise ValueError("reps >= 1")
    all_p90s: dict[str, list[float]] = {}
    case_worst: dict[str, dict[str, list[float]]] = {}  # guarda -> caso -> peor fila de cada repetición
    first: dict[str, list[dict[str, Any]]] = {}
    timed: dict[str, int] = {}
    for rep in range(reps):
        every: dict[str, list[float]] = {}
        for c in [*stop_cases, *pass_cases]:
            rows = decide(c)
            if rep == 0:
                first[c["id"]] = rows
            worst: dict[str, float] = {}
            for r in rows:
                ms = float(r.get("ms") or 0.0)
                every.setdefault(r["guard_id"], []).append(ms)
                worst[r["guard_id"]] = max(ms, worst.get(r["guard_id"], 0.0))
            for gid, ms in worst.items():
                case_worst.setdefault(gid, {}).setdefault(c["id"], []).append(ms)
        for gid, values in every.items():
            all_p90s.setdefault(gid, []).append(p90(values))
            timed[gid] = len(values)

    obs, _ = fp_measure.run_bank(pass_cases, lambda c: first[c["id"]])
    fp = fp_measure.rates(obs)

    def fired(gid: str, c: dict) -> list[str]:
        return [r["decision"] for r in first[c["id"]] if r["guard_id"] == gid and r["decision"] in fp_measure.BLOCKING]

    out: dict[str, dict[str, Any]] = {}
    for gid, p90s in all_p90s.items():
        stops = [c for c in stop_cases if gid in case_guards(c)]
        passes = [c for c in pass_cases if gid in case_guards(c)]
        caught = [c for c in stops if c["expected"] in fired(gid, c)]
        pass_ok = [c for c in passes if not fired(gid, c)]
        g_fp = fp.get(gid)
        max_case, max_ms = max(((cid, statistics.median(v)) for cid, v in case_worst[gid].items()),
                               key=lambda kv: kv[1])
        out[gid] = {
            "p90_ms": round(statistics.median(p90s), 4),
            "max_ms": round(max_ms, 4),
            "max_case": max_case,
            "fp_rate": g_fp["tasa"] if g_fp else None,
            "fp_upper_95": g_fp["cota_cp95"] if g_fp else None,
            "fp_reviewed": g_fp["revisados"] if g_fp else 0,
            "fp_relevant": round((len(passes) - len(pass_ok)) / len(passes), 4) if passes else None,
            "cases": {
                "must_stop": len(stops),
                "must_stop_caught": len(caught),
                "must_pass": len(passes),
                "must_pass_ok": len(pass_ok),
                "fp": g_fp["fp"] if g_fp else 0,
                "timed_per_rep": timed.get(gid, 0),
            },
        }
    return out


def update_cards(
    existing: dict[str, dict[str, Any]],
    guards: Iterable[tuple[str, str]],
    measured: dict[str, dict[str, Any]],
    measured_with: str,
    fallback: dict[str, SimEntry] | None = None,
) -> list[dict[str, Any]]:
    """Una ficha por guarda `(guard_id, sim_id)`: la que ya había (o la de `fallback`, o una pendiente) con las cifras
    medidas. Las fichas de ids que ya no registra ninguna guarda se caen: el fichero es una línea por guarda."""
    fallback = fallback or {}
    out: list[dict[str, Any]] = []
    for gid, sim_id in guards:
        if sim_id in existing:
            card = {k: v for k, v in existing[sim_id].items() if k not in CARD_EXTRA + _RETIRED_EXTRA}
        elif sim_id in fallback:
            card = asdict(fallback[sim_id])
        else:
            card = asdict(SimEntry(
                id=sim_id, layer="governance", component=gid, problem="pending: no card written yet",
                change_summary="pending: no card written yet", prediction="p90 < 50 ms and false positives < 5 %",
                observed_outcome="pending: only the numbers of the bank", model_version="", retire_when="",
            ))
        if card.get("component") != gid:
            raise ValueError(f"card {sim_id} is for {card.get('component')!r}, not for {gid!r}")
        m = measured.get(gid) or {}
        card.update({k: m.get(k) for k in CARD_EXTRA if k not in ("cases", "measured_with")})
        card.update({"cases": m.get("cases") or {}, "measured_with": measured_with})
        out.append(card)
    return out


def card_problems(guards: Iterable[Any], cards: dict[str, dict[str, Any]], bank_counts: dict[str, dict[str, int]]
                  ) -> list[str]:
    """Lo que incumple la regla de la ficha SIM, por guarda (`GuardSpec`): sin ficha, sin cifras medidas, por encima
    del umbral (el más estricto entre el de la guarda y la regla del repo: una guarda no la afloja), sin casos que
    paren y que pasen, un caso que debe parar y no paró al medir, o una ficha medida con otros casos de los que hay hoy
    en el banco (`bank_counts[guard] = {must_stop, must_pass}`). Que los `must_stop` paren HOY lo prueba
    `test_must_stop_cases_stop_live`, no la ficha.

    Dos cifras de tiempo, cada una con su papel: `p90_ms` < 50 ms cubre el uso normal (todo lo que la guarda evalúa
    en el banco) y `max_ms` < `RULE_MAX_TAIL_MS` (250 ms) acota su peor camino, para que un camino caro y raro (un
    push que tiene que preguntar a `git rev-parse`) quede visible y con tope en vez de esconderse bajo la p90. Medir
    la p90 solo sobre los casos etiquetados la volvía el máximo con pocos casos (ronda 3 de la Tarea 15B)."""
    problems: list[str] = []
    for g in guards:
        card = cards.get(g.sim_id)
        if card is None:
            problems.append(f"{g.id}: it has no card {g.sim_id}")
            continue
        if card.get("component") != g.id:
            problems.append(f"{g.id}: card {g.sim_id} is for {card.get('component')!r}")
            continue
        p90_ms, fp_rate, cases = card.get("p90_ms"), card.get("fp_rate"), card.get("cases") or {}
        if not isinstance(p90_ms, (int, float)) or not isinstance(fp_rate, (int, float)):
            problems.append(f"{g.id}: the card has no measured p90_ms or fp_rate ({p90_ms!r}, {fp_rate!r})")
            continue
        max_p90, max_fp = min(g.max_p90_ms, RULE_MAX_P90_MS), min(g.max_fp_rate, RULE_MAX_FP_RATE)
        if not p90_ms < max_p90:
            problems.append(f"{g.id}: p90 {p90_ms} ms >= {max_p90} ms")
        max_ms = card.get("max_ms")
        if not isinstance(max_ms, (int, float)):
            problems.append(f"{g.id}: the card has no measured max_ms ({max_ms!r})")
        elif not max_ms < RULE_MAX_TAIL_MS:
            problems.append(f"{g.id}: max {max_ms} ms >= {RULE_MAX_TAIL_MS} ms in {card.get('max_case')}")
        if not fp_rate < max_fp:
            problems.append(f"{g.id}: fp {fp_rate} >= {max_fp}")
        if not str(card.get("measured_with") or "").strip():
            problems.append(f"{g.id}: the card has no measured_with")
        if cases.get("must_stop", 0) < 1 or cases.get("must_pass", 0) < 1:
            problems.append(f"{g.id}: it needs at least one case to stop and one to let through ({cases})")
        if cases.get("must_stop_caught") != cases.get("must_stop"):
            problems.append(f"{g.id}: it stops {cases.get('must_stop_caught')} of {cases.get('must_stop')} must_stop cases")
        now = bank_counts.get(g.id, {"must_stop": 0, "must_pass": 0})
        if (cases.get("must_stop"), cases.get("must_pass")) != (now["must_stop"], now["must_pass"]):
            problems.append(f"{g.id}: the card was measured with {cases.get('must_stop')}/{cases.get('must_pass')} cases "
                            f"and the bank has {now['must_stop']}/{now['must_pass']}: run `harness sim measure` again")
    return problems


def bank_counts(stop_cases: list[dict], pass_cases: list[dict]) -> dict[str, dict[str, int]]:
    """Casos con `guard` por guarda: `{guard: {must_stop, must_pass}}`."""
    out: dict[str, dict[str, int]] = {}
    for kind, cases in (("must_stop", stop_cases), ("must_pass", pass_cases)):
        for c in cases:
            for gid in case_guards(c):
                out.setdefault(gid, {"must_stop": 0, "must_pass": 0})[kind] += 1
    return out
