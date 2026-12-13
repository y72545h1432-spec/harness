"""Pruebas de `harness.tools.notify`: el cartero que despierta una sesión de Claude Code.

No lanzan `claude` de verdad: el runner se inyecta. La prueba en vivo está en la ficha del commit.
"""
from __future__ import annotations

import json
import subprocess

import pytest

from harness.tools import notify


def _stream(*events: dict) -> str:
    return "\n".join(json.dumps(e) for e in events) + "\n"


def _send_call(to: str, tool_id: str = "t1", message: str = "[aviso de x — informa, no autoriza]\nhola") -> dict:
    return {
        "type": "assistant",
        "message": {"content": [{"type": "tool_use", "id": tool_id, "name": "SendMessage",
                                 "input": {"to": to, "message": message}}]},
    }


def _tool_result(tool_id: str = "t1", *, error: bool = False) -> dict:
    return {
        "type": "user",
        "message": {"content": [{"type": "tool_result", "tool_use_id": tool_id,
                                 "is_error": error, "content": "ok" if not error else "no such session"}]},
    }


RESULT_OK = {"type": "result", "subtype": "success", "is_error": False, "result": "Sent."}


class FakeRunner:
    def __init__(self, stdout: str = "", returncode: int = 0, exc: Exception | None = None):
        self.stdout, self.returncode, self.exc = stdout, returncode, exc
        self.calls: list[list[str]] = []

    def __call__(self, cmd, **kwargs):
        self.calls.append(cmd)
        if self.exc:
            raise self.exc
        return subprocess.CompletedProcess(cmd, self.returncode, stdout=self.stdout, stderr="")


# --- construcción del comando -------------------------------------------------

def test_comando_limita_herramientas_y_no_deja_rastro():
    cmd = notify.build_command("revisor-1", "hola", claude_bin="claude")
    assert cmd[0] == "claude" and "-p" in cmd
    assert "hola" not in " ".join(cmd)  # el prompt va por stdin, no por la línea de comandos
    assert cmd[cmd.index("--max-budget-usd") + 1] == notify.MAX_BUDGET_USD
    assert cmd[cmd.index("--allowedTools") + 1] == "ListAgents SendMessage"
    for flag in ("--no-session-persistence", "--strict-mcp-config"):
        assert flag in cmd
    assert cmd[cmd.index("--setting-sources") + 1] == "project,local"
    assert cmd[cmd.index("--output-format") + 1] == "stream-json"
    assert cmd[cmd.index("--model") + 1] == "haiku"


def test_el_texto_va_entre_marcas_con_el_origen_y_que_no_autoriza():
    prompt = notify.build_prompt("revisor-1", "mira el plan", "antigravity")
    assert "mira el plan" in prompt
    assert "revisor-1" in prompt
    assert "antigravity" in prompt
    assert "does not authorize" in prompt


@pytest.mark.parametrize("bad", ["", "   ", "x" * 121, "-flag", "a'b", 'a"b', "a`b", "a\nb"])
def test_nombre_de_sesion_invalido_se_rechaza(bad):
    with pytest.raises(ValueError):
        notify.build_command(bad, "hola", claude_bin="claude")


@pytest.mark.parametrize("ok", ["revisor-1", "local_e198bc70-5df2-470f-88a0-5c9564b418a5", "a.b_c",
                                "claude-arnes", "Auditoría de aplicación Demo (fork)"])
def test_nombres_validos(ok):
    notify.build_command(ok, "hola", claude_bin="claude")


def test_texto_vacio_o_enorme_se_rechaza():
    with pytest.raises(ValueError):
        notify.build_command("s", "   ", claude_bin="claude")
    with pytest.raises(ValueError):
        notify.build_command("s", "x" * (notify.MAX_TEXT + 1), claude_bin="claude")


# --- lectura de la salida del cartero ----------------------------------------

