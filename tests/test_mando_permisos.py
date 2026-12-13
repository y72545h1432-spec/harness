"""/mando muestra los permisos vigentes con su alcance y el comando que quita cada uno."""
from __future__ import annotations

import json
from pathlib import Path

from harness.execution.paths import resolve_paths
from harness.observability.dashboard import build_permissions_view, render_mando_html, render_mando_text


def _dec(id_: str, topic: str, domain: str, status: str = "active", title: str = "t") -> dict:
    return {"id": id_, "topic_key": topic, "domain": domain, "title": title, "status": status,
            "spec": {}, "decided_at": "2026-12-10T00:00:00+00:00"}


def _paths(tmp_path: Path, monkeypatch, layer: list[dict], toml: str = ""):
    ov = tmp_path / "ov"
    (ov / "policy").mkdir(parents=True)
    (ov / "overlay.toml").write_text(toml, encoding="utf-8")
    (ov / "policy" / "decisions.json").write_text(json.dumps(layer), encoding="utf-8")
    base = tmp_path / "code" / "policy" / "decisions.json"
    base.parent.mkdir(parents=True)
    base.write_text(json.dumps([_dec("BASE-001", "perm.secrets", "permission"),
                                _dec("BASE-002", "perm.base_only", "permission")]), encoding="utf-8")
    monkeypatch.setenv("HARNESS_OVERLAY", str(ov))
    return resolve_paths(tmp_path / "code")


PLUGIN = '[[plugins]]\nname = "video"\nentry = "plugins/video/plugin.py:register"\nworkspaces = ["*video*"]\n'


def test_solo_permisos_activos_con_alcance_y_comando_para_quitarlos(tmp_path, monkeypatch):
    paths = _paths(tmp_path, monkeypatch, [
        _dec("DEC-001", "perm.secrets", "permission", title="from the layer"),
        _dec("DEC-002", "video.push_master", "permission"),
        _dec("DEC-003", "perm.viejo", "permission", status="superseded"),
        _dec("DEC-004", "rule.24", "rule"),
    ], PLUGIN)
    v = build_permissions_view(paths)
    assert (v["count"], v["global"], v["project"]) == (3, 2, 1)
    por_tema = {i["topic_key"]: i for i in v["items"]}
    assert set(por_tema) == {"perm.secrets", "perm.base_only", "video.push_master"}
    assert por_tema["perm.secrets"]["title"] == "from the layer"      # la capa manda sobre la base
    # El alcance sale de los plugins de la capa: un tema que empieza por el nombre de uno vale solo en su proyecto.
    assert por_tema["video.push_master"]["scope"] == "video"
    assert por_tema["perm.secrets"]["scope"] == "global"
    assert por_tema["perm.secrets"]["revoke"].startswith(
        "py -X utf8 -m harness decide retire perm.secrets --domain permission --reason")


def test_el_comando_que_enseña_quita_el_permiso_de_verdad(tmp_path, monkeypatch):
    import shlex

    from harness.__main__ import main

    paths = _paths(tmp_path, monkeypatch, [_dec("DEC-001", "perm.x", "permission")])
    for topic in ("perm.x", "perm.base_only"):            # uno de la capa y uno que solo vive en la base
        (row,) = [i for i in build_permissions_view(paths)["items"] if i["topic_key"] == topic]
        args = shlex.split(row["revoke"])[4:]             # tras `py -X utf8 -m`
        assert args[:3] == ["harness", "decide", "retire"]
        assert main(["decide", "--root", str(paths.code_root), *args[2:], "--no-compile"]) == 0
        assert topic not in {i["topic_key"] for i in build_permissions_view(paths)["items"]}


def test_la_politica_viva_tiene_permisos_y_cada_uno_dice_como_quitarlo():
    v = build_permissions_view(resolve_paths(Path(__file__).resolve().parents[1]))
    assert v["count"] >= 1 and v["count"] == v["global"] + v["project"]
    assert all(i["topic_key"] in i["revoke"] for i in v["items"])


def _snapshot(perms: dict) -> dict:
    return {
        "doctor": {"ok": True, "passed": 1, "total": 1, "checks": []},
        "owner": {"active_vetos": [], "open_requests": []},
        "policy": {"present": False},
        "permissions": perms,
        "guards_health": {"summaries": {}, "breaches": []},
        "sim_retirement": {"current_model": "m", "candidates": []},
    }


def test_texto_y_html_muestran_los_permisos_escapados(tmp_path, monkeypatch):
    paths = _paths(tmp_path, monkeypatch, [_dec("DEC-009", "perm.x", "permission", title="<script>alert(1)</script>")])
    snap = _snapshot(build_permissions_view(paths))
    assert "Active permissions: 3 (3 global, 0 in one project)" in render_mando_text(snap)
    out = render_mando_html(snap)
    assert "<script>" not in out and "&lt;script&gt;alert(1)&lt;/script&gt;" in out
    assert "Active permissions (3)" in out and "decide retire perm.x" in out


def test_mando_lleva_los_permisos(tmp_path, monkeypatch):
    from harness.observability import dashboard
    from harness.observability.doctor import DoctorReport

    paths = _paths(tmp_path, monkeypatch, [])
    monkeypatch.setattr(dashboard, "run_doctor", lambda _p: DoctorReport(ok=True, checks=()))
    snap = dashboard.build_mando_snapshot(paths)
    assert [i["topic_key"] for i in snap["permissions"]["items"]] == ["perm.base_only", "perm.secrets"]
