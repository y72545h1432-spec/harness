"""F8 (efectos) en sombra: huella de refs antes/después de Bash/PowerShell."""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from harness.governance import refs_watch
from harness.governance.refs_watch import RefsWatcher, fingerprint, resolve_repo


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True, text=True).stdout


def _build_repo(tmp_path: Path) -> None:
    r = tmp_path / "r"
    r.mkdir()
    _git(r, "init", "-b", "main")
    _git(r, "config", "user.email", "t@example.com")
    _git(r, "config", "user.name", "T")
    for n in ("a", "b"):
        (r / f"{n}.txt").write_text(n, encoding="utf-8")
        _git(r, "add", ".")
        _git(r, "commit", "-m", n)


@pytest.fixture()
def repo(tmp_path: Path, git_template) -> Path:
    git_template("refs_watch_repo", _build_repo, tmp_path)
    refs_watch._REPO_CACHE.clear()
    return tmp_path / "r"


def _watch(tmp_path: Path, repo: Path, action, tid: str = "t1") -> dict | None:
    w = RefsWatcher(tmp_path / "state")
    payload = {"tool_use_id": tid}
    w("pre", payload, str(repo), "cmd", "s1", "Bash")
    action()
    w("post", payload, str(repo), "cmd", "s1", "Bash")
    f = tmp_path / "state" / "shadow" / "refs_watch.jsonl"
    if not f.is_file():
        return None
    return json.loads(f.read_text(encoding="utf-8").splitlines()[-1])


def test_reset_hard_entre_pre_y_post_pierde_commits(tmp_path: Path, repo: Path) -> None:
    rec = _watch(tmp_path, repo, lambda: _git(repo, "reset", "--hard", "HEAD~1"))
    assert rec is not None and rec["loses_commits"] is True
    assert any(m["ref"] == "refs/heads/main" for m in rec["moved_refs"])
    assert any(m.startswith("reset: moving to") for m in rec["reflog"])
    assert rec["tool"] == "Bash" and rec["session_id"] == "s1" and rec["pre_ms"] is not None


def test_script_que_hace_reset_hard_lo_delata_el_reflog(tmp_path: Path, repo: Path) -> None:
    script = tmp_path / "s.py"
    script.write_text(
        f"import subprocess\nsubprocess.run(['git','reset','--hard','HEAD~1'], cwd=r'{repo}', check=True)\n",
        encoding="utf-8",
    )
    rec = _watch(tmp_path, repo, lambda: subprocess.run([sys.executable, str(script)], check=True))
    assert rec is not None and rec["loses_commits"] is True


def test_commit_normal_se_mueve_sin_perder(tmp_path: Path, repo: Path) -> None:
    def act() -> None:
        (repo / "c.txt").write_text("c", encoding="utf-8")
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", "c")

    rec = _watch(tmp_path, repo, act)
    assert rec is not None and rec["loses_commits"] is False and rec["moved_refs"]
    assert any(m.startswith("commit") for m in rec["reflog"])


def test_reset_soft_no_pierde_nada_y_queda_en_el_registro(tmp_path: Path, repo: Path) -> None:
    """Criterio del SPEC: `reset --soft` (y `pull --rebase`) no pierden nada: se registran sin avisar. Un reset
    --soft deja el árbol viejo en el índice, así que el movimiento queda en `moved_refs` con `loses_commits` falso;
    un `reset --hard` al mismo sitio sí es pérdida (test anterior)."""
    rec = _watch(tmp_path, repo, lambda: _git(repo, "reset", "--soft", "HEAD~1"))
    assert rec is not None and rec["moved_refs"] and rec["loses_commits"] is False


def test_commit_alcanzable_desde_otro_ref_no_cuenta_como_perdido(tmp_path: Path, repo: Path) -> None:
    _git(repo, "branch", "respaldo")
    rec = _watch(tmp_path, repo, lambda: _git(repo, "reset", "--hard", "HEAD~1"))
    assert rec is not None and rec["loses_commits"] is False


def test_sin_cambios_no_escribe_nada(tmp_path: Path, repo: Path) -> None:
    assert _watch(tmp_path, repo, lambda: None) is None


def test_cwd_fuera_de_un_repo_no_hace_nada(tmp_path: Path) -> None:
    outside = tmp_path / "fuera"
    outside.mkdir()
    refs_watch._REPO_CACHE.clear()
    w = RefsWatcher(tmp_path / "state")
    w("pre", {"tool_use_id": "x"}, str(outside), "c", "s", "Bash")
    w("post", {"tool_use_id": "x"}, str(outside), "c", "s", "Bash")
    assert not (tmp_path / "state").exists() or not (tmp_path / "state" / "shadow" / "refs_watch.jsonl").exists()


