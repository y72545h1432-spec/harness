"""Hooks auxiliares (sonido, `rm -rf` temporal, ConfigChange) y barra de estado, con su punto de entrada ligero."""

from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

import pytest

from harness.lifecycle import aux_hooks as h
from harness.observability import statusline as sl

REPO = Path(__file__).resolve().parents[1]
ENTRY = REPO / "harness" / "_aux_entry.py"


@pytest.fixture
def root(tmp_path, monkeypatch):
    r = tmp_path / "Temp"
    (r / "claude" / "abc" / "sid" / "scratchpad").mkdir(parents=True)
    monkeypatch.setenv("TEMP", str(r))
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    return os.path.normcase(os.path.realpath(str(r)))


def _d(cmd, root, mode="bypassPermissions", tool="Bash", cwd=""):
    return h.decide_temp_delete(
        {"tool_name": tool, "tool_input": {"command": cmd}, "permission_mode": mode, "cwd": cwd},
        root=root,
        rules=[("Bash", "git push --force *"), ("Bash", "git branch -d *"), ("Bash", "rm -rf *")],
    )[0]


def _p(root, *parts):
    return os.path.join(root, *parts).replace("\\", "/")


# ------------------------------------------------------------------ rm -rf dentro de %TEMP%
def test_approves_inside_temp(root):
    s = _p(root, "claude", "abc", "sid", "scratchpad")
    assert _d(f'S={s}/web3; rm -rf "$S"; mkdir -p "$S"', root) == "allow"
    assert _d(f"cd {s} && rm -rf wt025 && git -C /c/x worktree add wt025 HEAD", root) == "allow"
    assert _d(f'D="{s}/lienzo221"; rm -rf "$D"; mkdir -p "$D" && cd /c/x && py foto.py', root) == "allow"
    assert _d('rm -rf "$TEMP/sueno-ensayo"', root) == "allow"
    assert _d(f"cd {s} && rm -rf s2_* 2>/dev/null", root) == "allow"
    ps = _p(root, "prueba-wrangler").replace("/", "\\")
    assert _d(f'Remove-Item -Recurse -Force "{ps}" -Confirm:$false', root, tool="PowerShell") == "allow"
    assert _d(f"$w='{ps}'; Remove-Item -LiteralPath $w -Recurse -Force", root, tool="PowerShell") == "allow"


def test_real_bash_forms(root):
    s = _p(root, "claude", "abc", "sid", "scratchpad")
    assert _d(f'S="{s}"; D="$S/para/f1"; rm -rf "$D" && mkdir -p "$D"', root) == "allow"
    assert _d(f'B="{s}/ronda"; for p in nora wilmer; do rm -rf "$B/r4-$p/trabajo" && mkdir "$B/r4-$p"; done', root) == "allow"
    assert _d(f"if [ -d {s}/x ]; then rm -rf {s}/x; fi", root) == "allow"
    assert _d(f"(cd {s} && rm -rf viejo)", root) == "allow"
    assert _d(f"py - <<'EOF'\nimport shutil\nprint('rm -rf /c/Users/you/proyecto')\nEOF\nrm -rf {s}/y", root) == "allow"
    assert _d(f'for p in $(ls); do rm -rf "{s}/$p"; done', root) is None
    assert _d(f"S='{s}/$x'; rm -rf \"$S\"", root) is None
    assert _d(f'for p in a ../../..; do rm -rf "{s}/$p"; done', root) is None


def test_git_bash_drive_path(root):
    s = _p(root, "x")
    assert _d(f"rm -rf /{s[0].lower()}{s[2:]}", root) == "allow"


