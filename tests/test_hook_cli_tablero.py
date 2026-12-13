"""`hook_cli` con `[board]` en la capa: los ganchos no escriben el diario de continuidad y Stop deja un cierre.

La capa es de juguete. La foto es la de contrato con `generado` puesto a ahora: fresca, el brief no regenera nada; y por
si acaso el lanzador falla la prueba si se llama. Sin `[board]` manda el diario: `test_context_continuity.py`.
"""

from __future__ import annotations

import io
import json
from datetime import datetime
from pathlib import Path

import pytest

from harness import hook_cli
from harness.context import tablero_brief

FOTO_V1 = Path(__file__).parent / "fixtures" / "foto_v1.json"


def _repo_falso(raiz: Path) -> Path:
    """Checkout `my-app` (rama por defecto `master` por `origin/HEAD`) y un worktree en `claude/x`."""
    repo = raiz / "my-app"
    (repo / ".git" / "refs" / "remotes" / "origin").mkdir(parents=True)
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/master\n", encoding="utf-8")
    (repo / ".git" / "refs" / "remotes" / "origin" / "HEAD").write_text(
        "ref: refs/remotes/origin/master\n", encoding="utf-8")
    gd = repo / ".git" / "worktrees" / "curso"
    gd.mkdir(parents=True)
    (gd / "HEAD").write_text("ref: refs/heads/claude/x\n", encoding="utf-8")
    (gd / "commondir").write_text("../..\n", encoding="utf-8")
    wt = repo / ".claude" / "worktrees" / "curso"
    wt.mkdir(parents=True)
    (wt / ".git").write_text("gitdir: %s\n" % gd, encoding="utf-8")
    return wt


@pytest.fixture
def entorno(tmp_path, monkeypatch):
    raiz = tmp_path / "u"
    wt = _repo_falso(raiz)
    state = tmp_path / "state"
    tablero = tmp_path / "tablero"
    tablero.mkdir()
    cierres = tmp_path / "cierres.jsonl"
    # La foto de contrato apunta a d:\work\...: se reescribe para que case con el repo falso.
    prefijo = str(raiz).replace("/", "\\").lower()
    foto = json.loads(FOTO_V1.read_text(encoding="utf-8"))
    foto["generado"] = datetime.now().astimezone().isoformat(timespec="seconds")
    texto = json.dumps(foto, ensure_ascii=False).replace(json.dumps("d:\\work")[1:-1],
                                                           json.dumps(prefijo)[1:-1])
    (tablero / "foto.json").write_text(texto, encoding="utf-8")
    capa = tmp_path / "capa"
    capa.mkdir()
    (capa / "overlay.toml").write_text(
        '[board]\nrefresh = ["boardgen"]\nview_command = "board show"\n' "waiting_pattern = 'T[0-9]+'\n", encoding="utf-8")
    monkeypatch.setenv("HARNESS_OVERLAY", str(capa))
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(state))
    monkeypatch.setenv("TABLERO_DIR", str(tablero))
    monkeypatch.setenv("TABLERO_CIERRES", str(cierres))
    monkeypatch.setenv("TABLERO_ARCHIVO", str(tmp_path / "archivo"))
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")

    def _no_lances(*_a):
        raise AssertionError("el brief no debe lanzar generar con la foto fresca")

    monkeypatch.setattr(tablero_brief, "lanzar_generar", _no_lances)
    return {"wt": wt, "state": state, "cierres": cierres}


def _gancho(monkeypatch, capsys, evento: str, cwd: Path, **extra) -> tuple[int, str]:
    payload = {"session_id": "s-tablero", "cwd": str(cwd), "hook_event_name": evento}
    payload.update(extra)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    rc = hook_cli._cmd_hook("claude-code", evento)
    out, _err = capsys.readouterr()
    return rc, out


def test_ganchos_sin_diario_y_stop_deja_un_cierre(entorno, monkeypatch, capsys):
    wt = entorno["wt"]
    rc, out = _gancho(monkeypatch, capsys, "SessionStart", wt)
    assert rc == 0
    assert "[board app" in out
    _gancho(monkeypatch, capsys, "UserPromptSubmit", wt, prompt="Arreglar el filtro ffmpeg del mezclador")
    _gancho(monkeypatch, capsys, "PostToolUse", wt, tool_name="Edit",
            tool_input={"file_path": str(wt / "app.py")}, tool_response={})
    rc, _out = _gancho(monkeypatch, capsys, "Stop", wt,
                       last_assistant_message="Done, T7 waits.\n\nNext: open the PR when the suite passes")
    assert rc == 0

    cont = entorno["state"] / "continuity"
    assert not cont.exists() or [p for p in cont.rglob("*") if p.is_file()] == []
    lineas = [json.loads(x) for x in entorno["cierres"].read_text(encoding="utf-8").splitlines() if x.strip()]
    assert len(lineas) == 1
    assert lineas[0]["v"] == 1
    assert lineas[0]["carpeta"] == "my-app" and lineas[0]["rama"] == "claude/x"
    assert lineas[0]["sesion"] == "s-tablero"
    assert lineas[0]["siguiente"] == "open the PR when the suite passes"
    assert lineas[0]["espera"] == ["T7"]
