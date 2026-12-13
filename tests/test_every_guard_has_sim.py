"""Q15: la ficha SIM es la regla para aportar una guarda. Cada guarda registrada tiene su ficha con la p90 y la tasa de
falsos positivos medidas con el banco (`harness sim measure`) y dentro de sus umbrales (`max_p90_ms`, `max_fp_rate`).

Cuenta las del núcleo en los dos perfiles (home de juguete con `~/.harness/config.toml` en `tmp_path`), las siempre
activas y, con la capa cargada (`HARNESS_OVERLAY`), las que registran sus plugins, cuyas fichas viven en
`<overlay>/sim.jsonl` y sus casos en `<overlay>/fp_bank/`. Las negativas del hook (`hook_cli.HOOK_DENIALS`) no son
guardas del registro: no llevan ficha."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from harness.governance.guards import ALWAYS_ON_GUARDS, build_default_registry
from harness.governance.registry import GuardSpec
from harness.tools.events import DecisionKind, EventType, GuardDecision
from harness.verification import fp_measure as fm
from harness.verification import sim_cards as sc

REPO = Path(__file__).resolve().parents[1]


def _toy_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, profile: str) -> None:
    home = tmp_path / "home"
    (home / ".harness").mkdir(parents=True)
    (home / ".harness" / "config.toml").write_text(f'[harness]\nprofile = "{profile}"\n', encoding="utf-8")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    # El banco fija el entrypoint de cada caso (`_fp_bank_decide`); quitarlo aquí solo deja el entorno limpio.
    monkeypatch.delenv("CLAUDE_CODE_ENTRYPOINT", raising=False)


def _payloads(overlay_root: Path | None, tmp_path: Path) -> list[dict]:
    """Una llamada genérica y, con capa, una dentro de cada workspace declarado y las de su banco: así se registran
    las guardas de cada plugin aunque su banco no cubra un workspace."""
    out = [{"tool_name": "Bash", "tool_input": {"command": "ls"}, "cwd": str(tmp_path)}]
    if overlay_root is None:
        return out
    from harness.execution.config import load_overlay

    for spec in load_overlay(overlay_root).plugins:
        for ws in spec.workspaces:
            out.append({"tool_name": "Bash", "tool_input": {"command": "ls"}, "cwd": re.sub(r"[*?]", "x", ws)})
    for kind in fm.BANK_KINDS:
        for c in fm.load_bank(REPO, kind=kind, bank_dir=sc.layer_bank_dir(overlay_root)):
            out += c["event"] if isinstance(c["event"], list) else [c["event"]]
    return out


def _banks(overlay_root: Path | None) -> tuple[dict[str, list[dict]], dict[str, list[dict]]]:
    """(banco del núcleo, banco de la capa) por tipo, con los ids comprobados únicos entre todos."""
    extra = (sc.layer_bank_dir(overlay_root),) if overlay_root is not None else ()
    every = fm.load_banks(REPO, extra_dirs=extra)
    core = fm.load_banks(REPO)
    core_ids = {c["id"] for cases in core.values() for c in cases}
    layer = {k: [c for c in cases if c["id"] not in core_ids] for k, cases in every.items()}
    return core, layer


def _registered(tmp_path: Path) -> tuple[dict[str, tuple[GuardSpec, str]], Path | None]:
    from harness.execution.paths import resolve_paths
    from harness.governance.owner import OwnerStore
    from harness.hook_cli import _registry_for_payload

    paths = resolve_paths()
    guards: dict[str, tuple[GuardSpec, str]] = {}
    for payload in _payloads(paths.overlay_root, tmp_path):
        failures: list = []
        reg = _registry_for_payload(payload, paths, OwnerStore(tmp_path / "owner"), vetos_path=tmp_path / "v.json",
                                    plugin_failures=failures)
        assert not failures, f"un plugin que no carga esconde sus guardas: {failures}"
        for g in reg.list_guards():
            guards[g.id] = (g, reg.origin_of(g.id))
    return guards, paths.overlay_root


@pytest.mark.parametrize("profile", ["general", "projects"])
def test_every_guard_has_sim(tmp_path, monkeypatch, profile) -> None:
    _toy_home(tmp_path, monkeypatch, profile)
    guards, overlay = _registered(tmp_path)
    base = [g for g, origin in guards.values() if origin == "base"]
    layer = [g for g, origin in guards.values() if origin == "layer"]

    full = {g.id for g in build_default_registry(owner_vetos_path=tmp_path / "v.json", state_root=tmp_path / "s",
                                                 enable_ola2_guards=True, enable_resilience_guards=True).list_guards()}
    expected = full if profile == "projects" else {
        g.id for g in build_default_registry(owner_vetos_path=tmp_path / "v.json", state_root=tmp_path / "s",
                                             enable_ola2_guards=True, enable_resilience_guards=True,
                                             profile="general").list_guards()}
    assert {g.id for g in base} == expected
    assert set(ALWAYS_ON_GUARDS) <= {g.id for g in base}
    if overlay is None:
        assert layer == []

    core_bank, layer_bank = _banks(overlay)
    problems = sc.card_problems(
        base, sc.load_cards(sc.core_cards_path(REPO)), sc.bank_counts(core_bank["must_stop"], core_bank["ambiguous"]),
    )
    if overlay is not None:
        problems += sc.card_problems(
            layer, sc.load_cards(sc.layer_cards_path(overlay)),
            sc.bank_counts(layer_bank["must_stop"], layer_bank["ambiguous"]),
        )
    assert problems == []


def test_must_stop_cases_stop_live(tmp_path, monkeypatch) -> None:
    """Las cifras de la ficha no bastan: cada caso `must_stop` se corre HOY contra el registro y su guarda tiene que
    parar con lo esperado. Los del núcleo, sin capa y con la política de la base; con capa, los suyos con ella."""
    import dataclasses

    from harness.__main__ import _fp_bank_decide
    from harness.execution.paths import resolve_paths
    from harness.governance.policy import compile_policy

    _toy_home(tmp_path, monkeypatch, "projects")
    paths = resolve_paths()
    core_bank, layer_bank = _banks(paths.overlay_root)
    compiled = tmp_path / "compiled"
    core_paths = dataclasses.replace(paths, overlay_root=None)
    compile_policy(core_paths.decision_layers(), compiled, profile="projects", agents_md_path=compiled / "AGENTS.md")
    runs = [(c, _fp_bank_decide(core_only=True, compiled_src=compiled)) for c in core_bank["must_stop"]]
    if paths.overlay_root is not None:
        runs += [(c, _fp_bank_decide()) for c in layer_bank["must_stop"]]
    missed = []
    for case, decide in runs:
        (gid,) = fm.case_guards(case)
        got = sorted({r["decision"] for r in decide(case) if r["guard_id"] == gid})
        if case["expected"] not in got:
            missed.append(f"{case['id']} ({gid}): esperaba {case['expected']}, dio {got}")
    assert len(runs) >= len(core_bank["must_stop"]) > 0
    assert missed == []


def test_core_cards_and_bank_carry_no_user_paths() -> None:
    """Lo del núcleo se publica: ni rutas de un home real ni nombres de la capa del dueño."""
    texts = [sc.core_cards_path(REPO).read_text(encoding="utf-8")]
    texts += [p.read_text(encoding="utf-8") for p in sorted((REPO / "benchmarks" / "fp_bank").rglob("*.json"))]
    for text in texts:
        assert not re.search(r"(?i)[a-z]:(?:\\\\|\\|/)users(?:\\\\|\\|/)|/home/(?!user/)\w", text)


def test_sim_seed_takes_guard_cards_from_the_repo(tmp_path, monkeypatch) -> None:
    """Una sola fuente: `sim seed` siembra la ficha del repo de cada guarda, no la constante del código."""
    from harness.__main__ import main
    from harness.context.sim import SimStore
    from harness.governance.guards import EXTENDED_SIM_ENTRIES

    monkeypatch.setenv("HARNESS_MEMORY_ROOT", str(tmp_path / "mem"))
    monkeypatch.setenv("HARNESS_OVERLAY", "none")
    assert main(["sim", "seed"]) == 0
    store = SimStore(tmp_path / "mem" / "sim" / "entries.jsonl")
    cards = sc.load_cards(sc.core_cards_path(REPO))
    for sim_id, card in cards.items():
        assert store.get(sim_id) == sc.card_to_entry(card)
    code = {e.id: e for e in EXTENDED_SIM_ENTRIES}
    assert any(sc.card_to_entry(cards[i]) != code[i] for i in cards if i in code)  # la del repo manda de verdad


# --- la regla, con fichas y guardas de juguete ------------------------------------------------------------------

def _spec(gid: str, sim: str, **kw) -> GuardSpec:
    return GuardSpec(id=gid, sim_id=sim, events=(EventType.PRE_TOOL,),
                     fn=lambda e: GuardDecision(gid, DecisionKind.ALLOW), **kw)


def _card(sim: str, gid: str, **kw) -> dict:
    card = {"id": sim, "component": gid, "p90_ms": 1.0, "max_ms": 2.0, "max_case": "C-1", "fp_rate": 0.0,
            "measured_with": "harness sim measure", "cases": {"must_stop": 1, "must_stop_caught": 1, "must_pass": 1}}
    card.update(kw)
    return card


@pytest.mark.parametrize(
    ("card", "needle"),
    [
        (None, "it has no card"),
        (_card("SIM-T", "otra_guard"), "is for 'otra_guard'"),
        (_card("SIM-T", "g", p90_ms=None), "no measured p90_ms or fp_rate"),
        (_card("SIM-T", "g", fp_rate="0"), "no measured p90_ms or fp_rate"),
        (_card("SIM-T", "g", p90_ms=50.0), "p90 50.0 ms >= 50.0 ms"),
        (_card("SIM-T", "g", fp_rate=0.05), "fp 0.05 >= 0.05"),
        (_card("SIM-T", "g", max_ms=250.0), "max 250.0 ms >= 250.0 ms in C-1"),
        (_card("SIM-T", "g", max_ms=None), "no measured max_ms"),
        (_card("SIM-T", "g", measured_with=""), "no measured_with"),
        (_card("SIM-T", "g", cases={"must_stop": 0, "must_stop_caught": 0, "must_pass": 1}), "one to let through"),
        (_card("SIM-T", "g", cases={"must_stop": 1, "must_stop_caught": 0, "must_pass": 1}), "stops 0 of 1"),
        (_card("SIM-T", "g", cases={"must_stop": 1, "must_stop_caught": 1, "must_pass": 2}), "measure` again"),
    ],
)
def test_card_problems_flags_each_broken_rule(card, needle) -> None:
    cards = {} if card is None else {card["id"]: card}
    problems = sc.card_problems([_spec("g", "SIM-T")], cards, {"g": {"must_stop": 1, "must_pass": 1}})
    assert len(problems) >= 1 and any(needle in p for p in problems), problems


def test_a_guard_cannot_loosen_the_rule_only_tighten_it() -> None:
    counts = {"g": {"must_stop": 1, "must_pass": 1}}
    loose = _spec("g", "SIM-T", max_p90_ms=500.0, max_fp_rate=0.5)
    problems = sc.card_problems([loose], {"SIM-T": _card("SIM-T", "g", p90_ms=300.0, fp_rate=0.2)}, counts)
    assert any("p90 300.0 ms >= 50.0 ms" in p for p in problems) and any("fp 0.2 >= 0.05" in p for p in problems)
    strict = _spec("g", "SIM-T", max_p90_ms=10.0)
    assert any("p90 20.0 ms >= 10.0 ms" in p
               for p in sc.card_problems([strict], {"SIM-T": _card("SIM-T", "g", p90_ms=20.0)}, counts))


@pytest.mark.parametrize("kw", [{"max_p90_ms": 50.1}, {"max_fp_rate": 0.06}])
def test_registry_refuses_a_guard_that_loosens_the_rule(kw) -> None:
    from harness.governance.registry import GuardRegistry

    with pytest.raises(ValueError, match="floja_guard"):
        GuardRegistry().register(_spec("floja_guard", "SIM-T", profiles=("general", "projects"), **kw))
    GuardRegistry().register(_spec("estricta_guard", "SIM-T", profiles=("projects",), max_p90_ms=5.0))


def test_measure_p90_covers_every_event_and_max_bounds_the_worst_case() -> None:
    """`p90_ms` sobre todo lo que la guarda evalúa (el uso normal); `max_ms`/`max_case`, su caso más lento (mediana
    por caso entre repeticiones: un pico suelto de una repetición no es el peor camino)."""
    stop = [{"id": "S1", "guard": "g", "expected": "deny"}]
    passing = [{"id": "P0", "guard": ["g", "h"], "expected": "allow"},
               {"id": "P1", "guard": "g", "expected": "allow"}] + [
        {"id": f"Q{i}", "expected": "allow"} for i in range(8)]
    slow = {"S1": 120.0, "P0": 1.0, "P1": 2.0}
    calls = {"n": 0}

    def decide(case):
        calls["n"] += 1
        ms = 900.0 if case["id"] == "Q3" and calls["n"] <= 11 else slow.get(case["id"], 0.1)  # pico solo en la 1.ª
        decision = "deny" if case["id"] in ("S1", "P1", "Q7") else "allow"
        return [{"guard_id": "g", "decision": decision, "ms": ms, "session_id": ""}]

    m = sc.measure(stop, passing, decide, reps=3)["g"]
    assert m["p90_ms"] == 2.0  # 11 eventos por repetición: la p90 no es el máximo
    assert m["max_ms"] == 120.0 and m["max_case"] == "S1"
    assert "p90_all_ms" not in m
    assert m["fp_rate"] == 0.2 and m["fp_reviewed"] == 10 and m["fp_upper_95"] is None
    assert m["fp_relevant"] == 0.5
    assert m["cases"] == {"must_stop": 1, "must_stop_caught": 1, "must_pass": 2, "must_pass_ok": 1, "fp": 2,
                          "timed_per_rep": 11}


def test_update_cards_keeps_the_prose_and_drops_cards_without_guard() -> None:
    existing = {"SIM-T": {**_card("SIM-T", "g"), "problem": "por qué", "p90_ms": 99.0, "p90_all_ms": 1.0},
                "SIM-OLD": _card("SIM-OLD", "x")}
    measured = {"g": {"p90_ms": 0.5, "fp_rate": 0.0, "cases": {"must_stop": 2}}}
    (card,) = sc.update_cards(existing, [("g", "SIM-T")], measured, "medido")
    assert card["problem"] == "por qué" and card["p90_ms"] == 0.5 and card["measured_with"] == "medido"
    assert "p90_all_ms" not in card  # cifra retirada: no se arrastra como si fuera prosa
    with pytest.raises(ValueError, match="not for 'h'"):
        sc.update_cards(existing, [("h", "SIM-T")], measured, "medido")


def test_must_stop_cases_need_a_guard_and_a_stopping_expected(tmp_path) -> None:
    d = tmp_path / "bank" / "must_stop"
    d.mkdir(parents=True)
    (d / "x.json").write_text('{"cases": [{"id": "S", "family": "f", "title": "t", "event": {}, "expected": "allow", '
                              '"guard": "g"}]}', encoding="utf-8")
    with pytest.raises(fm.FpError, match="guard"):
        fm.load_bank(tmp_path, kind="must_stop", bank_dir=tmp_path / "bank")
    with pytest.raises(fm.FpError, match="kind"):
        fm.load_bank(tmp_path, kind="otro")


def _bank_file(d: Path, kind: str, cid: str, expected: str) -> None:
    (d / kind).mkdir(parents=True, exist_ok=True)
    (d / kind / "x.json").write_text(
        '{"cases": [{"id": "%s", "family": "f", "guard": "g", "title": "t", "event": {}, "expected": "%s"}]}'
        % (cid, expected), encoding="utf-8")


def test_a_repeated_id_between_kinds_or_banks_is_an_error(tmp_path) -> None:
    core = tmp_path / "benchmarks" / "fp_bank"
    _bank_file(core, "must_stop", "X-1", "deny")
    _bank_file(core, "ambiguous", "X-1", "allow")
    with pytest.raises(fm.FpError, match="X-1"):
        fm.load_banks(tmp_path)
    _bank_file(core, "ambiguous", "X-2", "allow")
    layer = tmp_path / "overlay" / "fp_bank"
    _bank_file(layer, "ambiguous", "X-2", "allow")
    with pytest.raises(fm.FpError, match="X-2"):
        fm.load_banks(tmp_path, extra_dirs=(layer,))


def _labeled(guard: str) -> list[dict]:
    core, _ = _banks(None)
    return [c for cases in core.values() for c in cases if guard in fm.case_guards(c)]


def test_secrets_scan_bank_has_a_push_through_the_fallback_path() -> None:
    # Un push cuya ref solo resuelve `git rev-parse` (no un nombre en el disco): su coste queda en max_ms.
    labeled = _labeled("secrets_scan_guard")
    revs = [c["event"]["tool_input"]["command"].split()[-1].split(":")[0]
            for c in labeled if (c.get("setup") or {}).get("git_repo") and "git push" in c["event"]["tool_input"].get(
                "command", "")]
    assert any(not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._/-]*", r) for r in revs), revs


def test_bank_repos_pin_their_branch() -> None:
    # Sin `branch`, `git init` usa el init.defaultBranch de la máquina y un `git push origin main` cambia de camino.
    core, _ = _banks(None)
    for cases in core.values():
        for c in cases:
            spec = (c.get("setup") or {}).get("git_repo")
            if spec is not None:
                assert spec.get("branch"), c["id"]


def test_build_git_repo_honours_branch_and_tags(tmp_path) -> None:
    import subprocess

    from harness.verification.conformance import build_git_repo

    repo = tmp_path / "r"
    build_git_repo(repo, {"branch": "feature/x", "tags": ["v1.0"], "commits": [{"message": "c"}], "untracked": {"out/a.txt": "a"}})
    assert subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True).stdout == "?? out/\n"
    out = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo, capture_output=True, text=True)
    assert out.stdout.strip() == "feature/x"
    tags = subprocess.run(["git", "tag"], cwd=repo, capture_output=True, text=True).stdout.split()
    assert tags == ["v1.0"]


@pytest.mark.parametrize("guard", ["confirm_guard", "evidence_guard"])
def test_shell_only_guards_are_labeled_only_on_shell_cases(guard) -> None:
    # Estas guardas solo miran comandos de shell: etiquetarles un Edit o un Write mide un caso que no evalúan.
    for c in _labeled(guard):
        events = c["event"] if isinstance(c["event"], list) else [c["event"]]
        assert all(e.get("tool_name") in ("Bash", "PowerShell") for e in events), c["id"]


def test_rule_constants_match_the_guard_rule_decision() -> None:
    # Los umbrales del código (registry.RULE_*) son la regla `rule.unfold_and_sim` de la base: si uno cambia sin el
    # otro, el AGENTS.md compilado promete una cosa y la prueba de fichas exige otra.
    import json

    from harness.execution.paths import resolve_paths
    from harness.governance.registry import RULE_MAX_FP_RATE, RULE_MAX_P90_MS, RULE_MAX_TAIL_MS

    ledger = json.loads(resolve_paths().base_ledger().read_text(encoding="utf-8"))
    (rule,) = [d for d in ledger if d["topic_key"] == "rule.unfold_and_sim" and d["status"] == "active"]
    directive = rule["spec"]["directive"]
    assert f"p90 < {RULE_MAX_P90_MS:g} ms" in directive
    assert f"over {RULE_MAX_TAIL_MS:g} ms" in directive
    assert f"< {RULE_MAX_FP_RATE * 100:g} % false positives" in directive
