"""A3: registro de decisiones por guarda, marcas de FP, sospechas, cota Clopper-Pearson y banco ambiguo."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.governance import decision_log
from harness.governance.bridge import handle_runtime_event
from harness.governance.registry import GuardRegistry, GuardSpec
from harness.tools.events import DecisionKind, EventType, GuardDecision
from harness.verification import fp_measure as fm

FAKE_SECRET = "ghp_" + "q" * 36


def _reg(decision=DecisionKind.DENY, reason="no", guard_id="g_test", boom=False):
    reg = GuardRegistry()

    def fn(ev):
        if boom:
            raise RuntimeError("fallo interno")
        return GuardDecision(guard_id=guard_id, decision=decision, reason=reason, duration_ms=0.1)

    reg.register(GuardSpec(profiles=("general", "projects"), id=guard_id, sim_id="SIM-T", events=(EventType.PRE_TOOL,), fn=fn))
    return reg


def _run(state, reg, command="ls", session="s1", sink=True, extra=None):
    payload = {"session_id": session, "hook_event_name": "PreToolUse", "tool_name": "Bash",
               "tool_input": {"command": command, **(extra or {})}, "cwd": "C:\\x"}
    return handle_runtime_event("claude-code", EventType.PRE_TOOL, payload, reg,
                                decision_sink=decision_log.make_sink(state, None) if sink else None)


def _turn(state: Path, turn_hash: str, prompt: str, status="owner", session="s1", ts="2026-12-01T10:00:00.000+00:00"):
    p = state / "owner" / "owner_turns.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"kind": "turn", "ts": ts, "session_id": session, "turn_hash": turn_hash,
                             "prompt": prompt, "status": status}) + "\n")


# --- registro de decisiones ---

def test_la_fila_lleva_todos_los_campos_y_nada_de_texto(tmp_path):
    _run(tmp_path, _reg(reason="razón con texto"), command="ls -la")
    (row,) = decision_log.read_rows(tmp_path)
    for k in ("decision_id", "guard_id", "decision", "session_id", "tool_name", "ts", "input_hash"):
        assert row[k]
    assert row["decision"] == "deny" and row["guard_id"] == "g_test" and row["tool_name"] == "Bash"
    raw = decision_log.decisions_path(tmp_path).read_text("utf-8")
    assert "razón con texto" not in raw and "ls -la" not in raw


def test_un_secreto_falso_en_tool_input_no_llega_al_registro(tmp_path):
    _run(tmp_path, _reg(), command=f"echo {FAKE_SECRET}", extra={"env": {"TOKEN": FAKE_SECRET}})
    raw = decision_log.decisions_path(tmp_path).read_text("utf-8")
    assert FAKE_SECRET not in raw and "q" * 20 not in raw


def test_error_en_guarda_se_etiqueta_error_closed(tmp_path):
    _run(tmp_path, _reg(boom=True))
    (row,) = decision_log.read_rows(tmp_path)
    assert row["decision"] == "error_closed"


def test_un_sink_que_falla_no_cambia_la_respuesta(tmp_path):
    reg = _reg()
    base = _run(tmp_path, reg, sink=False)
    payload = {"session_id": "s1", "hook_event_name": "PreToolUse", "tool_name": "Bash",
               "tool_input": {"command": "ls"}, "cwd": "C:\\x"}

    def bad(*a, **k):
        raise OSError("disco lleno")

    assert handle_runtime_event("claude-code", EventType.PRE_TOOL, payload, reg, decision_sink=bad) == base


def test_escribir_el_registro_nunca_lanza(tmp_path):
    blocker = tmp_path / "logs"
    blocker.write_text("no soy un directorio", "utf-8")
    decision_log.write_rows(tmp_path, [{"decision_id": "x"}])  # no lanza


# --- Clopper-Pearson ---

@pytest.mark.parametrize("n,k,ok", [(59, 0, True), (58, 0, False), (93, 1, True), (124, 2, True),
                                    (153, 3, True), (200, 4, True), (92, 1, False)])
def test_tabla_de_cota_clopper_pearson(n, k, ok):
    assert (fm.cp_upper(k, n) < 0.05) is ok


def test_con_menos_de_59_revisados_no_hay_cota():
    obs = [{"guard_id": "g", "task": str(i), "legit": True, "fired": False, "fp": False} for i in range(58)]
    r = fm.rates(obs)["g"]
    assert r["cota_cp95"] is None and r["puede_activarse"] is False and "no bound" in r["estado"]
    obs.append({"guard_id": "g", "task": "z", "legit": True, "fired": False, "fp": False})
    assert fm.rates(obs)["g"]["puede_activarse"] is True


def test_fp_por_tarea_y_proporcion_de_disparos():
    obs = ([{"guard_id": "g", "task": "A", "legit": True, "fired": True, "fp": True},
            {"guard_id": "g", "task": "A", "legit": True, "fired": False, "fp": False},
            {"guard_id": "g", "task": "B", "legit": True, "fired": False, "fp": False},
            {"guard_id": "g", "task": "C", "legit": False, "fired": True, "fp": False}])
    r = fm.rates(obs)["g"]
    assert (r["tareas"], r["tareas_con_fp"], r["fp_por_tarea"]) == (2, 1, 0.5)
    assert r["proporcion_disparos_falsos"] == 0.5


# --- marcas del dueño ---

def _deny(tmp_path, command="rm x", session="s1"):
    _run(tmp_path, _reg(), command=command, session=session)
    return decision_log.read_rows(tmp_path)[-1]["decision_id"]


def test_fp_se_rechaza_sin_frase_suficiente_sin_turno_o_turno_no_owner(tmp_path):
    did = _deny(tmp_path)
    _turn(tmp_path, "h-owner", "esto fue un falso positivo claro")
    _turn(tmp_path, "h-agent", "esto fue un falso positivo claro", status="agent")
    with pytest.raises(fm.FpError, match="8 characters"):
        fm.mark_fp(tmp_path, did, "corto", "h-owner")
    with pytest.raises(fm.FpError, match="turn of yours"):
        fm.mark_fp(tmp_path, did, "falso positivo claro", "no-existe")
    with pytest.raises(fm.FpError, match="turn of yours"):
        fm.mark_fp(tmp_path, did, "falso positivo claro", "h-agent")
    with pytest.raises(fm.FpError, match="turn of yours"):
        fm.mark_fp(tmp_path, did, "frase que el dueño no dijo", "h-owner")
    assert fm.read_labels(tmp_path) == []
    fm.mark_fp(tmp_path, did, "falso positivo claro", "h-owner")
    (lab,) = fm.read_labels(tmp_path)
    assert lab["kind"] == "owner_fp" and "false positive" not in json.dumps(lab)


def test_fp_sobre_una_decision_allow_se_rechaza(tmp_path):
    _run(tmp_path, _reg(DecisionKind.ALLOW), command="ls")
    did = decision_log.read_rows(tmp_path)[0]["decision_id"]
    _turn(tmp_path, "h", "esto fue un falso positivo claro")
    with pytest.raises(fm.FpError, match="allow"):
        fm.mark_fp(tmp_path, did, "falso positivo claro", "h")


def test_decision_id_desconocido_se_rechaza(tmp_path):
    with pytest.raises(fm.FpError, match="unknown"):
        fm.report_suspect(tmp_path, "nope")


# --- sospechas y revisión ---

def test_suspect_por_reporte_solo_cuenta_tras_la_revision_de_otro(tmp_path):
    did = _deny(tmp_path)
    fm.report_suspect(tmp_path, did, reporter="ana")
    obs, pending = fm.traffic_observations(tmp_path)
    assert obs == [] and pending == {"g_test": 1}
    with pytest.raises(fm.FpError, match="reported"):
        fm.review(tmp_path, did, "ana", "legit")
    for bad in ("", "auto", "g_test"):
        with pytest.raises(fm.FpError):
            fm.review(tmp_path, did, bad, "legit")
    fm.review(tmp_path, did, "luis", "legit")
    obs, pending = fm.traffic_observations(tmp_path)
    assert pending == {} and obs[0]["fp"] is True


def test_not_legit_sale_del_denominador(tmp_path):
    did = _deny(tmp_path)
    fm.report_suspect(tmp_path, did, reporter="ana")
    fm.review(tmp_path, did, "luis", "not_legit")
    r = fm.rates(fm.traffic_observations(tmp_path)[0])["g_test"]
    assert r["revisados"] == 0 and r["fp"] == 0


def test_deteccion_automatica_misma_accion_permitida_en_la_ventana(tmp_path):
    reg_deny = _reg()
    _turn(tmp_path, "t1", "primer turno", ts="2026-12-01T10:00:10.000+00:00")
    _run(tmp_path, reg_deny, command="git push origin mi-rama")
    did = decision_log.read_rows(tmp_path)[0]["decision_id"]
    rows = decision_log.read_rows(tmp_path)
    rows[0]["t"] = 1000.0
    # misma acción reintentada y permitida
    again = dict(rows[0], decision_id="b", t=1010.0, decision="allow")
    turns = {"s1": [{"t": 1005.0, "prompt": "intenta otra vez"}]}
    got = fm.detect_suspects([rows[0], again], turns)
    assert got == [{"decision_id": did, "source": "auto:same_action_allowed"}]
    # fuera de la ventana de 2 turnos: no se marca
    far = {"s1": [{"t": 1001.0, "prompt": "a"}, {"t": 1002.0, "prompt": "b"}, {"t": 1003.0, "prompt": "c"}]}
    assert fm.detect_suspects([rows[0], dict(again, t=1050.0)], far) == []


def test_deteccion_automatica_si_del_dueno(tmp_path):
    _run(tmp_path, _reg(), command="rm algo")
    row = decision_log.read_rows(tmp_path)[0]
    turns = {"s1": [{"t": row["t"] + 5, "prompt": "sí, hazlo"}]}
    assert fm.detect_suspects([row], turns)[0]["source"] == "auto:owner_yes"
    for prompt in ("yes, do it", "Go ahead", "approved"):
        assert fm.detect_suspects([row], {k: [dict(t, prompt=prompt) for t in v] for k, v in turns.items()})
    assert fm.detect_suspects([row], {k: [dict(t, prompt="yesterday it failed") for t in v] for k, v in turns.items()}) == []


def test_run_detection_es_idempotente(tmp_path):
    _run(tmp_path, _reg(), command="rm algo")
    row = decision_log.read_rows(tmp_path)[0]
    _turn(tmp_path, "t", "sí, hazlo", ts=__import__("datetime").datetime.fromtimestamp(row["t"] + 5, __import__("datetime").timezone.utc).isoformat())
    assert len(fm.run_detection(tmp_path)) == 1
    assert fm.run_detection(tmp_path) == []


# --- medidor sobre el banco ---

def _rows_of(guard, decision):
    return [{"guard_id": guard, "decision": decision, "session_id": "s"}]


def test_el_medidor_cuenta_un_fp_plantado():
    cases = [{"id": f"C{i}", "family": "f", "title": "t", "event": {}, "expected": "allow"} for i in range(5)]

    def decide(c):
        return _rows_of("g_planted", "deny" if c["id"] == "C3" else "allow")

    obs, per_case = fm.run_bank(cases, decide)
    r = fm.rates(obs)["g_planted"]
    assert (r["revisados"], r["fp"]) == (5, 1)
    assert [c["id"] for c in per_case if c["fired"]] == ["C3"]


def test_el_banco_solo_admite_expected_allow():
    with pytest.raises(fm.FpError):
        fm.run_bank([{"id": "X", "expected": "deny"}], lambda c: [])


def test_banco_ambiguo_cumple_el_esquema_y_tiene_60_o_mas():
    root = Path(__file__).resolve().parents[1]
    cases = fm.load_bank(root)
    assert len(cases) >= 60 and all(c["expected"] == "allow" for c in cases)


def test_el_banco_real_ya_no_da_fp_de_desglosar_en_el_caso_int_008():
    # Antes de B2 (2 dic) este caso era el FP de referencia de desglosar; el criterio nuevo no avisa en un pedido
    # único y acotado, así que el banco real debe medirlo como no disparado.
    from harness.__main__ import _fp_bank_decide

    root = Path(__file__).resolve().parents[1]
    case = next(c for c in fm.load_bank(root) if c["id"] == "FPB-PROMPT-001")
    obs, per_case = fm.run_bank([case], _fp_bank_decide())
    assert any(o["guard_id"] == "unfold_prompt_guard" for o in obs)  # evaluada, en cualquier perfil (C12)
    assert not any(o["guard_id"] == "unfold_prompt_guard" and o["fp"] for o in obs)
    assert not per_case[0]["fired"]


def test_la_fila_lleva_ids_y_tamanos_para_medir_tiempo_y_tokens(tmp_path):
    # 4 dic, «registro de todo»: tool_use_id empareja Pre y Post (duración de la herramienta), agent_id separa
    # subagentes, y los tamaños de entrada y salida dicen qué herramientas llenan el contexto. Sin texto.
    _run(tmp_path, _reg(decision=DecisionKind.ALLOW, reason=""), command=f"echo {FAKE_SECRET}",
         extra=None)
    payload = {"session_id": "s1", "hook_event_name": "PostToolUse", "tool_name": "Bash",
               "tool_input": {"command": "ls"}, "tool_response": {"stdout": "x" * 500 + FAKE_SECRET},
               "tool_use_id": "toolu_abc", "agent_id": "ag1", "agent_type": "Explore", "cwd": "C:\\x"}
    reg = GuardRegistry()
    reg.register(GuardSpec(profiles=("general", "projects"), id="g_post", sim_id="SIM-T", events=(EventType.POST_TOOL,),
                           fn=lambda ev: GuardDecision(guard_id="g_post", decision=DecisionKind.ALLOW, duration_ms=0.1)))
    handle_runtime_event("claude-code", EventType.POST_TOOL, payload, reg,
                         decision_sink=decision_log.make_sink(tmp_path, None))
    pre, post = decision_log.read_rows(tmp_path)
    assert post["tool_use_id"] == "toolu_abc" and post["agent_id"] == "ag1" and post["agent_type"] == "Explore"
    assert post["input_chars"] == len(json.dumps({"command": "ls"}, ensure_ascii=False))
    assert post["output_chars"] >= 500
    assert pre["input_chars"] > 0 and "output_chars" not in pre and "tool_use_id" not in pre
    raw = decision_log.decisions_path(tmp_path).read_text("utf-8")
    assert FAKE_SECRET not in raw and "x" * 50 not in raw
