"""Ninguna guarda se atasca con un texto repetitivo: si el hook caduca antes de decidir, nadie ha revisado la orden.

Corre cada guarda del registro del hook, también la que se añada mañana, con cada entrada de `repetitive_worker.py` en un
proceso hijo que se mata si una sola entrada no acaba."""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

import pytest

import repetitive_worker as worker
from harness.governance import guards
from harness.governance.guards import build_default_registry
from harness.tools.events import DecisionKind, EventType, HarnessEvent, RuntimeKind

STUCK_S = 20  # sin noticias del hijo: la entrada está atascada, no es que la máquina vaya lenta
MAX_STUCK = 5  # con eso ya se sabe qué arreglar; seguir solo alarga la prueba
# Para repartir el trabajo entre procesos. Que no falte ninguna lo comprueba `test_estan_todas_las_guardas_del_hook`.
GUARDS = [s.id for s in build_default_registry(
    enable_ola2_guards=True, enable_resilience_guards=True, owner_vetos_path=Path("none")).list_guards()]
# Las de los plugins de la capa con la que corre la suite; sin capa, ninguna.
LAYER, LAYER_EXTRA = worker.overlay_root(), worker.layer_extra()
LAYER_GUARDS = subprocess.run(  # en otro proceso: cargar los plugins aquí se lo dejaría importado a las demás pruebas
    [sys.executable, "-X", "utf8", worker.__file__, "--layer"], check=True, stdout=subprocess.PIPE, text=True,
    encoding="utf-8").stdout.split() if LAYER else []


def _child(guard: str, first: int, env: dict[str, str]) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-X", "utf8", worker.__file__, guard, str(first)], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")


def _run(guard: str, first: int, env: dict[str, str], slow: list[str], texts: list[str]) -> int:
    """Corre desde `first`; devuelve por dónde seguir: tras la entrada atascada, o el final."""
    proc = _child(guard, first, env)
    lines: queue.Queue[str | None] = queue.Queue()

    def pump() -> None:
        for line in proc.stdout:  # type: ignore[union-attr]
            lines.put(line)
        lines.put(None)

    threading.Thread(target=pump, daemon=True).start()
    current, rest = first, []
    try:
        while True:
            try:
                line = lines.get(timeout=STUCK_S + (40 if current == first else 0))
            except queue.Empty:
                slow.append(f"atascada: {texts[current][:60]!r}... ({len(texts[current])} caracteres)")
                return current + 1
            if line is None:
                assert proc.wait() == 0, "".join(rest)[-3000:]
                return len(texts)
            word, *args = line.split()[:4] or [""]
            if word == "start":
                current = int(args[0])
            elif word == "done":
                if int(args[1]) >= worker.MAX_MS:
                    slow.append(f"{args[1]} ms en {args[2]}: {texts[current][:60]!r}... ({len(texts[current])} caracteres)")
            else:
                rest.append(line)
    finally:
        proc.kill()
        proc.wait()


@pytest.fixture()
def env(tmp_path, monkeypatch) -> dict[str, str]:
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("HARNESS_OVERLAY", "none")  # las guardas del núcleo, con la política de la base
    return dict(os.environ)


def test_estan_todas_las_guardas_del_hook(env):
    assert sorted(s.id for s in worker.build_registry().list_guards()) == sorted(GUARDS)


@pytest.mark.parametrize("guard", [*GUARDS, *(pytest.param(g, marks=pytest.mark.slow) for g in LAYER_GUARDS)])
def test_ninguna_guarda_se_atasca_con_texto_repetitivo(env, guard):
    texts, slow, first = worker.inputs(), [], 0
    if guard in LAYER_GUARDS:
        env, texts = {**env, "HARNESS_OVERLAY": str(LAYER)}, worker.inputs(LAYER_EXTRA)
    while first < len(texts) and sum(s.startswith("atascada") for s in slow) < MAX_STUCK:
        first = _run(guard, first, env, slow, texts)
    assert not slow, f"{len(slow)} entradas por encima de {worker.MAX_MS} ms:\n" + "\n".join(slow[:40])


def _event(tool: str, cwd: Path, **tool_input: str) -> HarnessEvent:
    return HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, cwd=str(cwd), tool_name=tool, tool_input=tool_input)


@pytest.mark.parametrize("make", [
    lambda home: guards.make_prefix_door_guard([], str(home)), lambda home: guards.make_harness_self_guard(home, home=str(home)),
])
def test_lo_que_no_cabe_en_el_tope_de_trabajo_se_niega(tmp_path, make):
    """Lo que no se llegó a leer puede ser justo lo que había que parar."""
    dec = make(tmp_path)(_event("Bash", tmp_path, command="sudo rm a; " * 20_000))
    assert dec.decision is DecisionKind.DENY and "split it" in dec.reason


def test_una_ruta_de_miles_de_carpetas_se_niega(tmp_path):
    policy = tmp_path / "permissions.json"
    policy.write_text("{}", encoding="utf-8")
    for guard in (guards.make_prefix_door_guard([], str(tmp_path)),
                  guards.make_permissions_guard(tmp_path, compiled_permissions_path=policy)):
        assert guard(_event("Write", tmp_path, file_path="a/" * 2_000, content="x")).decision is DecisionKind.DENY
        assert guard(_event("Write", tmp_path, file_path="a/" * 50 + "b", content="x")).decision is DecisionKind.ALLOW


def test_cada_destino_de_un_borrado_se_pregunta_a_git_una_vez(tmp_path, monkeypatch):
    asked: list[Path] = []
    monkeypatch.setattr(guards, "_delete_target_ok", lambda p, deadline: asked.append(p) or True)
    for name in [str(n) for n in range(100)]:
        (tmp_path / name).mkdir()
    guard = guards.make_confirm_guard(state_root=tmp_path)
    monkeypatch.setattr(guards, "_delete_in_temp", lambda tok: False)  # `tmp_path` está en la carpeta temporal
    assert guard(_event("Bash", tmp_path, command="rm -rf 1\n" * 300)).decision is DecisionKind.ALLOW and len(asked) == 1
    many = "rm -rf " + " ".join(str(n) for n in range(100))
    assert guard(_event("Bash", tmp_path, command=many)).decision is DecisionKind.DENY and len(asked) < 62


_ENV_FILE = "." + "env"


@pytest.mark.parametrize("cmd", [
    f"git add {_ENV_FILE}", f"git -C x --git-dir=y -c a=b add {_ENV_FILE}", f"(git --no-pager commit -F {_ENV_FILE}",
    f"git status; git -p stash push {_ENV_FILE}", f"git push git -C git show HEAD:{_ENV_FILE}",
])
def test_git_que_lee_un_secreto_se_sigue_viendo(tmp_path, cmd):
    assert guards.credentials_guard(_event("Bash", tmp_path, command=cmd)).decision is DecisionKind.DENY


@pytest.mark.parametrize("cmd", [f"git rm --cached {_ENV_FILE}", f"git status {_ENV_FILE}", f"git --git-dir=x log -- {_ENV_FILE}"])
def test_git_que_no_lo_lee_sigue_pasando(tmp_path, cmd):
    assert guards.credentials_guard(_event("Bash", tmp_path, command=cmd)).decision is DecisionKind.ALLOW