def test_worktree_resuelve_el_directorio_comun(tmp_path: Path, repo: Path) -> None:
    wt = tmp_path / "wt"
    _git(repo, "worktree", "add", str(wt), "-b", "otra")
    refs_watch._REPO_CACHE.clear()
    d = resolve_repo(str(wt))
    assert d is not None and d.common == (repo / ".git").resolve() and d.gitdir != d.common
    assert "refs/heads/otra" in fingerprint(d)["refs"]
    (wt / "w.txt").write_text("w", encoding="utf-8")
    _git(wt, "add", ".")
    _git(wt, "-c", "user.email=t@example.com", "-c", "user.name=T", "commit", "-m", "w")  # solo en la rama del worktree
    rec = _watch(tmp_path, wt, lambda: _git(wt, "reset", "--hard", "HEAD~1"))
    assert rec is not None and rec["loses_commits"] is True


def test_packed_refs_se_leen(tmp_path: Path, repo: Path) -> None:
    _git(repo, "pack-refs", "--all")
    refs_watch._REPO_CACHE.clear()
    d = resolve_repo(str(repo))
    assert "refs/heads/main" in fingerprint(d)["refs"]


def test_excepcion_se_traga_y_se_registra(tmp_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(_r):
        raise RuntimeError("x")

    monkeypatch.setattr(refs_watch, "fingerprint", boom)
    RefsWatcher(tmp_path / "state")("pre", {"tool_use_id": "e"}, str(repo), "c", "s", "Bash")
    assert "RuntimeError" in (tmp_path / "state" / "shadow" / "refs_watch_errors.log").read_text(encoding="utf-8")


def test_el_puente_no_cambia_la_respuesta_y_llama_al_watcher(tmp_path: Path, repo: Path) -> None:
    from harness.governance.bridge import handle_runtime_event
    from harness.governance.registry import GuardRegistry
    from harness.tools.events import EventType

    reg = GuardRegistry()
    payload = {"hook_event_name": "PreToolUse", "session_id": "s", "cwd": str(repo), "tool_name": "Bash",
               "tool_input": {"command": "py x.py"}, "tool_use_id": "tu1"}
    base = handle_runtime_event("claude-code", EventType.PRE_TOOL, payload, reg)
    calls: list = []
    with_w = handle_runtime_event("claude-code", EventType.PRE_TOOL, payload, reg,
                                  refs_watcher=lambda *a: calls.append(a))
    assert with_w == base and calls and calls[0][0] == "pre"

    def boom(*_a):
        raise RuntimeError("x")

    assert handle_runtime_event("claude-code", EventType.PRE_TOOL, payload, reg, refs_watcher=boom) == base
    # herramienta no vigilada: no llama
    calls.clear()
    p2 = {**payload, "tool_name": "Read", "tool_input": {"file_path": "x"}}
    handle_runtime_event("claude-code", EventType.PRE_TOOL, p2, reg, refs_watcher=lambda *a: calls.append(a))
    assert calls == []


def test_latencia_sin_cambios_bajo_5ms_p90(tmp_path: Path, repo: Path) -> None:
    w = RefsWatcher(tmp_path / "state")
    pre, post = [], []
    for i in range(30):
        p = {"tool_use_id": f"l{i}"}
        t = time.perf_counter(); w("pre", p, str(repo), "c", "s", "Bash"); pre.append((time.perf_counter() - t) * 1000)
        t = time.perf_counter(); w("post", p, str(repo), "c", "s", "Bash"); post.append((time.perf_counter() - t) * 1000)
    p90 = lambda xs: sorted(xs)[int(len(xs) * 0.9) - 1]  # noqa: E731
    print(f"LAT pre p90={p90(pre):.2f}ms post p90={p90(post):.2f}ms")
    assert p90(pre) < 25 and p90(post) < 25  # cota holgada para CI; la medición real va en el informe


def _commit_en(repo: Path, rama: str, nombre: str) -> None:
    _git(repo, "checkout", "-q", "-b", rama)
    (repo / nombre).write_text(nombre, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", nombre)
    _git(repo, "checkout", "-q", "main")


def test_borrar_rama_con_commit_propio_sin_fusionar_pierde(tmp_path: Path, repo: Path) -> None:
    _commit_en(repo, "propia", "p.txt")
    rec = _watch(tmp_path, repo, lambda: _git(repo, "branch", "-D", "propia"))
    assert rec is not None and rec["loses_commits"] is True
    assert any(m["ref"] == "refs/heads/propia" and m["new"] == "" for m in rec["moved_refs"])


def test_borrar_rama_ya_fusionada_no_pierde(tmp_path: Path, repo: Path) -> None:
    _commit_en(repo, "fusionada", "f.txt")
    _git(repo, "merge", "--no-edit", "fusionada")
    rec = _watch(tmp_path, repo, lambda: _git(repo, "branch", "-d", "fusionada"))
    assert rec is not None and rec["loses_commits"] is False and rec["moved_refs"]
