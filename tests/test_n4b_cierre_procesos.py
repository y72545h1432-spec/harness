"""Ronda 11 (SÍ de Antigravity): `multiprocessing`, `_winapi` y `asyncio.create_subprocess_*` son lanzar procesos por
otra puerta; `run_workflow` los niega, también en el respaldo por regex cuando el Script no parsea."""
from __future__ import annotations

import pytest

from harness.governance.guards import tool_boundary_guard
from harness.tools.events import DecisionKind, EventType, from_antigravity_payload


def _wf(script: str) -> DecisionKind:
    payload = {"toolCall": {"name": "run_workflow", "args": {"Script": script, "Description": "x"}},
               "conversationId": "c1", "cwd": "C:/x"}
    return tool_boundary_guard(from_antigravity_payload(EventType.PRE_TOOL, payload)).decision


@pytest.mark.parametrize("script", [
    "import multiprocessing\nmultiprocessing.Process(target=print).start()",
    "from multiprocessing import Pool",
    "import multiprocessing.pool",
    "import _winapi\n_winapi.CreateProcess(None, 'cmd', None, None, 0, 0, None, None, None)",
    "import asyncio\nasyncio.run(asyncio.create_subprocess_shell('dir'))",
    "import asyncio\nasyncio.run(asyncio.create_subprocess_exec('cmd'))",
    "from asyncio import create_subprocess_exec as c\nc('cmd')",
    "import multiprocessing\nmultiprocessing.Process(\n",
    "import asyncio\nasyncio.create_subprocess_shell('dir'\n",
    "import os\nos.system('dir'\n",
])
def test_otras_puertas_de_procesos_negadas(script):
    assert _wf(script) is DecisionKind.DENY


@pytest.mark.parametrize("script", [
    "import asyncio\nasyncio.run(asyncio.sleep(0))",
    "nota = 'multiprocessing no se usa aqui'",
    "import os\nx = os.path.join('a', 'b'\n",
])
def test_asyncio_y_texto_legitimos_pasan(script):
    assert _wf(script) is DecisionKind.ALLOW
