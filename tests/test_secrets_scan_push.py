"""U6 / §7.1 (a1): el chequeo de secretos antes de `git push` mira todo lo que se sube y falla cerrado.

Antes revisaba `git log -n 5 -p` y devolvía vacío si git fallaba: un secreto en el 6.º commit sin subir pasaba,
y un git roto también. Los secretos se construyen en el test y son claramente falsos.
"""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

from harness import _hook_entry
from harness.governance import guards, secrets_scan
from harness.governance.guards import secrets_scan_guard
from harness.tools.events import DecisionKind, EventType, HarnessEvent

FAKE_TOKEN = "ghp_" + "EJEMPLOFALSO" + "0" * 16  # forma de token de GitHub, contenido inventado


def _git(cwd: Path, *args: str) -> str:
    env = dict(os.environ)
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
    proc = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, env=env, check=True)
    return proc.stdout


def _init(path: Path) -> Path:
    path.mkdir(parents=True)
    _git(path, "init", "-q", "-b", "main")
    nohooks = path.parent / f"{path.name}-nohooks"
    nohooks.mkdir()
    _git(path, "config", "core.hooksPath", str(nohooks))
    return path


def _commit(repo: Path, name: str, content: str) -> None:
    (repo / name).write_text(content, encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", f"add {name}")


def _build_with_remote(tmp_path: Path) -> None:
    remote = tmp_path / "remote.git"
    remote.mkdir()
    _git(remote, "init", "-q", "--bare", "-b", "main")
    repo = _init(tmp_path / "repo")
    _commit(repo, "base.txt", "base\n")
    _git(repo, "remote", "add", "origin", str(remote))
    _git(repo, "push", "-q", "origin", "main")


_TEMPLATE = None


@pytest.fixture(autouse=True)
def _plantilla(git_template):
    global _TEMPLATE
    _TEMPLATE = git_template


def _with_remote(tmp_path: Path) -> Path:
    """Remoto bare + repo con 1 commit subido; se copia de la plantilla de la sesión (tests/conftest.py)."""
    _TEMPLATE("secrets_push_with_remote", _build_with_remote, tmp_path)
    return tmp_path / "repo"


def _push_ev(cwd: Path | str, command: str = "git push origin main") -> HarnessEvent:
    return HarnessEvent(event_type=EventType.PRE_TOOL, runtime="claude-code", cwd=str(cwd),
                        tool_name="Bash", tool_input={"command": command})


def test_secreto_en_el_sexto_commit_sin_subir_deniega(tmp_path):
    repo = _with_remote(tmp_path)
    _commit(repo, "cfg.py", f"TOKEN = '{FAKE_TOKEN}'\n")
    for i in range(5):
        _commit(repo, f"f{i}.txt", f"limpio {i}\n")
    dec = secrets_scan_guard(_push_ev(repo))
    assert dec.decision is DecisionKind.DENY
    assert "GitHub token" in dec.reason


def test_repo_limpio_deja_pasar(tmp_path):
    repo = _with_remote(tmp_path)
    for i in range(3):
        _commit(repo, f"f{i}.txt", f"limpio {i}\n")
    assert secrets_scan_guard(_push_ev(repo)).decision is DecisionKind.ALLOW


def test_lo_ya_subido_no_se_vuelve_a_mirar(tmp_path):
    repo = _with_remote(tmp_path)
    _commit(repo, "cfg.py", f"TOKEN = '{FAKE_TOKEN}'\n")
    _git(repo, "push", "-q", "origin", "main")
    _git(repo, "rm", "-q", "cfg.py")
    _git(repo, "commit", "-q", "-m", "quita el token")  # solo líneas borradas: no es un secreto nuevo
    assert secrets_scan_guard(_push_ev(repo)).decision is DecisionKind.ALLOW


def test_git_que_falla_deniega(tmp_path):
    no_repo = tmp_path / "sin-git"
    no_repo.mkdir()
    dec = secrets_scan_guard(_push_ev(no_repo))
    assert dec.decision is DecisionKind.DENY
    assert "could not be checked" in dec.reason


def test_carpeta_inexistente_deniega(tmp_path):
    dec = secrets_scan_guard(_push_ev(tmp_path / "no-existe"))
    assert dec.decision is DecisionKind.DENY


def test_sin_remotos_mira_todas_las_ramas(tmp_path):
    repo = _init(tmp_path / "solo-local")
    _commit(repo, "cfg.py", f"TOKEN = '{FAKE_TOKEN}'\n")
    for i in range(6):
        _commit(repo, f"f{i}.txt", f"limpio {i}\n")
    dec = secrets_scan_guard(_push_ev(repo, "git push https://example.invalid/r.git main"))
    assert dec.decision is DecisionKind.DENY


def test_rama_nombrada_en_el_push_tambien_se_mira(tmp_path):
    repo = _with_remote(tmp_path)
    _git(repo, "checkout", "-q", "-b", "otra")
    _commit(repo, "cfg.py", f"TOKEN = '{FAKE_TOKEN}'\n")
    _git(repo, "checkout", "-q", "main")
    dec = secrets_scan_guard(_push_ev(repo, "git push origin otra"))
    assert dec.decision is DecisionKind.DENY


def test_cd_y_git_c_apuntan_al_repo_real(tmp_path):
    repo = _with_remote(tmp_path)
    _commit(repo, "cfg.py", f"TOKEN = '{FAKE_TOKEN}'\n")
    elsewhere = tmp_path / "otra-carpeta"
    elsewhere.mkdir()
    msys = "/" + repo.drive[0].lower() + repo.as_posix()[2:]  # C:/x/y -> /c/x/y, como lo escribe Git Bash
    for cmd in (f'cd "{repo}" && git push origin main', f'git -C "{repo}" push origin main',
                f"cd {repo.as_posix()} && git push", f"cd {msys} && git push origin main",
                f'Set-Location "{repo}"; git push'):
        dec = secrets_scan_guard(_push_ev(elsewhere, cmd))
        assert dec.decision is DecisionKind.DENY, cmd


def test_tope_de_tamano_avisa_en_vez_de_pasar_callado(tmp_path, monkeypatch):
    repo = _with_remote(tmp_path)
    _commit(repo, "grande.txt", "x" * 5000 + "\n")
    monkeypatch.setattr(secrets_scan, "MAX_PUSH_SCAN_BYTES", 1000)
    dec = secrets_scan_guard(_push_ev(repo))
    assert dec.decision is DecisionKind.WARN
    assert "size limit" in dec.reason


def _change(repo: Path, name: str, before: str, after: str) -> None:
    """`before` ya está en el remoto; `after` es lo que se sube."""
    _commit(repo, name, before)
    _git(repo, "push", "-q", "origin", "main")
    _commit(repo, name, after)


def test_un_secreto_que_solo_es_contexto_del_cambio_no_cuenta(tmp_path):
    """Ya estaba subido: cambiar la línea de al lado no lo sube otra vez."""
    repo = _with_remote(tmp_path)
    _change(repo, "doc.md", f"uno\nclave {FAKE_TOKEN}\ntres\n", f"UNO\nclave {FAKE_TOKEN}\ntres\n")
    assert secrets_scan_guard(_push_ev(repo)).decision is DecisionKind.ALLOW


@pytest.mark.parametrize("message", [f"usa {FAKE_TOKEN}", f"titulo\n\n- con guion {FAKE_TOKEN}\n- otro", f"titulo\n\n@@ x\n {FAKE_TOKEN}"])
def test_un_secreto_en_el_mensaje_cuenta(tmp_path, message):
    repo = _with_remote(tmp_path)
    _commit(repo, "a.txt", "a\n")  # con otro commit y su diff por delante
    (repo / "b.txt").write_text("b\n", encoding="utf-8")
    _git(repo, "add", "b.txt")
    _git(repo, "commit", "-q", "-m", message)
    _commit(repo, "c.txt", "c\n")
    assert secrets_scan_guard(_push_ev(repo)).decision is DecisionKind.DENY


@pytest.mark.parametrize("line", [f"a\fclave {FAKE_TOKEN}", f"a\u2028clave {FAKE_TOKEN}", f"+ {FAKE_TOKEN}", f"- {FAKE_TOKEN}", f"@@ {FAKE_TOKEN}"])
def test_una_linea_anadida_cuenta_entera(tmp_path, line):
    """Un salto de página o `U+2028` dentro de la línea no la parte; git solo parte por `\\n`."""
    repo = _with_remote(tmp_path)
    _change(repo, "doc.md", "uno\ndos\n", f"uno\n{line}\ndos\n")
    assert secrets_scan_guard(_push_ev(repo)).decision is DecisionKind.DENY


def test_una_clave_privada_cambiada_bajo_la_misma_cabecera_cuenta(tmp_path):
    """La cabecera queda como contexto: lo que cambia es el material."""
    repo = _with_remote(tmp_path)
    head, tail = ("-" * 5 + f"{w} PRIVATE " + "KEY" + "-" * 5 for w in ("BEGIN", "END"))
    _change(repo, "k.txt", f"{head}\nnada\n{tail}\n", f"{head}\n{'QUJD' * 16}\n{tail}\n")
    assert secrets_scan_guard(_push_ev(repo)).decision is DecisionKind.DENY


def test_el_formato_del_log_que_use_la_persona_no_cambia_lo_que_se_mira(tmp_path):
    repo = _with_remote(tmp_path)
    _git(repo, "config", "format.pretty", "oneline")
    _commit(repo, "a.txt", "a\n")
    (repo / "b.txt").write_text("b\n", encoding="utf-8")
    _git(repo, "add", "b.txt")
    _git(repo, "commit", "-q", "-m", f"usa {FAKE_TOKEN}")
    assert secrets_scan_guard(_push_ev(repo)).decision is DecisionKind.DENY


def test_comando_sin_push_no_toca_git(tmp_path):
    assert secrets_scan_guard(_push_ev(tmp_path / "no-existe", "git status")).decision is DecisionKind.ALLOW


@pytest.mark.parametrize("cmd", ["git push --dry-run origin main", "echo git push"])
def test_variantes_que_no_suben_o_no_son_push(tmp_path, cmd):
    # `--dry-run` sigue siendo un push para la guarda (se revisa igual); `echo git push` no es un push.
    repo = _with_remote(tmp_path)
    assert secrets_scan_guard(_push_ev(repo, cmd)).decision is DecisionKind.ALLOW


def test_push_all_mira_todas_las_ramas_sin_subir(tmp_path):
    repo = _with_remote(tmp_path)
    _git(repo, "checkout", "-q", "-b", "otra")
    _commit(repo, "cfg.py", f"TOKEN = '{FAKE_TOKEN}'\n")
    _git(repo, "checkout", "-q", "main")
    assert secrets_scan_guard(_push_ev(repo, "git push origin main")).decision is DecisionKind.ALLOW
    assert secrets_scan_guard(_push_ev(repo, "git push --all origin")).decision is DecisionKind.DENY


# --- el push en cualquier posición, cada uno con su carpeta -----------------------------------------------------------

def _ps(cwd: Path | str, command: str) -> HarnessEvent:
    return HarnessEvent(event_type=EventType.PRE_TOOL, runtime="claude-code", cwd=str(cwd),
                        tool_name="PowerShell", tool_input={"command": command})


@pytest.fixture
def repos(tmp_path) -> tuple[Path, Path]:
    """(sucio, limpio): los dos con remoto; el sucio tiene un commit sin subir con un token."""
    dirty = _with_remote(tmp_path)
    _commit(dirty, "cfg.py", f"TOKEN = '{FAKE_TOKEN}'\n")
    (tmp_path / "b").mkdir()
    clean = _with_remote(tmp_path / "b")
    _commit(clean, "ok.txt", "limpio\n")
    return dirty, clean


@pytest.mark.parametrize("cmd", [
    "echo a\ngit push origin main",
    "git status\r\n  git push",
    "if git diff --quiet; then\n  git push\nfi",
    "{ git push origin main; }",
    "git fetch && { git push; }",
    "sudo git push", "time git push", "env A=1 git push", "GIT_TERMINAL_PROMPT=0 git push", "timeout 60 git push",
    "! git push", "git.exe push", "/usr/bin/git push",
    "git -c http.version=HTTP/1.1 push", "git --no-pager push",
    "git push \\\n  origin main", "git \\\n  push origin main",
    "for r in origin otro; do git push $r main; done",
    "echo $(git push 2>&1)", "git push 2>&1 | tee salida.txt",
    'bash -c "git push origin main"', "bash <<'EOF'\ngit push\nEOF",
    "(cd .. && ls); git push",
    "git commit -m 'sube `x`'\ngit push",
])
def test_push_en_cualquier_posicion_se_revisa(repos, cmd):
    dec = secrets_scan_guard(_push_ev(repos[0], cmd))
    assert dec.decision is DecisionKind.DENY and "GitHub token" in dec.reason, dec.reason


@pytest.mark.parametrize("cmd", [
    "if ($?) { git push }", "git status\ngit push", "$out = git push 2>&1", "& git push",
    'powershell -NoProfile -Command "git push origin main"', "try { git push origin main } catch { exit 1 }",
])
def test_push_en_powershell_en_cualquier_posicion_se_revisa(repos, cmd):
    dec = secrets_scan_guard(_ps(repos[0], cmd))
    assert dec.decision is DecisionKind.DENY and "GitHub token" in dec.reason, dec.reason


@pytest.mark.parametrize(("at", "cmd"), [
    ("clean", 'git push; cd "{dirty}"; git push'),
    ("clean", 'cd "{dirty}" && git push; cd "{clean}" && git push'),
    ("clean", 'git push && git -C "{dirty}" push'),
    ("clean", 'cd "{dirty}"\ngit push'),
    ("clean", 'R="{dirty}"\ncd "$R"\ngit push'),
    ("clean", 'R="{dirty}"; git -C "$R" push origin main'),
    ("clean", 'for d in "{clean}" "{dirty}"; do (cd "$d" && git push); done'),
    ("clean", 'git --git-dir="{dirty}/.git" push'),
    ("clean", 'pushd "{dirty}"; popd; git push; cd "{dirty}"; git push'),
    ("dirty", '(cd "{clean}" && git push); git push'),
    ("dirty", 'bash -c \'cd "{clean}" && git push\'; git push'),
    ("dirty", 'pushd "{clean}" && git push; popd; git push'),
    ("dirty", 'cd "{clean}" && git push; cd - && git push'),
    ("dirty", 'git -C "{clean}" push; git push'),
])
def test_con_varios_push_se_revisa_cada_uno_en_su_carpeta(repos, at, cmd):
    dirty, clean = repos
    ev = _push_ev(dirty if at == "dirty" else clean, cmd.format(dirty=dirty.as_posix(), clean=clean.as_posix()))
    dec = secrets_scan_guard(ev)
    assert dec.decision is DecisionKind.DENY and "GitHub token" in dec.reason, dec.reason


def test_cada_push_se_revisa_con_las_ramas_que_nombra(tmp_path):
    repo = _with_remote(tmp_path)
    _git(repo, "checkout", "-q", "-b", "otra")
    _commit(repo, "cfg.py", f"TOKEN = '{FAKE_TOKEN}'\n")
    _git(repo, "checkout", "-q", "main")
    for cmd in ("git push origin main\ngit push origin otra", "for b in main otra; do git push origin $b; done",
                "git push origin otra@{0}:refs/heads/otra", "{ git push origin otra; }"):
        assert secrets_scan_guard(_push_ev(repo, cmd)).decision is DecisionKind.DENY, cmd
    assert secrets_scan_guard(_push_ev(repo, "git status\ngit push origin main")).decision is DecisionKind.ALLOW


@pytest.mark.parametrize("cmd", [
    'cd "{clean}" && git push',
    'echo listo\ngit -C "{clean}" push origin main',
    'cd "{dirty}" && git status; cd "{clean}" && git push',
    "echo 'a; git push'", 'echo "luego: && git push"', 'git commit -m "x; git push"', "git commit -m 'uno\ngit push\ndos'",
    "grep -rn 'x && git push' .", "git log --grep push", "git stash push -m wip", "git config alias.p push",
    "ls # ; git push", "cat > nota.md <<'EOF'\ngit push\nEOF", "py - <<'EOF'\ncmds = ['x', 'a; git push']\nEOF",
    'gh pr create --title "x" --body "corre: git status; git push"',
])
def test_lo_que_no_sube_el_repo_sucio_pasa(repos, cmd):
    dirty, clean = repos
    dec = secrets_scan_guard(_push_ev(dirty, cmd.replace("{dirty}", dirty.as_posix()).replace("{clean}", clean.as_posix())))
    assert dec.decision is DecisionKind.ALLOW, dec.reason


@pytest.mark.parametrize("cmd", [
    'cd "$NO_SE_SABE" && git push', 'cd "$(mktemp -d)"\ngit push', 'git -C "$NO_SE_SABE" push', "popd; git push",
    "git push; cd $NO_SE_SABE; git push", "read D; cd $D; git push",
])
def test_si_no_se_sabe_la_carpeta_se_niega(repos, cmd):
    dec = secrets_scan_guard(_push_ev(repos[1], cmd))
    assert dec.decision is DecisionKind.DENY and "not known in which folder" in dec.reason


def test_el_tope_de_tiempo_es_de_toda_la_orden(repos, monkeypatch):
    """Muchos push no pueden sumar un tope cada uno: el hook caducaría y la orden pasaría sin revisar."""
    seen: list[float] = []
    real = secrets_scan._read_capped

    def slow(cmd, root, cap, timeout_s):
        seen.append(timeout_s)
        return real(cmd, root, cap, timeout_s)

    monkeypatch.setattr(secrets_scan, "_read_capped", slow)
    dirty, clean = repos
    secrets_scan_guard(_push_ev(clean, f'git push; git push; cd "{dirty.as_posix()}"; git push'))
    assert len(seen) == 2 and seen[1] < seen[0] <= secrets_scan.PUSH_SCAN_TIMEOUT_S


def test_lo_que_no_dio_tiempo_a_mirar_no_se_sube(repos, monkeypatch):
    """Un aviso dejaría subir justo los commits que nadie leyó. Cortado por tamaño, sí avisa: se miró el principio."""
    monkeypatch.setattr(guards, "PUSH_SCAN_S", 0.2)

    def cut(cmd, root, cap, timeout_s):
        time.sleep(timeout_s + 0.05 if late else 0)
        return b"", True, 0, ""

    monkeypatch.setattr(secrets_scan, "_read_capped", cut)
    late = True
    dec = secrets_scan_guard(_push_ev(repos[1], "git push"))
    assert dec.decision is DecisionKind.DENY and "could not be checked" in dec.reason
    late = False
    monkeypatch.setattr(guards, "PUSH_SCAN_S", 15.0)
    assert secrets_scan_guard(_push_ev(repos[1], "git push")).decision is DecisionKind.WARN


def test_el_tope_del_escaneo_cabe_en_el_del_hook():
    assert guards.PUSH_SCAN_S <= _hook_entry.BUDGET_S - 5
