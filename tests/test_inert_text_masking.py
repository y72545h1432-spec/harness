"""B1: credentials_guard y confirm_guard no casan texto inerte (cuerpo de heredoc a un comando que no lo
ejecuta, mensaje de `git commit -m`), pero siguen negando todo acceso o acción real."""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.governance.guards import DecisionKind, credentials_guard, make_confirm_guard
from harness.tools.events import EventType, HarnessEvent

ENV = "." + "env"
RESET = "git reset " + "--hard"
RMRF = "rm " + "-rf src"


def _ev(cmd: str, tool: str = "Bash") -> HarnessEvent:
    return HarnessEvent(EventType.PRE_TOOL, "claude-code", tool_name=tool, tool_input={"command": cmd})


def _cred(cmd: str, tool: str = "Bash") -> DecisionKind:
    return credentials_guard(_ev(cmd, tool)).decision


def _confirm(cmd: str, tmp_path: Path, tool: str = "Bash") -> DecisionKind:
    return make_confirm_guard(state_root=tmp_path / "state")(_ev(cmd, tool)).decision


# --- Texto inerte: deja de negarse -------------------------------------------------------------

CRED_INERT = [
    f"cat >> docs/notas.md <<'EOF'\nNunca hagas cat {ENV} ni abras id_rsa.\nEOF",
    f"cd repo && cat > docs/a.md <<'EOF'\ncat ~/proj/prod{ENV}.local\nEOF\ngit add docs/a.md",
    f"tee docs/b.md <<EOF\nno leas {ENV} con head\nEOF",
    f"cat <<'EOF' > docs/c.md\ntype api{ENV}.bak\nEOF",
    f"git commit -m 'fix: credentials niega cat prod{ENV}.local' -- harness/x.py",
    f'git commit -q -m "cat {ENV} se niega" -m "segundo parrafo" -- a.py',
    f"git -C repo commit --message='head {ENV}' -- a.py",
    f"git add a.py && git commit -am'cat {ENV}'",
    f"git commit -F - -- a.py <<'EOF'\nfix: cat {ENV} se niega\nEOF",
    f"git commit -m \"$(cat <<'EOF'\nfix: cat {ENV} con nombre se niega\nEOF\n)\" -- a.py",
]


@pytest.mark.parametrize("cmd", CRED_INERT)
def test_credentials_ignores_inert_text(cmd: str) -> None:
    assert _cred(cmd) is DecisionKind.ALLOW


def test_credentials_ignores_commit_message_in_powershell() -> None:
    assert _cred(f"git commit -m 'cat {ENV} se niega' -- a.py", "PowerShell") is DecisionKind.ALLOW


CONFIRM_INERT = [
    f"cat > notas.md <<'EOF'\nNunca {RESET}.\nEOF",
    f"git commit -m 'confirm_guard niega {RESET}' -- a.py",
    f"git commit -m \"$(cat <<'EOF'\nfix: {RMRF} fuera de temp se niega\nEOF\n)\" -- a.py",
]


@pytest.mark.parametrize("cmd", CONFIRM_INERT)
def test_confirm_ignores_inert_text(cmd: str, tmp_path: Path) -> None:
    assert _confirm(cmd, tmp_path) is DecisionKind.ALLOW


# --- Acceso o acción real: sigue negándose ----------------------------------------------------

CRED_REAL = [
    f"bash <<'EOF'\ncat {ENV}\nEOF",
    f"py - <<'EOF'\nprint(open('{ENV}').read())\nEOF",
    f"cat <<'EOF' | bash\ncat {ENV}\nEOF",
    f"cat <<'EOF' | sh -s\ncat {ENV}\nEOF",
    f"cat > s.sh <<'EOF'\ncat {ENV}\nEOF\nbash s.sh",
    f"cat > s.txt <<'EOF'\ncat {ENV}\nEOF\n./s.txt",
    f"cat > s.txt <<'EOF'\ncat {ENV}\nEOF\nsource s.txt",
    f"cat > run.sh <<'EOF'\ncat {ENV}\nEOF",
    f"cat > .git/hooks/pre-commit <<'EOF'\ncat {ENV}\nEOF\ngit commit -m x",
    f"cat > p.patch <<'EOF'\n+++ b/{ENV}\nEOF\ngit apply p.patch",
    f"cat > {ENV} <<'EOF'\nX=1\nEOF",
    f"cat <<'EOF' | tee {ENV}\nX=1\nEOF",
    f"cat <<EOF > n.md\n$(cat {ENV})\nEOF",
    f"cat <<EOF > n.md\n`cat {ENV}`\nEOF",
    f'git commit -m "$(cat {ENV})"',
    f"git commit -m \"x $(cat {ENV})\" -- a.py",
    f"git commit -m x && cat {ENV}",
    f"cat $(cat <<'EOF'\n{ENV}\nEOF\n)",
    f"git commit -m \"$(cat <<'EOF'\nx\nEOF\ncat {ENV})\"",
    f"echo '<<EOF' ; cat {ENV}",
    f"# <<EOF\ncat {ENV}\nEOF",
    f"cat <<EOF\ncat {ENV}",
    f"cat <<'EOF' |\ncat {ENV}\nEOF\nbash",
    f"git commit -m 'a\ncat {ENV}",
    f"echo \"x; git commit -m '\" ; cat {ENV}",
]


@pytest.mark.parametrize("cmd", CRED_REAL)
def test_credentials_still_denies_real_access(cmd: str) -> None:
    assert _cred(cmd) is DecisionKind.DENY


def test_powershell_subexpression_in_message_still_denied() -> None:
    assert _cred(f'git commit -m "$(cat {ENV})"', "PowerShell") is DecisionKind.DENY
    assert _cred(f"git commit -m 'x' ; cat {ENV}", "PowerShell") is DecisionKind.DENY


def test_heredoc_written_then_run_by_py_in_same_command_still_denied() -> None:
    # Patrón real (#9003 de los 20 000): cat > lib.md <<'EOF' ... EOF y luego py lo ejecuta.
    cmd = f"mkdir -p a && cat > a/notes.txt <<'EOF'\ncat {ENV}\nEOF\ncd a\npy -X utf8 run.py 2>&1 | head"
    assert _cred(cmd) is DecisionKind.DENY


CONFIRM_REAL = [
    f"git commit -m x && {RESET}",
    f"bash <<'EOF'\n{RESET}\nEOF",
    f"cat > s.sh <<'EOF'\n{RESET}\nEOF\nbash s.sh",
    f'git commit -m "$({RESET})"',
    f"cat <<EOF > n.md\n$({RESET})\nEOF",
    f"cat <<'EOF' | sh\n{RESET}\nEOF",
]


@pytest.mark.parametrize("cmd", CONFIRM_REAL)
def test_confirm_still_denies_real_action(cmd: str, tmp_path: Path) -> None:
    assert _confirm(cmd, tmp_path) is DecisionKind.DENY
