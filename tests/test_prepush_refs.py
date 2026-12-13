"""F2 (refs) en sombra: `harness prepush` con pushes reales contra un remoto bare local."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from harness.governance.prepush import AGENT_ENV_VARS, install_hook

CODE_ROOT = Path(__file__).resolve().parents[1]


def _env(state: Path, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in AGENT_ENV_VARS and k != "HARNESS_OWNER_PUSH"}
    env["HARNESS_STATE_ROOT"] = str(state)
    env.update(extra)
    return env


def _git(cwd: Path, env: dict[str, str], *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=str(cwd), env=env, capture_output=True, text=True, check=check)


def _build_rig(root: Path) -> None:
    env = _env(root / "state")
    bare = root / "remote.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(bare)], check=True, capture_output=True)
    work = root / "work"
    work.mkdir()
    _git(work, env, "init", "-b", "main")
    _git(work, env, "config", "user.email", "t@example.com")
    _git(work, env, "config", "user.name", "T")
    (work / "a.txt").write_text("1\n", encoding="utf-8")
    _git(work, env, "add", "a.txt")
    _git(work, env, "commit", "-m", "c1")
    _git(work, env, "remote", "add", "origin", str(bare))
    _git(work, env, "push", "origin", "main")  # primer push, aún sin hook
    rc, msg = install_hook(work, CODE_ROOT)
    assert rc == 0, msg


@pytest.fixture()
def rig(tmp_path: Path, git_template):
    git_template("prepush_rig", _build_rig, tmp_path)
    state = tmp_path / "state"
    env = _env(state)
    bare = tmp_path / "remote.git"
    work = tmp_path / "work"

    def commit(name: str) -> None:
        (work / name).write_text(name, encoding="utf-8")
        _git(work, env, "add", name)
        _git(work, env, "commit", "-m", name)

    def last() -> dict:
        rows = [json.loads(x) for x in (state / "shadow" / "prepush_refs.jsonl").read_text(encoding="utf-8").splitlines()]
        return rows[-1]

    return {"work": work, "env": env, "state": state, "commit": commit, "last": last, "bare": bare}


def _push(rig, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
    env = {**rig["env"], **extra}
    return _git(rig["work"], env, "push", *args, check=False)


def _rebase_rewrite(rig) -> None:
    rig["commit"]("b.txt")
    _push(rig, "origin", "main")
    _git(rig["work"], rig["env"], "commit", "--amend", "-m", "b reescrito")


def test_dueno_con_marca_force_with_lease_tras_reescribir_pasa(rig) -> None:
    _rebase_rewrite(rig)
    r = _push(rig, "--force-with-lease", "origin", "main", HARNESS_OWNER_PUSH="1")
    assert r.returncode == 0
    row = rig["last"]()
    assert row["verdict"] == "pass" and row["owner_mark"] is True and row["agent_vars"] == []
    assert row["reason"].startswith("salida_dueno")


def test_dueno_con_marca_borra_rama_remota_pasa(rig) -> None:
    _git(rig["work"], rig["env"], "push", "origin", "main:vieja")
    r = _push(rig, "origin", "--delete", "vieja", HARNESS_OWNER_PUSH="1")
    assert r.returncode == 0
    assert rig["last"]()["verdict"] == "pass"


def test_sin_marca_push_forzado_rechazaria_pero_rc0(rig) -> None:
    _rebase_rewrite(rig)
    r = _push(rig, "-f", "origin", "main")
    assert r.returncode == 0  # sombra: nunca bloquea
    row = rig["last"]()
    assert row["verdict"] == "would_reject" and row["reason"] == "no_fast_forward" and row["owner_mark"] is False


def test_sin_marca_borrado_rechazaria(rig) -> None:
    _git(rig["work"], rig["env"], "push", "origin", "main:vieja")
    r = _push(rig, "origin", "--delete", "vieja")
    assert r.returncode == 0
    row = rig["last"]()
    assert row["verdict"] == "would_reject" and row["reason"] == "borrado_rama_remota"


@pytest.mark.parametrize("var", list(AGENT_ENV_VARS))
def test_marca_con_variable_de_agente_rechazaria(rig, var: str) -> None:
    _rebase_rewrite(rig)
    _push(rig, "-f", "origin", "main", HARNESS_OWNER_PUSH="1", **{var: "1"})
    row = rig["last"]()
    assert row["verdict"] == "would_reject" and row["owner_mark"] is True and row["agent_vars"] == [var]
    assert "1" not in json.dumps(row["agent_vars"])  # solo nombres, nunca valores


def test_rama_nueva_pasa(rig) -> None:
    _git(rig["work"], rig["env"], "checkout", "-b", "nueva")
    rig["commit"]("n.txt")
    _push(rig, "origin", "nueva")
    row = rig["last"]()
    assert row["verdict"] == "pass" and row["reason"] == "rama_nueva"


def test_avance_normal_pasa(rig) -> None:
    rig["commit"]("c.txt")
    _push(rig, "origin", "main")
    row = rig["last"]()
    assert row["verdict"] == "pass" and row["reason"] == "avance_normal"
    assert set(row) >= {"ts", "repo", "remote", "local_ref", "remote_ref", "local_sha", "remote_sha", "latency_ms"}


def test_amend_en_rama_sin_remoto_previo_pasa(rig) -> None:
    _git(rig["work"], rig["env"], "checkout", "-b", "propia")
    rig["commit"]("p.txt")
    _git(rig["work"], rig["env"], "commit", "--amend", "-m", "p2")
    _push(rig, "origin", "propia")
    assert rig["last"]()["verdict"] == "pass"


def test_remote_sha_desconocido_rechazaria(rig) -> None:
    from harness.governance.prepush import run_prepush

    state = rig["state"] / "x"
    run_prepush("origin", "u", f"refs/heads/main {'a' * 40} refs/heads/main {'b' * 40}\n", state, repo=rig["work"], env={})
    row = json.loads((state / "shadow" / "prepush_refs.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert row["verdict"] == "would_reject" and row["reason"] == "remote_sha_desconocido"


def test_git_falla_registra_error_y_rc0(tmp_path: Path) -> None:
    from harness.governance.prepush import run_prepush

    sha = "a" * 40
    rc = run_prepush("o", "u", f"r {sha} r {'c' * 40}\n", tmp_path / "s", repo=tmp_path / "no_existe", env={})
    assert rc == 0
    row = json.loads((tmp_path / "s" / "shadow" / "prepush_refs.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert row["verdict"] == "error"


def test_install_no_pisa_hook_ajeno_y_funciona_en_worktree(rig, tmp_path: Path) -> None:
    other = tmp_path / "otro"
    subprocess.run(["git", "init", str(other)], check=True, capture_output=True)
    hook = other / ".git" / "hooks" / "pre-push"
    hook.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    rc, msg = install_hook(other, CODE_ROOT)
    assert rc != 0 and "someone else" in msg
    assert hook.read_text(encoding="utf-8") == "#!/bin/sh\nexit 0\n"
    # idempotente sobre el propio
    assert install_hook(rig["work"], CODE_ROOT)[0] == 0
    # worktree: el hook cae en el directorio común de hooks
    wt = tmp_path / "wt"
    _git(rig["work"], rig["env"], "worktree", "add", str(wt), "-b", "wtb")
    rc, msg = install_hook(wt, CODE_ROOT)
    assert rc == 0 and Path(msg).is_file()
