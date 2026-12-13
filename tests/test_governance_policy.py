from __future__ import annotations

import json
import shutil
from pathlib import Path

from harness.__main__ import main as cli_main
from harness.context.memory import MemoryFact, MemoryStore
from harness.execution.paths import HarnessPaths, resolve_paths
from harness.governance.guards import (
    build_default_registry,
    make_tests_integrity_guard,
    make_veto_guard,
)
from harness.governance.policy import (
    MAX_COMPILED_AGENTS_BYTES,
    DecisionStore,
    compile_policy,
    sweep_ghosts,
    verify_policy,
)
from harness.lifecycle.skills import SkillMeta, filter_active_skills
from harness.observability.doctor import _declared_extra_checks, run_doctor, select_checks
from harness.tools.events import DecisionKind, EventType, HarnessEvent, RuntimeKind


def _seed_minimal_repo(tmp_path: Path) -> Path:
    src = Path(__file__).resolve().parents[1]
    dst = tmp_path / "repo"
    shutil.copytree(src / "harness", dst / "harness", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(src / "docs", dst / "docs")
    (dst / "AGENTS.md").write_text((src / "AGENTS.md").read_text(encoding="utf-8"), encoding="utf-8")
    (dst / "adapters").mkdir(parents=True, exist_ok=True)
    (dst / "skills").mkdir(parents=True, exist_ok=True)
    (dst / "skills" / "manifest.json").write_text(
        json.dumps({"keep_core": ["verify-change"]}, indent=2),
        encoding="utf-8",
    )
    return dst


BASE_PROFILES = {"profiles": ["general", "projects"]}  # C12: toda decisión de la base lleva marca

def _paths(root: Path, tmp_path: Path) -> HarnessPaths:
    """Rutas de prueba: ledger en `root`, compilado en un `state_root` temporal (fuera del árbol)."""
    return HarnessPaths(
        code_root=root,
        state_root=tmp_path / "state",
        memory_root=tmp_path / "memory",
        data_root=tmp_path / "data",
    )


def test_cascading_supersession_and_live_guard_behavior(tmp_path: Path) -> None:
    root = _seed_minimal_repo(tmp_path)
    paths = _paths(root, tmp_path)
    dec_path = paths.base_ledger()
    comp_dir = paths.compiled_dir()
    agents_md = paths.agents_md_out()
    store = DecisionStore(dec_path)

    # 1. Inicialmente prohíbe editar tests en el repo
    d1, rep1 = store.set_decision(
        "perm.edit_tests",
        "permission",
        "No editar tests",
        {"mode": "deny_all"},
        "Regla estricta inicial",
    )
    assert rep1 == []
    assert d1.id == "DEC-001"
    compile_policy(dec_path, comp_dir, agents_md_path=agents_md)

    guard = make_tests_integrity_guard(
        repo_root=root,
        compiled_permissions_path=comp_dir / "permissions.json",
    )
    valid_edit = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        tool_name="Edit",
        tool_input={
            "file_path": str(root / "tests" / "test_pricing.py"),
            "old_string": "assert price(10) == 10",
            "new_string": "assert price(10) == 12",
        },
    )
    assert guard(valid_edit).decision is DecisionKind.DENY

    # 2. Dueño cambia de opinión: permite editar con anti-debilitamiento
    d2, rep2 = store.set_decision(
        "perm.edit_tests",
        "permission",
        "Permitir editar tests validados",
        {"mode": "allow_with_anti_weakening"},
        "Permiso permanente 2026-11-09",
    )
    assert len(rep2) == 1 and rep2[0].status == "superseded" and rep2[0].superseded_by == d2.id
    assert d2.supersedes == d1.id
    compile_policy(dec_path, comp_dir, agents_md_path=agents_md)

    # La misma guarda ya construida refleja al instante el cambio tras recompilar
    assert guard(valid_edit).decision is DecisionKind.ALLOW
    weakening_edit = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        tool_name="Edit",
        tool_input={
            "file_path": str(root / "tests" / "test_pricing.py"),
            "old_string": "assert price(10) == 10",
            "new_string": "pass",
        },
    )
    assert guard(weakening_edit).decision is DecisionKind.DENY

    # 3. Nuevo cambio de opinión: solo 1 activa en todo el historial
    d3, rep3 = store.set_decision(
        "perm.edit_tests",
        "permission",
        "Permitir todo",
        {"mode": "allow_all"},
        "Relajación temporal",
    )
    assert len(rep3) == 1 and rep3[0].id == d2.id and d3.supersedes == d2.id
    hist = store.history("perm.edit_tests")
    assert [h.status for h in hist] == ["superseded", "superseded", "active"]
    compile_policy(dec_path, comp_dir, agents_md_path=agents_md)
    assert guard(weakening_edit).decision is DecisionKind.ALLOW


