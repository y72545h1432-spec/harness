"""Ledger por capas (C3, Q2): base pública + capa del dueño, compiladas a `compiled_dir()`.

Todo con ledgers sintéticos en `tmp_path`: nunca se lee ni se escribe el ledger del dueño."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from harness.__main__ import main as cli_main
from harness.execution.paths import HarnessPaths
from harness.governance.policy import (
    LayeredDecisionStore,
    compile_policy,
    verify_policy,
)

BOTH = {"profiles": ["general", "projects"]}


def _dec(id_: str, topic: str, domain: str = "rule", status: str = "active", **extra) -> dict:
    row = {
        "id": id_,
        "topic_key": topic,
        "domain": domain,
        "title": extra.pop("title", topic),
        "status": status,
        "spec": extra.pop("spec", {}),
        "reason": "prueba",
        "source": "test",
        "decided_at": "2026-12-01T00:00:00+00:00",
        "supersedes": "",
        "superseded_by": "",
        "superseded_at": "",
        "retired_at": "",
        "ghost_tokens": [],
        "reversible": True,
    }
    row.update(extra)
    return row


def _write(path: Path, rows: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _layout(tmp_path: Path, base_rows: list[dict], overlay_rows: list[dict] | None, profile: str = "general"):
    """Repo con ledger base y, si `overlay_rows` no es None, una capa con el suyo."""
    code = tmp_path / "code"
    _write(code / "policy" / "decisions.json", base_rows)
    overlay = None
    if overlay_rows is not None:
        overlay = tmp_path / "overlay"
        (overlay).mkdir(parents=True, exist_ok=True)
        (overlay / "overlay.toml").write_text("", encoding="utf-8")
        _write(overlay / "policy" / "decisions.json", overlay_rows)
    return HarnessPaths(
        code_root=code,
        state_root=tmp_path / "state",
        memory_root=tmp_path / "memory",
        data_root=tmp_path / "data",
        overlay_root=overlay,
        profile=profile,
    )


def _compile(paths: HarnessPaths) -> dict:
    return compile_policy(
        paths.decision_layers(), paths.compiled_dir(), profile=paths.profile, agents_md_path=paths.agents_md_out()
    )


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# --- LayeredDecisionStore -------------------------------------------------------------------------------------------


def test_next_id_base_vacia_empieza_en_base_001(tmp_path):
    paths = _layout(tmp_path, [], [])
    store = LayeredDecisionStore(paths.decision_layers())
    first, _ = store.set("rule.a", "rule", "A", dict(BOTH), "r", layer="base")
    second, _ = store.set("rule.b", "rule", "B", dict(BOTH), "r", layer="base")
    assert (first.id, second.id) == ("BASE-001", "BASE-002")


def test_next_id_de_la_capa_sigue_su_numeracion_dec(tmp_path):
    paths = _layout(tmp_path, [], [_dec("DEC-005", "rule.x"), _dec("DEC-127", "rule.y")])
    store = LayeredDecisionStore(paths.decision_layers())
    created, _ = store.set("rule.z", "rule", "Z", {}, "r", layer="overlay")
    assert created.id == "DEC-128"
    tomb = store.retire_topic("project.gone", "r", domain="project", layer="overlay")
    assert [t.id for t in tomb] == ["DEC-129"]


def test_capa_desconocida_es_error_claro(tmp_path):
    paths = _layout(tmp_path, [], None)
    store = LayeredDecisionStore(paths.decision_layers())
    with pytest.raises(ValueError, match="overlay"):
        store.set("rule.a", "rule", "A", {}, "r", layer="overlay")


def test_la_capa_reemplaza_por_topic_key(tmp_path):
    paths = _layout(
        tmp_path,
        [_dec("BASE-001", "rule.shared", spec={**BOTH, "directive": "base"}), _dec("BASE-002", "rule.only_base", spec=BOTH)],
        [_dec("DEC-001", "rule.shared", spec={"directive": "dueño"})],
    )
    active = LayeredDecisionStore(paths.decision_layers()).active()
    assert set(active) == {"rule.shared", "rule.only_base"}
    assert active["rule.shared"].id == "DEC-001"
    assert active["rule.only_base"].id == "BASE-002"


def test_retired_en_la_capa_apaga_el_tema_base(tmp_path):
    paths = _layout(
        tmp_path,
        [_dec("BASE-001", "project.old", domain="project", spec=BOTH)],
        [_dec("DEC-001", "project.old", domain="project", status="retired", ghost_tokens=["oldproj"])],
    )
    active = LayeredDecisionStore(paths.decision_layers()).active()
    assert "project.old" not in active
    _compile(paths)
    filters = json.loads((paths.compiled_dir() / "catalog_filters.json").read_text(encoding="utf-8"))
    assert "project.old" not in filters["active_projects"]
    assert filters["retired_projects"] == ["old"]


def test_history_base_y_luego_capa(tmp_path):
    paths = _layout(
        tmp_path,
        [_dec("BASE-001", "rule.shared", spec=BOTH)],
        [_dec("DEC-001", "rule.shared")],
    )
    hist = LayeredDecisionStore(paths.decision_layers()).history("rule.shared")
    assert [d.id for d in hist] == ["BASE-001", "DEC-001"]


def test_load_all_lleva_la_capa(tmp_path):
    paths = _layout(tmp_path, [_dec("BASE-001", "rule.a", spec=BOTH)], [_dec("DEC-001", "rule.b")])
    rows = LayeredDecisionStore(paths.decision_layers()).load_all()
    assert [(layer, d.id) for layer, d in rows] == [("base", "BASE-001"), ("overlay", "DEC-001")]


def test_palabras_fantasma_se_unen_de_las_dos_capas(tmp_path):
    paths = _layout(
        tmp_path,
        [_dec("BASE-001", "skill.a", domain="skill", status="retired", spec=BOTH, ghost_tokens=["skill-a"])],
        [_dec("DEC-001", "skill.b", domain="skill", status="retired", ghost_tokens=["skill-b"])],
    )
    _compile(paths)
    filters = json.loads((paths.compiled_dir() / "catalog_filters.json").read_text(encoding="utf-8"))
    assert filters["retired_skills"] == ["skill-a", "skill-b"]
    assert [t["topic_key"] for t in filters["retired_topics"]] == ["skill.a", "skill.b"]


# --- compile / verify -----------------------------------------------------------------------------------------------


def _synthetic_owner_ledger() -> list[dict]:
    return [
        _dec("DEC-001", "rule.evidence", spec={"order": 1, "label": "Evidencia", "directive": "Comprueba en vivo."}),
        _dec("DEC-002", "lang.chat", domain="rule", spec={"directive": "Español."}),
        _dec("DEC-003", "veto.money", domain="veto", spec={"text": "Sin pagar", "pattern": "pagar", "match_scope": "command"}),
        _dec("DEC-004", "permission.git", domain="permission", spec={"commit": True}),
        _dec("DEC-005", "model.lead", domain="model", spec={"name": "opus"}),
        _dec("DEC-006", "project.alpha", domain="project", spec={"repo": "~/alpha"}),
        _dec("DEC-007", "project.beta", domain="project", status="retired", ghost_tokens=["beta"]),
        _dec("DEC-008", "budget.ram_limits", domain="budget", spec={"floor_gb": 1.5}),
        _dec("DEC-009", "rule.old", status="superseded", superseded_by="DEC-010"),
        _dec("DEC-010", "rule.old", spec={"order": 2, "label": "Nueva", "directive": "La nueva."}, supersedes="DEC-009"),
    ]


def test_capa_unica_y_base_vacia_mas_capa_compilan_igual(tmp_path):
    ledger = _write(tmp_path / "single" / "policy" / "decisions.json", _synthetic_owner_ledger())
    single_out = tmp_path / "single_out"
    compile_policy(ledger, single_out, agents_md_path=single_out / "AGENTS.md")

    paths = _layout(tmp_path / "layered", [], _synthetic_owner_ledger())
    layered = _compile(paths)
    out = paths.compiled_dir()

    for name in ("permissions.json", "vetos.json", "models.json", "catalog_filters.json", "AGENTS.md"):
        assert _sha(single_out / name) == _sha(out / name), name

    single = json.loads((single_out / "manifest.json").read_text(encoding="utf-8"))
    for key in ("compiled_at", "layers", "profile"):
        single.pop(key, None)
        layered.pop(key, None)
    assert single == layered


def test_manifest_gana_layers_y_profile(tmp_path):
    paths = _layout(tmp_path, [], [_dec("DEC-001", "rule.a")])
    manifest = _compile(paths)
    ov_ledger = paths.overlay_root / "policy" / "decisions.json"
    assert manifest["profile"] == "general"
    assert [entry["name"] for entry in manifest["layers"]] == ["base", "overlay"]
    assert manifest["layers"][1]["path"] == str(ov_ledger.resolve())
    assert manifest["layers"][1]["sha256"] == manifest["source_sha256"]
    on_disk = json.loads((paths.compiled_dir() / "manifest.json").read_text(encoding="utf-8"))
    assert on_disk["layers"] == manifest["layers"]


def test_verify_detecta_cada_capa_que_cambio_sin_recompilar(tmp_path):
    paths = _layout(tmp_path, [_dec("BASE-001", "rule.a", spec=BOTH)], [_dec("DEC-001", "rule.b")])
    _compile(paths)
    assert verify_policy(paths).ok

    base_ledger = paths.code_root / "policy" / "decisions.json"
    _write(base_ledger, [_dec("BASE-001", "rule.a", spec=BOTH), _dec("BASE-002", "rule.c", spec=BOTH)])
    rep = verify_policy(paths)
    sync = {c.name: c for c in rep.checks}["compiled_sync"]
    assert not sync.ok and "base" in sync.detail

    _compile(paths)
    assert verify_policy(paths).ok


def test_supersedes_entre_capas_falla_verify_con_el_texto_exacto(tmp_path, monkeypatch, capsys):
    paths = _layout(
        tmp_path,
        [_dec("BASE-001", "rule.shared", spec=BOTH)],
        [_dec("DEC-001", "rule.shared", supersedes="BASE-001")],
    )
    expected = "DEC-001 (overlay) supersedes BASE-001 from layer base: cross-layer supersession is only by topic_key"
    rep = verify_policy(paths)
    assert not rep.ok
    assert any(expected in c.detail for c in rep.checks if not c.ok)
    with pytest.raises(ValueError, match="cross-layer supersession"):
        _compile(paths)

    monkeypatch.setenv("HARNESS_OVERLAY", str(paths.overlay_root))
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(paths.state_root))
    assert cli_main(["policy", "--root", str(paths.code_root), "verify"]) == 1
    assert expected in capsys.readouterr().out


# --- CLI --------------------------------------------------------------------------------------------------------------


def _set_argv(root: Path, *extra: str) -> list[str]:
    return [
        "decide", "--root", str(root), "set", "rule.cli", "--domain", "rule", "--title", "CLI",
        "--reason", "prueba", *extra,
    ]


def test_decide_set_layer_overlay_sin_capa_sale_2(tmp_path, monkeypatch, capsys):
    paths = _layout(tmp_path, [], None)
    monkeypatch.setenv("HARNESS_OVERLAY", "none")
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(paths.state_root))
    ledger = paths.code_root / "policy" / "decisions.json"
    before = ledger.read_bytes()
    assert cli_main(_set_argv(paths.code_root, "--layer", "overlay")) == 2
    assert "overlay" in capsys.readouterr().err
    assert ledger.read_bytes() == before


def test_decide_set_escribe_en_la_capa_por_defecto_y_en_la_base_solo_con_layer_base(tmp_path, monkeypatch):
    paths = _layout(tmp_path, [], [_dec("DEC-041", "rule.x")])
    monkeypatch.setenv("HARNESS_OVERLAY", str(paths.overlay_root))
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(paths.state_root))
    assert cli_main(_set_argv(paths.code_root, "--no-compile")) == 0
    overlay_rows = json.loads((paths.overlay_root / "policy" / "decisions.json").read_text(encoding="utf-8"))
    assert overlay_rows[-1]["id"] == "DEC-042"
    assert json.loads((paths.code_root / "policy" / "decisions.json").read_text(encoding="utf-8")) == []

    assert cli_main(_set_argv(paths.code_root, "--layer", "base", "--spec-json", json.dumps(BOTH))) == 0
    base_rows = json.loads((paths.code_root / "policy" / "decisions.json").read_text(encoding="utf-8"))
    assert [r["id"] for r in base_rows] == ["BASE-001"]
    assert cli_main(["policy", "--root", str(paths.code_root), "verify"]) == 0


def test_decide_set_sin_capa_escribe_en_la_base(tmp_path, monkeypatch):
    paths = _layout(tmp_path, [], None)
    monkeypatch.setenv("HARNESS_OVERLAY", "none")
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(paths.state_root))
    assert cli_main(_set_argv(paths.code_root, "--spec-json", json.dumps(BOTH))) == 0
    rows = json.loads((paths.code_root / "policy" / "decisions.json").read_text(encoding="utf-8"))
    assert [r["id"] for r in rows] == ["BASE-001"]


def test_decide_list_e_history_leen_las_dos_capas(tmp_path, monkeypatch, capsys):
    paths = _layout(tmp_path, [_dec("BASE-001", "rule.shared", spec=BOTH)], [_dec("DEC-001", "rule.shared")])
    monkeypatch.setenv("HARNESS_OVERLAY", str(paths.overlay_root))
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(paths.state_root))
    assert cli_main(["decide", "--root", str(paths.code_root), "history", "rule.shared", "--json"]) == 0
    hist = json.loads(capsys.readouterr().out)
    assert [h["id"] for h in hist] == ["BASE-001", "DEC-001"]
    assert cli_main(["decide", "--root", str(paths.code_root), "list", "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert [d["id"] for d in listed] == ["DEC-001"]


# --- Perfiles (C12) y la capa del dueño (Tarea 9) -------------------------------------------------------------------


def test_set_en_la_base_sin_marca_de_perfil_se_rechaza(tmp_path):
    paths = _layout(tmp_path, [], [])
    store = LayeredDecisionStore(paths.decision_layers())
    with pytest.raises(ValueError, match="profiles"):
        store.set("rule.a", "rule", "A", {}, "r", layer="base")
    with pytest.raises(ValueError, match="profiles"):
        store.set("rule.a", "rule", "A", {"profiles": ["general"]}, "r", layer="base")
    created, _ = store.set("rule.a", "rule", "A", {}, "r", layer="overlay")  # la capa del dueño no se marca
    assert created.id == "DEC-001"


def test_lapida_en_la_base_nace_marcada_y_verifica(tmp_path):
    paths = _layout(tmp_path, [], None)
    store = LayeredDecisionStore(paths.decision_layers())
    (tomb,) = store.retire_topic("project.gone", "r", domain="project", ghost_tokens=["gone"], layer="base")
    assert tomb.id == "BASE-001" and tomb.spec["profiles"] == ["general", "projects"]
    _compile(paths)
    assert verify_policy(paths).ok


def _profiled_base() -> list[dict]:
    return [
        _dec("BASE-001", "rule.both", spec={"profiles": ["general", "projects"], "order": 1, "label": "Ambos", "directive": "a"}),
        _dec("BASE-002", "rule.team", spec={"profiles": ["projects"], "order": 2, "label": "Equipo", "directive": "b"}),
        _dec("BASE-003", "skill.old", domain="skill", status="retired", spec={"profiles": ["projects"]}, ghost_tokens=["old-skill"]),
    ]


@pytest.mark.parametrize(
    ("profile", "rules", "ghosts"),
    [("general", ["**Ambos:** a"], []), ("projects", ["**Ambos:** a", "**Equipo:** b"], ["old-skill"])],
)
def test_el_perfil_filtra_la_base(tmp_path, profile, rules, ghosts):
    paths = _layout(tmp_path, _profiled_base(), [_dec("DEC-001", "rule.owner", spec={"order": 3, "label": "Dueño", "directive": "c"})], profile=profile)
    manifest = _compile(paths)
    agents = paths.agents_md_out().read_text(encoding="utf-8")
    for rule in ("**Ambos:** a", "**Equipo:** b"):
        assert (rule in agents) == (rule in rules), rule
    assert "**Dueño:** c" in agents  # la capa vale en cualquier perfil
    filters = json.loads((paths.compiled_dir() / "catalog_filters.json").read_text(encoding="utf-8"))
    assert filters["retired_skills"] == ghosts
    assert manifest["profile"] == profile
    assert verify_policy(paths).ok


@pytest.mark.parametrize("bad_spec", [{}, {"profiles": []}, {"profiles": ["general"]}, {"profiles": "projects"}, {"profiles": ["projects", "solo"]}])
def test_decision_base_sin_marca_valida_falla_verify_y_compile(tmp_path, monkeypatch, capsys, bad_spec):
    paths = _layout(tmp_path, [_dec("BASE-007", "rule.unmarked", spec=bad_spec)], [])
    rep = verify_policy(paths)
    assert not rep.ok
    failed = " ".join(c.detail for c in rep.checks if not c.ok)
    assert "BASE-007" in failed and "spec.profiles" in failed
    with pytest.raises(ValueError, match=r"BASE-007.*spec\.profiles"):
        _compile(paths)

    monkeypatch.setenv("HARNESS_OVERLAY", str(paths.overlay_root))
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(paths.state_root))
    assert cli_main(["policy", "--root", str(paths.code_root), "verify"]) == 1
    assert "BASE-007" in capsys.readouterr().out


def test_la_capa_no_exige_marca(tmp_path):
    paths = _layout(tmp_path, [], [_dec("DEC-001", "rule.owner")])
    _compile(paths)
    assert verify_policy(paths).ok


def _tree_digest(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): _sha(p) for p in sorted(root.rglob("*")) if p.is_file()}


def test_nada_se_escribe_en_el_arbol_del_nucleo(tmp_path, monkeypatch):
    paths = _layout(tmp_path, [], [_dec("DEC-001", "rule.owner")])
    monkeypatch.setenv("HARNESS_OVERLAY", str(paths.overlay_root))
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(paths.state_root))
    before = _tree_digest(paths.code_root)
    root = ["--root", str(paths.code_root)]
    assert cli_main(["decide", *root, "set", "rule.new", "--domain", "rule", "--title", "N", "--reason", "r"]) == 0
    assert cli_main(["decide", *root, "retire", "project.gone", "--domain", "project", "--reason", "r"]) == 0
    assert cli_main(["policy", *root, "compile"]) == 0
    assert cli_main(["policy", *root, "verify"]) == 0
    assert _tree_digest(paths.code_root) == before
    assert (paths.overlay_root / "compiled" / "manifest.json").is_file()
    assert not (paths.state_root / "compiled").exists()


def test_el_hook_lee_el_compilado_de_la_capa(tmp_path):
    import os
    import subprocess
    import sys

    repo = Path(__file__).resolve().parents[1]
    paths = _layout(
        tmp_path,
        [],
        [_dec("DEC-001", "veto.layer_probe", domain="veto",
              spec={"text": "Sonda de capa", "pattern": "zzlayerprobezz", "match_scope": "command"})],
    )
    _compile(paths)
    assert json.loads((paths.overlay_root / "compiled" / "vetos.json").read_text(encoding="utf-8"))[0]["pattern"] == "zzlayerprobezz"

    def run(command: str) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env.update(
            HARNESS_OVERLAY=str(paths.overlay_root), HARNESS_STATE_ROOT=str(paths.state_root),
            HARNESS_MEMORY_ROOT=str(paths.memory_root), HARNESS_DATA_ROOT=str(paths.data_root),
            HARNESS_CODE_ROOT=str(repo),
        )
        env.pop("PYTHONPATH", None)
        payload = {"cwd": str(tmp_path), "tool_name": "Bash", "tool_input": {"command": command},
                   "session_id": "layer-probe", "hook_event_name": "PreToolUse"}
        return subprocess.run(
            [sys.executable, "-X", "utf8", str(repo / "harness" / "_hook_entry.py"), "claude-code", "PreToolUse"],
            cwd=str(tmp_path), env=env, input=json.dumps(payload), capture_output=True, text=True,
            encoding="utf-8", timeout=30, check=False,
        )

    denied = run("echo zzlayerprobezz")
    assert denied.returncode == 2, (denied.stdout, denied.stderr)
    assert "Sonda de capa" in denied.stdout + denied.stderr
    allowed = run("echo hola")
    assert allowed.returncode == 0, (allowed.stdout, allowed.stderr)


# --- Ronda 1: sincronía por sha, política vacía y retiro desde la capa ----------------------------------------------


def test_dos_checkouts_con_el_mismo_ledger_y_el_mismo_state_root_quedan_en_verde(tmp_path):
    rows = [_dec("BASE-001", "rule.a", spec=BOTH)]
    a = _layout(tmp_path / "a", rows, None)
    b = HarnessPaths(
        code_root=_write(tmp_path / "b" / "code" / "policy" / "decisions.json", rows).parents[1],
        state_root=a.state_root, memory_root=a.memory_root, data_root=a.data_root,
    )
    assert a.compiled_dir() == b.compiled_dir()
    _compile(a)
    assert verify_policy(a).ok
    assert verify_policy(b).ok, [c.detail for c in verify_policy(b).checks if not c.ok]
    _compile(b)
    assert verify_policy(a).ok and verify_policy(b).ok


EMPTY_REFUSAL = "refusing to replace a compiled policy with 1 active decisions by an empty one"


def test_compile_se_niega_a_vaciar_una_politica_compilada_con_decisiones(tmp_path):
    paths = _layout(tmp_path, [_dec("BASE-001", "rule.a", spec=BOTH)], None)
    _compile(paths)
    before = (paths.compiled_dir() / "manifest.json").read_bytes()
    _write(paths.code_root / "policy" / "decisions.json", [])
    with pytest.raises(ValueError, match=EMPTY_REFUSAL) as exc:
        _compile(paths)
    assert "--allow-empty" in str(exc.value) and "HARNESS_OVERLAY" in str(exc.value)
    assert (paths.compiled_dir() / "manifest.json").read_bytes() == before

    manifest = compile_policy(
        paths.decision_layers(), paths.compiled_dir(), profile=paths.profile,
        agents_md_path=paths.agents_md_out(), allow_empty=True,
    )
    assert manifest["counts"]["active"] == 0


def test_manifest_antiguo_sin_counts_cuenta_por_los_artefactos(tmp_path):
    paths = _layout(tmp_path, [], None)
    out = paths.compiled_dir()
    out.mkdir(parents=True)
    (out / "manifest.json").write_text(json.dumps({"version": 1}), encoding="utf-8")
    (out / "vetos.json").write_text(json.dumps([{"id": "DEC-001"}]), encoding="utf-8")
    with pytest.raises(ValueError, match="refusing to replace a compiled policy"):
        _compile(paths)


def test_instalacion_limpia_compila_vacia_sin_problema(tmp_path):
    paths = _layout(tmp_path, [], None)
    assert _compile(paths)["counts"]["active"] == 0
    assert verify_policy(paths).ok


def test_cli_policy_compile_vacia_sale_1_y_allow_empty_lo_permite(tmp_path, monkeypatch, capsys):
    paths = _layout(tmp_path, [_dec("BASE-001", "rule.a", spec=BOTH)], None)
    monkeypatch.setenv("HARNESS_OVERLAY", "none")
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(paths.state_root))
    root = ["policy", "--root", str(paths.code_root)]
    assert cli_main([*root, "compile"]) == 0
    _write(paths.code_root / "policy" / "decisions.json", [])
    capsys.readouterr()
    assert cli_main([*root, "compile"]) == 1
    assert "refusing to replace a compiled policy with 1 active decisions" in capsys.readouterr().err
    assert cli_main([*root, "compile", "--allow-empty"]) == 0
    assert cli_main([*root, "verify"]) == 0


def test_doctor_fix_no_vacia_la_politica_y_no_se_cae(tmp_path):
    from harness.observability.doctor import fix_doctor

    paths = _layout(tmp_path, [_dec("BASE-001", "rule.a", spec=BOTH)], None)
    _compile(paths)
    _write(paths.code_root / "policy" / "decisions.json", [])
    rep = fix_doctor(paths)
    assert any("refusing to replace a compiled policy with 1 active decisions" in b for b in rep.blocked)
    assert not any("Recompiled" in a for a in rep.actions)
    assert json.loads((paths.compiled_dir() / "manifest.json").read_text(encoding="utf-8"))["counts"]["active"] == 1


def test_retirar_desde_la_capa_un_tema_que_solo_esta_en_la_base(tmp_path, monkeypatch):
    paths = _layout(tmp_path, [_dec("BASE-001", "project.x", domain="project", spec=BOTH)], [])
    store = LayeredDecisionStore(paths.decision_layers())
    (tomb,) = store.retire_topic("project.x", "ya no", layer="overlay")
    assert (tomb.id, tomb.domain, tomb.status) == ("DEC-001", "project", "retired")
    assert "project.x" not in store.active()

    paths2 = _layout(tmp_path / "cli", [_dec("BASE-001", "project.y", domain="project", spec=BOTH)], [])
    monkeypatch.setenv("HARNESS_OVERLAY", str(paths2.overlay_root))
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(paths2.state_root))
    assert cli_main(["decide", "--root", str(paths2.code_root), "retire", "project.y", "--reason", "r"]) == 0
    assert "project.y" not in LayeredDecisionStore(paths2.decision_layers()).active()


def test_un_fantasma_en_el_manifiesto_de_skills_de_la_capa_pone_verify_en_rojo(tmp_path):
    # Ronda 1, M2: el barrido de fantasmas mira `<overlay>/skills/manifest.json`, igual que los adaptadores de la capa.
    overlay_rows = [_dec("DEC-001", "skill.old", domain="skill", status="retired", ghost_tokens=["old-skill"])]
    paths = _layout(tmp_path, [], overlay_rows)
    skills = paths.overlay_root / "skills"
    skills.mkdir()
    (skills / "manifest.json").write_text(json.dumps({"keep_core": ["fresh-skill"]}), encoding="utf-8")
    _compile(paths)
    assert verify_policy(paths).ok
    (skills / "manifest.json").write_text(json.dumps({"keep_core": ["old-skill"]}), encoding="utf-8")
    report = verify_policy(paths)
    ghosts = next(c for c in report.checks if c.name == "no_retired_ghosts")
    assert not report.ok and not ghosts.ok and "old-skill" in ghosts.detail and "manifest.json" in ghosts.detail


# --- cabecera del AGENTS.md compilado -------------------------------------------------------------------------------

def test_la_cabecera_de_fabrica_esta_en_ingles_con_capa_o_sin_ella(tmp_path):
    rule = _dec("DEC-001", "rule.a", spec={"directive": "Do A.", "label": "A"})
    for name, rows in (("solo-base", None), ("con-capa", [rule])):
        base = [_dec("BASE-001", "rule.b", spec={"directive": "Do B.", "label": "B", "profiles": ["general", "projects"]})]
        paths = _layout(tmp_path / name, base, rows)
        _compile(paths)
        first = paths.agents_md_out().read_text(encoding="utf-8").splitlines()[:2]
        assert "DO NOT EDIT BY HAND" in first[0] and first[1] == "# AGENTS.md — Harness"


def test_la_capa_puede_traer_su_cabecera_y_la_etiqueta_de_su_idioma(tmp_path):
    rows = [_dec("DEC-001", "lang.chat", spec={"directive": "Responde en español.", "label": "Idioma"})]
    paths = _layout(tmp_path, [], rows)
    (paths.overlay_root / "policy" / "agents_header.md").write_text("<!-- de {src} -->\n# Mis reglas\n", encoding="utf-8")
    _compile(paths)
    assert paths.agents_md_out().read_text(encoding="utf-8") == (
        "<!-- de policy/decisions.json -->\n# Mis reglas\n\n- **Idioma:** Responde en español.\n")
