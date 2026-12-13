"""El aviso de desglosar es para pedidos del dueño: no salta con los avisos automáticos que llegan como prompt
(fin de un subagente, eventos de otras sesiones o del monitor de CI). Medido en A3: saltaba en cada notificación."""

import pytest

from harness.governance.guards import unfold_prompt_guard
from harness.tools.events import DecisionKind, EventType, HarnessEvent, RuntimeKind


def _prompt(text: str) -> HarnessEvent:
    return HarnessEvent(EventType.PRE_PROMPT, RuntimeKind.CLAUDE_CODE, prompt=text)


@pytest.mark.parametrize(
    "text",
    [
        "<task-notification>\n<task-id>abc</task-id>\n<status>completed</status>\n</task-notification>",
        "  <side-sessions-event>la sesión x terminó su turno</side-sessions-event>",
        "<ci-monitor-event>checks fallaron en el PR</ci-monitor-event>",
    ],
)
def test_no_salta_con_avisos_automaticos(text):
    assert unfold_prompt_guard(_prompt(text)).decision is DecisionKind.ALLOW


def test_sigue_saltando_con_un_pedido_abierto_del_dueno():
    ev = _prompt("revisa todas las ideas y propuestas de las rutinas y arregla lo que quede obsoleto")
    assert unfold_prompt_guard(ev).decision is DecisionKind.WARN


def test_un_pedido_que_cita_la_etiqueta_en_medio_sigue_avisando():
    ev = _prompt("explícame qué hace el bloque <task-notification> y cómo lo trata el arnés en todos los eventos")
    assert unfold_prompt_guard(ev).decision is DecisionKind.WARN