def test_veto_match_scope_prevents_markdown_false_positive(tmp_path: Path) -> None:
    root = _seed_minimal_repo(tmp_path)
    paths = _paths(root, tmp_path)
    dec_path = paths.base_ledger()
    comp_dir = paths.compiled_dir()
    store = DecisionStore(dec_path)
    store.set_decision(
        "veto.blocked_tool",
        "veto",
        "Herramienta prohibida",
        {
            "text": "Herramienta bloqueada",
            "pattern": r"(?i)\bforbiddenctl\s+run\b|\.forbidden/config\.toml",
            "match_scope": "config",
        },
        "Veto solo para ejecución y archivos de config",
    )
    compile_policy(dec_path, comp_dir, agents_md_path=paths.agents_md_out())

    guard = make_veto_guard(compiled_vetos_path=comp_dir / "vetos.json")

    # Documentación .md mencionando el comando: ALLOW (0 FP)
    doc_write = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.ANTIGRAVITY,
        tool_name="Write",
        tool_input={
            "file_path": str(root / "docs" / "auditoria.md"),
            "content": "Prohibido usar forbiddenctl run según el veto.",
        },
    )
    assert guard(doc_write).decision is DecisionKind.ALLOW

    # Shell y archivo .toml config: DENY
    shell_exec = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        tool_name="Bash",
        tool_input={"command": "forbiddenctl run --all"},
    )
    toml_write = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.ANTIGRAVITY,
        tool_name="Write",
        tool_input={
            "file_path": str(root / ".forbidden" / "config.toml"),
            "content": "enabled = true",
        },
    )
    assert guard(shell_exec).decision is DecisionKind.DENY
    assert guard(toml_write).decision is DecisionKind.DENY


