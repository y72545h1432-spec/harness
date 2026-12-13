from __future__ import annotations

from pathlib import Path

from harness.execution.paths import HarnessPaths, resolve_paths


def test_resolve_paths_respects_env_overrides(monkeypatch, tmp_path: Path) -> None:
    code_dir = tmp_path / "code"
    state_dir = tmp_path / "state"
    mem_dir = tmp_path / "memory"
    data_dir = tmp_path / "data"

    monkeypatch.setenv("HARNESS_STATE_ROOT", str(state_dir))
    monkeypatch.setenv("HARNESS_MEMORY_ROOT", str(mem_dir))
    monkeypatch.setenv("HARNESS_DATA_ROOT", str(data_dir))

    paths = resolve_paths(code_root=code_dir)
    assert paths.code_root == code_dir.resolve()
    assert paths.state_root == state_dir.resolve()
    assert paths.memory_root == mem_dir.resolve()
    assert paths.data_root == data_dir.resolve()
    assert paths.outputs_cache_dir() == state_dir.resolve() / "cache" / "outputs"
    assert paths.sandboxes_dir() == state_dir.resolve() / "sandboxes"
    assert paths.logs_dir() == state_dir.resolve() / "logs"
    assert paths.sim_file() == mem_dir.resolve() / "sim" / "entries.jsonl"
    assert paths.validate_isolation() == []


def test_validate_isolation_fails_when_mutable_dir_inside_code_root(tmp_path: Path) -> None:
    code_dir = tmp_path / "repo"
    paths = HarnessPaths(
        code_root=code_dir,
        state_root=code_dir / ".state",
        memory_root=tmp_path / "memory",
        data_root=code_dir / "data",
    )
    errors = paths.validate_isolation()
    assert len(errors) == 2
    assert any("state_root" in err for err in errors)
    assert any("data_root" in err for err in errors)
