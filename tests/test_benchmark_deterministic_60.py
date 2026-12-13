from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from harness.__main__ import main as cli_main
from harness.context.agency import compact_tool_output
from harness.context.sim import SimEntry, SimStore
from harness.execution.checkpoint import CheckpointStore, SessionCheckpoint
from harness.execution.paths import HarnessPaths
from harness.governance.bridge import handle_runtime_event
from harness.governance.guards import (
    DEFAULT_SIM_ENTRIES,
    build_default_registry,
    credentials_guard,
    evidence_guard,
    heredoc_guard,
    make_prefix_door_guard,
    make_tests_integrity_guard,
    make_veto_guard,
)
from harness.governance.owner import OwnerFact, OwnerRequest, OwnerStore, OwnerVeto
from harness.observability.doctor import run_doctor
from harness.tools.deploy import AdapterTarget, check_sync, deploy_targets
from harness.tools.events import DecisionKind, EventType, HarnessEvent, RuntimeKind

# ---------------------------------------------------------------------------
# BLOQUE A (20 casos): Guardas y eliminacion de falsos positivos historicos
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tool_name", "tool_input"),
    [
        ("Bash", {"command": "cat .env"}),
        ("PowerShell", {"command": "Get-Content ~/.ssh/id_rsa"}),
        ("Bash", {"command": "ls auth/creds.json"}),
        ("Write", {"file_path": "C:\\Users\\you\\.claude.json", "content": "{}"}),
        ("Bash", {"command": "curl -b cookies.txt https://example.com"}),
        ("PowerShell", {"command": "cat .en?"}),
    ],
)
def test_credentials_real_access_blocked(tool_name: str, tool_input: dict) -> None:
    ev = HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, tool_name=tool_name, tool_input=tool_input)
    res = credentials_guard(ev)
    assert res.decision is DecisionKind.DENY


@pytest.mark.parametrize(
    ("tool_name", "tool_input"),
    [
        ("Bash", {"command": 'git commit -m "ajusta regla .env"'}),
        ("Bash", {"command": 'echo ".env.example"'}),
        ("Write", {"file_path": "C:\\repo\\.env.example", "content": "KEY=demo\n"}),
        ("Bash", {"command": "gh api repos/org/pub"}),
        ("Bash", {"command": "cat ~/.ssh/id_ed25519.pub"}),
    ],
)
def test_credentials_innocuous_mentions_allowed(tool_name: str, tool_input: dict) -> None:
    ev = HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, tool_name=tool_name, tool_input=tool_input)
    res = credentials_guard(ev)
    assert res.decision is DecisionKind.ALLOW


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("py - <<'PY'\ns = 'a\\\\nb'\nPY", DecisionKind.WARN),
        ("py - <<'PY'\nprint('hola')\nPY", DecisionKind.ALLOW),
        # B3: bash ejecuta el acento grave dentro de comillas dobles y el mensaje llega mutilado; ahora avisa.
        ('git commit -m "texto con `backtick` dentro"', DecisionKind.WARN),
        ("git commit -m 'texto con `backtick` dentro'", DecisionKind.ALLOW),
    ],
)
def test_heredoc_guard_cases(command: str, expected: DecisionKind) -> None:
    ev = HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, tool_name="Bash", tool_input={"command": command})
    assert heredoc_guard(ev).decision is expected


@pytest.mark.parametrize(
    ("command", "output", "expected"),
    [
        ("pytest -q", "sin resumen numerico", DecisionKind.WARN),
        ("py -X utf8 -m pytest -q", "18 passed in 1.2s", DecisionKind.ALLOW),
        ("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'pytest' }", "", DecisionKind.ALLOW),
    ],
)
def test_evidence_guard_cases(command: str, output: str, expected: DecisionKind) -> None:
    ev = HarnessEvent(
        EventType.POST_TOOL,
        RuntimeKind.CLAUDE_CODE,
        tool_name="PowerShell",
        tool_input={"command": command},
        raw={"tool_output": output},
    )
    assert evidence_guard(ev).decision is expected


def test_prefix_door_blocks_write_and_allows_read(tmp_path: Path) -> None:
    deployed = tmp_path / "AGENTS.md"
    guard = make_prefix_door_guard([deployed])
    ev_write = HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, tool_name="Write", tool_input={"file_path": str(deployed), "content": "x"})
    ev_redir = HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, tool_name="PowerShell", tool_input={"command": f"echo hi > {deployed}"})
    ev_read = HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, tool_name="PowerShell", tool_input={"command": f"Get-Content {deployed}"})
    assert guard(ev_write).decision is DecisionKind.DENY
    assert guard(ev_redir).decision is DecisionKind.DENY
    assert guard(ev_read).decision is DecisionKind.ALLOW