def test_retire_propagates_to_verify_memory_purge_and_skills_filter(tmp_path: Path) -> None:
    root = _seed_minimal_repo(tmp_path)
    paths = _paths(root, tmp_path)
    dec_path = paths.base_ledger()
    comp_dir = paths.compiled_dir()
    agents_md = paths.agents_md_out()
    store = DecisionStore(dec_path)

    store.set_decision(
        "rule.core",
        "rule",
        "Evidencia",
        {"order": 1, "label": "Evidencia", "directive": "Verifica en vivo siempre.", **BASE_PROFILES},
        "Base",
    )
    store.retire_topic(
        "project.ghostproj",
        "Proyecto cerrado",
        domain="project",
        ghost_tokens=["ghostproj"],
        tombstone_spec=BASE_PROFILES,
    )
    store.retire_topic(
        "skill.old-persona-skill",
        "Falló 3 evals",
        domain="skill",
        ghost_tokens=["old-persona-skill"],
        tombstone_spec=BASE_PROFILES,
    )
    compile_policy(paths.decision_layers(), comp_dir, profile=paths.profile, agents_md_path=agents_md)

    # Limpio pasa VERDE
    assert verify_policy(paths).ok is True

    # Si alguien reintroduce un fantasma en skills/manifest.json o en el AGENTS.md compilado -> ROJO
    (root / "skills" / "manifest.json").write_text(
        json.dumps({"keep_core": ["old-persona-skill"]}, indent=2),
        encoding="utf-8",
    )
    bad = verify_policy(paths)
    assert bad.ok is False
    by_name = {c.name: c for c in bad.checks}
    assert by_name["no_retired_ghosts"].ok is False

    # Restaurar limpio y probar sweep_ghosts + MemoryStore.purge_retired + filter_active_skills
    (root / "skills" / "manifest.json").write_text(
        json.dumps({"keep_core": ["adversarial-invariants"]}, indent=2),
        encoding="utf-8",
    )
    assert verify_policy(paths).ok is True

    stale_doc = tmp_path / "stale_notes.md"
    stale_doc.write_text("Todavía usamos ghostproj aquí.\n", encoding="utf-8")
    hits = sweep_ghosts(stale_doc, comp_dir / "catalog_filters.json")
    assert len(hits) == 1 and hits[0].token == "ghostproj"

    mem = MemoryStore(tmp_path / "facts")
    mem.save(MemoryFact(id="active-fact", title="Hecho vivo", domain="demo", body="Vigente"))
    mem.save(MemoryFact(id="old-fact", title="Nota ghostproj", domain="ghostproj", body="Vieja"))
    mem.rebuild_index(exclude_domains={"ghostproj"})
    assert "old-fact" not in (tmp_path / "facts" / "index.md").read_text(encoding="utf-8")

    dry = mem.purge_retired({"ghostproj"}, dry_run=True)
    assert dry == ["old-fact"]
    assert (tmp_path / "facts" / "old-fact.md").is_file()
    purged = mem.purge_retired({"ghostproj"}, dry_run=False)
    assert purged == ["old-fact"]
    assert not (tmp_path / "facts" / "old-fact.md").is_file()
    assert (tmp_path / "facts" / "_archive" / "old-fact.md").is_file()

    skills = [
        SkillMeta("old-persona-skill", "desc", tmp_path / "a.md", 10, 4),
        SkillMeta("verify-change", "desc", tmp_path / "b.md", 10, 4),
    ]
    filters = json.loads((comp_dir / "catalog_filters.json").read_text(encoding="utf-8"))
    active_skills = filter_active_skills(skills, filters["retired_skills"])
    assert [s.name for s in active_skills] == ["verify-change"]


def test_verify_policy_detects_duplicate_active_and_manual_drift(tmp_path: Path) -> None:
    root = _seed_minimal_repo(tmp_path)
    paths = _paths(root, tmp_path)
    dec_path = paths.base_ledger()
    comp_dir = paths.compiled_dir()
    agents_md = paths.agents_md_out()
    store = DecisionStore(dec_path)
    store.set_decision(
        "rule.one",
        "rule",
        "Regla 1",
        {"order": 1, "label": "Regla", "directive": "Cero duplicados.", **BASE_PROFILES},
        "Base",
    )
    compile_policy(paths.decision_layers(), comp_dir, profile=paths.profile, agents_md_path=agents_md)
    assert verify_policy(paths).ok is True

    # Deriva manual sobre el AGENTS.md compilado sin recompilar -> compiled_sync ROJO
    agents_md.write_text("# editado a mano\n", encoding="utf-8")
    drift = verify_policy(paths)
    assert drift.ok is False
    assert {c.name: c.ok for c in drift.checks}["compiled_sync"] is False

    # Recompilar arregla
    compile_policy(paths.decision_layers(), comp_dir, profile=paths.profile, agents_md_path=agents_md)
    assert verify_policy(paths).ok is True

    # Inyectar 2 activas del mismo topic_key directamente -> ROJO
    raw = json.loads(dec_path.read_text(encoding="utf-8"))
    dup = dict(raw[0])
    dup["id"] = "DEC-999"
    raw.append(dup)
    dec_path.write_text(json.dumps(raw, indent=2), encoding="utf-8")
    dup_rep = verify_policy(paths)
    assert dup_rep.ok is False
    assert {c.name: c.ok for c in dup_rep.checks}["unique_active_topics"] is False