def test_rejections_outside_temp(root):
    assert _d("rm -rf /c/Users/you/demo-material/revision-personas/personas/x", root) is None
    assert _d("rm -rf C:/Users/you/demo-editor/src", root) is None
    assert _d(f'rm -rf "{root}"', root) is None  # %TEMP% entero
    assert _d(f'rm -rf "{_p(root, "claude")}"', root) is None  # todas las sesiones
    assert _d(f'rm -rf "{_p(root, "a")}/../../x"', root) is None  # se sale con ..
    assert _d(f'rm -rf "{_p(root, "a")}" /c/Users/you/proyecto', root) is None  # un destino fuera basta
    assert _d('rm -rf "$DIR"/*', root) is None  # variable sin resolver
    assert _d(f'rm -rf "{root}"/*', root) is None  # comodín sin nada literal
    assert _d('rm -rf "$(pwd)/x"', root) is None
    assert _d("rm -rf build", root) is None  # relativo sin saber dónde
    assert _d("S=$(mktemp -d); rm -rf \"$S\"", root) is None  # valor no literal
    assert _d("rm -rf", root) is None  # sin objetivo
    assert _d('rm -rf "sin cerrar', root) is None


def test_does_not_grant_more_than_the_mode(root):
    s = _p(root, "x")
    assert _d(f"rm -rf {s} && git push --force origin main", root) is None
    assert _d(f"rm -rf {s} && py script.py", root, mode="auto") is None
    assert _d(f"rm -rf {s} && mkdir -p {s}", root, mode="auto") == "allow"
    assert _d(f"rm -rf {s} && py script.py", root, mode="bypassPermissions") == "allow"


def test_ignores_non_recursive_and_other_tools(root):
    assert _d("git branch -d vieja", root) is None
    assert _d(f"rm -f {_p(root, 'a.txt')}", root) is None
    assert h.decide_temp_delete({"tool_name": "Read", "tool_input": {"file_path": "x"}}, root=root)[0] is None


def test_junction_leaving_temp(root, tmp_path):
    outside = tmp_path / "datos_reales"
    outside.mkdir()
    link = os.path.join(root, "enlace")
    made = subprocess.run(["cmd", "/c", "mklink", "/J", link, str(outside)], capture_output=True, check=False)
    assert made.returncode == 0, "la unión (junction) no pide privilegios y debe poder crearse"
    assert _d(f'rm -rf "{link.replace(chr(92), "/")}"', root) is None


def test_reason_never_quotes_the_command(root):
    secret = "ZZ-" + "SECRETO-ZZ"
    _, reason = h.decide_temp_delete(
        {"tool_name": "Bash", "tool_input": {"command": f"rm -rf /c/{secret}"}, "permission_mode": "bypassPermissions"},
        root=root, rules=[],
    )
    assert secret not in reason


def test_off_switch_disables_approval(root, monkeypatch):
    monkeypatch.setattr(h, "_load_rules", lambda: [])
    s = _p(root, "x")
    payload = {"tool_name": "Bash", "tool_input": {"command": f"rm -rf {s}"}, "permission_mode": "bypassPermissions"}
    assert h.handle_permission_request(payload)[0] == "allow"
    h.off_switch().parent.mkdir(parents=True, exist_ok=True)
    h.off_switch().write_text("", encoding="utf-8")
    assert h.handle_permission_request(payload) == ("off_switch", None)