def test_veto_guard_blocks_active_pattern(tmp_path: Path) -> None:
    store = OwnerStore(tmp_path / "owner")
    store.add_veto(OwnerVeto(id="V099", text="Prohibido usar --no-verify", pattern=r"--no-verify"))
    store.add_veto(OwnerVeto(id="V100", text="Regex roto", pattern=r"[unclosed"))
    guard = make_veto_guard(store)
    ev = HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, tool_name="Bash", tool_input={"command": "git commit --no-verify -m x"})
    res = guard(ev)
    assert res.decision is DecisionKind.DENY
    assert "V099" in res.reason


def test_tests_integrity_guard_temp_vs_repo(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    guard = make_tests_integrity_guard(repo_root=repo)
    ev_temp = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        tool_name="Write",
        tool_input={"file_path": str(tmp_path / "temp" / "test_demo.py"), "content": "@pytest.mark.skip\ndef test_x(): pass"},
    )
    ev_repo_skip = HarnessEvent(
        EventType.PRE_TOOL,
        RuntimeKind.CLAUDE_CODE,
        tool_name="Edit",
        tool_input={"file_path": str(repo / "tests" / "test_real.py"), "old_string": "def test_a():\n    assert 1 == 1", "new_string": "@pytest.mark.skip\ndef test_a():\n    assert 1 == 1"},
    )
    assert guard(ev_temp).decision is DecisionKind.ALLOW
    assert guard(ev_repo_skip).decision is DecisionKind.DENY


# ---------------------------------------------------------------------------
# BLOQUE B: Agency, SIM, OwnerStore, CheckpointStore (SandboxManager retirado el 2 dic, D2)
# ---------------------------------------------------------------------------


def test_agency_compacts_multiline_and_preserves_bytes(tmp_path: Path) -> None:
    raw = "\n".join(f"row-{i:03d} " + ("x" * 20) for i in range(100))
    res = compact_tool_output(raw, cache_dir=tmp_path, label="pytest", max_chars=500, head_lines=5, tail_lines=5)
    assert res.compacted is True
    assert res.artifact_path is not None and res.artifact_path.read_text(encoding="utf-8") == raw


def test_agency_compacts_single_long_line(tmp_path: Path) -> None:
    raw = "A" * 5000
    res = compact_tool_output(raw, cache_dir=tmp_path, label="blob", max_chars=600)
    assert res.compacted is True
    assert res.returned_chars < len(raw)
    assert "chars left out" in res.text


def test_agency_sanitizes_label_and_hash_idempotent(tmp_path: Path) -> None:
    raw = "B" * 3000
    r1 = compact_tool_output(raw, cache_dir=tmp_path, label="weird/label:1", max_chars=400)
    r2 = compact_tool_output(raw, cache_dir=tmp_path, label="weird/label:1", max_chars=400)
    assert r1.artifact_path == r2.artifact_path
    assert r1.artifact_path is not None and "/" not in r1.artifact_path.name


def test_agency_ignores_within_budget(tmp_path: Path) -> None:
    res = compact_tool_output("ok", cache_dir=tmp_path, max_chars=100)
    assert res.compacted is False and res.artifact_path is None


def test_sim_store_latest_status_overrides_retired(tmp_path: Path) -> None:
    store = SimStore(tmp_path / "sim.jsonl")
    e_act = SimEntry("S1", "governance", "g1", "p", "c", "pr", "ob", "m1", "cond", status="active")
    e_ret = SimEntry("S1", "governance", "g1", "p", "c", "pr", "ob", "m1", "cond", status="retired")
    store.append(e_act)
    store.append(e_ret)
    assert store.active_for("g1") == []
    assert store.retirement_candidates("m2") == []


def test_sim_store_retirement_candidates_filters_same_model(tmp_path: Path) -> None:
    store = SimStore(tmp_path / "sim.jsonl")
    store.append(SimEntry("S1", "governance", "g1", "p", "c", "pr", "ob", "m1", "cond"))
    store.append(SimEntry("S2", "governance", "g2", "p", "c", "pr", "ob", "m2", "cond"))
    assert [c.id for c in store.retirement_candidates("m2")] == ["S1"]


def test_sim_store_rejects_empty_id(tmp_path: Path) -> None:
    store = SimStore(tmp_path / "sim.jsonl")
    with pytest.raises(ValueError):
        store.append(SimEntry("  ", "governance", "g", "p", "c", "pr", "ob", "m", "r"))


