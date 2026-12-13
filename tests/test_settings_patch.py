"""T1 de la Ola 4.3: `deploy` fija solo las claves del arnés en `settings.json` y se puede deshacer."""
from __future__ import annotations

import json
from pathlib import Path

from harness.tools.deploy import check_sync, deploy_targets, rollback_deploy
from harness.tools.settings_patch import merge, render, settings_target

LIVE = {
    "model": "opus",
    "cleanupPeriodDays": 365,
    "env": {"X": "1"},
    "hooks": {
        "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "keep"}]}],
        "Notification": [{"hooks": [{"type": "command", "command": "old-v1"}]}],
    },
}
PATCH = {
    "set": {"cleanupPeriodDays": 36500, "statusLine": {"type": "command", "command": "{python} {code_root}/s.py"}},
    "hooks": {"Notification": [{"hooks": [{"type": "command", "command": "{python} new"}]}]},
}


def _setup(tmp_path: Path, live: dict | None = None) -> tuple[Path, Path]:
    adapters, home = tmp_path / "adapters", tmp_path / "home"
    adapters.mkdir()
    (home / ".claude").mkdir(parents=True)
    (adapters / "claude-code-settings.json").write_text(json.dumps(PATCH), encoding="utf-8")
    (home / ".claude" / "settings.json").write_text(json.dumps(live or LIVE, indent=4), encoding="utf-8")
    return adapters, home


def test_merge_solo_toca_las_claves_y_eventos_del_arnes():
    out = merge(LIVE, PATCH)
    assert out["cleanupPeriodDays"] == 36500 and out["model"] == "opus" and out["env"] == {"X": "1"}
    assert out["hooks"]["PreToolUse"] == LIVE["hooks"]["PreToolUse"]
    assert out["hooks"]["Notification"][0]["hooks"][0]["command"] == "{python} new"
    assert LIVE["cleanupPeriodDays"] == 365  # no muta la entrada


def test_render_sustituye_interprete_y_raiz_tal_cual():
    out = render(PATCH, python="C:\\py\\python.exe", code_root="C:\\Users\\you\\harness")
    assert out["set"]["statusLine"]["command"] == "C:\\py\\python.exe C:\\Users\\you\\harness/s.py"


def test_deploy_fusiona_y_rollback_deja_el_fichero_byte_a_byte(tmp_path):
    adapters, home = _setup(tmp_path)
    dest = home / ".claude" / "settings.json"
    before = dest.read_bytes()
    tgt = settings_target(adapters, home, tmp_path / "work", python="py", code_root=tmp_path / "code")
    assert [s.state for s in check_sync([tgt])] == ["drifted"]
    deploy_targets([tgt], backup_dir=tmp_path / "bkp")
    live = json.loads(dest.read_text(encoding="utf-8"))
    assert live["cleanupPeriodDays"] == 36500 and live["model"] == "opus"
    assert live["hooks"]["Notification"][0]["hooks"][0]["command"] == "py new"
    # ya desplegado: la fusión equivale al vivo y sale en sincronía aunque el formato difiera
    again = settings_target(adapters, home, tmp_path / "work", python="py", code_root=tmp_path / "code")
    assert [s.state for s in check_sync([again])] == ["in_sync"]
    rollback_deploy(tmp_path / "bkp")
    assert dest.read_bytes() == before


def test_sin_canonico_no_hay_destino(tmp_path):
    adapters, home = _setup(tmp_path)
    (adapters / "claude-code-settings.json").unlink()
    assert settings_target(adapters, home, tmp_path / "w", python="py", code_root=tmp_path) is None


OLD_HOOK = '"C:\\py.exe" -X utf8 "C:\\Users\\you\\harness\\harness\\_hook_entry.py" claude-code PreToolUse'
OLD_AUX = '"C:\\py.exe" -X utf8 "C:\\Users\\you\\harness\\harness\\_aux_entry.py" notification'
NEW_HOOK = '"C:\\py.exe" -X utf8 -P -m harness._hook_entry claude-code PreToolUse'