def test_allow_output_shape_and_log_row(root, capfd, monkeypatch):
    monkeypatch.setattr(h, "_load_rules", lambda: [])
    s = _p(root, "claude", "abc", "sid", "x")
    payload = {"tool_name": "Bash", "tool_input": {"command": f"rm -rf {s}"}, "permission_mode": "bypassPermissions",
               "session_id": "S1"}
    assert h.run("permission_request", json.dumps(payload)) == 0
    out = json.loads(capfd.readouterr().out)
    assert out == {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": "allow"}}}
    rows = [json.loads(x) for x in (h.state_root() / "logs" / "aux_hooks.jsonl").read_text(encoding="utf-8").splitlines()]
    assert rows[-1]["event"] == "permission_request" and rows[-1]["result"] == "allow"
    assert rows[-1]["session_id"] == "S1" and isinstance(rows[-1]["ms"], (int, float))
    assert "rm -rf" not in json.dumps(rows) and s not in json.dumps(rows)


def test_permission_request_garbage_input_approves_nothing(root, capfd):
    assert h.run("permission_request", "{no es json") == 0
    assert h.run("permission_request", "[]") == 0
    assert capfd.readouterr().out == ""


def test_rm_approval_p90_under_50ms(root, monkeypatch):
    monkeypatch.setattr(h, "_load_rules", lambda: [("Bash", "git push --force *")])
    s = _p(root, "claude", "abc", "sid", "scratchpad")
    payload = {"tool_name": "Bash", "tool_input": {"command": f'S={s}/w; rm -rf "$S"; mkdir -p "$S" && cd {s} && ls'},
               "permission_mode": "bypassPermissions", "cwd": s}
    samples = []
    for _ in range(60):
        t0 = time.perf_counter()
        assert h.handle_permission_request(payload)[0] == "allow"
        samples.append((time.perf_counter() - t0) * 1000)
    p90 = sorted(samples)[int(len(samples) * 0.9) - 1]
    print(f"p90 aprobación rm: {p90:.2f} ms (mediana {statistics.median(samples):.2f})")
    assert p90 < 50


# ------------------------------------------------------------------ notification
def test_notification_skips_other_type_and_off(tmp_path, monkeypatch):
    monkeypatch.setenv("HARNESS_NOTIFY_NO_SOUND", "1")
    assert h.handle_notification({"notification_type": "idle_prompt"})[0] == "skipped_other_type"
    cfg = tmp_path / "s.json"
    monkeypatch.setenv("HARNESS_NOTIFY_SETTINGS", str(cfg))
    cfg.write_text(json.dumps({"inputNeededNotifEnabled": False, "agentPushNotifEnabled": False}), encoding="utf-8")
    assert h.handle_notification({"notification_type": "permission_prompt"})[0] == "skipped_off"
    cfg.write_text(json.dumps({"inputNeededNotifEnabled": False}), encoding="utf-8")  # solo uno apagado: suena
    monkeypatch.setattr(h.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0))
    assert h.handle_notification({"notification_type": "permission_prompt"})[0] == "sounded"
    cfg.write_text("{roto", encoding="utf-8")  # ilegible: suena
    assert h.handle_notification({})[0] == "sounded"


def test_notification_sound_failure_still_exits_zero(monkeypatch, root, capfd):
    def boom(*a, **k):
        raise OSError("sin powershell")

    monkeypatch.setattr(h.subprocess, "run", boom)
    monkeypatch.setenv("HARNESS_NOTIFY_SETTINGS", str(Path(root) / "no-existe.json"))
    assert h.run("notification", json.dumps({"notification_type": "permission_prompt", "session_id": "N1"})) == 0
    assert capfd.readouterr().out == ""
    last = (h.state_root() / "logs" / "aux_hooks.jsonl").read_text(encoding="utf-8").splitlines()[-1]
    assert json.loads(last)["result"] == "sound_failed"


# ------------------------------------------------------------------ config_change
def _cc(root, text, source="user_settings", session="C1", name="settings.json"):
    f = Path(root).parent / name
    f.write_text(text, encoding="utf-8")
    ev = {"source": source, "file_path": str(f), "session_id": session}
    return h.handle_config_change(ev), f