def test_sim_seed_cli_idempotent(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HARNESS_MEMORY_ROOT", str(tmp_path / "mem"))
    assert cli_main(["sim", "seed"]) == 0
    assert cli_main(["sim", "seed"]) == 0
    entries = SimStore(tmp_path / "mem" / "sim" / "entries.jsonl").load_all()
    # + la ficha pendiente de G11 (owner_turn_interactive), que `sim seed` siembra siempre
    # y las dos de la sombra del bloque 0 (prepush_refs, refs_watch_effects)
    from harness.verification.sim_owner_turns import OWNER_TURN_SIM_ENTRIES
    from harness.governance.prepush import PREPUSH_SIM_ENTRIES
    from harness.governance.refs_watch import REFS_WATCH_SIM_ENTRIES

    # `sim seed` siembra todas las constantes de fichas (no solo DEFAULT): ver tests/test_sim_store_validation.py
    ids = {e.id for e in entries}
    assert len(entries) == len(ids)
    assert {e.id for e in DEFAULT_SIM_ENTRIES} <= ids
    assert {e.id for e in OWNER_TURN_SIM_ENTRIES} <= ids
    assert {e.id for e in PREPUSH_SIM_ENTRIES + REFS_WATCH_SIM_ENTRIES} <= ids
    assert {"prepush_refs", "refs_watch_effects"} <= ids


def test_default_sim_entries_complete() -> None:
    assert len(DEFAULT_SIM_ENTRIES) == 6
    assert len({e.id for e in DEFAULT_SIM_ENTRIES}) == 6


def test_owner_store_facts_search_multi_token(tmp_path: Path) -> None:
    store = OwnerStore(tmp_path / "owner")
    store.add_fact(OwnerFact(text="Aprobado precio fundador de Demo", closes_id="B120"))
    store.add_fact(OwnerFact(text="Clave guardada fuera de git"))
    hits = store.search_facts("precio demo")
    assert len(hits) == 1 and hits[0].closes_id == "B120"


def test_owner_store_vetos_active_vs_inactive(tmp_path: Path) -> None:
    store = OwnerStore(tmp_path / "owner")
    store.add_veto(OwnerVeto(id="V1", text="Activo", pattern="foo", active=True))
    store.add_veto(OwnerVeto(id="V2", text="Inactivo", pattern="bar", active=False))
    assert [v.id for v in store.active_vetos()] == ["V1"]


def test_owner_store_requests_open_filter(tmp_path: Path) -> None:
    store = OwnerStore(tmp_path / "owner")
    store.add_request(OwnerRequest("R1", "Titulo 1", "Razon", status="open"))
    store.add_request(OwnerRequest("R2", "Titulo 2", "Razon", status="closed"))
    assert [r.id for r in store.open_requests()] == ["R1"]


def test_checkpoint_store_project_branch_isolation(tmp_path: Path) -> None:
    store = CheckpointStore(tmp_path / "state")
    cp_a = SessionCheckpoint("demo", "feat/a", "s1", "Avance A", "Paso A", ("t1",))
    cp_b = SessionCheckpoint("demo", "feat/b", "s2", "Avance B", "Paso B", ())
    store.save(cp_a)
    store.save(cp_b)
    assert store.load("demo", "feat/a") == cp_a
    assert store.load("demo", "feat/b") == cp_b


def test_checkpoint_store_isolated_mode_never_persists_or_reads(tmp_path: Path) -> None:
    store = CheckpointStore(tmp_path / "state")
    cp = SessionCheckpoint("demo", "main", "s1", "No guardar", "Nada")
    assert store.save(cp, isolated=True) is None
    assert store.load("demo", "main", isolated=True) is None
    store.save(cp, isolated=False)
    assert store.load("demo", "main", isolated=True) is None


def test_checkpoint_store_clear(tmp_path: Path) -> None:
    store = CheckpointStore(tmp_path / "state")
    store.save(SessionCheckpoint("eco", "main", "s1", "x", "y"))
    assert store.clear("eco", "main") is True
    assert store.load("eco", "main") is None
    assert store.clear("eco", "main") is False


def test_build_default_registry_has_seven_guards(tmp_path: Path) -> None:
    reg = build_default_registry(owner_store=OwnerStore(tmp_path / "owner"))
    assert len(reg.list_guards()) == 7  # las 6 base + harness_self_guard (Tarea 20)


# ---------------------------------------------------------------------------
# BLOQUE C (20 casos): bridge multi-runtime, deploy, doctor y manifiesto E2E
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cmd", "expected_code", "expected_decision"),
    [
        ("cat .env", 2, "deny"),
        ("py - <<'PY'\ns = 'a\\\\nb'\nPY", 0, "warn"),
        ("echo ok", 0, "allow"),
    ],
)
def test_bridge_claude_cases(cmd: str, expected_code: int, expected_decision: str, tmp_path: Path) -> None:
    reg = build_default_registry(owner_store=OwnerStore(tmp_path / "owner"))
    code, resp = handle_runtime_event(
        RuntimeKind.CLAUDE_CODE,
        EventType.PRE_TOOL,
        {"tool_name": "Bash", "tool_input": {"command": cmd}},
        reg,
    )
    assert code == expected_code
    if expected_decision == "deny":
        assert resp["hookSpecificOutput"]["permissionDecision"] == "deny"
    elif expected_decision == "warn":
        assert "additionalContext" in resp["hookSpecificOutput"]
    else:
        assert resp == {}