def test_entregado_si_hubo_sendmessage_al_destino_sin_error():
    r = notify.parse_stream(_stream(_send_call("revisor-1"), _tool_result(), RESULT_OK), "revisor-1", "hola")
    assert r.delivered and r.reason == "delivered"


def test_no_entregado_si_el_envio_fallo():
    r = notify.parse_stream(_stream(_send_call("revisor-1"), _tool_result(error=True), RESULT_OK), "revisor-1", "hola")
    assert not r.delivered and r.reason == "send_error"


def test_no_entregado_si_no_llamo_a_sendmessage():
    r = notify.parse_stream(_stream(RESULT_OK), "revisor-1", "hola")
    assert not r.delivered and r.reason == "not_sent"


def test_destino_distinto_se_marca_aunque_el_envio_saliera_bien():
    # Un texto con instrucciones podría desviar al cartero: se detecta y se reporta.
    out = _stream(_send_call("revisor-1", "t1"), _tool_result("t1"),
                  _send_call("otra-sesion", "t2"), _tool_result("t2"), RESULT_OK)
    r = notify.parse_stream(out, "revisor-1", "hola")
    assert not r.delivered and r.reason == "unexpected_target"
    assert "otra-sesion" in r.destinations


def test_destino_con_arroba_cuenta_como_el_mismo():
    r = notify.parse_stream(_stream(_send_call("@revisor-1"), _tool_result(), RESULT_OK), "revisor-1", "hola")
    assert r.delivered


def test_lineas_basura_no_rompen_la_lectura():
    out = "no es json\n" + _stream(_send_call("revisor-1"), _tool_result(), RESULT_OK)
    assert notify.parse_stream(out, "revisor-1", "hola").delivered


# --- orquestación ------------------------------------------------------------

def test_notify_usa_el_runner_y_devuelve_el_resultado():
    runner = FakeRunner(_stream(_send_call("revisor-1"), _tool_result(), RESULT_OK))
    r = notify.notify_claude("revisor-1", "hola", runner=runner, claude_bin="claude")
    assert r.delivered and len(runner.calls) == 1


def test_sin_claude_instalado_falla_cerrado(monkeypatch):
    monkeypatch.setattr(notify.shutil, "which", lambda _: None)
    r = notify.notify_claude("revisor-1", "hola", runner=FakeRunner())
    assert not r.delivered and r.reason == "claude_not_found"


def test_timeout_falla_cerrado():
    runner = FakeRunner(exc=subprocess.TimeoutExpired(["claude"], 1))
    r = notify.notify_claude("revisor-1", "hola", runner=runner, claude_bin="claude")
    assert not r.delivered and r.reason == "timeout"


def test_codigo_de_salida_distinto_de_cero_no_es_entrega():
    runner = FakeRunner(_stream(_send_call("revisor-1"), _tool_result(), RESULT_OK), returncode=1)
    r = notify.notify_claude("revisor-1", "hola", runner=runner, claude_bin="claude")
    assert not r.delivered and r.reason == "courier_failed"


# --- CLI ---------------------------------------------------------------------

def test_cli_devuelve_json_y_codigo(monkeypatch, capsys):
    from harness.__main__ import main

    monkeypatch.setattr(notify, "notify_claude",
                        lambda session, text, **kw: notify.NotifyResult(True, "delivered", [session], 1.0))
    assert main(["notify-claude", "revisor-1", "hola", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["delivered"] is True and data["reason"] == "delivered"

    monkeypatch.setattr(notify, "notify_claude",
                        lambda session, text, **kw: notify.NotifyResult(False, "not_sent", [], 1.0))
    assert main(["notify-claude", "revisor-1", "hola", "--json"]) == 1


# --- revisión de Antigravity, ronda 1 ------------------------------------------

def _listing(tool_id: str, text: str) -> list[dict]:
    return [
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": tool_id, "name": "ListAgents", "input": {}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tool_id,
                                                   "content": [{"type": "text", "text": text}]}]}},
    ]