def test_config_change_verdicts_and_duplicates(root):
    hook = '{"hooks":{"SessionStart":[{"hooks":[{"command":"x"}]}]}}'
    v, _ = _cc(root, hook)
    assert v == "ejecutable-sin-sellar"
    v2, _ = _cc(root, hook, session="C2")
    assert v2 == "ejecutable-sin-sellar"
    assert _cc(root, '{"theme":"dark"}')[0] == "inerte"
    assert _cc(root, '{"permissions":{"allow":[]}}')[0] == "inerte"
    assert _cc(root, '{"mcpServers":{"x":{"command":"npx","args":["-y","p"]}}}')[0] == "ejecutable-sin-sellar"
    assert _cc(root, '{"hooks":{"A":[,,]}')[0] == "ejecutable-sin-sellar"  # JSON roto: se mira como texto
    assert _cc(root, "# Skill\nTrae su .claude/settings.json", source="skills")[0] == "ejecutable-sin-sellar"
    assert _cc(root, "# Skill\nprosa normal", source="skills")[0] == "inerte"
    rows = [json.loads(x) for x in (h.state_root() / "logs" / "configchange.jsonl").read_text(encoding="utf-8").splitlines()]
    assert rows[0]["duplicate"] is False and rows[1]["duplicate"] is True
    assert rows[0]["session_id"] == "C1" and rows[1]["session_id"] == "C2"
    assert all(r["mode"] == "warn" for r in rows)


def test_config_change_baseline_and_unreadable(root):
    hook = '{"hooks":{"SessionStart":[{"hooks":[{"command":"ya-revisado"}]}]}}'
    f = Path(root).parent / "settings.json"
    f.write_text(hook, encoding="utf-8")
    base = h.state_root() / "agent_config_baseline.json"
    base.parent.mkdir(parents=True, exist_ok=True)
    base.write_text(json.dumps({str(f): h.sha(hook)}), encoding="utf-8")
    assert h.handle_config_change({"source": "user_settings", "file_path": str(f)}) == "sellado"
    assert h.handle_config_change({"source": "local_settings"}) == "no-concluyente"
    assert h.handle_config_change({"source": "user_settings", "file_path": str(f) + ".no"}) == "no-concluyente"
    base.write_text("{roto", encoding="utf-8")  # base ilegible no es base vacía: queda anotado
    h.handle_config_change({"source": "user_settings", "file_path": str(f)})
    last = (h.state_root() / "logs" / "configchange.jsonl").read_text(encoding="utf-8").splitlines()[-1]
    assert json.loads(last)["baseline_unreadable"] is True


def test_config_change_policy_not_blockable_and_no_output(root, capfd):
    _, _, blockable = h.classify_config_change({"source": "policy_settings", "file_path": "x"}, {}, "{}")
    assert blockable is False
    f = Path(root).parent / "p.json"
    f.write_text('{"hooks":{"A":1}}', encoding="utf-8")
    assert h.run("config_change", json.dumps({"source": "user_settings", "file_path": str(f)})) == 0
    assert capfd.readouterr().out == ""  # sin --bloquear: solo anota


# ------------------------------------------------------------------ statusline
FULL = {
    "session_id": "sess/1", "model": {"id": "claude-x", "display_name": "X"}, "cwd": "C:/a/b",
    "context_window": {"used_percentage": 81.4, "context_window_size": 200000},
    "rate_limits": {"five_hour": {"used_percentage": 40, "resets_at": 1}, "seven_day": {"used_percentage": 85}},
    "cost": {"total_cost_usd": 1.5, "total_duration_ms": 1000},
}


def test_statusline_paints_same_numbers(capsys, tmp_path, monkeypatch):
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path))
    assert sl.main(json.dumps(FULL)) == 0
    out = capsys.readouterr().out
    assert "context" in out and "81%" in out and "session 5h" in out and "40%" in out and "week" in out and "85%" in out


@pytest.mark.parametrize("raw", ["", "   ", "{roto", "[]", "null", '{"rate_limits":"x","context_window":[1]}', "{}"])
def test_statusline_never_crashes_on_bad_input(raw, capsys, tmp_path, monkeypatch):
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path))
    assert sl.main(raw) == 0
    assert capsys.readouterr().out.strip()  # nunca queda mudo


def test_statusline_survives_unwritable_log(capsys, tmp_path, monkeypatch):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(blocker / "sub"))  # no se puede crear
    assert sl.main(json.dumps(FULL)) == 0
    assert "81%" in capsys.readouterr().out


