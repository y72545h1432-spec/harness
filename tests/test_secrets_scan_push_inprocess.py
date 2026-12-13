"""`secrets_scan_guard` en `git push`: remotos y ramas se leen del disco y solo queda el `git log -p`.

Cada subproceso de git cuesta ~30 ms en Windows (SIM-010). Lo que no se puede leer con certeza (config con algo
raro, una revisión que no es una rama, variables de entorno de git) cae al subproceso de antes, nunca a permitir.
Los secretos se construyen en el test y son claramente falsos.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from harness.governance import secrets_scan
from harness.governance.guards import secrets_scan_guard
from harness.governance.secrets_scan import branch_on_disk, git_dirs, has_remotes_on_disk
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


def _init(path: Path) -> Path:
    path.mkdir(parents=True)
    _git(path, "init", "-q", "-b", "main")
    nohooks = path.parent / f"{path.name}_nohooks"
    nohooks.mkdir()
    _git(path, "config", "core.hooksPath", str(nohooks))
    _commit(path, "base.txt", "base\n")
    return path


def _with_remote(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    remote.mkdir()
    _git(remote, "init", "-q", "--bare", "-b", "main")
    repo = _init(tmp_path / "repo")
    _git(repo, "remote", "add", "origin", str(remote))
    _git(repo, "push", "-q", "origin", "main")
    return repo


def _ev(cwd: Path, command: str) -> HarnessEvent:
    return HarnessEvent(event_type=EventType.PRE_TOOL, runtime="claude-code", cwd=str(cwd),
                        tool_name="Bash", tool_input={"command": command})


def _count_git(monkeypatch) -> list[list[str]]:
    calls: list[list[str]] = []
    real_popen = subprocess.Popen

    class Popen(real_popen):  # type: ignore[misc, valid-type]
        def __init__(self, cmd, *a, **k):
            if isinstance(cmd, (list, tuple)) and cmd and cmd[0] == "git":
                calls.append(list(cmd))
            super().__init__(cmd, *a, **k)

    monkeypatch.setattr(subprocess, "Popen", Popen)
    return calls


def _subcommands(calls: list[list[str]]) -> list[str]:
    return [c[1] for c in calls]


def _git_says_remotes(repo: Path) -> bool:
    return bool(_git(repo, "remote").strip())


# --- remotos: la lectura del disco dice lo mismo que `git remote` -------------------------------------------------

def test_without_remotes_only_git_log_runs_and_all_branches_are_scanned(tmp_path, monkeypatch):
    repo = _init(tmp_path / "repo")
    _git(repo, "checkout", "-q", "-b", "lado")
    _commit(repo, "lado.txt", f"TOKEN = '{FAKE_TOKEN}'\n")
    _git(repo, "checkout", "-q", "main")
    assert has_remotes_on_disk(*git_dirs(str(repo))) is False
    calls = _count_git(monkeypatch)
    dec = secrets_scan_guard(_ev(repo, "git push https://example.invalid/x.git main"))
    assert dec.decision is DecisionKind.DENY
    assert "GitHub token" in dec.reason
    assert _subcommands(calls) == ["log"], calls


def test_with_a_remote_only_git_log_runs(tmp_path, monkeypatch):
    repo = _with_remote(tmp_path)
    _commit(repo, "f.txt", f"TOKEN = '{FAKE_TOKEN}'\n")
    assert has_remotes_on_disk(*git_dirs(str(repo))) is True
    calls = _count_git(monkeypatch)
    assert secrets_scan_guard(_ev(repo, "git push origin main")).decision is DecisionKind.DENY
    assert _subcommands(calls) == ["log"], calls


@pytest.mark.parametrize(
    "extra",
    [
        "",  # sin remoto
        '[remote "a"]\n\tfetch = +refs/heads/*:refs/remotes/a/*\n',  # remoto sin url: git lo lista igual
        '[remote "b"]\n\tprune = true\n',
        '[remote "vacio"]\n',  # sección sin claves: git no la lista
        '[remote]\n\tpushDefault = x\n',  # clave de dos partes: no crea remoto
        '[branch "main"]\n\tremote = origin\n',  # nombrar un remoto en una rama no lo crea
        '[remote "c"] url = /x\n',  # clave en la misma línea de la cabecera
        '[remote.legado]\n\turl = /x\n',  # cabecera antigua
        '[core]\n\tx = "uno \\\n[remote \\"no\\"]"\n',  # una cabecera dentro de un valor continuado no cuenta
    ],
)
def test_disk_reading_agrees_with_git_remote(tmp_path, extra):
    repo = _init(tmp_path / "repo")
    with (repo / ".git" / "config").open("a", encoding="utf-8") as fh:
        fh.write(extra)
    on_disk = has_remotes_on_disk(*git_dirs(str(repo)))
    assert on_disk is None or on_disk == _git_says_remotes(repo), (extra, on_disk)
    assert on_disk is not None, extra  # todas estas formas son legibles: no hace falta preguntar a git


def test_unreadable_config_falls_back_to_git_remote(tmp_path, monkeypatch):
    repo = _with_remote(tmp_path)
    _commit(repo, "f.txt", f"TOKEN = '{FAKE_TOKEN}'\n")
    real = secrets_scan._read_config_text

    def broken(path: Path) -> str:
        if path.name == "config":
            raise OSError("ilegible")
        return real(path)

    monkeypatch.setattr(secrets_scan, "_read_config_text", broken)
    assert has_remotes_on_disk(*git_dirs(str(repo))) is None
    calls = _count_git(monkeypatch)
    dec = secrets_scan_guard(_ev(repo, "git push origin main"))
    assert dec.decision is DecisionKind.DENY
    assert _subcommands(calls) == ["remote", "log"], calls


def test_config_git_cannot_parse_still_denies(tmp_path):
    repo = _init(tmp_path / "repo")
    with (repo / ".git" / "config").open("a", encoding="utf-8") as fh:
        fh.write('[remote "roto"\n\turl = /x\n')
    assert has_remotes_on_disk(*git_dirs(str(repo))) is None
    dec = secrets_scan_guard(_ev(repo, "git push origin main"))
    assert dec.decision is DecisionKind.DENY
    assert "could not be checked" in dec.reason


def test_include_with_a_remote_falls_back_to_git(tmp_path, monkeypatch):
    repo = _init(tmp_path / "repo")
    inc = tmp_path / "inc.cfg"
    inc.write_text('[remote "desde_include"]\n\turl = /x\n', encoding="utf-8")
    _git(repo, "config", "includeIf.gitdir:/nunca/.path", str(inc))
    assert has_remotes_on_disk(*git_dirs(str(repo))) is None  # la condición no se evalúa aquí: pregunta a git
    calls = _count_git(monkeypatch)
    secrets_scan_guard(_ev(repo, "git push origin main"))
    assert _subcommands(calls)[0] == "remote", calls


def test_git_environment_overrides_fall_back_to_git(tmp_path, monkeypatch):
    repo = _with_remote(tmp_path)
    monkeypatch.setenv("GIT_NAMESPACE", "otro")
    assert git_dirs(str(repo)) is None
    calls = _count_git(monkeypatch)
    secrets_scan_guard(_ev(repo, "git push origin main"))
    assert _subcommands(calls)[0] == "remote", calls


# --- ramas: refs/heads/<rama> suelta o en packed-refs, también en un worktree -----------------------------------

def test_branch_only_in_packed_refs_is_resolved_on_disk(tmp_path, monkeypatch):
    repo = _with_remote(tmp_path)
    _git(repo, "checkout", "-q", "-b", "otra")
    _commit(repo, "otra.txt", f"TOKEN = '{FAKE_TOKEN}'\n")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "pack-refs", "--all")
    assert not (repo / ".git" / "refs" / "heads" / "otra").exists()
    calls = _count_git(monkeypatch)
    assert secrets_scan_guard(_ev(repo, "git push origin otra")).decision is DecisionKind.DENY
    assert _subcommands(calls) == ["log"], calls
    assert "otra" in calls[0]


def test_worktree_with_gitdir_file_reads_refs_and_config_from_the_common_dir(tmp_path, monkeypatch):
    repo = _with_remote(tmp_path)
    wt = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", "-b", "wtrama", str(wt))
    _git(repo, "branch", "-q", "lado")
    _git(repo, "pack-refs", "--all")
    _commit(wt, "wt.txt", f"TOKEN = '{FAKE_TOKEN}'\n")
    assert (wt / ".git").is_file()
    gitdir, common = git_dirs(str(wt))
    assert gitdir != common and (common / "config").is_file()
    assert has_remotes_on_disk(gitdir, common) is True
    calls = _count_git(monkeypatch)
    dec = secrets_scan_guard(_ev(wt, "git push origin lado wtrama"))
    assert dec.decision is DecisionKind.DENY
    assert _subcommands(calls) == ["log"], calls


def test_a_tag_on_disk_is_scanned_without_rev_parse(tmp_path, monkeypatch):
    # Ronda 3: cualquier ref que rev-parse miraría y existe en el disco se pasa tal cual a `git log`, que la resuelve
    # igual que rev-parse; si no es un commit, `git log` la ignora o falla (y la guarda niega): nunca más laxo.
    repo = _with_remote(tmp_path)
    _commit(repo, "f.txt", f"TOKEN = '{FAKE_TOKEN}'\n")
    _git(repo, "tag", "v1")
    _git(repo, "reset", "-q", "--hard", "HEAD~1")
    calls = _count_git(monkeypatch)
    assert secrets_scan_guard(_ev(repo, "git push origin v1")).decision is DecisionKind.DENY
    assert _subcommands(calls) == ["log"], calls


def test_an_expression_still_asks_rev_parse(tmp_path, monkeypatch):
    repo = _with_remote(tmp_path)
    _commit(repo, "g.txt", "limpio\n")
    calls = _count_git(monkeypatch)
    secrets_scan_guard(_ev(repo, "git push origin HEAD~1:refs/heads/x"))
    assert _subcommands(calls) == ["rev-parse", "log"], calls


@pytest.mark.parametrize("rev", ["abcd", "v1-1-gabcd123", "lado", "main-worktree/HEAD", "HEAD~1", "config",
                                 "noexiste"])
def test_names_git_could_resolve_another_way_still_ask_git(tmp_path, rev):
    repo = _with_remote(tmp_path)
    _git(repo, "fetch", "-q", "origin")
    _git(repo, "branch", "-q", "lado/x")
    assert branch_on_disk(*git_dirs(str(repo)), rev) is None


# --- ronda 2: la lectura del disco nunca deja pasar lo que el subproceso negaba ------------------------------------

def _decision_via_subprocess(ev: HarnessEvent, monkeypatch) -> DecisionKind:
    """La decisión con las lecturas del disco apagadas: el camino de antes, todo preguntado a git."""
    with monkeypatch.context() as m:
        m.setattr(secrets_scan, "has_remotes_on_disk", lambda *a: None)
        m.setattr(secrets_scan, "branch_on_disk", lambda *a: None)
        return secrets_scan_guard(ev).decision


def _assert_same_or_stricter(ev: HarnessEvent, monkeypatch) -> None:
    old = _decision_via_subprocess(ev, monkeypatch)
    assert old is DecisionKind.DENY  # el escenario solo sirve si el camino de antes niega
    assert secrets_scan_guard(ev).decision is DecisionKind.DENY


def _no_remote_repo_with_secret_on_other_branch(tmp_path: Path) -> Path:
    repo = _init(tmp_path / "repo")
    _git(repo, "checkout", "-q", "-b", "lado")
    _commit(repo, "lado.txt", f"TOKEN = '{FAKE_TOKEN}'\n")
    _git(repo, "checkout", "-q", "main")
    return repo


def test_main_worktree_ref_from_a_linked_worktree_is_not_dropped(tmp_path, monkeypatch):
    # Hallazgo 1: git resuelve `main-worktree/HEAD` sin ruta en disco; «no está» no puede volverse «no existe».
    repo = _with_remote(tmp_path)
    wt = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", "-b", "wtrama", str(wt))  # limpio, igual que origin/main
    _commit(repo, "f.txt", f"TOKEN = '{FAKE_TOKEN}'\n")  # el secreto, solo en el HEAD del worktree principal
    assert subprocess.run(["git", "rev-parse", "--verify", "--quiet", "main-worktree/HEAD^{commit}"], cwd=str(wt),
                          capture_output=True).returncode == 0
    _assert_same_or_stricter(_ev(wt, "git push origin main-worktree/HEAD:refs/heads/x"), monkeypatch)


def test_nested_dot_git_that_git_skips_is_not_read_as_the_repo(tmp_path, monkeypatch):
    # Hallazgo 2: una `.git` sin `objects` no es un repo para git, que sigue subiendo hasta el de verdad.
    repo = _no_remote_repo_with_secret_on_other_branch(tmp_path)
    fake = repo / "sub" / ".git"
    fake.mkdir(parents=True)
    (fake / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (fake / "config").write_text('[remote "falso"]\n\turl = /x\n', encoding="utf-8")
    assert Path(_git(repo / "sub", "rev-parse", "--absolute-git-dir").strip()) == (repo / ".git").resolve()
    _assert_same_or_stricter(_ev(repo / "sub", "git push https://example.invalid/x.git main"), monkeypatch)
    assert git_dirs(str(repo / "sub")) in (None, (repo / ".git", repo / ".git"))


def test_empty_nested_dot_git_does_not_hide_a_named_branch(tmp_path, monkeypatch):
    repo = _with_remote(tmp_path)
    _git(repo, "checkout", "-q", "-b", "otra")
    _commit(repo, "otra.txt", f"TOKEN = '{FAKE_TOKEN}'\n")
    _git(repo, "checkout", "-q", "main")
    (repo / "sub" / ".git").mkdir(parents=True)
    _assert_same_or_stricter(_ev(repo / "sub", "git push origin otra"), monkeypatch)


@pytest.mark.parametrize(
    "extra",
    [
        '[remote "/barra"]\n\turl = /x\n',  # git descarta un remoto que empieza por «/»
        '[core]\n\tx = a\x0c[remote "z"] url = /y\n',  # salto de página: splitlines corta, git no (es parte del valor)
        '[core]\n\tx = a\x1c[remote "z"] url = /y\n',  # separador de fichero: splitlines corta, git no
        '[core]\n\tx = a\x85[remote "z"] url = /y\n',  # NEL: splitlines corta, git no
        '[core]\n\tx = a\u2028[remote "z"] url = /y\n',  # separador de línea Unicode: splitlines corta, git no
    ],
)
def test_remote_sections_git_ignores_do_not_narrow_the_scan(tmp_path, monkeypatch, extra):
    # Hallazgo 3: decir «hay remotos» cuando git no ve ninguno estrecha el escaneo a `--not --remotes`.
    repo = _no_remote_repo_with_secret_on_other_branch(tmp_path)
    with (repo / ".git" / "config").open("a", encoding="utf-8", newline="") as fh:
        fh.write(extra)
    assert not _git_says_remotes(repo)
    assert has_remotes_on_disk(*git_dirs(str(repo))) is not True
    _assert_same_or_stricter(_ev(repo, "git push https://example.invalid/x.git main"), monkeypatch)


def test_git_dirs_that_cannot_be_read_fall_back_to_git(tmp_path, monkeypatch):
    # Hallazgo 4: un `.git` o un `commondir` ilegible no rompe la guarda: se pregunta a git.
    repo = _with_remote(tmp_path)
    _commit(repo, "f.txt", f"TOKEN = '{FAKE_TOKEN}'\n")

    def unreadable(start: str):
        raise OSError("ilegible")

    monkeypatch.setattr(secrets_scan, "git_dirs", unreadable)
    calls = _count_git(monkeypatch)
    assert secrets_scan_guard(_ev(repo, "git push origin main")).decision is DecisionKind.DENY
    assert _subcommands(calls)[0] == "remote", calls


@pytest.mark.parametrize("rev", ["v1", "secreto", "anotada", "origin/main", "FETCH_HEAD", "blobtag", "treetag",
                                 "doble", "otra", "config", "noexiste"])
def test_refs_found_on_disk_decide_the_same_or_stricter_than_rev_parse(tmp_path, monkeypatch, rev):
    """Diferencial contra git real: con la lectura del disco la decisión es la del subproceso o más estricta."""
    repo = _with_remote(tmp_path)
    _git(repo, "fetch", "-q", "origin")
    _git(repo, "tag", "v1")
    _git(repo, "branch", "-q", "doble")
    _git(repo, "tag", "doble")
    _git(repo, "checkout", "-q", "-b", "otra")
    _commit(repo, "otra.txt", f"TOKEN = '{FAKE_TOKEN}'\n")
    _git(repo, "tag", "secreto")
    _git(repo, "tag", "-a", "anotada", "-m", "anotada")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "branch", "-q", "-D", "otra") if rev != "otra" else None
    blob = _git(repo, "hash-object", "-w", "base.txt").strip()
    _git(repo, "tag", "blobtag", blob)
    _git(repo, "tag", "treetag", _git(repo, "rev-parse", "HEAD^{tree}").strip())
    _git(repo, "pack-refs", "--all")
    ev = _ev(repo, f"git push origin {rev}")
    old = _decision_via_subprocess(ev, monkeypatch)
    new = secrets_scan_guard(ev).decision
    assert new == old or (old is DecisionKind.ALLOW and new is DecisionKind.DENY), (rev, old, new)
    if rev in ("secreto", "anotada", "otra"):
        assert new is DecisionKind.DENY