def test_entrada_del_arnes_por_modulo_o_por_ruta_vieja():
    from harness.tools.settings_patch import is_harness_command

    assert is_harness_command(NEW_HOOK)
    assert is_harness_command('"C:\\py.exe" -X utf8 -P -m harness._aux_entry statusline')
    assert is_harness_command(OLD_HOOK) and is_harness_command(OLD_AUX)
    assert is_harness_command('"C:\\py.exe" "C:\\Users\\you\\harness\\harness\\_aux_entry.py" statusline')
    assert is_harness_command('"C:\\py.exe" -X utf8 "C:\\Users\\you\\harness\\harness\\_hook_entry.py" antigravity Stop')
    assert is_harness_command('"C:\\py.exe" -X utf8 -P -m harness._aux_entry permission_request')
    assert not is_harness_command("keep")
    assert not is_harness_command('py -m harness hook claude PreTool')  # el CLI entero no es la entrada desplegada
    assert not is_harness_command('py C:\\otro\\mi_hook_entry.py')


def test_entrada_ajena_que_menciona_la_ruta_o_el_modulo_no_se_borra():
    # Anclada a la forma real: ruta o módulo seguidos de un runtime o una auxiliar conocidos, y nada detrás.
    from harness.tools.settings_patch import is_harness_command

    assert not is_harness_command('"C:\\py.exe" "C:\\proyectos\\otro\\harness\\_hook_entry.py" mi-evento')
    assert not is_harness_command('echo C:\\x\\harness\\_hook_entry.py >> log.txt')
    assert not is_harness_command('py -m harness._hook_entry otro-runtime X')
    assert not is_harness_command('py -m harness._aux_entry otra-cosa')
    assert not is_harness_command('py -m harness._hook_entry claude-code PreToolUse >> log.txt')
    assert not is_harness_command('echo -m harness._hook_entry claude-code Stop')  # empieza por un intérprete
    assert not is_harness_command('echo "C:\\x\\harness\\_hook_entry.py" claude-code Stop')


# Las 11 órdenes del arnés de un `settings.json` desplegado con la forma vieja (la de la máquina del dueño, con el
# usuario cambiado): 7 hooks, 3 auxiliares y la barra. `deploy` debe reconocerlas todas para reemplazarlas.
_PY = '"C:\\Users\\you\\AppData\\Local\\Python\\pythoncore-3.14-64\\python.exe"'
_ENTRY = '"C:\\Users\\you\\harness\\harness\\_hook_entry.py"'
_AUX = '"C:\\Users\\you\\harness\\harness\\_aux_entry.py"'
LIVE_OLD_COMMANDS = [
    *(f"{_PY} -X utf8 {_ENTRY} claude-code {ev}" for ev in (
        "PreToolUse", "PostToolUse", "UserPromptSubmit", "Stop", "SessionStart", "SessionEnd", "PreCompact")),
    *(f"{_PY} -X utf8 {_AUX} {ev}" for ev in ("notification", "config_change", "permission_request")),
    f"{_PY} {_AUX} statusline",
]


def test_las_11_ordenes_vivas_de_la_forma_vieja_se_reconocen():
    from harness.tools.settings_patch import is_harness_command

    assert len(LIVE_OLD_COMMANDS) == 11
    assert [c for c in LIVE_OLD_COMMANDS if not is_harness_command(c)] == []
    assert is_harness_command(f'{_PY} -X utf8 "C:\\Users\\you María\\harness\\harness\\_hook_entry.py" claude-code Stop')
    for interp in ('py', 'python', 'py.exe', 'C:\\Python314\\python.exe', '"C:\\Program Files\\Py\\python3.exe"'):
        assert is_harness_command(f"{interp} -X utf8 -P -m harness._hook_entry antigravity PreToolUse"), interp