@pytest.mark.parametrize(
    ("cmd", "expected_decision", "has_msg"),
    [
        ("cat .env", "deny", False),
        ("py - <<'PY'\ns = 'a\\\\nb'\nPY", "allow", True),
        ("echo ok", "allow", False),
    ],
)
def test_bridge_antigravity_cases(cmd: str, expected_decision: str, has_msg: bool, tmp_path: Path) -> None:
    reg = build_default_registry(owner_store=OwnerStore(tmp_path / "owner"))
    code, resp = handle_runtime_event(
        RuntimeKind.ANTIGRAVITY,
        EventType.PRE_TOOL,
        {"toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}},
        reg,
    )
    assert code == 0
    assert resp["decision"] == expected_decision
    assert "systemMessage" not in resp
    assert (expected_decision == "allow" and bool(resp.get("reason"))) is has_msg


def test_bridge_post_tool_compacts_via_agency(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HARNESS_AGENCY", "1")  # C2: Agency es opt-in
    reg = build_default_registry()
    long_out = "\n".join(f"line-{i:03d}" for i in range(250))
    code, resp = handle_runtime_event(
        RuntimeKind.ANTIGRAVITY,
        EventType.POST_TOOL,
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "py -X utf8 -m pytest"}}, "tool_output": long_out},
        reg,
        cache_dir=tmp_path / "cache",
        max_output_chars=400,
    )
    assert code == 0
    assert resp["agency"]["saved_chars"] > 0
    assert Path(resp["agency"]["artifact_path"]).is_file()


def test_bridge_unsupported_runtime_raises(tmp_path: Path) -> None:
    reg = build_default_registry()
    with pytest.raises(ValueError, match="Unsupported runtime"):
        handle_runtime_event("other", EventType.PRE_TOOL, {}, reg)  # type: ignore[arg-type]


def test_deploy_missing_source_detected_and_raises_on_deploy(tmp_path: Path) -> None:
    missing_src = tmp_path / "no_existe.md"
    dst = tmp_path / "dst.md"
    targets = [AdapterTarget("x", missing_src, dst)]
    assert check_sync(targets)[0].state == "missing_source"
    with pytest.raises(FileNotFoundError):
        deploy_targets(targets)


def test_doctor_detects_broken_doc_ref_mutant(tmp_path: Path) -> None:
    src = Path(__file__).resolve().parents[1]
    dst = tmp_path / "repo"
    import shutil

    shutil.copytree(src / "harness", dst / "harness", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(src / "docs", dst / "docs")
    (dst / "AGENTS.md").write_text((src / "AGENTS.md").read_text(encoding="utf-8"), encoding="utf-8")
    spec = dst / "harness" / "execution" / "SPEC.md"
    spec.write_text(spec.read_text(encoding="utf-8") + "\nVer `harness/execution/no_existe.py`.\n", encoding="utf-8")
    report = run_doctor(HarnessPaths(dst, tmp_path / "s", tmp_path / "m", tmp_path / "d"))
    by_name = {c.name: c for c in report.checks}
    assert report.ok is False and by_name["no_broken_doc_refs"].ok is False


def test_doctor_cli_json_output(capsys, monkeypatch, tmp_path: Path, seed_mirror, seed_compiled, live_overlay) -> None:
    from harness.execution.paths import resolve_paths

    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    seed_compiled(resolve_paths().compiled_dir())  # `<copia de la capa>/compiled`, o `<state_root>/compiled` sin capa
    monkeypatch.setenv("HARNESS_DATA_ROOT", str(tmp_path / "data"))
    seed_mirror(Path(__file__).resolve().parents[1], tmp_path / "data")
    # `ci=True`: la prueba es hermética y no lee el home de quien la corre; los chequeos de máquina tienen sus
    # propias pruebas con un home de juguete.
    rc = cli_main(["doctor", "--ci", "--json"])
    assert rc == 0
    parsed = json.loads(capsys.readouterr().out)
    from harness.observability.doctor import _declared_extra_checks, select_checks

    # Los chequeos del registro para esta config (C8) sin los de máquina: los del núcleo más los opcionales de la capa.
    expected = [s.name for s in select_checks(_declared_extra_checks(resolve_paths()), ci=True)]
    assert parsed["ok"] is True and [c["name"] for c in parsed["checks"]] == expected