def test_cli_decide_and_policy_end_to_end_and_live_repo(
    tmp_path: Path, capsys, monkeypatch, seed_mirror, live_overlay
) -> None:
    monkeypatch.delenv("HARNESS_OVERLAY", raising=False)  # la parte sintética escribe en la base de `root`
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    root = _seed_minimal_repo(tmp_path)
    assert (
        cli_main(
            [
                "decide",
                "--root",
                str(root),
                "set",
                "rule.solo",
                "--domain",
                "rule",
                "--title",
                "Regla CLI",
                "--reason",
                "Prueba E2E",
                "--spec-json",
                '{"order": 1, "label": "CLI", "directive": "Todo compila.", "profiles": ["general", "projects"]}',
            ]
        )
        == 0
    )
    assert (
        cli_main(
            [
                "decide",
                "--root",
                str(root),
                "retire",
                "project.obsolete",
                "--domain",
                "project",
                "--reason",
                "Ya no va",
                "--ghost-token",
                "obsolete-proj",
            ]
        )
        == 0
    )
    assert cli_main(["decide", "--root", str(root), "history", "rule.solo"]) == 0
    assert cli_main(["policy", "--root", str(root), "verify"]) == 0
    capsys.readouterr()

    # Verificar el repo vivo real de Harness v2 con una copia de la capa del dueño (Fase 2: su ledger vive ahí):
    # compila fuera del árbol y verifica en VERDE
    live_root = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("HARNESS_OVERLAY", str(live_overlay) if live_overlay is not None else "none")
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "live_state"))
    assert cli_main(["policy", "--root", str(live_root), "compile"]) == 0
    assert cli_main(["policy", "--root", str(live_root), "verify"]) == 0
    live_paths = resolve_paths(live_root)
    expected_compiled = live_overlay / "compiled" if live_overlay is not None else tmp_path / "live_state" / "compiled"
    assert live_paths.compiled_dir() == expected_compiled.resolve()
    rep = verify_policy(live_paths)
    assert rep.ok is True
    assert len(live_paths.agents_md_out().read_text(encoding="utf-8").encode("utf-8")) <= MAX_COMPILED_AGENTS_BYTES

    monkeypatch.setenv("HARNESS_DATA_ROOT", str(tmp_path / "data"))
    seed_mirror(live_root, tmp_path / "data")
    # `ci=True`: la prueba es hermética y no lee el home de quien la corre; los chequeos de máquina tienen sus
    # propias pruebas con un home de juguete.
    doc = run_doctor(ci=True)
    assert doc.ok is True
    assert [c.name for c in doc.checks] == [s.name for s in select_checks(_declared_extra_checks(resolve_paths()),
                                                                          ci=True)]

    reg = build_default_registry(repo_root=live_root, compiled_policy_dir=live_paths.compiled_dir())
    assert "veto_guard" in [g.id for g in reg.list_guards()]


def test_constitution_budget_counts_text_not_windows_line_endings(tmp_path: Path) -> None:
    """Git baja el archivo con CRLF en Windows: el tope mide lo que lee el agente, igual que la huella."""
    paths = _paths(_seed_minimal_repo(tmp_path), tmp_path)
    agents_md = paths.agents_md_out()
    store = DecisionStore(paths.base_ledger())
    store.set_decision("rule.solo", "rule", "Solo", {"label": "Solo", "directive": "Una.", **BASE_PROFILES}, "prueba")
    compile_policy(paths.base_ledger(), paths.compiled_dir(), agents_md_path=agents_md)
    text = agents_md.read_text(encoding="utf-8")
    size = len(text.encode("utf-8"))

    agents_md.write_bytes(text.replace("\n", "\r\n").encode("utf-8"))
    by_name = {c.name: c for c in verify_policy(paths, max_agents_bytes=size).checks}
    assert by_name["constitution_budget"].ok
    by_name = {c.name: c for c in verify_policy(paths, max_agents_bytes=size - 1).checks}
    assert not by_name["constitution_budget"].ok
