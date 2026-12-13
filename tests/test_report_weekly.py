"""A2: informe semanal. Todo con fixtures sintéticas; nada lee los transcripts reales del dueño."""

from __future__ import annotations

import json
import os
import subprocess
from datetime import date, datetime, timedelta
from pathlib import Path

from harness.observability import report_transcripts as rt
from harness.observability import report_weekly as rw
from harness.observability.report_otlp import read_otlp
from harness.observability.report_prices import cost_usd, model_key, price_for

SECRET = "sk-" + "ant-" + "FALSO-1234567890abcdef"  # armado en ejecución: el literal lo frenaría la guarda de credenciales
PHRASE = "frase-marcada-xyzzy-no-debe-salir"


def _ts(day: str, hh: int = 12) -> str:
    return datetime.fromisoformat(f"{day}T{hh:02d}:00:00").astimezone().isoformat()


def _asst(mid, day, usage, *, model="claude-sonnet-5-5", side=False, sid="s1", cwd="C:\\Users\\you\\harness", tool=None, text=""):
    content = [{"type": "text", "text": text}] if text else []
    if tool:
        content.append({"type": "tool_use", "id": tool, "name": "Bash", "input": {"command": SECRET}})
    return {"type": "assistant", "isSidechain": side, "sessionId": sid, "cwd": cwd, "timestamp": _ts(day),
            "uuid": mid + "u", "message": {"id": mid, "model": model, "content": content, "usage": usage}}


def _usage(i=10, cr=1000, cc=500, out=50, cc1=0):
    return {"input_tokens": i, "cache_read_input_tokens": cr, "cache_creation_input_tokens": cc, "output_tokens": out,
            "cache_creation": {"ephemeral_5m_input_tokens": cc - cc1, "ephemeral_1h_input_tokens": cc1}}


def _user(day, text, sid="s1"):
    return {"type": "user", "sessionId": sid, "timestamp": _ts(day), "message": {"role": "user", "content": text}}


