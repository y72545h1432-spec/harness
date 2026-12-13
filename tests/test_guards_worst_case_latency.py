"""Una orden hecha para ser lenta no puede pasar del tope por llamada: si el hook caduca, la orden corre sin revisar.

Cada entrada repite lo que más le cuesta a una parte de `confirm_guard` o de `secrets_scan_guard`. Lo que no cabe en el
tope de trabajo se niega."""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from harness.governance import guards
from harness.governance.guards import make_confirm_guard, secrets_scan_guard
from harness.governance.secrets_scan import PushScanResult
from harness.tools.events import DecisionKind, EventType, HarnessEvent, RuntimeKind

MAX_MS = 250  # el tope por llamada de una ficha SIM
N = 5000

SLOW = {
    "reset": "git reset " * N,
    "reset_lines": "git reset \\\n" * N,
    "every_verb": "git reset git push git clean git branch git checkout git restore git stash git switch " * (N // 8),
    "branch_d": "git branch -d x " * N,
    "checkout": "git checkout x " * N,
    "checkout_ours": "git checkout x --ours " * N,
    "option_without_value": "git " + "--git-dir " * 41 + "!",
    "option_with_value": "git " + "--git-dir=a " * 40 + "!",
    "open_quotes": "git -c '" * N,
    "long_push_flag": "git push -" + "f" * 30_000 + ".",
    "long_branch_flag": "git branch -" + "d" * 30_000 + ".",
    "commas_in_braces": "rm -rf {" + "," * 30_000,
    "braces_after_long_word": "rm -rf " + "a" * 30_000 + "{a,b}",
    "substitutions_in_a_pipe": "$(a)|" * N + " rm -rf x push",
    "doubling_variable": "V=/tmp/x\n" + "V=$V$V\n" * 40 + "rm -rf $V; cd $V; git push",
    "long_variable_chain": "V=a\nrm -rf /tmp/" + "$V" * 3_000 + "; git push",
    "shells_in_a_pipe": "echo 'rm push' | bash " * 1_500,
    "shells_in_a_row": 'bash -c "rm push" ' * 2_000,
    "nested_parens": "(" * 3_000 + "rm push" + ")" * 3_000,
    "backticks": "rm push ` " * 3_001,
    "sudo_rm": "sudo rm -r /tmp/x " * 2_000,
    "sudo_push": "sudo git push " * 2_500,
    "sudo_cd": "sudo cd x push " * 2_500,
    "pushes": "cd a; git push\n" * 2_500,
    "nested_heredocs": "".join(f"bash <<A{i}\n" for i in range(800)) + "rm x; git push\n"
                       + "".join(f"A{i}\n" for i in reversed(range(800))),
    "heredocs": "bash <<A\nrm x push\nA\n" * 2_000,
}


def _event(cmd: str, tool: str) -> HarnessEvent:
    return HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, cwd=str(Path(__file__).parent), tool_name=tool,
                        tool_input={"command": cmd})


def _best_ms(guard, event: HarnessEvent) -> float:
    """La mejor de tres: mide la guarda, no lo que haga la máquina a la vez."""
    best = float("inf")
    for _ in range(3):
        t = time.perf_counter()
        guard(event)
        best = min(best, (time.perf_counter() - t) * 1000)
        if best < MAX_MS:
            break
    return best


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("name", SLOW)
def test_una_orden_repetitiva_no_pasa_del_tope(tmp_path, monkeypatch, name, tool):
    monkeypatch.setattr(guards, "scan_commits_to_push", lambda *a, **k: PushScanResult())
    event = _event(SLOW[name], tool)
    assert _best_ms(make_confirm_guard(state_root=tmp_path), event) < MAX_MS
    assert _best_ms(secrets_scan_guard, event) < MAX_MS


@pytest.mark.parametrize("act", ["rm -rf ~/notes", "git push"])
def test_lo_que_no_cabe_en_el_tope_de_trabajo_se_niega(tmp_path, monkeypatch, act):
    monkeypatch.setattr(guards, "scan_commits_to_push", lambda *a, **k: PushScanResult())
    guard = secrets_scan_guard if act == "git push" else make_confirm_guard(state_root=tmp_path)
    word = "push" if act == "git push" else "rm"
    for filler in (f'bash -c "true {word}" ' * 20_000, "(" * 3_000 + f"true {word}" + ")" * 3_000):
        dec = guard(_event(f"{filler}\n{act}", "Bash"))
        assert dec.decision is DecisionKind.DENY
        assert "too long" in dec.reason and "split it" in dec.reason


def test_un_for_con_mas_valores_de_los_que_se_siguen_se_niega(tmp_path):
    """El destino que no se mira es justo el que se borraría sin avisar."""
    cmd = "for d in " + " ".join(f"/tmp/x{i}" for i in range(100)) + " ~/notes; do rm -rf $d; done"
    assert make_confirm_guard(state_root=tmp_path)(_event(cmd, "Bash")).decision is DecisionKind.DENY
    cmd = "for d in " + " ".join(f"/tmp/x{i}" for i in range(20)) + "; do rm -rf $d; done"
    assert make_confirm_guard(state_root=tmp_path)(_event(cmd, "Bash")).decision is DecisionKind.ALLOW


@pytest.mark.parametrize("cmd", [
    "git reset " * 50 + "--hard", "git " + "-p " * 100 + "reset --hard", "git -c 'a;b' -c \"c d\" reset --hard",
    "git push -f; echo ok", "(git push -f)", '{ git push -uf; }', 'bash -c "git push -f"', "git clean -fd; ls",
    "git branch -D vieja; ls", "git branch -d -f vieja; ls", "git checkout --ours a; git checkout -- b",
    "git checkout --ours a git checkout -- b", "git stash; git stash drop", "git stash" + " " * 200 + "drop",
    '& "C:\\Program Files\\Git\\cmd\\git.exe" reset --hard', "git switch -f main; ls", "git checkout .; ls",
])
def test_los_actos_de_git_se_siguen_viendo(tmp_path, cmd):
    assert make_confirm_guard(state_root=tmp_path)(_event(cmd, "Bash")).decision is DecisionKind.DENY


@pytest.mark.parametrize("cmd", [
    "git push origin main; rm -f x", "git branch -d feature-f; ls -f", "git checkout -b fix-f; ls -f",
    "git checkout --theirs -- a; git add a", "git clean -n; rm -f x", "git reset --soft HEAD~1; echo --hard",
    "git restore --staged a; git status", "git switch main | tail -f", "git stash push -m drop",
])
def test_los_vecinos_legitimos_siguen_pasando(tmp_path, cmd):
    assert make_confirm_guard(state_root=tmp_path)(_event(cmd, "Bash")).decision is DecisionKind.ALLOW
