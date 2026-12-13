from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.__main__ import main as cli_main
from harness.context.agency import ContextItem, prune_context_items
from harness.context.memory import MemoryFact, MemoryStore
from harness.execution.paths import HarnessPaths
from harness.lifecycle.multisession import MultisesionStore
from harness.lifecycle.skills import discover_skills, search_skills
from harness.observability.dashboard import build_mando_snapshot, render_mando_text
from harness.observability.telemetry import GuardMetricEvent, TelemetryStore
from harness.tools.events import DecisionKind


def test_memory_store_empty_search_and_missing_dir(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "missing")
    assert store.load_all() == []
    assert store.search("   ") == []


def test_memory_store_overwrites_same_id_without_duplication(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "facts")
    store.save(MemoryFact("f1", "V1", "general", "Viejo"))
    store.save(MemoryFact("f1", "V2", "general", "Nuevo"))
    loaded = store.load_all()
    assert len(loaded) == 1
    assert loaded[0].title == "V2"


def test_memory_store_rejects_blank_id(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "facts")
    with pytest.raises(ValueError):
        store.save(MemoryFact("   ", "T", "general", "B"))


def test_prune_context_items_keeps_all_pinned_even_above_budget() -> None:
    items = [
        ContextItem("p1", "P" * 80, pinned=True),
        ContextItem("n1", "N" * 10, pinned=False),
    ]
    report = prune_context_items(items, max_total_chars=50)
    assert [it.id for it in report.kept] == ["p1"]
    assert report.dropped_ids == ("n1",)


def test_multisession_same_session_refreshes_lock_and_unknown_ack(tmp_path: Path) -> None:
    ms = MultisesionStore(tmp_path / "state")
    ok1, _ = ms.acquire_lock("gpu", "sess-a", ttl_seconds=10.0, now=100.0)
    ok2, info2 = ms.acquire_lock("gpu", "sess-a", ttl_seconds=20.0, now=105.0)
    assert ok1 is True and ok2 is True and info2.acquired_at == 105.0
    assert ms.ack_message("does-not-exist") is False


def test_discover_skills_missing_root(tmp_path: Path) -> None:
    found, issues = discover_skills(tmp_path / "no-such-dir")
    assert found == []
    assert len(issues) == 1


def test_search_skills_empty_query_returns_limited(tmp_path: Path) -> None:
    skills_dir = tmp_path / "skills"
    for name in ("s1", "s2", "s3"):
        (skills_dir / name).mkdir(parents=True)
        (skills_dir / name / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Desc {name}\n---\n", encoding="utf-8"
        )
    found, _ = discover_skills(skills_dir)
    assert len(search_skills(found, "", limit=2)) == 2


def test_telemetry_empty_day_and_clean_budget(tmp_path: Path) -> None:
    store = TelemetryStore(tmp_path / "logs")
    assert store.summarize_day("2026-01-01") == {}
    assert store.detect_budget_breaches({}) == []


def test_telemetry_accumulates_saved_chars_in_daily_json(tmp_path: Path) -> None:
    store = TelemetryStore(tmp_path / "logs")
    day = "2026-11-27"
    store.record(GuardMetricEvent("g1", DecisionKind.ALLOW, 1.0, saved_chars=250, day=day))
    store.record(GuardMetricEvent("g1", DecisionKind.ALLOW, 2.0, saved_chars=350, day=day))
    daily = json.loads((tmp_path / "logs" / "daily" / f"{day}.json").read_text(encoding="utf-8"))
    assert daily["total_saved_chars"] == 600


def test_mando_text_prints_budget_breaches(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    paths = HarnessPaths(repo_root, tmp_path / "state", tmp_path / "memory", tmp_path / "data")
    tel = TelemetryStore(paths.logs_dir())
    tel.record(GuardMetricEvent("slow_g", DecisionKind.WARN, 120.0, false_positive=True, day="2026-11-27"))
    snap = build_mando_snapshot(paths, telemetry_store=tel, day="2026-11-27")
    txt = render_mando_text(snap)
    assert "OVER ITS LIMIT: slow_g" in txt


def test_mando_cli_text_mode(monkeypatch, tmp_path: Path, capsys) -> None:
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("HARNESS_MEMORY_ROOT", str(tmp_path / "memory"))
    monkeypatch.setenv("HARNESS_DATA_ROOT", str(tmp_path / "data"))
    assert cli_main(["mando"]) == 0
    assert "HARNESS SUMMARY" in capsys.readouterr().out