def _tool_result(day, tool_id, payload):
    return {"type": "user", "timestamp": _ts(day), "toolUseResult": payload,
            "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tool_id, "content": "x"}]}}


def _write(path: Path, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # compacto, como escribe Claude Code (el lector prefiltra por subcadena sin espacios)
    path.write_text("\n".join(json.dumps(r, separators=(",", ":")) for r in rows) + "\n", encoding="utf-8")


def _fixture(tmp_path: Path, day="2026-11-25") -> Path:
    proj = tmp_path / "projects" / "C--p"
    rows = [
        _user(day, PHRASE),
        _asst("m1", day, _usage(), text=SECRET, tool="t1"),
        _asst("m1", day, _usage(), text=SECRET, tool="t1"),  # mismo id repartido en dos bloques: cuenta una vez
        _tool_result(day, "t1", {"stdout": SECRET * 10}),
        _asst("m2", day, _usage(cr=2000, cc=0, out=70)),
        _user(day, "segunda tarea"),
        _asst("m3", day, _usage(), model="claude-opus-5-5", cwd="C:\\Users\\you\\shop"),
        _asst("m4", day, _usage(), side=True),
    ]
    _write(proj / "s1.jsonl", rows)
    _write(proj / "s1" / "subagents" / "agent-a.jsonl", [_asst("sa1", day, _usage(), side=True, sid="s1")])
    return tmp_path / "projects"


def test_rollup_dedup_y_sin_texto(tmp_path):
    projects = _fixture(tmp_path)
    reports = tmp_path / "state" / "reports"
    res = rt.load_rollups(projects, reports, date(2026, 11, 24), date(2026, 11, 26), groups={"product": ("shop",)})
    day = res["days"]["2026-11-25"]
    b = day["buckets"]["claude-sonnet-5-5|0|harness"]
    assert b["turns"] == 2  # m1 (una vez) y m2
    assert b["u"][0] == 20 and b["u"][1] == 3000 and b["u"][4] == 120
    assert [t[0] for t in day["tasks"]] == [2, 1]
    assert day["tools"]["Bash"][0] == 1
    assert day["buckets"]["claude-sonnet-5-5|1|harness"]["turns"] == 2  # sidechain inline + fichero subagents/
    assert day["buckets"]["claude-opus-5-5|0|product"]["turns"] == 1
    for f in reports.rglob("*.json"):  # privacidad: ni la frase ni el secreto en ningún fichero escrito
        raw = f.read_text(encoding="utf-8")
        assert SECRET not in raw and PHRASE not in raw and "segunda tarea" not in raw


def test_segunda_corrida_usa_cache(tmp_path):
    projects = _fixture(tmp_path)
    reports = tmp_path / "state" / "reports"
    r1 = rt.load_rollups(projects, reports, date(2026, 11, 24), date(2026, 11, 26))
    assert r1["stats"]["leidos"] == 2 and r1["stats"]["de_cache"] == 0

    def boom(*a, **k):
        raise AssertionError("no debe reabrir un transcript sin cambios")

    r2 = rt.load_rollups(projects, reports, date(2026, 11, 24), date(2026, 11, 26), parser=boom)
    assert r2["stats"]["de_cache"] == 2 and r2["days"] == r1["days"]


def test_informe_sin_secreto_ni_frase_y_cada_cifra_tiene_fuente(tmp_path):
    projects = _fixture(tmp_path)
    state = tmp_path / "state"
    rep = rw.build_report(weeks=2, until=date(2026, 11, 26), projects_dir=projects, state_root=state,
                          repos=[], buzon=str(tmp_path / "no_buzon.md"))
    raw = json.dumps(rep, ensure_ascii=False)
    assert SECRET not in raw and PHRASE not in raw
    for w in rep["weeks"]:
        for k, f in w["figures"].items():
            assert {"value", "formula", "source", "n"} <= f.keys(), k
            if f["value"] is None:
                assert f.get("why"), f"{k}: null sin why"
    figs = rep["weeks"][-1]["figures"]
    assert figs["turns_per_task"]["value"]["p75"] is not None
    assert figs["cost_by_model"]["value"]["claude-sonnet-5-5"]["usd"] > 0
    for k in ("fixed_context_first_turn", "input_tokens_per_turn", "cache_hit_by_model", "cache_hit_by_subagent",
              "cost_by_model", "turns_per_task", "hook_p90_and_blocks", "rework_commits", "commit_size",
              "tokens_harness_vs_product", "owner_interruptions", "active_time_total", "amdahl_f_per_phase"):
        assert k in figs  # la lista del SPEC aparece completa: ninguna se omite en silencio


def test_precio_desconocido_es_null_no_inventado():
    assert price_for("claude-modelo-raro-9") is None
    assert cost_usd("claude-modelo-raro-9", 1, 1, 1, 1, 1) is None
    assert cost_usd("claude-sonnet-5-5", 1_000_000, 0, 0, 0, 0) == 2.0
    assert abs(cost_usd("claude-sonnet-5-5", 0, 1_000_000, 0, 0, 0) - 0.1) < 1e-9
    assert abs(cost_usd("claude-sonnet-5-5", 0, 0, 1_000_000, 0, 0) - 2.5) < 1e-9
    assert abs(cost_usd("claude-sonnet-5-5", 0, 0, 0, 1_000_000, 0) - 4.0) < 1e-9
    assert model_key("claude-haiku-5-5", 150_000).endswith(">100k")
    assert cost_usd("claude-haiku-5-5>100k", 1_000_000, 0, 0, 0, 0) == 0.5


def test_percentil_lineal():
    assert rw.pct([1, 2, 3, 4], 50) == 2.5
    assert rw.pct([], 90) is None
    assert rw.pct([5], 95) == 5


def test_otlp_lector_y_ausente(tmp_path):
    assert read_otlp(tmp_path / "nada.jsonl") is None
    nanos = int(datetime(2026, 11, 25, 12).timestamp() * 1e9)
    doc = {"resourceMetrics": [{"scopeMetrics": [{"metrics": [
        {"name": "claude_code.token.usage", "sum": {"dataPoints": [
            {"asInt": 7, "timeUnixNano": str(nanos), "attributes": [{"key": "type", "value": {"stringValue": "cacheRead"}}]}]}},
        {"name": "claude_code.cost.usage", "sum": {"dataPoints": [{"asDouble": 0.5, "timeUnixNano": str(nanos)}]}}]}]}]}
    f = tmp_path / "m.jsonl"
    f.write_text(json.dumps(doc) + "\n", encoding="utf-8")
    out = read_otlp(f)
    assert out["2026-11-25"]["tokens_cache_read"] == 7 and out["2026-11-25"]["cost_usd"] == 0.5


def _git(repo, *a, env=None):
    subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, env=env)


def test_rehacer_fix_que_corrige_en_menos_de_48h(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    base = datetime.now().astimezone().replace(microsecond=0) - timedelta(days=1)

    def commit(name, content, subject, when):
        (repo / name).write_text(content, encoding="utf-8")
        _git(repo, "add", name)
        d = when.isoformat()
        env = {**os.environ, "GIT_AUTHOR_DATE": d, "GIT_COMMITTER_DATE": d}
        _git(repo, "commit", "-q", "-m", subject, env=env)

    commit("a.py", "1\n", "feat: a", base - timedelta(hours=30))
    commit("a.py", "1\n2\n", "fix: corrige a", base - timedelta(hours=2))  # < 48 h, mismo fichero: rehacer
    commit("b.py", "x\n", "fix: otro tema sin relacion", base - timedelta(hours=1))  # sin fichero previo: no
    today = date.today()
    figs, _ = rw.git_figures([str(repo)], today - timedelta(days=3), today)
    assert figs["commits"]["value"] == 3
    assert figs["rework_commits"]["value"] == 1
    assert figs["commit_size"]["value"]["p50"] == 1.0
    assert figs["rework_pct_lines"]["value"] == round(1 / 3, 4)
    figs2, notes2 = rw.git_figures([str(tmp_path / "no_existe")], today - timedelta(days=3), today)
    assert figs2["commits"]["value"] is None and notes2


def test_buzon_cuenta_turnos_sin_copiar_texto(tmp_path):
    f = tmp_path / "b.md"
    f.write_text(f"## 2026-11-25 · x\n\n> **10:05** — «{PHRASE}»\n\n> **~23:30** — «otra»\n\n## 2026-11-26\n> **01:10** — «z»\n",
                 encoding="utf-8")
    turns = rw.owner_turns_by_day(f)
    assert turns == {"2026-11-25": [10, 23], "2026-11-26": [1]}
    fig = rw.owner_figures(turns, date(2026, 11, 23), date(2026, 11, 29), str(f))["owner_interruptions"]
    assert fig["value"] == 3 and fig["de_noche_22_a_06"] == 2
    assert PHRASE not in json.dumps(fig)
    g = tmp_path / "c.md"
    g.write_text("## 2026-11-25\n**Dueño (08:39):** «a»\n**Dueño (2026-11-26, x):** «b»\n", encoding="utf-8")
    assert rw.owner_turns_by_day(g) == {"2026-11-25": [8], "2026-11-26": [-1]}


def test_guardas_desde_registro_diario_y_decisiones(tmp_path):
    logs = tmp_path / "logs"
    (logs / "daily").mkdir(parents=True)
    (logs / "daily" / "2026-11-25.json").write_text(json.dumps({"guards": {"hook:PreTool": {
        "calls": 4, "denies": 1, "warns": 0, "durations_ms": [10, 20, 30, 40]}}}), encoding="utf-8")
    ts = _ts("2026-11-25")
    (logs / "guard_decisions.jsonl").write_text(
        json.dumps({"ts": ts, "guard_id": "g1", "decision": "deny", "ms": 2.0}) + "\n"
        + json.dumps({"ts": ts, "guard_id": "g1", "decision": "allow", "ms": 4.0}) + "\n", encoding="utf-8")
    figs = rw.guard_figures(tmp_path, date(2026, 11, 23), date(2026, 11, 29))
    h = figs["hook_p90_and_blocks"]["value"]["hook:PreTool"]
    assert h["denies"] == 1 and h["p90_ms"] == 37.0
    g = figs["guard_p90_and_blocks"]["value"]["g1"]
    assert g["evaluaciones"] == 2 and g["deny"] == 1
    vacio = rw.guard_figures(tmp_path, date(2026, 10, 1), date(2026, 10, 7))
    assert vacio["guard_p90_and_blocks"]["value"] is None and vacio["guard_p90_and_blocks"]["why"]


def test_buzon_semana_sin_turnos_reconocibles_es_null_con_why(tmp_path):
    f = tmp_path / "b.md"
    f.write_text("## 2026-11-25\n> **10:05** — «a»\n", encoding="utf-8")
    turns = rw.owner_turns_by_day(f)
    vacia = rw.owner_figures(turns, date(2026, 11, 9), date(2026, 11, 15), str(f))["owner_interruptions"]
    assert vacia["value"] is None and vacia["why"]
    con = rw.owner_figures(turns, date(2026, 11, 23), date(2026, 11, 29), str(f))["owner_interruptions"]
    assert con["value"] == 1


def test_los_grupos_de_repos_salen_de_la_config():
    groups = {"tools": ("toolbox",), "product": ("shop", "site")}
    assert rt.repo_kind("C:\\Users\\you\\toolbox\\dispatch", groups) == "tools"
    assert rt.repo_kind("C:\\Users\\you\\harness-v2", groups) == "harness"
    assert rt.repo_kind("/home/you/Shop-v2", groups) == "product"
    assert rt.repo_kind("C:\\", groups) == "other"
    assert rt.repo_kind("/home/you/shop") == "other"  # sin config, solo se distingue el arnés


def test_un_grupo_nuevo_se_aplica_a_lo_ya_leido(tmp_path):
    """La clase se guarda en la caché de cada transcript: cambiar la config tiene que releerlo."""
    proj = tmp_path / "projects" / "p"
    proj.mkdir(parents=True)
    row = {"type": "assistant", "timestamp": _ts("2026-11-25"), "sessionId": "s", "cwd": "/home/you/shop",
           "message": {"id": "m", "model": "claude-sonnet-5-5", "content": [], "usage": {"input_tokens": 5, "output_tokens": 1}}}
    (proj / "s.jsonl").write_text(json.dumps(row, separators=(",", ":")) + "\n", encoding="utf-8")

    def kinds(groups):
        rep = rw.build_report(weeks=1, until=date(2026, 11, 29), projects_dir=tmp_path / "projects",
                              state_root=tmp_path / "state", repos=[], buzon=None, groups=groups)
        fig = rep["weeks"][0]["figures"]["tokens_harness_vs_product"]
        return set(fig["value"]), fig["formula"]

    assert kinds({})[0] == {"other"}
    names, formula = kinds({"product": ("shop",)})
    assert names == {"product"} and "shop* = product" in formula
