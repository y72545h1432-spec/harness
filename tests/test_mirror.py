"""U23/J1: espejo del repo harness y chequeo mirror_fresh del doctor."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from harness.observability.doctor import check_mirror_fresh
from harness.tools.mirror import MirrorError, git_common_dir, sync_mirror


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True, text=True).stdout


@pytest.fixture()
def origin(tmp_path: Path) -> Path:
    repo = tmp_path / "origin"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "T")
    (repo / "a.txt").write_text("1\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-m", "init")
    return repo


def test_espejo_ausente_es_rojo(origin: Path, tmp_path: Path) -> None:
    r = check_mirror_fresh(origin / ".git", tmp_path / "harness.git")
    assert r.name == "mirror_fresh" and r.ok is False


def test_espejo_al_dia_es_verde(origin: Path, tmp_path: Path) -> None:
    mirror = tmp_path / "harness.git"
    sync_mirror(origin / ".git", mirror)
    assert check_mirror_fresh(origin / ".git", mirror).ok is True


def test_commit_nuevo_sin_sync_es_rojo_y_sync_lo_arregla(origin: Path, tmp_path: Path) -> None:
    mirror = tmp_path / "harness.git"
    sync_mirror(origin / ".git", mirror)
    (origin / "a.txt").write_text("2\n", encoding="utf-8")
    _git(origin, "commit", "-am", "segundo")
    assert check_mirror_fresh(origin / ".git", mirror).ok is False
    res = sync_mirror(origin / ".git", mirror)
    assert res["in_sync"] is True and res["branches"] == 1
    assert check_mirror_fresh(origin / ".git", mirror).ok is True


def test_rama_nueva_sin_sync_es_rojo(origin: Path, tmp_path: Path) -> None:
    mirror = tmp_path / "harness.git"
    sync_mirror(origin / ".git", mirror)
    _git(origin, "branch", "otra")
    assert check_mirror_fresh(origin / ".git", mirror).ok is False


def test_git_que_falla_da_error(tmp_path: Path) -> None:
    with pytest.raises(MirrorError):
        sync_mirror(tmp_path / "no-existe.git", tmp_path / "harness.git")


def test_git_common_dir_desde_worktree(origin: Path, tmp_path: Path) -> None:
    wt = tmp_path / "wt"
    _git(origin, "worktree", "add", str(wt), "-b", "rama-wt")
    assert git_common_dir(wt).resolve() == (origin / ".git").resolve()