def test_desplegar_sobre_entradas_viejas_deja_solo_las_nuevas_y_conserva_las_ajenas(tmp_path):
    live = {
        "model": "opus",
        "hooks": {
            "PreToolUse": [
                {"matcher": "Bash", "hooks": [{"type": "command", "command": "keep-pre"}]},
                {"matcher": "Read|Bash", "hooks": [{"type": "command", "command": OLD_HOOK, "timeout": 30,
                                                    "onFailure": "block"}]},
            ],
            "Notification": [{"matcher": "permission_prompt", "hooks": [
                {"type": "command", "command": OLD_AUX}, {"type": "command", "command": "keep-notif"}]}],
            "Stop": [{"hooks": [{"type": "command", "command": "keep-stop"}]}],
        },
    }
    patch = {"hooks": {
        "PreToolUse": [{"matcher": "Read|Bash", "hooks": [{"type": "command", "command": NEW_HOOK, "timeout": 30,
                                                           "onFailure": "block"}]}],
        "Notification": [{"matcher": "permission_prompt", "hooks": [
            {"type": "command", "command": '"C:\\py.exe" -X utf8 -P -m harness._aux_entry notification'}]}],
    }}
    adapters, home = _setup(tmp_path, live)
    (adapters / "claude-code-settings.json").write_text(json.dumps(patch), encoding="utf-8")
    tgt = settings_target(adapters, home, tmp_path / "work", python="py", code_root=tmp_path / "code")
    deploy_targets([tgt], backup_dir=tmp_path / "bkp")
    out = json.loads((home / ".claude" / "settings.json").read_text(encoding="utf-8"))

    def cmds(event):
        return [h["command"] for g in out["hooks"][event] for h in g["hooks"]]

    assert cmds("PreToolUse").count(NEW_HOOK) == 1 and OLD_HOOK not in cmds("PreToolUse")
    assert "keep-pre" in cmds("PreToolUse")
    assert OLD_AUX not in cmds("Notification") and "keep-notif" in cmds("Notification")
    assert cmds("Stop") == ["keep-stop"] and out["model"] == "opus"
    # La vieja con su `onFailure` se va y la nueva lo trae: exactamente una vez.
    assert [h.get("onFailure") for g in out["hooks"]["PreToolUse"] for h in g["hooks"]].count("block") == 1
    # Idempotente: una segunda corrida no duplica nada y sale en sincronía.
    again = settings_target(adapters, home, tmp_path / "work", python="py", code_root=tmp_path / "code")
    assert [s.state for s in check_sync([again])] == ["in_sync"]


def test_la_plantilla_real_desplegada_conserva_onfailure_block(tmp_path):
    """Desplegar `adapters/claude-code-settings.json` en un home de juguete: el `PreToolUse` del arnés llega con
    `onFailure: "block"` (falla cerrado, C5) y una sola vez, también sobre un `settings.json` con la entrada vieja."""
    repo = Path(__file__).resolve().parents[1]
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    old = {"hooks": {"PreToolUse": [{"matcher": "Read", "hooks": [{"type": "command", "command": OLD_HOOK,
                                                                     "onFailure": "block"}]}]}}
    (home / ".claude" / "settings.json").write_text(json.dumps(old), encoding="utf-8")
    tgt = settings_target(repo / "adapters", home, tmp_path / "work", python="C:\\py\\python.exe",
                          code_root=tmp_path / "code")
    deploy_targets([tgt], backup_dir=tmp_path / "bkp")
    out = json.loads((home / ".claude" / "settings.json").read_text(encoding="utf-8"))
    hooks = [h for g in out["hooks"]["PreToolUse"] for h in g["hooks"]]
    assert [h.get("onFailure") for h in hooks] == ["block"], hooks
    assert hooks[0]["command"].endswith(" -X utf8 -P -m harness._hook_entry claude-code PreToolUse")