def test_statusline_jsonl_rate_limit_per_session(tmp_path):
    t = 1_000_000.0
    assert sl.log_numbers(FULL, now=t, root=tmp_path) is True
    assert sl.log_numbers(FULL, now=t + 30, root=tmp_path) is False
    assert sl.log_numbers({**FULL, "session_id": "otra"}, now=t + 30, root=tmp_path) is True  # otra sesión
    assert sl.log_numbers(FULL, now=t + 61, root=tmp_path) is True
    rows = [json.loads(x) for x in (tmp_path / "logs" / "statusline.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 3
    r = rows[0]
    assert r["five_hour_pct"] == 40 and r["seven_day_pct"] == 85 and r["context_pct"] == 81.4
    assert r["cost_usd"] == 1.5 and r["model"] == "claude-x" and r["session_id"] == "sess/1" and r["ts"] == t


def test_statusline_jsonl_has_no_text_or_paths(tmp_path):
    d = {**FULL, "transcript_path": "C:/secreto/t.jsonl", "prompt": "texto del mensaje", "cwd": "C:/privado"}
    sl.log_numbers(d, now=5.0, root=tmp_path)
    raw = (tmp_path / "logs" / "statusline.jsonl").read_text(encoding="utf-8")
    assert "secreto" not in raw and "mensaje" not in raw and "privado" not in raw


# ------------------------------------------------------------------ punto de entrada
def _entry(event, stdin, state):
    env = dict(os.environ, HARNESS_STATE_ROOT=str(state), HARNESS_NOTIFY_NO_SOUND="1")
    env.pop("PYTHONPATH", None)
    return subprocess.run([sys.executable, str(ENTRY), event], input=stdin, capture_output=True, text=True,
                          encoding="utf-8", env=env, cwd=str(state), timeout=60, check=False)


def test_entry_end_to_end(tmp_path):
    state = tmp_path / "st"
    state.mkdir()
    p = _entry("statusline", json.dumps(FULL), state)
    assert p.returncode == 0 and "81%" in p.stdout
    assert (state / "logs" / "statusline.jsonl").exists()
    p = _entry("permission_request", json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}}), state)
    assert p.returncode == 0 and p.stdout == ""
    p = _entry("config_change", "{}", state)
    assert p.returncode == 0 and p.stdout == ""
    p = _entry("notification", json.dumps({"notification_type": "idle_prompt"}), state)
    assert p.returncode == 0 and "skipped" in p.stderr
    events = [json.loads(x)["event"] for x in (state / "logs" / "aux_hooks.jsonl").read_text(encoding="utf-8").splitlines()]
    assert events == ["permission_request", "config_change", "notification"]


def test_entry_fail_safe_when_harness_import_breaks(tmp_path):
    # Copia solo `_aux_entry.py` a un árbol sin el paquete: el import falla y debe responder lo seguro.
    # `-S` deja fuera site-packages: con `harness` instalado en modo editable el import funcionaría desde
    # cualquier carpeta y la prueba solo fallaba de verdad mientras `main` no tenía `aux_hooks`.
    fake = tmp_path / "repo" / "harness"
    fake.mkdir(parents=True)
    (fake / "_aux_entry.py").write_text(ENTRY.read_text(encoding="utf-8"), encoding="utf-8")
    state = tmp_path / "st"
    state.mkdir()
    env = dict(os.environ, HARNESS_STATE_ROOT=str(state))
    env.pop("PYTHONPATH", None)
    for event in ("permission_request", "notification", "config_change", "statusline"):
        p = subprocess.run([sys.executable, "-S", str(fake / "_aux_entry.py"), event], input="{}", capture_output=True,
                           text=True, encoding="utf-8", env=env, cwd=str(state), timeout=60, check=False)
        assert p.returncode == 0, event
        if event == "statusline":
            assert "statusline:" in p.stdout
        else:
            assert p.stdout == "", event
    assert (state / "logs" / "hook_entry_failures.jsonl").exists()


def test_entry_unknown_event_is_harmless(tmp_path):
    p = _entry("nada", "{}", tmp_path)
    assert p.returncode == 0 and p.stdout == ""