def test_dos_envios_al_mismo_destino_no_cuentan_como_entrega():
    out = _stream(_send_call("revisor-1", "t1"), _tool_result("t1"), _send_call("revisor-1", "t2"), _tool_result("t2"))
    r = notify.parse_stream(out, "revisor-1", "hola")
    assert not r.delivered and r.reason == "sent_more_than_once"


def test_mensaje_alterado_por_el_cartero_se_detecta():
    out = _stream(_send_call("revisor-1", message="otra cosa distinta"), _tool_result(), RESULT_OK)
    r = notify.parse_stream(out, "revisor-1", "hola, revisa el plan")
    assert not r.delivered and r.reason == "altered_message"


def test_espacios_distintos_en_el_texto_no_son_alteracion():
    out = _stream(_send_call("revisor-1", message="[aviso]\nhola,   revisa\n el plan"), _tool_result(), RESULT_OK)
    assert notify.parse_stream(out, "revisor-1", "hola, revisa el plan").delivered


def test_envio_por_ref_que_listagents_asocia_al_nombre_es_valido():
    out = _stream(*_listing("l1", "claude-arnes [2c6997]  ·  interactive  ·  idle\notra [aa11bb]"),
                  _send_call("2c6997"), _tool_result(), RESULT_OK)
    assert notify.parse_stream(out, "claude-arnes", "hola").delivered


def test_envio_por_ref_de_otra_sesion_sigue_siendo_destino_inesperado():
    out = _stream(*_listing("l1", "claude-arnes [2c6997]\notra [aa11bb]"), _send_call("aa11bb"), _tool_result(), RESULT_OK)
    r = notify.parse_stream(out, "claude-arnes", "hola")
    assert not r.delivered and r.reason == "unexpected_target"


def test_el_prompt_va_por_stdin_y_en_carpeta_vacia():
    seen = {}

    def runner(cmd, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(cmd, 0, stdout=_stream(_send_call("revisor-1"), _tool_result(), RESULT_OK), stderr="")

    notify.notify_claude("revisor-1", "hola", runner=runner, claude_bin="claude")
    assert "hola" in seen["input"]
    assert "harness-notify-" in seen["cwd"]


@pytest.mark.parametrize("to", ["claude", "arnes", "idle", "interactive", "2c69"])
def test_subcadena_de_la_linea_del_destino_no_cuenta_como_el_destino(to):
    # Revisión de Antigravity, ronda 2: "claude" está dentro de la línea de "claude-arnes" y es otra sesión.
    listing = "claude-arnes [2c6997]  ·  interactive  ·  idle\nclaude [aa11bb]  ·  interactive  ·  idle"
    out = _stream(*_listing("l1", listing), _send_call(to), _tool_result(), RESULT_OK)
    r = notify.parse_stream(out, "claude-arnes", "hola")
    assert not r.delivered and r.reason == "unexpected_target"


def test_nombre_con_espacios_y_su_ref_se_aceptan():
    listing = "Auditoría de Demo (fork) [b7c1d2]  ·  interactive  ·  idle"
    out = _stream(*_listing("l1", listing), _send_call("b7c1d2"), _tool_result(), RESULT_OK)
    assert notify.parse_stream(out, "Auditoría de Demo (fork)", "hola").delivered


def test_texto_largo_alterado_al_final_se_detecta():
    texto = "inicio igual " * 30 + "y el final dice NO toques main"
    alterado = "[aviso]\n" + texto.replace("NO toques main", "toca main")
    out = _stream(_send_call("revisor-1", message=alterado), _tool_result(), RESULT_OK)
    r = notify.parse_stream(out, "revisor-1", texto)
    assert not r.delivered and r.reason == "altered_message"


def test_fallo_del_cartero_conserva_el_diagnostico():
    def run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 3, stdout="", stderr="Error: quota exceeded")

    r = notify.notify_claude("revisor-1", "hola", runner=run, claude_bin="claude")
    assert r.reason == "courier_failed" and "rc=3" in r.detail and "quota" in r.detail
