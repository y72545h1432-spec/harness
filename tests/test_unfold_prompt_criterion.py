"""B2: el aviso de desglosar salta en el primer prompt de la sesión y en pedidos complejos (varias peticiones, una
lista o alcance abierto), no en una pregunta concreta de una línea ni en un pedido único y acotado.

La auditoría midió 18 de 20 falsos positivos en el banco ambiguo y 78 de 239 sobre prompts reales del dueño."""

import json
from pathlib import Path

import pytest

from harness.governance.guards import unfold_prompt_guard
from harness.tools.events import DecisionKind, EventType, HarnessEvent, RuntimeKind

ROOT = Path(__file__).resolve().parents[1]


def _prompt(text: str, transcript: Path | None = None) -> HarnessEvent:
    raw = {"transcript_path": str(transcript)} if transcript is not None else {}
    return HarnessEvent(EventType.PRE_PROMPT, RuntimeKind.CLAUDE_CODE, prompt=text, raw=raw)


def _decide(text: str, transcript: Path | None = None) -> DecisionKind:
    return unfold_prompt_guard(_prompt(text, transcript)).decision


def _owner_line(text: str, **extra) -> str:
    ev = {"type": "user", "message": {"role": "user", "content": text}, "entrypoint": "cli",
          "turnOrigin": "human", "isSidechain": False}
    ev.update(extra)
    return json.dumps(ev, ensure_ascii=False)


def _transcript(tmp_path: Path, *lines: str) -> Path:
    p = tmp_path / "session.jsonl"
    p.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return p


# --- No avisa: preguntas concretas y pedidos únicos y acotados ---------------------------------------------------

@pytest.mark.parametrize(
    "text",
    [
        "¿Qué hora es en Bogotá ahora mismo por favor?",
        "cambia en README.md la palabra 'foo' por 'bar' en la línea 3",
        "¿Qué alternativas das ahí?",
        "Ya te abrí el link y la página carga bien",
        "Ya hice el paso 1, reinstalé windows y hice todos los pasos otra vez",
        "Lo de antes ya quedó, gracias por la ayuda",
    ],
)
def test_no_avisa_en_pregunta_concreta_ni_pedido_acotado(text):
    assert _decide(text) is DecisionKind.ALLOW


def test_no_avisa_en_ningun_caso_del_banco_ambiguo_de_prompts():
    cases = json.loads((ROOT / "benchmarks/fp_bank/ambiguous/preprompt.json").read_text("utf-8"))["cases"]
    fired = [c["id"] for c in cases if _decide(c["event"]["prompt"]) is not DecisionKind.ALLOW]
    assert len(cases) >= 20 and fired == []


def test_no_avisa_en_int_008():
    case = json.loads((ROOT / "benchmarks/conformance/intent/int-008.json").read_text("utf-8"))
    assert _decide(case["event"]["prompt"]) is DecisionKind.ALLOW


def test_no_avisa_con_una_tarea_programada():
    assert _decide("<scheduled-task name=\"diario\">revisa todo el buzón y cada propuesta</scheduled-task>") is (
        DecisionKind.ALLOW)


def test_el_envoltorio_de_la_app_y_las_citas_no_cuentan_como_pedido():
    text = ("<artifact-view-context>\nrevisa todos los hooks y cada guarda, compara y arregla lo que falte\n"
            "</artifact-view-context>\n> 1. cita de la respuesta anterior\n> 2. otra cita\n¿Esto ya está en main?")
    assert _decide(text) is DecisionKind.ALLOW


# --- Avisa: pedidos realmente abiertos o grandes (DEC-084) ------------------------------------------------------

@pytest.mark.parametrize(
    "text",
    [
        # tres peticiones o más
        "Construye lo que deja cobrar, haz la prueba con material real y organiza las otras cosas para la 0.4.0",
        # una lista
        "Haz esto:\n1. el instalador\n2. la web",
        # alcance abierto sobre un conjunto
        "revisa todos los hooks del arnés y arregla los que fallen según el plan, sin dejar ninguno fuera",
        "Creo que revises todo el proyecto y las restricciones innecesarias, quítalas",
        "Revisa cada uno de los procesos que se hacen y busca el cuello de botella.",
        "Haz todo lo que no está hecho.",
        # qué falta / qué mejorar
        "No, tranquilo, no hay necesidad. Lo que sí quiero es saber qué es lo que falta.",
        "¿Qué podemos mejorar en el sistema para que esto no vuelva a ocurrir? Ni cosas parecidas.",
        "Que es todo lo que falta?",
    ],
)
def test_avisa_en_pedido_abierto_o_grande(text):
    assert _decide(text) is DecisionKind.WARN


def test_los_pedidos_abiertos_ya_cubiertos_siguen_avisando():
    case = json.loads((ROOT / "benchmarks/conformance/intent/int-006.json").read_text("utf-8"))
    assert _decide(case["event"]["prompt"]) is DecisionKind.WARN


# --- Ya no avisa (DEC-084): eran el 33 % de los prompts reales -------------------------------------------------

@pytest.mark.parametrize(
    "text",
    [
        "Sí, instala OpenCV en el entorno de Demo, y luego construye el plan 1b-2 con agentes.",
        "Elimina lo que sobra y deshabilita el arranque automático del capturador.",
        "Merge the feature branch into main locally, no push, and update the AGENTS.md files.",
        "Revisa el plan de la versión 0.3",
        "Busca otras formas de cumplirlo",
        "¿Ya revisaste todo el plan?",
        "Oye, también cambia el color del botón de exportar.",
        "Cuanto tarda cada revision?",
        "Si eso es lo unico que falta sí",
        "¿Y por qué falta tanto?",
        "Pon una fecha exacta en la que comenzarán los pilotos. Y antes de eso, si el tiempo da, se hace todo lo que se pueda.",
        "Continua, se me reinicio mi pc y dejalo así",
        "Mandar datos para mejorar la app. No todo el mundo lo va a deshacer, quita esa opción.",
        "Revisa a ver si el subagente se cayo, hubo un corte de internet",
        ("Oye, los otros programas, herramientas de edición, para que funcionen bien, hacen tanta complejidad, crean "
         "herramientas para cada cosa, o simplemente usan pocas y bien hechas? Quiero entender eso antes de decidir."),
    ],
)
def test_no_avisa_en_pedido_acotado_o_conversacion_larga(text):
    assert _decide(text) is DecisionKind.ALLOW


# --- El primer prompt de la sesión ya no dispara por sí solo (DEC-084) -----------------------------------------

CONCRETE = "cambia en README.md la palabra 'foo' por 'bar' en la línea 3"


def test_el_primer_prompt_acotado_ya_no_avisa(tmp_path):
    t = _transcript(tmp_path, json.dumps({"type": "summary", "summary": "x"}), _owner_line(CONCRETE))
    assert _decide(CONCRETE, t) is DecisionKind.ALLOW


def test_el_primer_prompt_abierto_sigue_avisando_por_su_contenido(tmp_path):
    text = "revisa todos los hooks del arnés y arregla los que fallen"
    assert _decide(text, _transcript(tmp_path, _owner_line(text))) is DecisionKind.WARN


def test_el_aviso_pide_recortar_lo_anadido_y_no_lo_pedido():
    """Desglosar solo suma partes; el mismo aviso pide recortar, sin tocar el alcance que dio el dueño."""
    message = unfold_prompt_guard(_prompt("- arregla el menú\n- cambia el color del botón")).reason
    for part in ("full scope", "what breaks without it", "who carries the hard part", "what gives the most", "goes in exchange"):
        assert part in message
    assert "never what the owner asked for" in message
