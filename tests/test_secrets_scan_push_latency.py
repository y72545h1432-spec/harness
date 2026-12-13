"""B4: `secrets_scan_guard` lanza menos subprocesos de git en `git push` sin perder detección.

Cada subproceso de git cuesta unos 50 ms en Windows. `git push origin main` lanzaba 4 (`git remote`, un
`rev-parse` por «origin» y otro por «main», y `git log -p`). El primer posicional de `git push` es el repositorio,
no una rama que se sube, y una rama que es la que ya apunta HEAD no añade commits a `git log -p HEAD`: ninguna de
las dos necesita su `rev-parse`. Los secretos se construyen en el test y son claramente falsos.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from harness.governance.guards import secrets_scan_guard
from harness.tools.events import DecisionKind, EventType, HarnessEvent

FAKE_TOKEN = "ghp_" + "EJEMPLOFALSO" + "0" * 16  # forma de token de GitHub, contenido inventado


def _git(cwd: Path, *args: str) -> str:
    env = dict(os.environ)
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
    return subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, env=env, check=True).stdout


def _commit(repo: Path, name: str, content: str) -> None:
    (repo / name).write_text(content, encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", f"add {name}")


def _build_repo(tmp_path: Path) -> None:
    remote = tmp_path / "remote.git"
    remote.mkdir()
    _git(remote, "init", "-q", "--bare", "-b", "main")
    r = tmp_path / "repo"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main")
    nohooks = tmp_path / "nohooks"
    nohooks.mkdir()
    _git(r, "config", "core.hooksPath", str(nohooks))
    _commit(r, "base.txt", "base\n")
    _git(r, "remote", "add", "origin", str(remote))
    _git(r, "push", "-q", "origin", "main")
    for i in range(1, 8):
        _commit(r, f"f{i}.txt", f"TOKEN = '{FAKE_TOKEN}'\n" if i == 6 else f"limpio {i}\n")


@pytest.fixture
def repo(tmp_path: Path, git_template) -> Path:
    """Repo con remoto, 1 commit subido y 7 pendientes; el secreto va en el 6.º pendiente."""
    git_template("secrets_push_latency", _build_repo, tmp_path)
    return tmp_path / "repo"


def _ev(cwd: Path, command: str) -> HarnessEvent:
    return HarnessEvent(event_type=EventType.PRE_TOOL, runtime="claude-code", cwd=str(cwd),
                        tool_name="Bash", tool_input={"command": command})


def _count_git(monkeypatch) -> list[list[str]]:
    """Cuenta los procesos git que se crean. `subprocess.run` crea el suyo con `subprocess.Popen` (global del módulo),
    así que basta con envolver Popen: envolver también run contaría dos veces cada llamada."""
    calls: list[list[str]] = []
    real_popen = subprocess.Popen

    class Popen(real_popen):  # type: ignore[misc, valid-type]
        def __init__(self, cmd, *a, **k):
            if isinstance(cmd, (list, tuple)) and cmd and cmd[0] == "git":
                calls.append(list(cmd))
            super().__init__(cmd, *a, **k)

    monkeypatch.setattr(subprocess, "Popen", Popen)
    return calls


@pytest.mark.parametrize(
    "cmd",
    ["git push origin main", "git push -u origin main", "git push origin HEAD", "git push --force origin main",
     "git push origin main 2>&1", "git push origin main > salida.txt"],
)
def test_push_de_la_rama_actual_lanza_dos_subprocesos_y_sigue_negando(repo, monkeypatch, cmd):
    calls = _count_git(monkeypatch)
    dec = secrets_scan_guard(_ev(repo, cmd))
    assert dec.decision is DecisionKind.DENY, cmd
    assert "GitHub token" in dec.reason
    assert len(calls) <= 2, calls


def test_push_sin_argumentos_sigue_negando_el_sexto_pendiente(repo):
    assert secrets_scan_guard(_ev(repo, "git push")).decision is DecisionKind.DENY


def test_etiqueta_con_el_nombre_de_la_rama_no_se_salta(repo):
    # `main` ambiguo: `git rev-parse main` elige la etiqueta (refs/tags va antes que refs/heads). Si el atajo
    # diera `main` por HEAD sin mirar, el secreto de la etiqueta pasaría.
    _git(repo, "reset", "-q", "--hard", "HEAD~3")  # HEAD limpio: el secreto (6.º) queda fuera de main
    _git(repo, "checkout", "-q", "-b", "lado")
    _commit(repo, "lado.txt", f"TOKEN = '{FAKE_TOKEN}'\n")
    _git(repo, "tag", "main")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "branch", "-q", "-D", "lado")
    assert secrets_scan_guard(_ev(repo, "git push origin")).decision is DecisionKind.ALLOW
    assert secrets_scan_guard(_ev(repo, "git push origin main")).decision is DecisionKind.DENY


def test_worktree_resuelve_su_rama_y_sigue_negando(repo, tmp_path, monkeypatch):
    wt = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", "-b", "wtrama", str(wt), "HEAD~3")  # limpio hasta aquí
    _commit(wt, "wt.txt", f"TOKEN = '{FAKE_TOKEN}'\n")
    calls = _count_git(monkeypatch)
    dec = secrets_scan_guard(_ev(wt, "git push origin wtrama"))
    assert dec.decision is DecisionKind.DENY
    assert len(calls) <= 2, calls


def test_otra_rama_nombrada_sigue_revisandose(repo):
    _git(repo, "reset", "-q", "--hard", "HEAD~3")
    _git(repo, "checkout", "-q", "-b", "otra")
    _commit(repo, "otra.txt", f"TOKEN = '{FAKE_TOKEN}'\n")
    _git(repo, "checkout", "-q", "main")
    assert secrets_scan_guard(_ev(repo, "git push origin main")).decision is DecisionKind.ALLOW
    assert secrets_scan_guard(_ev(repo, "git push origin otra")).decision is DecisionKind.DENY
    assert secrets_scan_guard(_ev(repo, "git push origin main otra")).decision is DecisionKind.DENY
