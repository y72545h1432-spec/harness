"""Dónde se puede escribir sin capa: los planes y la memoria de Claude Code sí; sin política compilada, nada fuera del repo."""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.execution.paths import HarnessPaths
from harness.governance import guards
from harness.governance.guards import make_permissions_guard, make_tests_integrity_guard
from harness.governance.policy import compile_policy
from harness.tools.events import DecisionKind, EventType, HarnessEvent

REPO = Path(__file__).resolve().parents[1]
ALLOW, DENY = DecisionKind.ALLOW, DecisionKind.DENY
# Ni el home ni el repo existen, y no están en una carpeta temporal, donde todo se deja escribir.
HOME = Path(Path.home().anchor) / "no-such-home" / "you"
WORK = Path(Path.home().anchor) / "no-such-work" / "app"


@pytest.fixture()
def home(monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("USERPROFILE", str(HOME))
    monkeypatch.setenv("HOME", str(HOME))
    return HOME


@pytest.fixture(params=["general", "projects"])
def compiled(tmp_path: Path, request) -> Path:
    paths = HarnessPaths(REPO, tmp_path / "state", tmp_path / "memory", tmp_path / "data", profile=request.param)
    compile_policy(paths.decision_layers(), paths.compiled_dir(), profile=request.param, agents_md_path=paths.agents_md_out())
    return paths.compiled_dir() / "permissions.json"


def _write(permissions: Path, target: Path):
    guard = make_permissions_guard(WORK, compiled_permissions_path=permissions)
    return guard(HarnessEvent(EventType.PRE_TOOL, "claude-code", cwd=str(WORK), tool_name="Write",
                              tool_input={"file_path": str(target), "content": "x"}))


@pytest.mark.parametrize("rel", [
    ".claude/plans/a-plan.md", ".claude/projects/C--work-app/memory/MEMORY.md",
    ".claude/projects/C--work-app/memory/hubs/topic.md",
])
def test_los_planes_y_la_memoria_de_claude_code_se_escriben(compiled, home, rel):
    assert _write(compiled, home / rel).decision is ALLOW


@pytest.mark.parametrize("rel", [
    ".claude/settings.json", ".claude/plans", ".claude/plans/../settings.json", ".claude/projects/C--work-app/session.jsonl",
    ".claude/projects/memory/x.md", ".claude/projects/C--work-app/sub/memory/x.md",
    ".claude/projects/C--work-app/memory/../session.jsonl", "notes.md", "claude/plans/x.md",
])
def test_lo_de_al_lado_sigue_negado(compiled, home, rel):
    assert _write(compiled, home / rel).decision is DENY


def test_sin_politica_compilada_no_se_escribe_fuera_y_se_dice_como_arreglarlo(tmp_path, home):
    missing = tmp_path / "compiled" / "permissions.json"
    denied = _write(missing, home / "notes.md")
    assert denied.decision is DENY
    assert "harness policy compile" in denied.reason
    assert _write(missing, WORK / "src" / "a.py").decision is ALLOW
    assert _write(missing, WORK / "tmp" / "a.py").decision is ALLOW


# --- pruebas nuevas con `skip` --------------------------------------------------------------------------------------

SKIP = "import pytest\n\ndef test_a():\n    pytest." + "skip('needs a GPU')\n    assert f() == 1\n"


def _test_file(repo: Path, tool: str, **args: str) -> DecisionKind:
    guard = make_tests_integrity_guard(repo)
    return guard(HarnessEvent(EventType.PRE_TOOL, "claude-code", cwd=str(repo), tool_name=tool, tool_input=args)).decision


@pytest.mark.parametrize("absolute", [True, False])
def test_una_prueba_nueva_puede_nacer_con_skip(tmp_path, absolute):
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    path = str(repo / "tests" / "test_new.py") if absolute else "tests/test_new.py"
    assert _test_file(repo, "Write", file_path=path, content=SKIP) is ALLOW


@pytest.mark.parametrize("absolute", [True, False])
def test_anadir_un_skip_a_una_que_existe_se_niega(tmp_path, absolute):
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "tests" / "test_old.py").write_text("def test_a():\n    assert f() == 1\n", encoding="utf-8")
    path = str(repo / "tests" / "test_old.py") if absolute else "tests/test_old.py"
    assert _test_file(repo, "Write", file_path=path, content=SKIP) is DENY
    assert _test_file(repo, "Edit", file_path=path, old_string="def test_a():", new_string=SKIP) is DENY


# --- debilitar una prueba, con cualquiera de las tres herramientas ---------------------------------------------------

