"""Cierre de N4b (revisión de Claude, ronda 11): la opción (b) de `run_workflow` abrió `os` entero salvo una lista;
en `main` `os` estaba prohibido del todo. Dos huecos nuevos respecto a `main`: lanzar procesos con
`os.posix_spawn*`/`os.fork*` y leer el entorno (`os.environ`, `os.getenv`), que P4 ya niega en shell como volcado
del entorno. `os.path`, `os.getcwd` y `os.listdir` siguen permitidos."""
from __future__ import annotations

import pytest

from harness.governance.guards import tool_boundary_guard
from harness.tools.events import DecisionKind, EventType, from_antigravity_payload


def _wf(script: str) -> DecisionKind:
    payload = {"toolCall": {"name": "run_workflow", "args": {"Script": script, "Description": "x"}},
               "conversationId": "c1", "cwd": "C:/x"}
    return tool_boundary_guard(from_antigravity_payload(EventType.PRE_TOOL, payload)).decision


@pytest.mark.parametrize("script", [
    "import os\nos.posix_spawn('/bin/sh', ['sh'], {})",
    "import os\nos.posix_spawnp('sh', ['sh'], {})",
    "import os\npid = os.fork()",
    "import os\nos.forkpty()",
    "from os import posix_spawn",
    "import os\nprint(dict(os.environ))",
    "import os\nk = os.environ['ANTHROPIC_API_KEY']",
    "import os\nk = os.getenv('ANTHROPIC_API_KEY')",
    "import os\nb = os.environb",
    "import os\nos.putenv('X', '1')",
    "from os import environ",
    "from os import getenv as g",
    "import os as o\nprint(o.environ)",
    "import os\nprint(os.environ\n",
])
def test_procesos_y_entorno_siguen_negados(script):
    assert _wf(script) is DecisionKind.DENY


@pytest.mark.parametrize("script", [
    "import os\nx = os.path.join('a', 'b')",
    "import os\nd = os.getcwd()",
    "import os\nfiles = os.listdir('.')",
    "nota = 'environ y getenv son palabras'",
])
def test_os_de_solo_lectura_sigue_permitido(script):
    assert _wf(script) is DecisionKind.ALLOW


@pytest.mark.parametrize("script", [
    "from os import environ\nprint(environ",
    "from nt import getenv as g, path\nx = (",
    "from posix import fork\ndef f(:",
])
def test_respaldo_sin_parsear_niega_el_import_directo(script):
    assert _wf(script) is DecisionKind.DENY
