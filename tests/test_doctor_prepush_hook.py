"""`doctor` `prepush_hook_active`: avisa si `core.hooksPath` apaga el hook de privacidad instalado en un repo, y falla si
falta en un clon del repo público que declara la capa."""
from __future__ import annotations

import os
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from harness.execution.paths import resolve_paths
from harness.governance import privacy_scan as ps
from harness.observability import doctor

REPO = Path(__file__).resolve().parents[1]


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    for var in [v for v in os.environ if v.startswith("GIT_")]:
        monkeypatch.delenv(var)
    work = tmp_path / "work"
    (work / "sub").mkdir(parents=True)
    _git(work, "init", "-b", "main")
    monkeypatch.chdir(work)
    return work


def _check(code_root: Path) -> doctor.CheckResult:
    return doctor.CHECKS["prepush_hook_active"].run(replace(resolve_paths(), code_root=code_root))


def test_silent_without_the_hook(repo, tmp_path):
    _git(repo, "config", "core.hooksPath", ".husky")
    assert not _check(repo).warn
    (tmp_path / "plain").mkdir()
    assert not _check(tmp_path / "plain").warn  # ni siquiera es un repo


@pytest.mark.parametrize("where", ["cwd", "code_root"])
def test_warns_when_hooks_path_turns_it_off(repo, tmp_path, monkeypatch, where):
    ps.install_hook(REPO, None, chain=False)
    assert not _check(repo).warn
    _git(repo, "config", "core.hooksPath", ".husky")
    (tmp_path / "plain").mkdir()
    monkeypatch.chdir(repo / "sub" if where == "cwd" else tmp_path / "plain")
    result = _check(tmp_path / "plain" if where == "cwd" else repo)
    assert result.ok and result.warn and "core.hooksPath" in result.detail


def test_silent_when_the_other_hook_runs_the_scan(repo):
    ps.install_hook(REPO, None, chain=False)
    _git(repo, "config", "core.hooksPath", ".husky")
    (repo / ".husky").mkdir()
    (repo / ".husky" / "pre-push").write_text('harness privacy scan --pre-push "$1" "$2"\n', encoding="utf-8")
    assert not _check(repo).warn


# --- el repo público de la capa ---------------------------------------------------------------------------------------

@pytest.fixture()
def layer(tmp_path):
    root = tmp_path / "layer"
    root.mkdir()
    (root / "overlay.toml").write_text("[public_repo]\nrepo = 'Acme/Widget'\n", encoding="utf-8")
    return root


def _check_with(layer: Path, code_root: Path) -> doctor.CheckResult:
    paths = replace(resolve_paths(), code_root=code_root, overlay_root=layer)
    return doctor.CHECKS["prepush_hook_active"].run(paths)


@pytest.mark.parametrize("url", [
    "https://github.com/acme/widget.git", "https://github.com/Acme/Widget", "https://dev" + "@github.com/acme/widget/",
    "git@github.com:acme/widget.git", "ssh://git@ssh.github.com:443/acme/widget.git", "work-alias:acme/widget",
])
def test_a_clone_of_the_public_repo_needs_the_hook(repo, layer, url):
    _git(repo, "remote", "add", "origin", url)
    result = _check_with(layer, repo)
    assert not result.ok and "install-hook" in result.detail
    ps.install_hook(REPO, None, chain=False)
    result = _check_with(layer, repo)
    assert result.ok and not result.warn
    _git(repo, "config", "core.hooksPath", ".husky")
    assert not _check_with(layer, repo).ok


def test_a_push_address_of_its_own_counts_too(repo, layer):
    _git(repo, "remote", "add", "origin", "https://github.com/someone/fork.git")
    assert _check_with(layer, repo).ok
    _git(repo, "remote", "set-url", "--push", "origin", "https://github.com/acme/widget.git")
    assert not _check_with(layer, repo).ok


def test_another_hook_in_the_place_of_ours_is_not_enough(repo, layer):
    _git(repo, "remote", "add", "origin", "https://github.com/acme/widget.git")
    (repo / ".git" / "hooks").mkdir(exist_ok=True)
    (repo / ".git" / "hooks" / "pre-push").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    assert not _check_with(layer, repo).ok


@pytest.mark.parametrize("url", [
    None, "https://github.com/acme/widget-old.git", "https://github.com/other/acme/widget2", "https://github.com/xacme/widget",
    "D:/backup/acme/widget.git", "/srv/acme/widget.git",
])
def test_any_other_clone_is_left_alone(repo, layer, tmp_path, url):
    if url:
        _git(repo, "remote", "add", "origin", url)
    (tmp_path / "plain").mkdir()
    for folder in (repo, tmp_path / "plain"):
        result = _check_with(layer, folder)
        assert result.ok and not result.warn, folder


def test_without_git_the_clone_is_not_called_safe(repo, layer, tmp_path, monkeypatch):
    def _no_git(*_a, **_k):
        raise FileNotFoundError("git")

    (tmp_path / "plain").mkdir()
    monkeypatch.setattr(ps.subprocess, "run", _no_git)
    result = _check_with(layer, repo)
    assert not result.ok and "git" in result.detail
    monkeypatch.chdir(tmp_path / "plain")
    assert _check_with(layer, tmp_path / "plain").ok  # aquí no hay nada que subir


def test_a_clone_that_git_refuses_to_read_is_not_called_safe(repo, layer):
    (repo / ".git" / "config").write_text("[broken\n", encoding="utf-8")
    assert not _check_with(layer, repo).ok
    assert _check(repo).ok  # sin repo público declarado, no hay nada que exigir