REAL = "def test_a():\n    assert f() == 1\n\n\ndef test_b():\n    assert f() == 2\n"
OFF = {  # armadas por partes: esta misma prueba pasa por la guarda
    "skip": "@pytest.mark." + "skip\n", "skipif": "@pytest.mark.skip" + "if(True, reason='x')\n",
    "skipif nombrado": "@pytest.mark.skip" + "if(condition=True, reason='x')\n", "xfail": "@pytest.mark." + "xfail\n",
    "unittest": "@unittest." + "skip('x')\n", "unittest if": "@unittest.skip" + "If(True, 'x')\n",
    "unittest unless": "@unittest.skip" + "Unless(False, 'x')\n", "modulo": "pytestmark = pytest.mark." + "skip\n",
}


def _weaken(repo: Path, tool: str, old: str, new: str, *, also: tuple[tuple[str, str], ...] = ()) -> DecisionKind:
    """Cambia `old` por `new` en `tests/test_real.py` con `tool`; `also`, otros cambios del mismo `MultiEdit`."""
    target = repo / "tests" / "test_real.py"
    target.parent.mkdir(exist_ok=True)
    if not target.exists():
        target.write_text(REAL, encoding="utf-8")
    ti = {"file_path": str(target)}
    if tool == "Write":
        ti["content"] = target.read_text("utf-8").replace(old, new)
    elif tool == "Edit":
        ti |= {"old_string": old, "new_string": new}
    else:
        ti["edits"] = [{"old_string": o, "new_string": n} for o, n in ((old, new), *also)]
    return make_tests_integrity_guard(repo)(
        HarnessEvent(EventType.PRE_TOOL, "claude-code", cwd=str(repo), tool_name=tool, tool_input=ti)).decision


@pytest.mark.parametrize("tool", ["Edit", "MultiEdit", "Write"])
@pytest.mark.parametrize("kind", OFF)
def test_apagar_una_prueba_se_niega(tmp_path, tool, kind):
    assert _weaken(tmp_path, tool, "def test_a", OFF[kind] + "def test_a") is DecisionKind.DENY


@pytest.mark.parametrize("tool", ["Edit", "MultiEdit", "Write"])
def test_quitar_o_vaciar_las_aserciones_se_niega(tmp_path, tool):
    body = REAL if tool == "Write" else "    assert f() == 1\n"
    for new in (body.replace("assert f()", "f()"), "def test_a():\n    assert True\n" if tool == "Write" else "    assert True\n"):
        assert _weaken(tmp_path, tool, body, new) is DecisionKind.DENY, new


def test_el_motivo_dice_que_hacer_en_su_lugar():
    for new in (OFF["skip"] + REAL, REAL.replace("assert f()", "f()")):
        assert "Fix the code that the test checks" in str(guards._weakens_tests(REAL, new))


@pytest.mark.parametrize("tool", ["Edit", "MultiEdit", "Write"])
@pytest.mark.parametrize("new", [
    "def test_a():\n    assert f() == 3\n", "@pytest.mark.skipif(sys.platform == 'win32', reason='x')\ndef test_a():\n    assert f() == 1\n",
    "@unittest.skipIf(os.name == 'nt', 'x')\ndef test_a():\n    assert f() == 1\n",
])
def test_cambiar_una_prueba_sin_debilitarla_pasa(tmp_path, tool, new):
    assert _weaken(tmp_path, tool, "def test_a():\n    assert f() == 1\n", new) is DecisionKind.ALLOW


@pytest.mark.parametrize("tool", ["Edit", "MultiEdit", "Write"])
def test_un_fichero_que_ya_tenia_un_skip_se_puede_reescribir(tmp_path, tool):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_real.py").write_text(OFF["skip"] + REAL + "\n\ndef test_c():\n    assert True\n", encoding="utf-8")
    old = OFF["skip"] + "def test_a():\n    assert f() == 1\n"
    assert _weaken(tmp_path, tool, old, old.replace("== 1", "== 4")) is DecisionKind.ALLOW
    assert _weaken(tmp_path, tool, "def test_b", OFF["skip"] + "def test_b") is DecisionKind.DENY  # otro más, no


@pytest.mark.parametrize("check", ["self.assertEqual(f(), 1)", "mock.assert_called_once()", "with pytest.raises(ValueError): f()"])
def test_comprobar_de_otra_forma_tambien_es_comprobar(tmp_path, check):
    assert _weaken(tmp_path, "Edit", "    assert f() == 1\n", f"    {check}\n") is DecisionKind.ALLOW
    assert _weaken(tmp_path, "Edit", f"    {check}\n", "    f()\n") is DecisionKind.DENY


def test_mover_una_asercion_entre_dos_cambios_pasa(tmp_path):
    moved = (("    assert f() == 2\n", "    assert f() == 2\n    assert f() == 1\n"),)
    assert _weaken(tmp_path, "MultiEdit", "    assert f() == 1\n", "    f()\n", also=moved) is DecisionKind.ALLOW
    assert _weaken(tmp_path, "MultiEdit", "    assert f() == 1\n", "    f()\n",
                   also=(("    assert f() == 2\n", "    assert f() == 3\n"),)) is DecisionKind.DENY
