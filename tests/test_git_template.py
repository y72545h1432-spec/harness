"""El fixture `git_template` (tests/conftest.py): cada copia es independiente de la plantilla y de las demás."""
from __future__ import annotations

import subprocess
from pathlib import Path


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True, text=True).stdout.strip()


def _build(root: Path) -> None:
    bare = root / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True, capture_output=True)
    work = root / "work"
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    _git(work, "config", "user.email", "t@example.com")
    _git(work, "config", "user.name", "T")
    _git(work, "config", "core.hooksPath", str(root / "nohooks"))
    (work / "a.txt").write_text("a", encoding="utf-8")
    _git(work, "add", "a.txt")
    _git(work, "commit", "-q", "-m", "a")
    _git(work, "remote", "add", "origin", str(bare))
    _git(work, "push", "-q", "origin", "main")


def test_la_copia_apunta_a_su_propio_remoto_y_un_push_no_toca_la_siguiente(tmp_path, git_template):
    one = git_template("selftest", _build, tmp_path / "one")
    url = Path(_git(one / "work", "remote", "get-url", "origin")).resolve()
    assert url == (one / "remote.git").resolve()
    assert Path(_git(one / "work", "config", "core.hooksPath")).resolve() == (one / "nohooks").resolve()

    (one / "work" / "b.txt").write_text("b", encoding="utf-8")
    _git(one / "work", "add", "b.txt")
    _git(one / "work", "commit", "-q", "-m", "b")
    _git(one / "work", "push", "-q", "origin", "main")

    two = git_template("selftest", _build, tmp_path / "two")
    assert _git(two / "remote.git", "rev-list", "--count", "main") == "1"
    assert _git(one / "remote.git", "rev-list", "--count", "main") == "2"
