"""CLI unificado de Harness v2 (`py -X utf8 -m harness ...`)."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict
from pathlib import Path

from harness.context.continuity import SessionContinuityStore
from harness.context.dream import DreamStagingStore, validate_proposal
from harness.context.memory import MemoryStore
from harness.context.memory_migrate import migrate_memory_dirs
from harness.context.sim import SimStore
from harness.context.master_watch import MASTER_WATCH_SIM_ENTRIES
from harness.context.tablero_brief import TABLERO_SIM_ENTRIES
from harness.execution.checkpoint import CheckpointStore, resolve_project_branch
from harness.execution.config import VALID_PROFILES
from harness.execution.paths import HarnessPaths, core_drivers_dir, resolve_paths
from harness.governance.bridge import MEMORY_AUTO_RECALL, handle_runtime_event, resolve_event_template
from harness.governance.guards import (
    ALL_SIM_ENTRIES,
    EXTENDED_SIM_ENTRIES,
    build_default_registry,
)
from harness.governance import decision_log
from harness.governance.owner import OwnerStore, VetoReminder, owner_vetos_path
from harness.verification.sim_owner_turns import (
    OWNER_TURN_SIM_ENTRIES, outcome_text, recent_transcripts, replay as replay_owner_turns, sim_entry_with_outcome,
)
from harness.governance.prepush import PREPUSH_SIM_ENTRIES
from harness.governance.refs_watch import REFS_WATCH_SIM_ENTRIES, RefsWatcher
from harness.governance.owner_turns import capture_turn, owner_turns_path, reconcile_session, verify_owner_quote
from harness.governance.policy import (
    VALID_DOMAINS,
    LayeredDecisionStore,
    compile_policy,
    sweep_ghosts,
    verify_policy,
)
from harness.hook_cli import (  # noqa: F401  (el camino del hook vive en hook_cli; aqui se reexporta)
    _cmd_hook,
    _cmd_hook_safe,
    _hook_failure,
    _hook_reason,
    _load_adapter_targets,
    _registry_for_payload,
    _render_hook_template,
    plugin_fail_closed,
    _resolve_active_repo_root,
    hook_response_decision,
)
from harness.lifecycle.skills import filter_active_skills, plan_skills, search_skills
from harness.observability.dashboard import build_mando_snapshot, render_mando_text
from harness.observability.doctor import fix_doctor, run_doctor
from harness.observability.telemetry import GuardMetricEvent, TelemetryStore
from harness.tools.deploy import (
    AdapterTarget,
    check_retire,
    check_skills,
    check_sync,
    deploy_skills,
    deploy_targets,
    load_deploy_targets,
    load_skill_plan,
    retire_skills,
    rollback_deploy,
)
from harness.tools.events import (
    TRUST_TIERS,
    DecisionKind,
    EventType,
    resolve_driver,
    resolve_event_type,
)
from harness.tools.mcp_server import serve_mcp_stdio
from harness.tools.mirror import MirrorError, git_common_dir, mirror_path, sync_mirror


def _cmd_doctor(as_json: bool, *, do_fix: bool = False, ci: bool = False) -> int:
    from harness.execution.config import ConfigError

    try:  # una config inválida (C1), p. ej. un nombre desconocido en `doctor.extra_checks`, sale con 2
        paths = resolve_paths()
        fix_rep = fix_doctor(paths, ci=ci) if do_fix else None
        report = run_doctor(paths, ci=ci)
    except ConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if as_json:
        payload: dict[str, Any] = asdict(report)
        if fix_rep is not None:
            payload["fix"] = asdict(fix_rep)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        if fix_rep is not None:
            for act in fix_rep.actions:
                print(f"[FIX ] {act}")
            for blk in fix_rep.blocked:
                print(f"[HOLD] {blk}")
        for check in report.checks:
            tag = "OK  " if check.ok else "FAIL"
            print(f"[{tag}] {check.name}: {check.detail}")
        passed = sum(1 for c in report.checks if c.ok)
        print(f"RESULT: {passed} passed, {len(report.checks) - passed} failed")
    return 0 if report.ok else 1


def _cmd_knowledge_lint(root: Path | None) -> int:
    from harness.observability import knowledge_lint

    root = root if root is not None else resolve_paths().code_root / "knowledge"
    if not root.is_dir():
        print(f"knowledge lint: {root} is not a folder", file=sys.stderr)
        return 2
    problems = knowledge_lint.lint(root, guards=knowledge_lint.core_guards())
    for problem in problems:
        print(problem)
    files = sum(1 for p in root.rglob("*") if p.is_file())
    print(f"knowledge lint: {files} files, {len(problems)} problems")
    return 1 if problems else 0


def _cmd_knowledge_guards(check: bool) -> int:
    from harness.observability import knowledge_guards

    code_root = resolve_paths().code_root
    if check:
        names = knowledge_guards.stale(code_root)
        for name in names:
            print(f"knowledge/guards/{name}: out of date or not a guard of the core")
        print(f"knowledge guards: {len(names)} pages to update" if names else "knowledge guards: every page is up to date")
        return 1 if names else 0
    names = knowledge_guards.write(code_root)
    for name in names:
        print(f"wrote knowledge/guards/{name}")
    extra = knowledge_guards.stale(code_root)   # tras escribir, solo quedan las que no son de ninguna guarda
    for name in extra:
        print(f"knowledge/guards/{name} is not a guard of the core: remove it by hand", file=sys.stderr)
    print(f"knowledge guards: {len(names)} pages written")
    return 1 if extra else 0


def _cmd_knowledge_translations(stamp_path: str | None) -> int:
    from harness.observability import translations

    code_root = resolve_paths().code_root
    if stamp_path:
        try:
            print(translations.stamp(Path(stamp_path).resolve()))
        except ValueError as exc:
            print(f"knowledge translations: {exc}")
            return 1
        return 0
    found = translations.problems(code_root)
    for line in found:
        print(line)
    if found:
        return 1
    print(f"knowledge translations: {len(translations.translations(code_root))} up to date")
    return 0


def _cmd_knowledge_install_guide(check: bool) -> int:
    from harness.observability import install_guide

    code_root = resolve_paths().code_root
    found = install_guide.problems(code_root)
    for problem in found:
        print(f"knowledge install-guide: {problem}")
    if found:
        return 1
    if check:
        if install_guide.stale(code_root):
            print("knowledge install-guide: INSTALL.md is out of date; run `harness knowledge install-guide`")
            return 1
        print("knowledge install-guide: INSTALL.md is up to date and every folder belongs to a part")
        return 0
    print("wrote INSTALL.md" if install_guide.write(code_root) else "knowledge install-guide: no changes")
    return 0


def _cmd_knowledge_capabilities(check: bool) -> int:
    from harness.observability import capabilities

    code_root = resolve_paths().code_root
    parser, _sub = build_parser()
    if check:
        if capabilities.stale(code_root, parser):
            print("knowledge capabilities: CAPABILITIES.md is out of date; run `harness knowledge capabilities`")
            return 1
        print("knowledge capabilities: CAPABILITIES.md is up to date")
        return 0
    print("wrote CAPABILITIES.md" if capabilities.write(code_root, parser) else "knowledge capabilities: no changes")
    return 0


def _cmd_knowledge_evidence(check: bool) -> int:
    from harness.observability import knowledge_guards

    code_root = resolve_paths().code_root
    path = code_root / "knowledge" / "EVIDENCE.md"
    expected = knowledge_guards.render_evidence_table(code_root)
    if check:
        if path.is_file() and path.read_text(encoding="utf-8") == expected:
            print("knowledge evidence: EVIDENCE.md is up to date")
            return 0
        print("knowledge evidence: knowledge/EVIDENCE.md is out of date; run `harness knowledge evidence`")
        return 1
    changed = knowledge_guards.write_evidence_table(code_root)
    print("wrote knowledge/EVIDENCE.md" if changed else "knowledge evidence: no changes")
    return 0


def _cmd_knowledge_new(kind: str, slug: str, title: str | None, root: Path | None) -> int:
    from harness.observability import knowledge_guards

    kroot = root if root is not None else resolve_paths().code_root / "knowledge"
    try:
        dest = knowledge_guards.scaffold_piece(kroot, kind=kind, slug=slug, title=title)
    except (ValueError, FileExistsError) as exc:
        print(f"knowledge new: {exc}", file=sys.stderr)
        return 2
    print(f"created {dest}")
    return 0


def _cmd_dev_gate(no_pytest: bool) -> int:
    import os
    import tempfile

    code_root = resolve_paths().code_root
    py = sys.executable
    with tempfile.TemporaryDirectory(prefix="harness-gate-") as tmp:
        env = os.environ.copy()
        env["HARNESS_OVERLAY"] = "none"
        env["HARNESS_STATE_ROOT"] = str(Path(tmp) / "state")
        env["HARNESS_MEMORY_ROOT"] = str(Path(tmp) / "memory")
        env["HARNESS_DATA_ROOT"] = str(Path(tmp) / "data")
        steps: list[tuple[str, list[str]]] = [
            ("policy compile", [py, "-X", "utf8", "-m", "harness", "policy", "compile"]),
            ("policy verify", [py, "-X", "utf8", "-m", "harness", "policy", "verify"]),
            ("doctor --ci", [py, "-X", "utf8", "-m", "harness", "doctor", "--ci"]),
            ("knowledge lint", [py, "-X", "utf8", "-m", "harness", "knowledge", "lint"]),
            ("privacy scan (knowledge)", [py, "-X", "utf8", "-m", "harness", "privacy", "scan", "--dir", "knowledge", "--generic"]),
        ]
        has_origin_main = subprocess.run(
            ["git", "-C", str(code_root), "rev-parse", "--verify", "origin/main"],
            capture_output=True, check=False,
        ).returncode == 0
        if has_origin_main:
            steps.append(("privacy scan (history)", [py, "-X", "utf8", "-m", "harness", "privacy", "scan", "--generic", "--history", "--base", "origin/main"]))
        if not no_pytest:
            steps.append(("pytest", [py, "-X", "utf8", "-m", "pytest", "-q", "-m", "not slow", "-n", "auto"]))
        for label, cmd in steps:
            res = subprocess.run(cmd, cwd=str(code_root), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
            if res.returncode != 0:
                print(f"[FAIL] {label}", file=sys.stderr)
                if res.stdout:
                    print(res.stdout.strip(), file=sys.stderr)
                if res.stderr:
                    print(res.stderr.strip(), file=sys.stderr)
                return res.returncode
            print(f"[OK  ] {label}")
    print("DEV GATE [PASS]")
    return 0


def _cmd_paths() -> int:
    paths = resolve_paths()
    payload = {
        "code_root": str(paths.code_root),
        "state_root": str(paths.state_root),
        "memory_root": str(paths.memory_root),
        "data_root": str(paths.data_root),
        "outputs_cache_dir": str(paths.outputs_cache_dir()),
        "sandboxes_dir": str(paths.sandboxes_dir()),
        "logs_dir": str(paths.logs_dir()),
        "sim_file": str(paths.sim_file()),
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def _cmd_config(action: str) -> int:
    from harness.execution.config import ConfigError, load_config

    try:
        cfg = load_config()
    except ConfigError as exc:
        print(str(exc))
        return 2
    if action == "check":
        for w in cfg.warnings:
            print(f"warning: {w}", file=sys.stderr)
        print("config OK")
        return 0
    print(f"config file: {cfg.config_file} ({'present' if cfg.config_file.is_file() else 'absent'})")
    print(f"overlay: {cfg.overlay_root if cfg.overlay_root else '(none)'}  [origin: {cfg.origins['overlay']}]")
    print(f"profile: {cfg.profile}  [origin: {cfg.origins['profile']}]")
    if cfg.overlay is not None:
        o = cfg.overlay
        print(f"deploy.namespace: {o.deploy.namespace}")
        print(f"report.repos: {[str(p) for p in o.report.repos]}")
        print(f"report.buzon: {o.report.buzon}")
        print(f"report.groups: { {k: list(v) for k, v in o.report.groups.items()} }")
        print(f"owner.vetos: {o.owner.vetos}")
        print(f"public_repo.repo: {o.public_repo.repo}")
        print(f"sim.current_model: {o.sim.current_model}")
        print(f"plugins: {[p.name for p in o.plugins]}")
        print(f"doctor.extra_checks: {list(o.doctor.extra_checks)}")
        print(f"protected_files: {[r.label for r in o.protected_files]}")
        print(f"board: {'on' if o.board else 'off'}" + (f"  refresh: {list(o.board.refresh)}" if o.board else ""))
        print(f"watch: {'on' if o.watch else 'off'}" + (f"  repos: {[str(p) for p in o.watch.repos]}" if o.watch else ""))
    print(f"warnings: {len(cfg.warnings)}")
    for w in cfg.warnings:
        print(f"  {w}")
    return 0


def _cmd_sim_list() -> int:
    paths = resolve_paths()
    entries = SimStore(paths.sim_file()).load_all()
    print(json.dumps([asdict(e) for e in entries], ensure_ascii=False, indent=2))
    return 0


def _plugin_sim_entries() -> list:
    """`sim_entries()` de cada plugin declarado en la capa (C4); sin capa, ninguna."""
    from harness.execution.config import load_config
    from harness.lifecycle.plugins import plugin_sim_entries

    return plugin_sim_entries(load_config().overlay)


def _cmd_sim_seed(*, include_all: bool = False) -> int:
    from harness.verification import sim_cards

    paths = resolve_paths()
    store = SimStore(paths.sim_file())
    existing_ids = {e.id for e in store.load_all()}
    already = len(existing_ids)
    # Fuente única de las guardas: sus fichas del repo (`knowledge/guards/sim.jsonl` y `<overlay>/sim.jsonl`, las que
    # mide `sim measure` y vigila `test_every_guard_has_sim`). Las constantes del código solo aportan ids sin ficha
    # (turnos del dueño, piezas en sombra, guardas retiradas) y `sim_entries()` de un plugin, lo que su capa no tenga en
    # `sim.jsonl`. `--all` se conserva por compatibilidad, ya no restringe nada. Idempotente por id.
    card_files = [sim_cards.core_cards_path(paths.code_root)]
    if paths.overlay_root is not None:
        card_files.append(sim_cards.layer_cards_path(paths.overlay_root))
    cards = [sim_cards.card_to_entry(c) for f in card_files for c in sim_cards.load_cards(f).values()]
    carded = {e.id for e in cards}
    code_entries = (
        EXTENDED_SIM_ENTRIES + OWNER_TURN_SIM_ENTRIES + PREPUSH_SIM_ENTRIES + REFS_WATCH_SIM_ENTRIES
        + TABLERO_SIM_ENTRIES + MASTER_WATCH_SIM_ENTRIES
    ) + tuple(_plugin_sim_entries())
    source_entries = tuple(cards) + tuple(e for e in code_entries if e.id not in carded)
    added = 0
    for entry in source_entries:
        if entry.id not in existing_ids:
            store.append(entry)
            existing_ids.add(entry.id)
            added += 1
    print(f"SIM seed: {added} new cards added ({already} already there)")
    return 0


def _measured_with(reps: int, n_stop: int, n_pass: int, bank: str, policy: str) -> str:
    import platform
    from datetime import date

    return (
        f"harness sim measure --reps {reps} on {date.today().isoformat()}: {n_pass} ambiguous + {n_stop} must_stop "
        f"cases of {bank}; {policy}; p90_ms = median over {reps} reps of the p90 of the guard's own time inside "
        f"registry.evaluate (row `ms`) over every event of the bank it evaluated; max_ms = its slowest case (per "
        f"case, the median over reps of its worst row), max_case that case's id; "
        f"fp_rate = fp_measure.run_bank over every allow event it evaluated, "
        f"fp_upper_95 its Clopper-Pearson bound (None under 59 reviewed), fp_relevant over its labeled must_pass "
        f"cases; Python {platform.python_version()} on {platform.system()}"
    )


def _cmd_sim_measure(reps: int, as_json: bool) -> int:
    """Mide las fichas SIM con el banco y las escribe: las del núcleo sin capa y con la política de la base (nada del
    dueño) en `knowledge/guards/sim.jsonl`; con la capa cargada, las de sus plugins con su banco en `<overlay>/sim.jsonl`."""
    import dataclasses

    from harness.verification import sim_cards

    paths = resolve_paths()
    fallback = {e.id: e for e in EXTENDED_SIM_ENTRIES}
    summary: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix="harness-sim-") as td:
        compiled = Path(td) / "compiled"
        core_paths = dataclasses.replace(paths, overlay_root=None)
        compile_policy(core_paths.decision_layers(), compiled, profile="projects", agents_md_path=compiled / "AGENTS.md")
        seen: dict[str, tuple[str, str]] = {}
        stop, passing = _bank_cases(paths, "must_stop", layer=False), _bank_cases(paths, "ambiguous", layer=False)
        measured = sim_cards.measure(stop, passing, _fp_bank_decide(core_only=True, compiled_src=compiled, seen=seen),
                                     reps=reps)
    guards = [(gid, sim) for gid, (sim, origin) in seen.items() if origin == "base"]
    out = sim_cards.core_cards_path(paths.code_root)
    with_text = _measured_with(reps, len(stop), len(passing), "benchmarks/fp_bank",
                               "core policy only (policy of the base compiled for `projects`), no private layer")
    sim_cards.write_cards(out, sim_cards.update_cards(sim_cards.load_cards(out), guards, measured, with_text, fallback))
    summary["core"] = {"file": str(out), "guards": {g: measured.get(g) for g, _ in guards}}

    if paths.overlay_root is not None and sim_cards.layer_bank_dir(paths.overlay_root).is_dir():
        seen = {}
        stop, passing = _bank_cases(paths, "must_stop", layer=True), _bank_cases(paths, "ambiguous", layer=True)
        measured = sim_cards.measure(stop, passing, _fp_bank_decide(seen=seen), reps=reps)
        guards = [(gid, sim) for gid, (sim, origin) in seen.items() if origin == "layer"]
        out = sim_cards.layer_cards_path(paths.overlay_root)
        with_text = _measured_with(reps, len(stop), len(passing), "<overlay>/fp_bank",
                                   "with the private layer loaded (its compiled policy and plugins)")
        sim_cards.write_cards(out, sim_cards.update_cards(sim_cards.load_cards(out), guards, measured, with_text))
        summary["layer"] = {"file": str(out), "guards": {g: measured.get(g) for g, _ in guards}}

    if as_json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        for where, part in summary.items():
            print(f"[{where}] {part['file']}")
            for gid, m in part["guards"].items():
                if m is None:
                    print(f"  {gid}: not measured (it evaluated no case)")
                    continue
                c = m["cases"]
                print(f"  {gid}: p90={m['p90_ms']} ms max={m['max_ms']} ms ({m['max_case']}) fp={m['fp_rate']} "
                      f"bound={m['fp_upper_95']} relevant={m['fp_relevant']} "
                      f"stopped={c['must_stop_caught']}/{c['must_stop']} passed={c['must_pass_ok']}/{c['must_pass']} "
                      f"reviewed={m['fp_reviewed']}")
    return 0


def _cmd_sim_owner_turns(limit: int, as_json: bool, record: bool) -> int:
    res = replay_owner_turns(recent_transcripts(limit))
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(outcome_text(res))
        print("targets:", ", ".join(f"{k}={'OK' if v else 'NO'}" for k, v in res["targets"].items()))
    if record:
        SimStore(resolve_paths().sim_file()).append(sim_entry_with_outcome(res))
    return 0 if all(res["targets"].values()) else 1


class _RecordingRegistry:
    """Envuelve el registro real y guarda el último informe: así se sabe qué guardas dispararon."""

    def __init__(self, inner) -> None:
        self._inner = inner
        self.last = None

    def evaluate(self, event):
        self.last = self._inner.evaluate(event)
        return self.last

    def __getattr__(self, name):
        return getattr(self._inner, name)


def _conformance_decide(case_payloads_fn):
    """Fábrica del `decide` real: puente en proceso con estado temporal, sin v1 ni buzón vivo."""
    import dataclasses
    import tempfile

    def decide(case: dict) -> tuple[str, list[str]]:
        base = resolve_paths()
        with tempfile.TemporaryDirectory(prefix="harness-conf-") as td:
            tmp = Path(td)
            paths = dataclasses.replace(base, state_root=tmp / "state")
            paths.state_root.mkdir(parents=True, exist_ok=True)
            d_dir = core_drivers_dir(base.code_root)
            driver = resolve_driver("claude-code", d_dir)
            code, resp, fired = 0, {}, []
            for payload in case_payloads_fn(case, tmp):
                ev_type = resolve_event_type(driver, str(payload["hook_event_name"]))
                failures: list = []
                reg = _RecordingRegistry(
                    _registry_for_payload(
                        payload, paths, OwnerStore(paths.state_root / "owner"),
                        vetos_path=tmp / "no-vetos.json", driver=driver, plugin_failures=failures,
                        all_profiles=True,  # mide todas las guardas de la base, no el perfil de esta máquina
                    )
                )
                broken = plugin_fail_closed(driver, str(payload["hook_event_name"]), ev_type, payload, failures)
                if broken is not None:  # como el hook en vivo: un plugin caído niega sin evaluar guardas
                    code, resp, _ = broken
                    fired = ["plugin_fail_closed"]
                    continue
                code, resp = handle_runtime_event(
                    driver.driver_id, ev_type, payload, reg,
                    cache_dir=paths.outputs_cache_dir(), driver=driver, drivers_dir=d_dir,
                    matcher_shadow_path=paths.state_root / "shadow" / "matcher_wide.jsonl",
                )
                rep = reg.last
                fired = [d.guard_id for d in rep.decisions if d.decision is not DecisionKind.ALLOW] if rep else []
            return hook_response_decision(code, resp).value, fired

    return decide


def _cmd_conformance_run(suite: str | None, as_json: bool) -> int:
    from harness.verification import conformance as cf

    paths = resolve_paths()
    suites = [suite] if suite else list(cf.SUITES)
    decide = _conformance_decide(cf.materialize)
    summaries, code, all_results = [], 0, []
    for s in suites:
        try:
            cases = cf.load_cases(paths.code_root, s)
        except cf.CaseSchemaError as exc:
            print(f"[FAIL] {exc}")
            return 1
        results = cf.run_cases(cases, decide)
        all_results += results
        summaries.append(cf.summarize(results, suite=s))
        code = max(code, cf.exit_code(results))
    if as_json:
        print(json.dumps(summaries if len(summaries) > 1 else summaries[0], ensure_ascii=False, indent=2))
    else:
        for sm in summaries:
            print(f"[{sm['suite']}] {sm['total']} cases: {sm['by_status']} (incidental: {sm['match_incidental']})")
            for r in sm["cases"]:
                if r["status"] in ("mismatch", "gap"):
                    print(f"  {r['status'].upper():8} {r['id']} [{r['layer']}] {r['note']}")
    return code


def _fp_bank_decide(*, core_only: bool = False, compiled_src: Path | None = None, seen: dict | None = None):
    """`decide` del banco: puente real con estado temporal y el registro de decisiones activo.

    `core_only` mide sin la capa (ni sus plugins ni su política); con `compiled_src`, cada caso usa una copia de esa
    política compilada (la de la base, para `sim measure`). `seen` recoge `{guarda: (sim_id, origen)}` de cada registro.
    Un caso puede declarar en `setup` vetos (`owner_vetos`, en el almacén temporal del caso) y la RAM libre que ven
    los plugins (`free_ram_gb`), para decidir igual en cualquier máquina; y el repo público (`public_repo`), que se pone
    en lugar del de la capa. El entrypoint de la sesión
    (`CLAUDE_CODE_ENTRYPOINT`, del que depende el `ask` de `harness_self_guard`) es el del caso (`setup.entrypoint`,
    `cli` si no lo dice), no el de quien mide; `permission_mode` lo trae el payload del caso."""
    import dataclasses
    import shutil
    import tempfile

    from harness.execution.config import PublicRepoConfig, load_overlay
    from harness.governance.owner import OwnerVeto
    from harness.verification import conformance as cf

    if compiled_src is not None and not core_only:
        raise ValueError("compiled_src needs core_only: with a layer, the policy is the one of the layer")

    def decide(case: dict) -> list[dict]:
        before = os.environ.get("CLAUDE_CODE_ENTRYPOINT")
        os.environ["CLAUDE_CODE_ENTRYPOINT"] = str((case.get("setup") or {}).get("entrypoint", "cli"))
        try:
            return _decide(case)
        finally:
            if before is None:
                os.environ.pop("CLAUDE_CODE_ENTRYPOINT", None)
            else:
                os.environ["CLAUDE_CODE_ENTRYPOINT"] = before

    def _decide(case: dict) -> list[dict]:
        base = resolve_paths()
        if core_only:
            base = dataclasses.replace(base, overlay_root=None)
        with tempfile.TemporaryDirectory(prefix="harness-fp-") as td:
            tmp = Path(td)
            paths = dataclasses.replace(base, state_root=tmp / "state")
            paths.state_root.mkdir(parents=True, exist_ok=True)
            if compiled_src is not None:
                shutil.copytree(compiled_src, paths.compiled_dir())
            owner = OwnerStore(paths.state_root / "owner")
            setup = case.get("setup") or {}
            for v in setup.get("owner_vetos") or ():
                owner.add_veto(OwnerVeto(**v))
            ram = setup.get("free_ram_gb")
            ram_probe = (lambda: float(ram)) if ram is not None else None
            overlay = None
            if paths.overlay_root is not None and setup.get("public_repo"):
                overlay = dataclasses.replace(load_overlay(paths.overlay_root),
                                              public_repo=PublicRepoConfig(repo=setup["public_repo"]))
            d_dir = core_drivers_dir(base.code_root)
            driver = resolve_driver("claude-code", d_dir)
            sink = decision_log.make_sink(paths.state_root, None)
            for payload in cf.materialize(case, tmp):
                ev_type = resolve_event_type(driver, str(payload["hook_event_name"]))
                failures: list = []
                reg = _registry_for_payload(
                    payload, paths, owner,
                    vetos_path=tmp / "no-vetos.json", driver=driver, plugin_failures=failures,
                    all_profiles=True,  # el banco mide todas las guardas de la base, en cualquier perfil
                    ram_probe=ram_probe,
                    overlay=overlay,
                )
                if seen is not None:
                    for g in reg.list_guards():
                        seen[g.id] = (g.sim_id, reg.origin_of(g.id))
                if plugin_fail_closed(
                    driver, str(payload["hook_event_name"]), ev_type, payload, failures, decision_sink=sink,
                ) is not None:
                    continue
                handle_runtime_event(
                    driver.driver_id, ev_type, payload, reg,
                    cache_dir=paths.outputs_cache_dir(), driver=driver, drivers_dir=d_dir,
                    matcher_shadow_path=paths.state_root / "shadow" / "matcher_wide.jsonl",
                    decision_sink=sink,
                )
            return decision_log.read_rows(paths.state_root)

    return decide


def _fp_coverage() -> dict:
    import dataclasses
    import tempfile

    from harness.governance.bridge import LEGACY_MATCHER
    from harness.tools.events import EventType
    from harness.verification import fp_measure

    base = resolve_paths()
    with tempfile.TemporaryDirectory(prefix="harness-fp-") as td:
        p2 = dataclasses.replace(base, state_root=Path(td) / "s")
        reg = _registry_for_payload(
            {"cwd": r"C:\proyectos\demo"}, p2, OwnerStore(p2.state_root / "owner"),
            vetos_path=Path(td) / "nv.json", all_profiles=True,
        )
        guards = [(g.id, tuple(e.value for e in g.events)) for g in reg.list_guards()]
    outside = {e.value: [f"every tool except {sorted(names)}"] for e, names in LEGACY_MATCHER.items()}
    return fp_measure.coverage_map(guards, [e.value for e in EventType], outside)


def _cmd_fp_mark(decision_id: str, quote: str, turn: str) -> int:
    from harness.verification import fp_measure

    try:
        fp_measure.mark_fp(resolve_paths().state_root, decision_id, quote, turn)
    except fp_measure.FpError as exc:
        print(f"[REJECTED] {exc}")
        return 1
    print(f"[OK] false positive marked for {decision_id}")
    return 0


def _cmd_fp_report(decision_id: str, reporter: str) -> int:
    from harness.verification import fp_measure

    try:
        fp_measure.report_suspect(resolve_paths().state_root, decision_id, reporter=reporter)
    except fp_measure.FpError as exc:
        print(f"[REJECTED] {exc}")
        return 1
    print(f"[OK] fp_suspect created for {decision_id}")
    return 0


def _cmd_fp_review(decision_id: str, reviewer: str, verdict: str) -> int:
    from harness.verification import fp_measure

    try:
        fp_measure.review(resolve_paths().state_root, decision_id, reviewer, verdict)
    except fp_measure.FpError as exc:
        print(f"[REJECTED] {exc}")
        return 1
    print(f"[OK] {decision_id}: {verdict} by {reviewer}")
    return 0


def _cmd_fp_list(limit: int) -> int:
    rows = [r for r in decision_log.read_rows(resolve_paths().state_root) if r["decision"] != "allow"]
    for r in rows[-limit:]:
        print(f"{r['decision_id']} {r['ts']} {r['guard_id']} {r['decision']} {r['tool_name']} session={r['session_id']}")
    print(f"{min(limit, len(rows))} of {len(rows)} decisions that were not `allow`")
    return 0


def _bank_cases(paths, kind: str, *, layer: bool | None = None) -> list[dict]:
    """Casos del banco: los del núcleo (`layer=False`), los de la capa en `<overlay>/fp_bank/` (`layer=True`) o
    ambos (`None`, la capa solo si está cargada). Los ids se comprueban únicos en los dos bancos y los dos tipos."""
    from harness.verification import fp_measure, sim_cards

    extra = (sim_cards.layer_bank_dir(paths.overlay_root),) if paths.overlay_root is not None else ()
    cases = fp_measure.load_banks(paths.code_root, extra_dirs=extra)[kind]
    if layer is None:
        return cases
    core_ids = {c["id"] for c in fp_measure.load_bank(paths.code_root, kind=kind)}
    return [c for c in cases if (c["id"] not in core_ids) == layer]


def _cmd_fp_rate(guard: str | None, as_json: bool, source: str) -> int:
    from harness.verification import fp_measure

    paths = resolve_paths()
    per_case: list[dict] = []
    pending: dict[str, int] = {}
    if source == "bank":
        cases = _bank_cases(paths, "ambiguous")
        obs, per_case = fp_measure.run_bank(cases, _fp_bank_decide())
    else:
        fp_measure.run_detection(paths.state_root)
        obs, pending = fp_measure.traffic_observations(paths.state_root)
    result = fp_measure.rates(obs, guard)
    cov = _fp_coverage()
    if guard:
        cov = {k: v for k, v in cov.items() if k == guard}
    out = {"source": source, "umbral": fp_measure.THRESHOLD, "minimo_revisados": fp_measure.MIN_REVIEWED,
           "guardas": result, "sospechas_sin_revisar": pending, "cobertura": cov,
           "casos_con_disparo": [c for c in per_case if c["fired"]]}
    if source == "bank":
        out["aviso"] = ("whoever measures writes the ambiguous bank, so it is not real traffic: a `puede_activarse` here "
                        "is not enough to turn a guard on; measure the rate on reviewed traffic too (--source traffic)")
    if as_json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        for gid, r in result.items():
            print(f"{gid}: reviewed={r['revisados']} fp={r['fp']} rate={r['tasa']} bound={r['cota_cp95']} -> {r['estado']}")
        for c in out["casos_con_disparo"]:
            print(f"  FP {c['id']}: {c['fired']}")
        print(f"({len(result)} guards with data; source {source})")
    return 0


def _cmd_report_weekly(weeks: int, until: str | None, as_json: bool, out_path: str | None, repos: list[str] | None) -> int:
    from datetime import date

    from harness.observability import report_weekly as rw

    paths = resolve_paths()
    cfg_repos, cfg_buzon = rw.configured_sources()
    report = rw.build_report(
        weeks=weeks, until=date.fromisoformat(until) if until else date.today(),
        projects_dir=Path.home() / ".claude" / "projects", state_root=paths.state_root,
        repos=repos or cfg_repos, buzon=cfg_buzon, groups=rw.configured_groups())
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if out_path:
        Path(out_path).write_text(text, encoding="utf-8")
    print(text if as_json else rw.render_text(report))
    return 0


def _cmd_report_verify(path: str) -> int:
    from harness.observability.report_verify import verify_report_detail

    try:
        report = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"cannot read the report: {exc}")
        return 2
    res = verify_report_detail(report, code_root=resolve_paths().code_root)
    for f in res.fails:
        print(f"FAIL {f}")
    for tag in res.not_recalculable:
        print(f"NOT RECOMPUTABLE {tag}: it has no `recompute`, so only its structure was checked")
    print(f"{res.checked} figures checked, {len(res.fails)} failed, {len(res.recalculated)} recomputed, "
          f"{len(res.not_recalculable)} not recomputable")
    return 1 if res.fails else 0


def _cmd_deploy(dry_run: bool, home: str | None, *, do_rollback: bool = False, stamp: str | None = None) -> int:
    from harness.tools.deploy import DeployError, deploy_namespace, deploy_targets_for

    paths = resolve_paths()
    backup_dir = paths.state_root / "deploy_backups"
    if do_rollback:
        actions = rollback_deploy(backup_dir, stamp=stamp)
        for act in actions:
            print(f"[ROLLBACK] {act['action']}: {act['destination']}")
        return 0
    base_home = Path(home) if home else Path.home()
    mode = "DRY-RUN" if dry_run else "DEPLOY"
    # Todo se valida antes de escribir (C9): plan de skills unido, settings (canónico y vivo), sombra de la capa,
    # manifiestos y marcadores de todas las plantillas. Cualquier fallo de forma sale `ERROR deploy`, código 1.
    try:
        namespace = deploy_namespace(paths.overlay_root)
        skill_plan = _skill_plan_for(paths)
        if _is_main_checkout(paths):
            _settings_plan_for(paths, base_home, namespace=namespace)
        targets = deploy_targets_for(paths, base_home)
        settings_tgt = _settings_target_for(paths, base_home, namespace=namespace)
    except (DeployError, ValueError, KeyError, TypeError, OSError) as exc:
        print(f"ERROR deploy: {exc}", file=sys.stderr)
        return 1
    if settings_tgt is not None:
        targets.append(settings_tgt)
    for skipped in (t for t in targets if not t.runtime_installed):
        print(f"[{mode}] {skipped.name}: skipped (runtime not installed: {skipped.runtime})")
    targets = [t for t in targets if t.runtime_installed]
    statuses = check_sync(targets) if dry_run else deploy_targets(targets, backup_dir=backup_dir)
    for st in statuses:
        print(f"[{mode}] {st.name}: {st.state} (src={st.source_sha256[:12]})")
    if skill_plan is not None:
        _deploy_skills_report(paths.code_root / "skills", base_home, backup_dir, dry_run, mode, plan=skill_plan)
    return 0


def _skill_plan_for(paths):
    """Plan de skills del núcleo (las del perfil de `paths`) unido al de la capa (`<overlay>/skills/manifest.json`);
    None sin manifiesto."""
    core = paths.code_root / "skills"
    if not (core / "manifest.json").is_file():
        return None
    overlay = paths.overlay_root / "skills" if paths.overlay_root is not None else None
    return load_skill_plan(core, overlay if overlay is not None and (overlay / "manifest.json").is_file() else None,
                           profile=paths.profile)  # C12: las del núcleo del perfil activo y todas las de la capa


def _is_main_checkout(paths) -> bool:
    """`code_root` es el checkout principal (su `.git` es una carpeta), no un worktree."""
    return (paths.code_root / ".git").is_dir()


def _settings_plan_for(paths, home: Path, *, namespace: str = "harness"):
    """La fusión de `settings.json` en memoria, sin escribir: valida canónico, vivo y marcadores antes del deploy."""
    from harness.tools.settings_patch import settings_plan

    return settings_plan(paths.adapter_dirs()[0], home, python=sys.executable, code_root=paths.code_root,
                         namespace=namespace)


def _settings_target_for(paths, home: Path, *, namespace: str = "harness"):
    """Claves del arnés en `settings.json` para `deploy`; None desde un worktree, porque los hooks ejecutan siempre el
    código del checkout principal y la plantilla de otra rama podría pedirle algo que no tiene. Por lo mismo
    `install` y `uninstall` no corren desde un worktree (`install._worktree_refusal`)."""
    from harness.tools.deploy import deploy_code_root
    from harness.tools.settings_patch import settings_target

    if not _is_main_checkout(paths):
        print(f"[DEPLOY] claude-settings: skipped ({paths.code_root} is a worktree; deploy from the main checkout)")
        return None
    return settings_target(paths.adapter_dirs()[0], home, paths.state_root / "cache" / "deploy_settings",
                           python=sys.executable, code_root=deploy_code_root(paths.code_root), namespace=namespace)


def _install_compile(paths, out_dir: Path) -> dict:
    """El paso `compile` de `install`: la política del perfil de `paths` compilada en `out_dir` (el instalador copia
    después solo lo que cambia a `compiled_dir()`)."""
    return compile_policy(paths.decision_layers(), out_dir, profile=paths.profile, agents_md_path=out_dir / "AGENTS.md")


def _install_doctor(paths, home: Path) -> list[str]:
    """El paso `doctor` de `install`: los chequeos de `doctor --ci` más dos de máquina que miden la instalación,
    `profile_consistent` (el home instalado) y `hook_import_target` (el riesgo de dejar al agente sin herramientas,
    y es barato). Los demás de máquina (disco, caché de plugins, versión de Claude Code) no dicen nada de ella."""
    from harness.observability.doctor import CHECKS

    report = run_doctor(paths, ci=True)
    checks = [*report.checks, *(CHECKS[name].run(paths) for name in ("profile_consistent", "hook_import_target"))]
    return [f"{c.name}: {c.detail}" for c in checks if not c.ok]


def _emit(outcome) -> int:
    for line in outcome.out:
        print(line)
    for line in outcome.err:
        print(line, file=sys.stderr)
    return outcome.code


def _cmd_install(profile: str | None, overlay: str | None) -> int:
    from harness.tools.install import run_install

    return _emit(run_install(None, Path.home(), profile=profile, overlay=overlay, compile_fn=_install_compile,
                             doctor_fn=_install_doctor))


def _cmd_uninstall(restore_backup: bool) -> int:
    from harness.tools.install import run_restore_backup, run_uninstall

    return _emit(run_restore_backup(None, Path.home()) if restore_backup else run_uninstall(None, Path.home()))


def _deploy_skills_report(canon_dir: Path, home: Path, backup_dir: Path, dry_run: bool, mode: str, *,
                          plan=None) -> None:
    """Skills del canon (`skills/manifest.json`, unido al de la capa) hacia `<home>/.claude/skills`, y retiro de
    las marcadas (el retiro solo lo declara la capa)."""
    from datetime import datetime, timezone

    if plan is None:
        if not (canon_dir / "manifest.json").is_file():
            return
        plan = load_skill_plan(canon_dir)
    dest = home / ".claude" / "skills"
    if dry_run:
        statuses = check_skills(canon_dir, dest, plan)
        retired = check_retire(dest, plan)
    else:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        bkp = backup_dir / f"skills-{stamp}"
        statuses = deploy_skills(canon_dir, dest, plan, backup_dir=bkp)
        retired = retire_skills(dest, plan, backup_dir=bkp)
    for st in statuses:
        print(f"[{mode}] skill {st.name}: {st.state}" + (f" ({st.detail})" if st.detail else ""))
    for name, state, why in retired:
        print(f"[{mode}] skill {name}: {state}" + (f" ({why})" if why else ""))


def _cmd_mirror_sync(as_json: bool) -> int:
    paths = resolve_paths()
    try:
        res = sync_mirror(git_common_dir(paths.code_root), mirror_path(paths.data_root))
    except MirrorError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        estado = "same as the origin" if res["in_sync"] else f"DIFFERENT from the origin ({len(res['drift'])} branches)"
        print(f"Mirror {res['action']}: {res['mirror']} | {res['branches']} branches | {estado}")
    return 0 if res["in_sync"] else 1


def _cmd_mando(as_json: bool) -> int:
    paths = resolve_paths()
    snapshot = build_mando_snapshot(paths)
    if as_json:
        print(json.dumps(snapshot, ensure_ascii=False, indent=2))
    else:
        print(render_mando_text(snapshot))
    return 0


def _skills_search_result(paths, query: str, limit: int = 5) -> dict:
    """`harness_skills_search` del MCP: busca en las skills que `deploy` instala (el mismo plan y el mismo filtro de
    perfil, núcleo más capa), menos las retiradas del compilado."""
    plan = _skill_plan_for(paths)
    skills = plan_skills(plan, paths.code_root / "skills")[0] if plan is not None else []
    filters_path = paths.compiled_dir() / "catalog_filters.json"
    if filters_path.is_file():
        retired = json.loads(filters_path.read_text(encoding="utf-8")).get("retired_skills", [])
        skills = filter_active_skills(skills, retired)
    matches = search_skills(skills, query, limit=limit)
    return {
        "count": len(matches),
        "skills": [{"name": s.name, "description": s.description} for s in matches],
    }


def _cmd_mcp() -> int:
    paths = resolve_paths()
    telemetry = TelemetryStore(paths.logs_dir())

    def _policy_status(_args: dict) -> dict:
        rep = verify_policy(paths)
        return {
            "ok": rep.ok,
            "active": rep.active_count,
            "superseded": rep.superseded_count,
            "retired": rep.retired_count,
            "checks": [asdict(c) for c in rep.checks],
        }

    def _memory_search(args: dict) -> dict:
        query = str(args.get("query") or "")
        limit = int(args.get("limit") or 5)
        store = MemoryStore(paths.memory_root / "facts")
        hits = store.search(query, limit=limit)
        return {
            "count": len(hits),
            "results": [
                {"id": f.id, "title": f.title, "domain": f.domain, "score": s}
                for f, s in hits
            ],
        }

    def _skills_search(args: dict) -> dict:
        return _skills_search_result(paths, str(args.get("query") or ""), int(args.get("limit") or 5))

    def _doctor(_args: dict) -> dict:
        rep = run_doctor(paths)
        return {"ok": rep.ok, "checks": [asdict(c) for c in rep.checks]}

    def _handoff_read(args: dict) -> dict:
        cont = SessionContinuityStore(paths.state_root)
        query = str(args.get("query") or "").strip()
        if query:
            proj_filter = str(args.get("project") or "").strip() or None
            limit = int(args.get("limit") or 5)
            hits = cont.search(query, project=proj_filter, limit=limit)
            return {
                "count": len(hits),
                "matches": [
                    {
                        "timestamp": e.timestamp,
                        "project": e.project,
                        "branch": e.branch,
                        "runtime": e.runtime,
                        "session_id": e.session_id,
                        "kind": e.kind,
                        "summary": e.summary,
                        "files": list(e.files),
                        "status": e.status,
                        "score": s,
                    }
                    for e, s in hits
                ],
            }
        project = str(args.get("project") or "harness")
        branch = str(args.get("branch") or "main")
        cp = CheckpointStore(paths.state_root).load(project, branch)
        recent = [
            {
                "timestamp": e.timestamp,
                "runtime": e.runtime,
                "session_id": e.session_id,
                "kind": e.kind,
                "summary": e.summary,
                "files": list(e.files),
                "status": e.status,
            }
            for e in cont.recent_entries(project, branch=branch, limit=6)
        ]
        return {"found": cp is not None, "checkpoint": asdict(cp) if cp else None, "recent": recent}

    providers = {
        "harness_policy_status": _policy_status,
        "harness_memory_search": _memory_search,
        "harness_skills_search": _skills_search,
        "harness_doctor": _doctor,
        "harness_handoff_read": _handoff_read,
    }

    def _on_call(tool_name: str, duration_ms: float, ok: bool) -> None:
        telemetry.record(
            GuardMetricEvent(
                guard_id=f"mcp:{tool_name}",
                decision=DecisionKind.ALLOW if ok else DecisionKind.DENY,
                duration_ms=duration_ms,
            )
        )

    serve_mcp_stdio(sys.stdin, sys.stdout, providers, on_call=_on_call)
    return 0


def _resolve_policy_paths(root_arg: str | None) -> HarnessPaths:
    """`--root` cambia `code_root` (y con él solo la capa base); la capa sale siempre de la config (C3)."""
    return resolve_paths(Path(root_arg)) if root_arg else resolve_paths()


def _layered_store(paths: HarnessPaths) -> LayeredDecisionStore:
    return LayeredDecisionStore(paths.decision_layers())


def _write_layer(paths: HarnessPaths, layer_arg: str | None) -> str | None:
    """Capa donde escribe `decide`: la pedida, o `overlay` si hay capa y si no `base`. `None` si no se puede."""
    if layer_arg is None:
        return "overlay" if paths.overlay_root is not None else "base"
    if layer_arg == "overlay" and paths.overlay_root is None:
        print(
            "decide: --layer overlay, but no overlay is configured (HARNESS_OVERLAY or ~/.harness/config.toml); use "
            "--layer base to write in the public base",
            file=sys.stderr,
        )
        return None
    return layer_arg


def _compile_from(paths: HarnessPaths, *, allow_empty: bool = False) -> dict:
    return compile_policy(
        paths.decision_layers(),
        paths.compiled_dir(),
        profile=paths.profile,
        agents_md_path=paths.agents_md_out(),
        allow_empty=allow_empty,
    )


def _try_compile(paths: HarnessPaths, *, allow_empty: bool = False) -> dict | None:
    """Compila; si `compile_policy` se niega (política inválida o que quedaría vacía), lo dice y devuelve None."""
    try:
        return _compile_from(paths, allow_empty=allow_empty)
    except ValueError as exc:
        print(f"policy compile: {exc}", file=sys.stderr)
        return None


def _cmd_decide_list(root_arg: str | None, domain: str | None, status: str, as_json: bool) -> int:
    paths = _resolve_policy_paths(root_arg)
    store = _layered_store(paths)
    if status == "active":
        rows = store.active_rows()  # las vigentes de verdad: una base reemplazada o apagada por la capa no sale
    else:
        rows = store.load_all()
        if status != "all":
            rows = [(layer, d) for layer, d in rows if d.status == status]
    if domain:
        rows = [(layer, d) for layer, d in rows if d.domain == domain]
    if as_json:
        print(json.dumps([{**d.to_dict(), "layer": layer} for layer, d in rows], ensure_ascii=False, indent=2))
    else:
        for layer, d in rows:
            print(f"[{d.id}] ({d.status}/{d.domain}) {d.topic_key} — {d.title} <{layer}>")
        print(f"Total: {len(rows)} decisions")
    return 0


def _cmd_decide_set(
    root_arg: str | None,
    topic_key: str,
    domain: str,
    title: str,
    reason: str,
    spec_json: str,
    source: str,
    ghost_tokens: list[str],
    compile_after: bool,
    as_json: bool,
    layer_arg: str | None = None,
) -> int:
    paths = _resolve_policy_paths(root_arg)
    layer = _write_layer(paths, layer_arg)
    if layer is None:
        return 2
    spec = json.loads(spec_json) if spec_json else {}
    if not isinstance(spec, dict):
        raise ValueError("--spec-json must be a JSON object")
    created, superseded = _layered_store(paths).set(
        topic_key,
        domain,
        title,
        spec,
        reason,
        layer=layer,
        source=source,
        ghost_tokens=ghost_tokens,
    )
    manifest = None
    if compile_after:
        manifest = _try_compile(paths)
        if manifest is None:
            print(f"DECIDED [{created.id}] but not compiled", file=sys.stderr)
            return 1
    if as_json:
        print(
            json.dumps(
                {
                    "created": created.to_dict(),
                    "layer": layer,
                    "superseded": [s.id for s in superseded],
                    "manifest": manifest,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        prev = f" (supersedes {', '.join(s.id for s in superseded)})" if superseded else ""
        print(f"DECIDED [{created.id}] {created.topic_key} [{created.domain}] <{layer}>{prev}")
        if manifest is not None:
            c = manifest["counts"]
            print(f"COMPILED: {c['active']} active / {c['superseded']} superseded / {c['retired']} retired")
    return 0


def _cmd_decide_retire(
    root_arg: str | None,
    topic_key: str,
    reason: str,
    domain: str | None,
    ghost_tokens: list[str],
    source: str,
    compile_after: bool,
    as_json: bool,
    layer_arg: str | None = None,
) -> int:
    paths = _resolve_policy_paths(root_arg)
    layer = _write_layer(paths, layer_arg)
    if layer is None:
        return 2
    retired = _layered_store(paths).retire_topic(
        topic_key,
        reason,
        layer=layer,
        domain=domain,
        source=source,
        ghost_tokens=ghost_tokens,
    )
    manifest = None
    if compile_after:
        manifest = _try_compile(paths)
        if manifest is None:
            print(f"RETIRED [{', '.join(r.id for r in retired)}] but not compiled", file=sys.stderr)
            return 1
    if as_json:
        print(
            json.dumps(
                {"retired": [r.to_dict() for r in retired], "layer": layer, "manifest": manifest},
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        ids = ", ".join(r.id for r in retired)
        print(f"RETIRED [{ids}] {topic_key} <{layer}>")
        if manifest is not None:
            c = manifest["counts"]
            print(f"COMPILED: {c['active']} active / {c['superseded']} superseded / {c['retired']} retired")
    return 0


def _cmd_decide_history(root_arg: str | None, topic_key: str, as_json: bool) -> int:
    paths = _resolve_policy_paths(root_arg)
    hist = _layered_store(paths).history(topic_key)
    if as_json:
        print(json.dumps([h.to_dict() for h in hist], ensure_ascii=False, indent=2))
    else:
        for h in hist:
            chain = f" -> {h.superseded_by}" if h.superseded_by else ""
            print(f"[{h.id}] {h.status}{chain} ({h.decided_at}) | {h.title} | {h.reason}")
        print(f"History of '{topic_key}': {len(hist)} entries")
    return 0


def _cmd_policy_compile(root_arg: str | None, as_json: bool, allow_empty: bool = False) -> int:
    paths = _resolve_policy_paths(root_arg)
    manifest = _try_compile(paths, allow_empty=allow_empty)
    if manifest is None:
        return 1
    if as_json:
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
    else:
        c = manifest["counts"]
        agents_size = paths.agents_md_out().stat().st_size
        print(
            f"POLICY COMPILE [OK] | {c['active']} active / {c['superseded']} superseded / {c['retired']} retired | "
            f"{paths.agents_md_out()}={agents_size} B"
        )
    return 0


def _cmd_policy_verify(root_arg: str | None, as_json: bool) -> int:
    rep = verify_policy(_resolve_policy_paths(root_arg))
    if as_json:
        print(json.dumps(asdict(rep), ensure_ascii=False, indent=2))
    else:
        for c in rep.checks:
            tag = "OK  " if c.ok else "FAIL"
            print(f"[{tag}] {c.name}: {c.detail}")
        verdict = "PASS" if rep.ok else "FAIL"
        n_ok = sum(1 for c in rep.checks if c.ok)
        print(
            f"POLICY VERIFY [{verdict}] | {n_ok} passed, {len(rep.checks) - n_ok} failed | "
            f"{rep.active_count} active / {rep.superseded_count} superseded / {rep.retired_count} retired"
        )
    return 0 if rep.ok else 1


def _cmd_policy_sweep(root_arg: str | None, target_arg: str, as_json: bool) -> int:
    filters_path = _resolve_policy_paths(root_arg).compiled_dir() / "catalog_filters.json"
    if not filters_path.is_file():
        print(f"policy sweep: no compiled policy in {filters_path.parent}: run `harness policy compile`",
              file=sys.stderr)
        return 2
    if not Path(target_arg).exists():
        print(f"policy sweep: {target_arg} does not exist", file=sys.stderr)
        return 2
    hits = sweep_ghosts(Path(target_arg), filters_path)
    if as_json:
        print(
            json.dumps(
                {"target": target_arg, "hits_count": len(hits), "hits": [asdict(h) for h in hits]},
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(f"SWEEP '{target_arg}': {len(hits)} mentions of retired topics")
        for h in hits[:30]:
            print(f"  {h.path}:{h.line} [{h.topic_key} | {h.token}] {h.snippet}")
        if len(hits) > 30:
            print(f"  ... ({len(hits) - 30} more not shown; --json lists them all)")
    return 0


def _load_retired_filters(compiled_dir: Path) -> tuple[list[str], list[str]]:
    filters_path = Path(compiled_dir) / "catalog_filters.json"
    if not filters_path.is_file():
        return [], []
    data = json.loads(filters_path.read_text(encoding="utf-8"))
    # La política compilada trae `retired_projects`, `retired_services` y `retired_topics` (con sus
    # `ghost_tokens`), no `retired_domains`/`retired_tokens`: leer solo estas dejaba el filtro vacío
    # (auditoría del 2 dic). Se aceptan las dos formas.
    domains = list(data.get("retired_domains") or [])
    domains += [str(x) for x in (data.get("retired_projects") or []) + (data.get("retired_services") or [])]
    tokens = list(data.get("retired_tokens") or [])
    for topic in data.get("retired_topics") or []:
        if isinstance(topic, dict):
            tokens += [str(t) for t in topic.get("ghost_tokens") or [] if str(t).strip()]
    return sorted(set(domains)), sorted(set(tokens))


def _cmd_memory_migrate(from_dirs: list[str], dry_run: bool, as_json: bool) -> int:
    paths = resolve_paths()
    retired_domains, retired_tokens = _load_retired_filters(paths.compiled_dir())
    report = migrate_memory_dirs(
        [Path(p) for p in from_dirs],
        paths.memory_root / "facts",
        retired_domains=retired_domains,
        retired_tokens=retired_tokens,
        dry_run=dry_run,
    )
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        mode = "DRY-RUN" if dry_run else "MIGRATE"
        print(
            f"MEMORY {mode}: scanned={report['scanned']} migrated={report['migrated']} "
            f"skipped_retired={report['skipped_retired']} skipped_duplicate={report['skipped_duplicate']}"
        )
    return 0


def _cmd_memory_purge(apply_purge: bool, include_body: bool, as_json: bool) -> int:
    paths = resolve_paths()
    retired_domains, retired_tokens = _load_retired_filters(paths.compiled_dir())
    store = MemoryStore(paths.memory_root / "facts")
    matched = store.purge_retired(
        retired_domains,
        retired_tokens,
        dry_run=not apply_purge,
        include_body=include_body,
    )
    if as_json:
        print(json.dumps({"dry_run": not apply_purge, "matched_ids": matched}, ensure_ascii=False, indent=2))
    else:
        mode = "APPLY" if apply_purge else "DRY-RUN"
        print(f"MEMORY PURGE [{mode}]: {len(matched)} matches")
    return 0


def _cmd_dream_list(as_json: bool) -> int:
    paths = resolve_paths()
    pending = DreamStagingStore(paths.state_root / "dream").list_pending()
    if as_json:
        print(json.dumps([asdict(p) for p in pending], ensure_ascii=False, indent=2))
    else:
        print(f"DREAM STAGING: {len(pending)} pending")
        for p in pending:
            print(f"  [{p.id}] ({p.domain}) {p.title} | citations={len(p.citations)}")
    return 0


def _dream_cite_roots(paths) -> list[Path]:
    """Raíces donde una cita de dream debe existir (TrustMem: citas verificadas locales)."""
    return [paths.code_root, paths.memory_root, Path.home()]


def _cmd_dream_validate(proposal_id: str, as_json: bool) -> int:
    paths = resolve_paths()
    store = DreamStagingStore(paths.state_root / "dream")
    pending = [p for p in store.list_pending() if p.id == proposal_id]
    if not pending:
        print(f"Dream proposal not found or not pending: {proposal_id}")
        return 1
    _doms, retired_tokens = _load_retired_filters(paths.compiled_dir())
    ok, reason = validate_proposal(pending[0], retired_tokens=retired_tokens,
                                   cite_roots=_dream_cite_roots(paths))
    if as_json:
        print(json.dumps({"id": proposal_id, "ok": ok, "reason": reason}, ensure_ascii=False, indent=2))
    else:
        print(f"DREAM VALIDATE [{proposal_id}]: {'OK' if ok else 'FAIL'} - {reason}")
    return 0 if ok else 1


def _cmd_dream_promote(proposal_id: str, approve_phrase: str, turn_hash: str, as_json: bool) -> int:
    paths = resolve_paths()
    staging = DreamStagingStore(paths.state_root / "dream")
    mem_store = MemoryStore(paths.memory_root / "facts")
    _doms, retired_tokens = _load_retired_filters(paths.compiled_dir())
    turns_file = owner_turns_path(paths.state_root)
    try:
        saved = staging.promote_approved(
            proposal_id,
            mem_store,
            approval_phrase=approve_phrase,
            approval_turn_hash=turn_hash,
            # #28: la verificación contra los turnos del dueño vive en governance y se inyecta desde aquí
            verify_owner_quote=lambda quote, h: verify_owner_quote(turns_file, quote, h),
            retired_tokens=retired_tokens,
            cite_roots=_dream_cite_roots(paths),
        )
    except (ValueError, KeyError) as exc:
        print(f"DREAM NOT PROMOTED [{proposal_id}]: {exc.args[0] if exc.args else exc}")
        return 1
    if as_json:
        print(json.dumps({"promoted": proposal_id, "path": str(saved)}, ensure_ascii=False, indent=2))
    else:
        print(f"DREAM PROMOTED [{proposal_id}] -> {saved}")
    return 0


def _cmd_continuity_show(cwd_arg: str | None, as_json: bool) -> int:
    paths = resolve_paths()
    proj, branch = resolve_project_branch(cwd_arg or str(Path.cwd()))
    store = SessionContinuityStore(paths.state_root)
    brief = store.format_startup_brief(proj, branch, max_tokens=250)
    entries = store.recent_entries(proj, branch=branch, limit=10)
    if as_json:
        print(json.dumps({"project": proj, "branch": branch, "brief": brief, "recent": [asdict(e) for e in entries]}, ensure_ascii=False, indent=2))
    else:
        print(brief or f"[continuity {proj}@{branch}] No earlier entries.")
    return 0


def _cmd_continuity_search(query: str, project: str | None, limit: int, as_json: bool) -> int:
    paths = resolve_paths()
    hits = SessionContinuityStore(paths.state_root).search(query, project=project, limit=limit)
    if as_json:
        print(json.dumps({"count": len(hits), "matches": [{"entry": asdict(e), "score": s} for e, s in hits]}, ensure_ascii=False, indent=2))
    else:
        print(SessionContinuityStore.format_cross_session_hits(hits, max_tokens=200) or "No matches in other sessions.")
    return 0


def _add_plugin_subcommands(sub) -> None:
    """Subcomandos de los plugins declarados en la capa (C4). Sin capa, sin plugins o con la config rota, ninguno:
    el error de config lo dan los comandos que la necesitan. Un plugin roto avisa por stderr y la CLI sigue."""
    from harness.execution.config import ConfigError, load_config
    from harness.lifecycle.plugins import add_plugin_clis

    try:
        overlay = load_config().overlay
    except ConfigError:
        return
    if overlay is not None and overlay.plugins:
        add_plugin_clis(sub, overlay)


def _positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise ValueError(text)
    return value


def build_parser() -> tuple[argparse.ArgumentParser, argparse._SubParsersAction]:
    """The parser of the core commands, without plugins. `knowledge capabilities` reads it to list them all."""
    parser = argparse.ArgumentParser(prog="harness", description="Harness v2 CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    doc_p = sub.add_parser("doctor", help="Run the structural checks of the harness")
    doc_p.add_argument("--json", action="store_true", help="Print JSON")
    doc_p.add_argument("--fix", action="store_true", help="Repair mechanical, reversible drift before the checks")
    doc_p.add_argument("--ci", action="store_true",
                       help="Leave out the checks that read the machine (disk, plugin cache, runtimes, deployed copies)")

    sub.add_parser("paths", help="Show the four boundaries, resolved")

    cfg_p = sub.add_parser("config", help="Configuration and private overlay")
    cfg_p.add_argument("config_cmd", choices=("show", "check"), help="show: the resolved configuration; check: exit 0 if valid, 2 if not")

    sim_p = sub.add_parser("sim", help="Self-Improvement Memory (SIM): why each guard exists and what it costs")
    sim_sub = sim_p.add_subparsers(dest="sim_cmd", required=True)
    sim_sub.add_parser("list", help="List the SIM cards")
    sim_seed_p = sim_sub.add_parser("seed", help="Add the base SIM cards without duplicates")
    sim_seed_p.add_argument("--all", action="store_true", help="Kept for compatibility; it changes nothing")
    sim_measure_p = sim_sub.add_parser("measure", help="Measure the p90 and the false positives of each guard on the "
                                                       "bank, and write its cards (knowledge/guards/sim.jsonl and "
                                                       "<overlay>/sim.jsonl)")
    sim_measure_p.add_argument("--reps", type=int, default=5, help="Repetitions; the p90 is their median (default 5)")
    sim_measure_p.add_argument("--json", action="store_true", help="Print JSON")
    sim_ot_p = sim_sub.add_parser("owner-turns", help="SIM owner_turn_interactive: replay real transcripts")
    sim_ot_p.add_argument("--limit", type=int, default=400, help="How many of the newest transcripts to replay")
    sim_ot_p.add_argument("--json", action="store_true", help="Print JSON")
    sim_ot_p.add_argument("--record", action="store_true", help="Append the SIM card with the measured figures")

    know_p = sub.add_parser("knowledge", help="The knowledge base in knowledge/")
    know_sub = know_p.add_subparsers(dest="knowledge_cmd", required=True)
    know_lint = know_sub.add_parser("lint", help="Check sections, links, JSON lines, the guard cards and that every file "
                                                 "is two links from knowledge/README.md; exit 1 with file and reason")
    know_lint.add_argument("--root", type=Path, default=None, help="The folder to check (default: knowledge/ of the code)")
    know_guards = know_sub.add_parser("guards", help="Write one page per guard of the core in knowledge/guards/ from its "
                                                     "SIM card, the guard registry and the false-positive bank")
    know_guards.add_argument("--check", action="store_true", help="Write nothing; exit 1 if a page is out of date")
    know_ev = know_sub.add_parser("evidence", help="Write knowledge/EVIDENCE.md summary table of all core guards")
    know_ev.add_argument("--check", action="store_true", help="Write nothing; exit 1 if EVIDENCE.md is out of date")
    know_cap = know_sub.add_parser("capabilities", help="Write CAPABILITIES.md: every command, skill, guard and layer")
    know_cap.add_argument("--check", action="store_true", help="Write nothing; exit 1 if CAPABILITIES.md is out of date")
    know_inst = know_sub.add_parser("install-guide", help="Write INSTALL.md from parts.json: the whole harness or "
                                                          "only one part, with what each part brings along")
    know_inst.add_argument("--check", action="store_true",
                           help="Write nothing; exit 1 if INSTALL.md is out of date or a folder belongs to no part")
    know_tr = know_sub.add_parser("translations", help="Check that every <name>.<lang>.md is up to date with its source")
    know_tr.add_argument("--stamp", default=None, metavar="TRANSLATION",
                         help="After updating a translation, write the hash of its source in its first line")
    know_new = know_sub.add_parser("new", help="Scaffold a new lintable knowledge piece from TEMPLATE.md")
    know_new.add_argument("kind", choices=("lesson", "research", "benchmark"))
    know_new.add_argument("slug", help="Lowercase hyphenated filename slug (e.g. windows-path-quoting)")
    know_new.add_argument("--title", default=None, help="Short title / question heading")
    know_new.add_argument("--root", type=Path, default=None, help="Knowledge folder (default: knowledge/ of the code)")

    dev_p = sub.add_parser("dev", help="Contributor workflows with isolated throwaway state")
    dev_sub = dev_p.add_subparsers(dest="dev_cmd", required=True)
    dev_gate = dev_sub.add_parser("gate", help="Run the full CI gate safely in an isolated temporary state folder")
    dev_gate.add_argument("--no-pytest", action="store_true", help="Skip pytest and run policy, doctor, lint and privacy checks")

    conf_p = sub.add_parser("conformance", help="Shared conformance matrices (negatives and intent)")
    conf_sub = conf_p.add_subparsers(dest="conf_cmd", required=True)
    c_run = conf_sub.add_parser("run", help="Send each case through the real bridge and classify it")
    c_run.add_argument("--suite", choices=("negative", "intent"), default=None, help="Only this suite")
    c_run.add_argument("--json", action="store_true", help="Print JSON")

    fp_p = sub.add_parser("fp", help="Mark a false positive (a sentence of yours and its owner_turn_hash)")
    fp_p.add_argument("decision_id")
    fp_p.add_argument("--quote", required=True, help="Your exact words (8 characters or more)")
    fp_p.add_argument("--turn", required=True, help="owner_turn_hash of the turn that contains them")
    fpr_p = sub.add_parser("fp-report", help="Create an fp_suspect for review")
    fpr_p.add_argument("decision_id")
    fpr_p.add_argument("--reporter", default="anon")
    fpc_p = sub.add_parser("fp-review", help="Verdict of a reviewer who did not write the guard")
    fpc_p.add_argument("decision_id")
    fpc_p.add_argument("--reviewer", required=True)
    fpc_p.add_argument("--verdict", choices=("legit", "not_legit"), required=True)
    fpl_p = sub.add_parser("fp-list", help="Recent decisions that were not `allow` (to find the decision_id)")
    fpl_p.add_argument("--limit", type=int, default=20)
    fpt_p = sub.add_parser("fp-rate", help="False positive rate of each guard, with its 95 %% Clopper-Pearson bound")
    fpt_p.add_argument("--guard", default=None)
    fpt_p.add_argument("--json", action="store_true")
    fpt_p.add_argument("--source", choices=("traffic", "bank"), default="bank", help="reviewed traffic or the ambiguous bank")

    rep_p = sub.add_parser("report", help="Usage reports, with a starting point computed from the past")
    rep_sub = rep_p.add_subparsers(dest="report_cmd", required=True)
    rw = rep_sub.add_parser("weekly", help="Weekly report: each figure with its formula, source and count")
    rw.add_argument("--weeks", type=int, default=4)
    rw.add_argument("--until", default=None, help="YYYY-MM-DD (default: today)")
    rw.add_argument("--json", action="store_true")
    rw.add_argument("--out", default=None, help="Write the JSON to this path")
    rw.add_argument("--repo", action="append", default=None, help="git repository to measure (repeatable)")
    rv = rep_sub.add_parser("verify", help="Check that each figure of a report leads to its source")
    rv.add_argument("report_json", help="JSON report (what `report weekly --out` writes)")

    dep_p = sub.add_parser("deploy", help="Check the adapters, or deploy them to the runtimes")
    dep_p.add_argument("--dry-run", action="store_true", help="Only compare hashes, without writing")
    dep_p.add_argument("--rollback", action="store_true", help="Undo the last recorded deploy")
    dep_p.add_argument("--to", default=None, help="Timestamp of the snapshot to roll back to")
    dep_p.add_argument("--home", default=None, help="Another home folder")

    inst_p = sub.add_parser("install", help="Install the harness in your home folder: config, policy, adapters, hooks and "
                                            "skills, with a backup")
    inst_p.add_argument("--profile", choices=VALID_PROFILES, default=None,
                        help="general or projects (default: the one already compiled, or general)")
    inst_p.add_argument("--overlay", default=None, help="Private overlay to write in ~/.harness/config.toml")
    uninst_p = sub.add_parser("uninstall", help="Remove what install added and give back what was there")
    uninst_p.add_argument("--restore-backup", action="store_true",
                          help="Go back to the backup of the last run of install")

    mir_p = sub.add_parser("mirror", help="Local mirror of the repository of the harness")
    mir_sub = mir_p.add_subparsers(dest="mirror_cmd", required=True)
    mir_sync = mir_sub.add_parser("sync", help="Create or update the git mirror of the source repository")
    mir_sync.add_argument("--json", action="store_true", help="Print JSON")

    logs_p = sub.add_parser("logs", help="Logs of the harness: compress the old ones, delete nothing")
    logs_sub = logs_p.add_subparsers(dest="logs_cmd", required=True)
    logs_arch = logs_sub.add_parser("archive", help="Compress into harness-data the logs over the size limit")
    logs_arch.add_argument("--max-mb", type=int, default=64, help="Size limit of a live log, in MB (default 64)")

    pp_p = sub.add_parser("prepush", help="Pre-push check in shadow mode: reads the refs from stdin; `install --repo <path>`")
    pp_p.add_argument("rest", nargs=argparse.REMAINDER)

    prv_p = sub.add_parser("privacy", help="Find personal data and secrets before they are published")
    prv_sub = prv_p.add_subparsers(dest="privacy_cmd", required=True)
    prv_scan = prv_sub.add_parser("scan", help="Scan the tracked files; prints `path:line: kind`, never the value")
    prv_scan.add_argument("--dir", default=None, metavar="DIR", help="Scan every file of a folder instead")
    prv_scan.add_argument("--history", action="store_true", help="Also scan every file version reachable from HEAD")
    prv_scan.add_argument("--metadata", action="store_true", help="Also scan commit authors, committers and messages")
    prv_scan.add_argument("--base", default=None, metavar="COMMIT",
                          help="With --history or --metadata, leave out what this commit or branch already has")
    prv_scan.add_argument("--pre-push", nargs=2, default=None, metavar=("REMOTE", "URL"),
                          help="Scan only what a push sends (git pre-push hook: refs on stdin)")
    prv_hook = prv_sub.add_parser("install-hook", help="Write a pre-push hook that blocks a push with findings")
    prv_hook.add_argument("--chain", action="store_true", help="Keep an existing pre-push hook and run it first")
    for prv_x in (prv_scan, prv_hook):
        prv_src = prv_x.add_mutually_exclusive_group()
        prv_src.add_argument("--denylist", default=None, metavar="FILE",
                             help="Private list (default: privacy/denylist.txt of your overlay)")
        prv_src.add_argument("--generic", action="store_true", help="Use only the built-in patterns")

    rev_p = sub.add_parser("review-pr", formatter_class=argparse.RawDescriptionHelpFormatter,
                           help="Review the diff of a pull request with an isolated Claude and comment the report on it",
                           description="Reviews the diff of a pull request with an isolated Claude and comments the report on it.\n"
                                       "It needs no clone. Run it from a folder that is not one:\n\n"
                                       "    py -P -X utf8 -m harness review-pr <n> -R owner/name\n\n"
                                       "Never run it while the branch of the pull request is checked out in the folder you are in, or\n"
                                       "in the one your harness is installed from: Python would load the harness of that branch, with\n"
                                       "your GitHub credential, and any check in it would be the author's too.")
    rev_p.add_argument("number", type=_positive_int, help="Number of the pull request")
    rev_p.add_argument("-R", "--repo", default=None, metavar="OWNER/NAME",
                       help="Repository (default: [public_repo] repo of your overlay)")
    rev_p.add_argument("--dry-run", action="store_true", help="Do everything except publishing, and print the comment")

    repo_p = sub.add_parser("repo", help="Protect the default branch of a GitHub repository, or check that it is protected")
    repo_sub = repo_p.add_subparsers(dest="repo_cmd", required=True)
    repo_prot = repo_sub.add_parser("protect", help="Show the ruleset that the default branch needs; --apply writes it")
    repo_prot.add_argument("--apply", action="store_true", help="Create or update the ruleset on GitHub")
    repo_check = repo_sub.add_parser(
        "check-protection", help="Exit 0 if the default branch is protected, 1 with each difference, 2 if GitHub did not say")
    for repo_x in (repo_prot, repo_check):
        repo_x.add_argument("-R", "--repo", default=None, metavar="OWNER/NAME",
                            help="Repository (default: [public_repo] repo of your overlay)")

    mando_p = sub.add_parser("mando", help="Summary of the harness: doctor, guards, policy, permissions and SIM")
    mando_p.add_argument("--json", action="store_true", help="Print JSON")

    hook_p = sub.add_parser("hook", help="Run the hook bridge on stdin and stdout")
    hook_p.add_argument("runtime", help="Name or alias of the driver in adapters/drivers/*.json")
    hook_p.add_argument("event", help="Canonical event, or the native one of the driver")
    hook_p.add_argument("--trust-tier", choices=TRUST_TIERS, default="trusted_local")
    hook_p.add_argument("--drivers-dir", default=None)

    sub.add_parser("mcp", help="Start the read-only MCP server on stdio")

    ntf_p = sub.add_parser(
        "notify-claude",
        help="Wake an idle Claude Code session with a message (a single-use `claude -p`)",
    )
    ntf_p.add_argument("session", help="Name or id (local_…) of the target session")
    ntf_p.add_argument("text", help="Text of the message (it informs, it does not authorize)")
    ntf_p.add_argument("--origin", default="antigravity", help="Who sends the message")
    ntf_p.add_argument("--model", default="haiku")
    ntf_p.add_argument("--timeout", type=int, default=120)
    ntf_p.add_argument("--json", action="store_true", help="Print JSON")

    dec_p = sub.add_parser("decide", help="Manage your decisions; a new one supersedes the one on the same topic")
    dec_p.add_argument("--root", default=None, help="Another root of the harness")
    dec_sub = dec_p.add_subparsers(dest="decide_cmd", required=True)

    dec_list = dec_sub.add_parser("list", help="List the decisions")
    dec_list.add_argument("--domain", choices=VALID_DOMAINS, default=None)
    dec_list.add_argument("--status", choices=("active", "superseded", "retired", "all"), default="active")
    dec_list.add_argument("--json", action="store_true")

    dec_set = dec_sub.add_parser("set", help="Record a decision and supersede the previous one on the same topic")
    dec_set.add_argument("topic_key")
    dec_set.add_argument("--domain", choices=VALID_DOMAINS, required=True)
    dec_set.add_argument("--title", required=True)
    dec_set.add_argument("--reason", required=True)
    dec_set.add_argument("--spec-json", default="{}")
    dec_set.add_argument("--source", default="owner_chat")
    dec_set.add_argument("--ghost-token", action="append", default=[])
    dec_set.add_argument("--layer", choices=("base", "overlay"), default=None,
                         help="Where to write (default: overlay if there is one, base if not)")
    dec_set.add_argument("--no-compile", action="store_true")
    dec_set.add_argument("--json", action="store_true")

    dec_ret = dec_sub.add_parser("retire", help="Retire a topic and record the words that should not come back")
    dec_ret.add_argument("topic_key")
    dec_ret.add_argument("--reason", required=True)
    dec_ret.add_argument("--domain", choices=VALID_DOMAINS, default=None)
    dec_ret.add_argument("--ghost-token", action="append", default=[])
    dec_ret.add_argument("--source", default="owner_chat")
    dec_ret.add_argument("--layer", choices=("base", "overlay"), default=None,
                         help="Where to retire it (default: overlay if there is one, base if not)")
    dec_ret.add_argument("--no-compile", action="store_true")
    dec_ret.add_argument("--json", action="store_true")

    dec_hist = dec_sub.add_parser("history", help="Show the history of a topic")
    dec_hist.add_argument("topic_key")
    dec_hist.add_argument("--json", action="store_true")

    pol_p = sub.add_parser("policy", help="Compile and verify the policy, and sweep for retired topics")
    pol_p.add_argument("--root", default=None, help="Another root of the harness")
    pol_sub = pol_p.add_subparsers(dest="policy_cmd", required=True)

    pol_comp = pol_sub.add_parser("compile", help="Compile decisions.json and its AGENTS.md into the compiled folder (machine state or overlay)")
    pol_comp.add_argument("--json", action="store_true")
    pol_comp.add_argument("--allow-empty", action="store_true",
                          help="Allow an empty policy to replace a compiled one that has decisions")

    pol_ver = pol_sub.add_parser("verify", help="Check for contradictions, broken chains, compiled files out of date, size and retired topics")
    pol_ver.add_argument("--json", action="store_true")

    pol_sweep = pol_sub.add_parser("sweep", help="Look for mentions of retired topics in a file or folder")
    pol_sweep.add_argument("--target", required=True)
    pol_sweep.add_argument("--json", action="store_true")

    mem_p = sub.add_parser("memory", help="Migrate and purge the durable memory")
    mem_sub = mem_p.add_subparsers(dest="memory_cmd", required=True)
    mem_mig = mem_sub.add_parser("migrate", help="Migrate Markdown facts, leaving out the retired ones")
    mem_mig.add_argument("--from", dest="from_dirs", action="append", required=True)
    mem_mig.add_argument("--dry-run", action="store_true")
    mem_mig.add_argument("--json", action="store_true")
    mem_prg = mem_sub.add_parser("purge", help="Archive the facts about retired topics")
    mem_prg.add_argument("--apply", action="store_true", help="Move them to _archive/ (default: only list them)")
    mem_prg.add_argument("--include-body", action="store_true")
    mem_prg.add_argument("--json", action="store_true")

    drm_p = sub.add_parser("dream", help="Proposals that consolidate the memory")
    drm_sub = drm_p.add_subparsers(dest="dream_cmd", required=True)
    drm_lst = drm_sub.add_parser("list", help="List the pending proposals")
    drm_lst.add_argument("--json", action="store_true")
    drm_val = drm_sub.add_parser("validate", help="Check the citations, the taint and the contradictions")
    drm_val.add_argument("proposal_id")
    drm_val.add_argument("--json", action="store_true")
    drm_pro = drm_sub.add_parser("promote", help="Promote a proposal after your explicit approval")
    drm_pro.add_argument("proposal_id")
    drm_pro.add_argument("--approve-phrase", required=True, help="Your exact words that approve it (8 characters or more)")
    drm_pro.add_argument("--turn", default="", help="owner_turn_hash of your message that contains them")
    drm_pro.add_argument("--json", action="store_true")

    cnt_p = sub.add_parser("continuity", help="Query and search the memory shared by sessions and agents")
    cnt_sub = cnt_p.add_subparsers(dest="continuity_cmd", required=True)
    cnt_shw = cnt_sub.add_parser("show", help="Show the automatic brief of a project and branch")
    cnt_shw.add_argument("--cwd", default=None)
    cnt_shw.add_argument("--json", action="store_true")
    cnt_src = cnt_sub.add_parser("search", help="Search the activity of earlier sessions (any runtime)")
    cnt_src.add_argument("query")
    cnt_src.add_argument("--project", default=None)
    cnt_src.add_argument("--limit", type=int, default=5)
    cnt_src.add_argument("--json", action="store_true")

    return parser, sub


def main(argv: list[str] | None = None) -> int:
    parser, sub = build_parser()

    # Un subcomando del núcleo (`hook`, `doctor`...) no carga plugins: solo lo que no es del núcleo puede venir de uno.
    first = next(iter(sys.argv[1:] if argv is None else argv), None)
    if first not in sub.choices:
        _add_plugin_subcommands(sub)

    args = parser.parse_args(argv)
    plugin_handler = getattr(args, "plugin_handler", None)
    if plugin_handler is not None:  # subcomando de un plugin: su `cli` lo enlaza con `set_defaults(plugin_handler=...)`
        return int(plugin_handler(args))
    if args.command == "doctor":
        return _cmd_doctor(as_json=args.json, do_fix=args.fix, ci=args.ci)
    if args.command == "paths":
        return _cmd_paths()
    if args.command == "config":
        return _cmd_config(args.config_cmd)
    if args.command == "sim":
        if args.sim_cmd == "list":
            return _cmd_sim_list()
        if args.sim_cmd == "owner-turns":
            return _cmd_sim_owner_turns(args.limit, args.json, args.record)
        if args.sim_cmd == "seed":
            return _cmd_sim_seed(include_all=args.all)
        if args.sim_cmd == "measure":
            return _cmd_sim_measure(args.reps, args.json)
    if args.command == "knowledge" and args.knowledge_cmd == "lint":
        return _cmd_knowledge_lint(args.root)
    if args.command == "knowledge" and args.knowledge_cmd == "guards":
        return _cmd_knowledge_guards(args.check)
    if args.command == "knowledge" and args.knowledge_cmd == "translations":
        return _cmd_knowledge_translations(args.stamp)
    if args.command == "knowledge" and args.knowledge_cmd == "capabilities":
        return _cmd_knowledge_capabilities(args.check)
    if args.command == "knowledge" and args.knowledge_cmd == "install-guide":
        return _cmd_knowledge_install_guide(args.check)
    if args.command == "knowledge" and args.knowledge_cmd == "evidence":
        return _cmd_knowledge_evidence(args.check)
    if args.command == "knowledge" and args.knowledge_cmd == "new":
        return _cmd_knowledge_new(args.kind, args.slug, args.title, args.root)
    if args.command == "dev" and args.dev_cmd == "gate":
        return _cmd_dev_gate(args.no_pytest)
    if args.command == "conformance":
        return _cmd_conformance_run(args.suite, as_json=args.json)
    if args.command == "fp":
        return _cmd_fp_mark(args.decision_id, args.quote, args.turn)
    if args.command == "fp-report":
        return _cmd_fp_report(args.decision_id, args.reporter)
    if args.command == "fp-review":
        return _cmd_fp_review(args.decision_id, args.reviewer, args.verdict)
    if args.command == "fp-list":
        return _cmd_fp_list(args.limit)
    if args.command == "fp-rate":
        return _cmd_fp_rate(args.guard, args.json, args.source)
    if args.command == "report":
        if args.report_cmd == "verify":
            return _cmd_report_verify(args.report_json)
        return _cmd_report_weekly(args.weeks, args.until, args.json, args.out, args.repo)
    if args.command == "deploy":
        return _cmd_deploy(
            dry_run=args.dry_run,
            home=args.home,
            do_rollback=args.rollback,
            stamp=args.to,
        )
    if args.command == "install":
        return _cmd_install(args.profile, args.overlay)
    if args.command == "uninstall":
        return _cmd_uninstall(args.restore_backup)
    if args.command == "logs" and args.logs_cmd == "archive":
        from harness.observability.log_archive import archive_logs

        _lp = resolve_paths()
        results = archive_logs(_lp.logs_dir(), _lp.data_root / "logs-archive", max_bytes=args.max_mb * 1024 * 1024)
        for r in results:
            if r.action != "skipped":
                print(f"[logs] {r.name}: {r.action} {r.detail}")
        return 1 if any(r.action == "error" for r in results) else 0
    if args.command == "mirror" and args.mirror_cmd == "sync":
        return _cmd_mirror_sync(args.json)
    if args.command == "prepush":
        from harness.governance.prepush import main_cli as _prepush_main

        _pp_paths = resolve_paths()
        return _prepush_main(args.rest, _pp_paths.state_root, _pp_paths.code_root)
    if args.command == "privacy":
        from harness.execution.paths import code_root_of_package
        from harness.governance.privacy_scan import run as _privacy_run

        return _privacy_run(args, code_root_of_package())
    if args.command == "review-pr":
        from harness.governance.review_pr import run as _review_pr_run

        return _review_pr_run(args)
    if args.command == "repo":
        from harness.governance.repo_protection import run as _repo_run

        return _repo_run(args)
    if args.command == "mando":
        return _cmd_mando(as_json=args.json)
    if args.command == "hook":
        return _cmd_hook_safe(
            args.runtime,
            args.event,
            trust_tier=args.trust_tier,
            drivers_dir=Path(args.drivers_dir) if args.drivers_dir else None,
        )
    if args.command == "mcp":
        return _cmd_mcp()
    if args.command == "notify-claude":
        from harness.tools import notify

        try:
            res = notify.notify_claude(
                args.session, args.text, origin=args.origin, model=args.model, timeout_s=args.timeout
            )
        except ValueError as exc:
            res = notify.NotifyResult(False, f"invalid_input: {exc}")
        if args.json:
            print(json.dumps(res.to_dict(), ensure_ascii=False))
        else:
            print(f"{'delivered' if res.delivered else 'NOT delivered'}: {res.reason} ({res.seconds:.1f} s)")
        return 0 if res.delivered else 1
    if args.command == "decide":
        if args.decide_cmd == "list":
            return _cmd_decide_list(args.root, args.domain, args.status, args.json)
        if args.decide_cmd == "set":
            return _cmd_decide_set(
                args.root,
                args.topic_key,
                args.domain,
                args.title,
                args.reason,
                args.spec_json,
                args.source,
                args.ghost_token,
                not args.no_compile,
                args.json,
                args.layer,
            )
        if args.decide_cmd == "retire":
            return _cmd_decide_retire(
                args.root,
                args.topic_key,
                args.reason,
                args.domain,
                args.ghost_token,
                args.source,
                not args.no_compile,
                args.json,
                args.layer,
            )
        if args.decide_cmd == "history":
            return _cmd_decide_history(args.root, args.topic_key, args.json)
    if args.command == "policy":
        if args.policy_cmd == "compile":
            return _cmd_policy_compile(args.root, args.json, args.allow_empty)
        if args.policy_cmd == "verify":
            return _cmd_policy_verify(args.root, args.json)
        if args.policy_cmd == "sweep":
            return _cmd_policy_sweep(args.root, args.target, args.json)
    if args.command == "memory":
        if args.memory_cmd == "migrate":
            return _cmd_memory_migrate(args.from_dirs, args.dry_run, args.json)
        if args.memory_cmd == "purge":
            return _cmd_memory_purge(args.apply, args.include_body, args.json)
    if args.command == "dream":
        if args.dream_cmd == "list":
            return _cmd_dream_list(args.json)
        if args.dream_cmd == "validate":
            return _cmd_dream_validate(args.proposal_id, args.json)
        if args.dream_cmd == "promote":
            return _cmd_dream_promote(args.proposal_id, args.approve_phrase, args.turn, args.json)
    if args.command == "continuity":
        if args.continuity_cmd == "show":
            return _cmd_continuity_show(args.cwd, args.json)
        if args.continuity_cmd == "search":
            return _cmd_continuity_search(args.query, args.project, args.limit, args.json)
    return 2


if __name__ == "__main__":
    sys.exit(main())
