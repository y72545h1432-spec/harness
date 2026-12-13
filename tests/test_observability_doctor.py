from __future__ import annotations

import shutil
from pathlib import Path

from harness.execution.paths import HarnessPaths
from harness.observability.doctor import _declared_extra_checks, run_doctor, select_checks


def _clone_minimal_repo(tmp_path: Path) -> HarnessPaths:
    src_root = Path(__file__).resolve().parents[1]
    dst_root = tmp_path / "repo"
    shutil.copytree(src_root / "harness", dst_root / "harness", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(src_root / "docs", dst_root / "docs")
    (dst_root / "AGENTS.md").write_text(
        (src_root / "AGENTS.md").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    return HarnessPaths(
        code_root=dst_root,
        state_root=tmp_path / "state",
        memory_root=tmp_path / "memory",
        data_root=tmp_path / "data",
    )


def test_doctor_passes_on_live_repo(monkeypatch, tmp_path: Path, seed_mirror, seed_compiled, live_overlay) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    paths = HarnessPaths(
        code_root=repo_root,
        state_root=tmp_path / "state",
        memory_root=tmp_path / "memory",
        data_root=tmp_path / "data",
        overlay_root=live_overlay,  # la política del dueño vive en su capa (Fase 2)
    )
    seed_mirror(repo_root, paths.data_root)
    seed_compiled(paths.compiled_dir())
    # `ci=True`: la prueba es hermética y no lee el home de quien la corre; los chequeos de máquina tienen sus
    # propias pruebas con un home de juguete.
    report = run_doctor(paths, ci=True)
    assert report.ok is True
    # Tarea 13 (C8): los del núcleo más los opcionales que la capa del dueño declara en `doctor.extra_checks`.
    assert [c.name for c in report.checks] == [s.name for s in select_checks(_declared_extra_checks(paths), ci=True)]
    assert all(c.ok for c in report.checks)


def test_doctor_mutant_agents_md_over_budget(tmp_path: Path) -> None:
    paths = _clone_minimal_repo(tmp_path)
    (paths.code_root / "AGENTS.md").write_text("x" * 5000, encoding="utf-8")
    report = run_doctor(paths)
    by_name = {c.name: c for c in report.checks}
    assert report.ok is False
    assert by_name["agents_md_budget"].ok is False


def test_doctor_mutant_layer_boundary_violation(tmp_path: Path) -> None:
    paths = _clone_minimal_repo(tmp_path)
    bad_file = paths.code_root / "harness" / "execution" / "bad_import.py"
    bad_file.write_text("from harness.governance import GuardRegistry\n", encoding="utf-8")
    report = run_doctor(paths)
    by_name = {c.name: c for c in report.checks}
    assert report.ok is False
    assert by_name["layer_boundaries"].ok is False
    assert "execution -> governance" in by_name["layer_boundaries"].detail


def test_doctor_mutant_legacy_reference_detected(tmp_path: Path) -> None:
    paths = _clone_minimal_repo(tmp_path)
    bad_file = paths.code_root / "harness" / "execution" / "legacy_leak.py"
    bad_file.write_text('LEGACY = "' + "." + 'cerebro"\n', encoding="utf-8")
    report = run_doctor(paths)
    by_name = {c.name: c for c in report.checks}
    assert report.ok is False
    assert by_name["no_legacy_refs"].ok is False
