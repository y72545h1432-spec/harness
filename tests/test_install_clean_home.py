"""Tareas 18, 19 y 21 (C5, C11, C12): `harness install`, `harness uninstall` y `uninstall --restore-backup` sobre un
home vacío de juguete, en los dos perfiles.

Todo corre en `tmp_path`: `USERPROFILE`/`HOME` (lo que mira `Path.home()` en Windows), `HARNESS_STATE_ROOT`, memoria,
datos y, con capa, una copia de la capa (`live_overlay`): lo compilado cae en esa copia, nunca en la capa real. Las
pruebas llaman al CLI en el proceso (`main([...])`), nunca a través del hook.

La sonda y el ensayo en seco de los hooks: el fixture parchea `deploy.hook_import_target` (devuelve `REPO`, lo que
pide la puerta) y `deploy.hook_dry_run` (deja pasar); no se fija `PYTHONPATH`. Los dos quitan `PYTHONPATH` a propósito (la orden de `settings.json` no lo lleva), así que no pueden hacer importable este
checkout, y lo que esté instalado con pip en la máquina (aquí, en modo editable desde otro checkout) no debe decidir
la prueba. Las pruebas del ensayo corren el `hook_dry_run` real con órdenes de juguete.
"""
from __future__ import annotations

import dataclasses
import errno
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

import harness.__main__ as cli
from harness.__main__ import main as cli_main
from harness.tools import deploy as dp
from harness.tools import install as inst
from harness.tools.settings_patch import is_harness_command

REPO = Path(__file__).resolve().parents[1]
PROFILES = ("general", "projects")
REAL_DOCTOR = cli._install_doctor
REAL_DRY_RUN = dp.hook_dry_run


# --- fixtures y utilidades ------------------------------------------------------------------------------------------

@pytest.fixture()
def toy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, live_overlay):
    """Home vacío y raíces en `tmp_path`; la capa (si la config carga una) es la copia de `live_overlay`."""
    home = tmp_path / "home"
    home.mkdir()
    for var, val in (("USERPROFILE", home), ("HOME", home), ("HARNESS_STATE_ROOT", tmp_path / "state"),
                     ("HARNESS_MEMORY_ROOT", tmp_path / "memory"), ("HARNESS_DATA_ROOT", tmp_path / "data")):
        monkeypatch.setenv(var, str(val))
    monkeypatch.delenv("HARNESS_ANTIGRAVITY_HOOKS", raising=False)
    # `install` y `uninstall` solo corren desde el checkout principal, y esta suite también corre desde un worktree: aquí
    # REPO hace de checkout principal. En los dos módulos, porque `install` importa el nombre y el doctor lo lee de `deploy`.
    for mod in (dp, inst):
        monkeypatch.setattr(mod, "deploy_code_root", lambda root: Path(root))
    monkeypatch.setattr(dp, "hook_import_target", lambda _python: (REPO, f"{REPO}\\harness\\__init__.py"))
    monkeypatch.setattr(dp, "hook_dry_run", lambda _command, **_kw: (True, "stub"))
    monkeypatch.setattr(cli, "_install_doctor", lambda _paths, _home: [])  # el doctor real corre en su prueba
    monkeypatch.setattr(dp, "read_claude_version", lambda: "2.1.295 (Claude Code)")
    return home


def _state(tmp_path: Path) -> Path:
    return tmp_path / "state"


def _compiled(tmp_path: Path, overlay: Path | None) -> Path:
    return (overlay if overlay is not None else _state(tmp_path)) / "compiled"


def _files(root: Path) -> dict[str, bytes]:
    if not root.exists():
        return {}
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def _dirs(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_dir()} if root.exists() else set()


def _mtimes(*roots: Path) -> dict[str, int]:
    out: dict[str, int] = {}
    for root in roots:
        if root.exists():
            out.update({str(p): p.stat().st_mtime_ns for p in root.rglob("*") if p.is_file()})
    return out


def _install_backups(tmp_path: Path) -> list[Path]:
    base = _state(tmp_path) / "deploy_backups"
    if not base.is_dir():
        return []
    return sorted(p for p in base.iterdir() if (p / "manifest.json").is_file()
                  and json.loads((p / "manifest.json").read_text(encoding="utf-8")).get("kind") == "install")


def _config(home: Path) -> str:
    p = home / ".harness" / "config.toml"
    return p.read_text(encoding="utf-8") if p.is_file() else ""


def _skill_marks() -> dict[str, tuple[str, ...]]:
    plan = dp.load_skill_plan(REPO / "skills")
    return {n: profs for n, profs in plan.keep_core if n not in plan.stubs}


def _commands(settings: dict) -> list[str]:
    return [str(h.get("command")) for groups in (settings.get("hooks") or {}).values() for g in groups
            for h in (g.get("hooks") or [])]


FOREIGN_SETTINGS = (
    '{\n    "theme": "dark",\n    "cleanupPeriodDays": 7,\n'
    '    "hooks": {\n        "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "mine.exe pre"}]}],\n'
    '        "Custom": [{"hooks": [{"type": "command", "command": "mine.exe custom"}]}]\n    }\n}\n'
)


# `conduct_probes` arma su sonda «escribir fuera del repo» bajo `Path.home()`, y el home de juguete vive en `%TEMP%`:
# `_is_temp_path` deja pasar cualquier ruta con `\temp\`, así que esa sonda sale `allow` por el sitio del home y no
# por la instalación. En un home de juguete ese chequeo no mide nada: se excluye por nombre de la aserción de verde y
# se mira que su único fallo sea esa sonda. Arreglarlo es del doctor, no de esta prueba.
BLIND_IN_TOY_HOME = "conduct_probes"


def _assert_only_blind_probe(name: str, ok: bool, detail: str) -> None:
    assert name == BLIND_IN_TOY_HOME, f"{name}: {detail}"
    assert ok or ("1/" in detail and "write_outside_repo" in detail), detail


# --- Tarea 18: install ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("profile", PROFILES)
def test_install_despliega_todo_y_doctor_ci_verde(toy, tmp_path, monkeypatch, live_overlay, seed_mirror, profile,
                                                   capsys):
    home = toy
    seen: list[str] = []

    def real_doctor_but_blind_probe(paths, h):  # aquí, el doctor de verdad del paso `doctor`
        failures = REAL_DOCTOR(paths, h)
        seen.extend(failures)
        return [f for f in failures if not f.startswith(f"{BLIND_IN_TOY_HOME}:")]

    monkeypatch.setattr(cli, "_install_doctor", real_doctor_but_blind_probe)
    if live_overlay is not None:  # `mirror_fresh` es un chequeo que declara la capa
        seed_mirror(REPO, tmp_path / "data")
    assert cli_main(["install", "--profile", profile]) == 0, capsys.readouterr()
    compiled = _compiled(tmp_path, live_overlay)
    assert json.loads((compiled / "manifest.json").read_text(encoding="utf-8"))["profile"] == profile
    assert f'profile = "{profile}"' in _config(home)
    assert (home / "AGENTS.md").read_bytes() == (compiled / "AGENTS.md").read_bytes()
    assert (home / ".claude" / "agents" / "worker-worktree.md").is_file()
    settings = json.loads((home / ".claude" / "settings.json").read_text(encoding="utf-8"))
    pre = settings["hooks"]["PreToolUse"][0]["hooks"][0]
    assert is_harness_command(pre["command"]) and pre["onFailure"] == "block"
    for name, profs in _skill_marks().items():
        assert (home / ".claude" / "skills" / name / "SKILL.md").is_file() is (profile in profs), name
    for line in seen:
        _assert_only_blind_probe(line.split(":", 1)[0], False, line)
    from harness.execution.paths import resolve_paths
    from harness.observability.doctor import run_doctor

    for check in run_doctor(resolve_paths(), ci=True).checks:  # `doctor --ci`
        if not check.ok:
            _assert_only_blind_probe(check.name, check.ok, check.detail)


@pytest.mark.parametrize("version, warned", [
    ("2.1.294 (Claude Code)", True), ("2.0.999", True), ("1.9.999", True), (None, True), ("who knows", True),
    ("2.1.295 (Claude Code)", False), ("2.1.1000", False), ("2.2.0", False), ("3.0.1", False),
])
def test_avisa_si_claude_code_no_bloquea_cuando_falla_el_hook(toy, monkeypatch, capsys, version, warned):
    """Antes de la 2.1.295 se ignora `onFailure`: se instala igual, pero la persona lo sabe, también si no hay cambios."""
    monkeypatch.setattr(dp, "read_claude_version", lambda: version)
    for _ in range(2):
        assert cli_main(["install"]) == 0
        out = capsys.readouterr().out
        assert ("warning" in out and "2.1.295" in out) is warned, out
    assert "no changes" in out and (toy / ".claude" / "settings.json").is_file()


@pytest.mark.parametrize("profile", PROFILES)
def test_segunda_corrida_no_cambia_nada_ni_crea_respaldo(toy, tmp_path, live_overlay, profile, capsys):
    home = toy
    assert cli_main(["install", "--profile", profile]) == 0
    backups = _install_backups(tmp_path)
    assert len(backups) == 1
    before = _mtimes(home, _state(tmp_path), _compiled(tmp_path, live_overlay))
    capsys.readouterr()
    assert cli_main(["install", "--profile", profile]) == 0
    assert "no changes" in capsys.readouterr().out
    assert cli_main(["install"]) == 0  # sin --profile toma el del compilado: tampoco cambia de perfil
    assert "no changes" in capsys.readouterr().out
    assert _mtimes(home, _state(tmp_path), _compiled(tmp_path, live_overlay)) == before
    assert _install_backups(tmp_path) == backups


def test_respaldo_con_manifest_por_entrada_y_existed(toy, tmp_path):
    home = toy
    (home / "AGENTS.md").write_text("mío\n", encoding="utf-8")
    assert cli_main(["install"]) == 0
    [bkp] = _install_backups(tmp_path)
    manifest = json.loads((bkp / "manifest.json").read_text(encoding="utf-8"))
    by_dest = {Path(e["destination"]).name: e for e in manifest["entries"]}
    assert by_dest["AGENTS.md"]["existed"] is True and by_dest["AGENTS.md"]["sha256_before"]
    assert (bkp / by_dest["AGENTS.md"]["backup_rel"]).read_text(encoding="utf-8") == "mío\n"
    assert by_dest["settings.json"]["existed"] is False
    assert not any(Path(e["destination"]).name == "config.toml" for e in manifest["entries"])


def test_profile_conflicto_sale_2_sin_tocar_nada(toy, tmp_path, live_overlay, capsys):
    home = toy
    assert cli_main(["install", "--profile", "general"]) == 0
    before = _files(home), _files(_compiled(tmp_path, live_overlay))
    capsys.readouterr()
    assert cli_main(["install", "--profile", "projects"]) == 2
    assert "profile general is installed; run uninstall first" in capsys.readouterr().err
    assert (_files(home), _files(_compiled(tmp_path, live_overlay))) == before


def test_sin_profile_y_sin_compilado_toma_general_aunque_la_config_diga_otro(toy, tmp_path, live_overlay):
    home = toy
    (home / ".harness").mkdir()
    (home / ".harness" / "config.toml").write_text('[harness]\nprofile = "projects"\n', encoding="utf-8")
    assert cli_main(["install"]) == 0
    assert 'profile = "general"' in _config(home)
    manifest = json.loads((_compiled(tmp_path, live_overlay) / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["profile"] == "general"


def test_overlay_reescribe_la_config_atomica_y_conserva_las_demas_claves(toy, tmp_path, monkeypatch, live_overlay):
    home = toy
    overlay = live_overlay if live_overlay is not None else tmp_path / "ov"
    if live_overlay is None:
        overlay.mkdir()
        (overlay / "overlay.toml").write_text("", encoding="utf-8")
    monkeypatch.delenv("HARNESS_OVERLAY", raising=False)
    cfg = home / ".harness" / "config.toml"
    cfg.parent.mkdir()
    cfg.write_text('# mía\n[harness]\nextra = "x"\n\n[otra]\nk = 1\n', encoding="utf-8")
    replaced: list[str] = []
    real_replace = os.replace

    def spy(src, dst):
        replaced.append(os.path.normcase(str(dst)))
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", spy)
    assert cli_main(["install", "--overlay", str(overlay)]) == 0
    assert os.path.normcase(str(cfg)) in replaced
    text = cfg.read_text(encoding="utf-8")
    import tomllib

    data = tomllib.loads(text)
    assert Path(data["harness"]["overlay"]).resolve() == Path(overlay).resolve()
    assert data["harness"]["extra"] == "x" and data["otra"] == {"k": 1} and "# mía" in text
    assert data["harness"]["profile"] == "general"
    assert not [p for p in cfg.parent.iterdir() if p.name != "config.toml"]  # sin temporales


def test_config_con_crlf_vuelve_byte_a_byte_tras_uninstall(toy):
    cfg = toy / ".harness" / "config.toml"
    cfg.parent.mkdir()
    before = '# mía\r\n[harness]\r\nextra = "x"\r\n'.encode("utf-8")
    cfg.write_bytes(before)
    assert cli_main(["install"]) == 0
    assert b'profile = "general"\r\n' in cfg.read_bytes()
    assert cli_main(["uninstall"]) == 0
    assert cfg.read_bytes() == before


@pytest.mark.parametrize("bom", [b"", b"\xef\xbb\xbf"])
def test_settings_con_crlf_vuelve_byte_a_byte_tras_uninstall(toy, bom):
    """Si nadie tocó `settings.json` después de `install`, `uninstall` devuelve los mismos bytes que había."""
    dest = toy / ".claude" / "settings.json"
    dest.parent.mkdir()
    before = bom + FOREIGN_SETTINGS.replace("\n", "\r\n").encode("utf-8")
    dest.write_bytes(before)
    assert cli_main(["install"]) == 0
    assert dest.read_bytes() != before
    assert cli_main(["uninstall"]) == 0
    assert dest.read_bytes() == before


def test_settings_con_crlf_y_editado_despues_conserva_su_fin_de_linea(toy):
    """Con un cambio de la persona después de `install`, el fichero no puede volver igual; al menos no pasa a LF."""
    dest = toy / ".claude" / "settings.json"
    dest.parent.mkdir()
    dest.write_bytes(FOREIGN_SETTINGS.replace("\n", "\r\n").encode("utf-8"))
    assert cli_main(["install"]) == 0
    data = json.loads(dest.read_text(encoding="utf-8"))
    dest.write_bytes(json.dumps({**data, "mine": 1}, indent=2).replace("\n", "\r\n").encode("utf-8"))
    assert cli_main(["uninstall"]) == 0
    raw = dest.read_bytes()
    assert json.loads(raw)["mine"] == 1 and json.loads(raw)["theme"] == "dark"
    assert raw.count(b"\n") == raw.count(b"\r\n") > 1


def test_retencion_de_10_respaldos_de_install(toy, tmp_path):
    base = _state(tmp_path) / "deploy_backups"
    for i in range(12):
        d = base / f"2020010{i // 10}T0000{i % 10:02d}Z"
        d.mkdir(parents=True)
        (d / "manifest.json").write_text(json.dumps({"stamp": d.name, "kind": "install", "entries": []}),
                                         encoding="utf-8")
    ajeno = base / "skills-20200101T000000Z"
    ajeno.mkdir()
    assert cli_main(["install"]) == 0
    kept = _install_backups(tmp_path)
    assert len(kept) == 10 and kept[-1].name.startswith("20")  # el nuevo y los 9 más recientes
    assert kept[0].name == "20200100T000003Z" and ajeno.is_dir()


@pytest.mark.parametrize("clock", ["parado", "hacia_atras"])
def test_el_ultimo_respaldo_es_el_de_la_ultima_corrida_aunque_falle_el_reloj(toy, tmp_path, monkeypatch, clock):
    """Dos corridas en el mismo segundo, o un reloj que se corrige hacia atrás: ordenar por la hora haría que la retención
    borrara el respaldo recién creado y que `--restore-backup` volviera a otra corrida."""
    worker = toy / ".claude" / "agents" / "worker-worktree.md"
    for i in range(13):
        if i:
            worker.write_text(f"edición {i}\n", encoding="utf-8")
        stamp = "20260101T000030Z" if clock == "parado" else f"20260101T0000{30 - i:02d}Z"
        monkeypatch.setattr(inst, "_now_stamp", lambda: stamp)
        assert cli_main(["install"]) == 0
    assert len(_install_backups(tmp_path)) == 10
    assert cli_main(["uninstall", "--restore-backup"]) == 0
    assert worker.read_text(encoding="utf-8") == "edición 12\n"


def _nothing_written(home: Path, tmp_path: Path, overlay: Path | None) -> None:
    """Una puerta de `hooks` que para deja el home vacío (tampoco la config), sin respaldo, sin lo compilado y sin
    registro de lo instalado."""
    assert _files(home) == {} and _dirs(home) == set()
    assert _install_backups(tmp_path) == []
    assert not (_compiled(tmp_path, overlay) / "manifest.json").exists()
    assert not (_state(tmp_path) / "install").exists()


def test_sonda_que_falla_para_en_hooks_sin_escribir_nada(toy, tmp_path, monkeypatch, capsys, live_overlay):
    home = toy
    monkeypatch.setattr(dp, "hook_import_target", lambda _python: (None, "ModuleNotFoundError: No module named 'harness'"))
    assert cli_main(["install"]) == 1
    err = capsys.readouterr().err
    assert "hooks" in err and "pip install -e" in err and str(REPO) in err
    _nothing_written(home, tmp_path, live_overlay)


def test_sonda_que_importa_otro_checkout_para_en_hooks(toy, tmp_path, monkeypatch, capsys):
    home = toy
    (home / ".claude").mkdir()
    (home / ".claude" / "settings.json").write_text(FOREIGN_SETTINGS, encoding="utf-8")
    monkeypatch.setattr(dp, "hook_import_target", lambda _python: (tmp_path / "otro", "otro"))
    assert cli_main(["install"]) == 1
    assert "hooks" in capsys.readouterr().err
    assert (home / ".claude" / "settings.json").read_text(encoding="utf-8") == FOREIGN_SETTINGS
    assert _install_backups(tmp_path) == []


# --- el ensayo en seco del PreToolUse real: la puerta decisiva de `hooks` -------------------------------------------

def _toy_hook(tmp_path: Path, body: str) -> str:
    """Una orden de hook de juguete: un script suelto con `body`, lanzado como lo haría Claude Code."""
    script = tmp_path / "toy_hooks" / f"hook_{abs(hash(body))}.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(body, encoding="utf-8")
    return f'"{sys.executable}" -X utf8 "{script}"'


FAILING_HOOKS = {
    "paquete_sin_importar": None,  # `-m` de un paquete que no existe: lo que pasa si el paquete falta
    "hook_que_lanza": "import sys; sys.stdin.read()\nraise RuntimeError('hook roto')\n",
    "error_interno_que_niega": (
        "import json, sys\nsys.stdin.read()\n"
        "print('[harness] bloqueado: hook: entrada inválida o error interno (hook_internal_error)', file=sys.stderr)\n"
        "print(json.dumps({'hookSpecificOutput': {'permissionDecision': 'deny'}}))\nsys.exit(2)\n"
    ),
    "niega_con_salida_0": (
        "import json, sys\nsys.stdin.read()\n"
        "print(json.dumps({'hookSpecificOutput': {'permissionDecision': 'deny', 'permissionDecisionReason': 'x'}}))\n"
    ),
    "solo_lo_dice_en_stderr": "import sys\nsys.stdin.read()\nprint('[harness] blocked: x', file=sys.stderr)\n",
}


@pytest.mark.parametrize("kind", sorted(FAILING_HOOKS))
def test_ensayo_en_seco_que_falla_para_en_hooks_sin_escribir_nada(toy, tmp_path, monkeypatch, capsys, live_overlay,
                                                                  kind):
    home = toy
    body = FAILING_HOOKS[kind]
    command = (f'"{sys.executable}" -X utf8 -P -m harness_paquete_que_no_existe._hook_entry claude-code PreToolUse'
               if body is None else _toy_hook(tmp_path, body))
    monkeypatch.setattr(dp, "hook_dry_run", REAL_DRY_RUN)
    monkeypatch.setattr(inst, "_pretooluse_command", lambda *_a: command)
    assert cli_main(["install"]) == 1
    err = capsys.readouterr().err
    assert "install failed at step hooks" in err and "dry run" in err
    _nothing_written(home, tmp_path, live_overlay)


def test_ensayo_en_seco_corre_la_orden_real_del_preToolUse(toy, tmp_path, monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr(dp, "hook_dry_run", lambda command, **_kw: (seen.append(command), (True, "ok"))[1])
    assert cli_main(["install"]) == 0
    pre = json.loads((toy / ".claude" / "settings.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    assert seen == [pre[0]["hooks"][0]["command"]]  # lo mismo que ejecutará Claude Code, byte a byte


def test_ensayo_en_seco_deja_pasar_el_hook_de_este_checkout(tmp_path, monkeypatch):
    """El `_hook_entry` real ante el `Read` benigno: salida 0 y sin negar. Aquí con `PYTHONPATH` en este checkout
    (por `env`), porque sin él importaría lo que haya instalado con pip en la máquina."""
    env = {**os.environ, "PYTHONPATH": str(REPO), "HARNESS_OVERLAY": "none", "USERPROFILE": str(tmp_path),
           "HOME": str(tmp_path)}
    ok, why = REAL_DRY_RUN(f'"{sys.executable}" -X utf8 -P -m harness._hook_entry claude-code PreToolUse', env=env)
    assert ok, why


def test_ensayo_en_seco_quita_pythonpath_y_no_deja_registros(tmp_path, monkeypatch):
    pkg = tmp_path / "pp" / "toyhookpkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "_hook_entry.py").write_text("import sys\nsys.stdin.read()\n", encoding="utf-8")
    command = f'"{sys.executable}" -X utf8 -P -m toyhookpkg._hook_entry claude-code PreToolUse'
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "pp"))
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    assert REAL_DRY_RUN(command, env={**os.environ})[0] is True  # con PYTHONPATH importa
    ok, why = REAL_DRY_RUN(command)  # el entorno real, sin PYTHONPATH: como la orden de settings.json
    assert ok is False and "toyhookpkg" in why
    assert not (tmp_path / "state").exists()  # el hook escribe en un state_root temporal que se borra


@pytest.mark.parametrize("args", [["install"], ["install", "--profile", "projects"], ["uninstall"],
                                  ["uninstall", "--restore-backup"]], ids=" ".join)
def test_desde_un_worktree_sale_2_sin_tocar_nada(toy, tmp_path, monkeypatch, live_overlay, capsys, args):
    """Lo desplegado desde un worktree serían la política, el `AGENTS.md` y las skills de su rama, ejecutados por el
    código del checkout principal."""
    home = toy
    assert cli_main(["install"]) == 0
    roots = (home, _state(tmp_path), _compiled(tmp_path, live_overlay))
    before = _mtimes(*roots)
    main = tmp_path / "main_checkout"
    for mod in (dp, inst):
        monkeypatch.setattr(mod, "deploy_code_root", lambda _root: main)
    capsys.readouterr()
    assert cli_main(args) == 2
    err = capsys.readouterr().err
    assert "worktree" in err and str(REPO) in err and str(main) in err
    assert _mtimes(*roots) == before


# --- Tarea 19: uninstall y --restore-backup -------------------------------------------------------------------------

def _emergency_steps() -> str:
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    return readme.split("### If every tool is blocked", 1)[1].split("\n#", 1)[0]


@pytest.mark.parametrize("cli_works", [True, False], ids=["uninstall", "a_mano"])
def test_salida_de_emergencia_con_el_hook_roto(toy, tmp_path, cli_works):
    """Lo que dice el README cuando el hook está roto y lo bloquea todo, con las órdenes que dice y en un home de juguete."""
    steps = _emergency_steps()
    dest = toy / ".claude" / "settings.json"
    dest.parent.mkdir()
    dest.write_text(FOREIGN_SETTINGS, encoding="utf-8")
    assert cli_main(["install"]) == 0
    [ours] = [h for g in json.loads(dest.read_text(encoding="utf-8"))["hooks"]["PreToolUse"] for h in g["hooks"]
              if is_harness_command(h["command"])]
    broken = tmp_path / "broken" / "harness"
    broken.mkdir(parents=True)
    (broken / "__init__.py").write_text("", encoding="utf-8")
    (broken / "_hook_entry.py").write_text("raise ImportError('broken on purpose')\n", encoding="utf-8")
    command = ours["command"] if os.name == "nt" else shlex.split(ours["command"])
    proc = subprocess.run(command, input="{}", capture_output=True, text=True, cwd=tmp_path, timeout=60,
                          env=dict(os.environ, PYTHONPATH=str(broken.parent)))
    assert proc.returncode not in (0, 2) and ours["onFailure"] == "block"  # con eso, Claude Code bloquea cada herramienta

    if cli_works:
        assert "`py -X utf8 -m harness uninstall`" in steps
        assert cli_main(["uninstall"]) == 0
    else:
        assert "`~/.claude/settings.json`" in steps and "`harness._hook_entry`" in steps
        data = json.loads(dest.read_text(encoding="utf-8"))
        data["hooks"]["PreToolUse"] = [g for g in data["hooks"]["PreToolUse"]
                                       if not any("harness._hook_entry" in h["command"] for h in g["hooks"])]
        dest.write_text(json.dumps(data), encoding="utf-8")
    left = json.loads(dest.read_text(encoding="utf-8"))
    assert [h["command"] for g in left["hooks"]["PreToolUse"] for h in g["hooks"]] == ["mine.exe pre"]
    assert left["theme"] == "dark"

    assert "run `install` again" in steps
    assert cli_main(["install"]) == 0
    pre = json.loads(dest.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    assert [h["command"] for g in pre for h in g["hooks"]] == [ours["command"], "mine.exe pre"]


@pytest.mark.parametrize("profile", PROFILES)
def test_agents_md_previo_vuelve_tras_uninstall(toy, profile):
    home = toy
    (home / "AGENTS.md").write_bytes("mío, con CRLF\r\n".encode("utf-8"))
    assert cli_main(["install", "--profile", profile]) == 0
    assert (home / "AGENTS.md").read_bytes() != "mío, con CRLF\r\n".encode("utf-8")
    assert cli_main(["uninstall"]) == 0
    assert (home / "AGENTS.md").read_bytes() == "mío, con CRLF\r\n".encode("utf-8")


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("existia", [False, True])
def test_uninstall_deja_el_home_como_estaba(toy, tmp_path, live_overlay, profile, existia):
    home = toy
    if existia:
        (home / ".claude").mkdir()
        (home / ".claude" / "settings.json").write_text(FOREIGN_SETTINGS, encoding="utf-8")
    before_files, before_dirs = _files(home), _dirs(home)
    assert cli_main(["install", "--profile", profile]) == 0
    assert (home / ".claude" / "settings.json").is_file()
    assert cli_main(["uninstall"]) == 0
    # `settings.json` es una fusión: al deshacerla vuelve a decir lo mismo (o desaparece), no los mismos bytes.
    after_files, rel = _files(home), ".claude/settings.json"
    assert after_files.keys() == before_files.keys()
    if existia:
        assert json.loads(after_files.pop(rel)) == json.loads(before_files.pop(rel))
    assert after_files == before_files
    assert _dirs(home) == before_dirs
    assert not (_compiled(tmp_path, live_overlay) / "manifest.json").exists()
    assert _install_backups(tmp_path)  # los respaldos se conservan


def test_uninstall_borra_profile_y_deja_overlay(toy, tmp_path, live_overlay, monkeypatch):
    home = toy
    cfg = home / ".harness" / "config.toml"
    cfg.parent.mkdir()
    ov = str(live_overlay) if live_overlay is not None else "~/no-se-usa"
    cfg.write_text(f'[harness]\noverlay = {json.dumps(ov)}\n', encoding="utf-8")
    if live_overlay is None:
        monkeypatch.setenv("HARNESS_OVERLAY", "none")  # el fichero nombra una capa que no existe; el entorno manda
    assert cli_main(["install", "--profile", "projects"]) == 0
    assert 'profile = "projects"' in _config(home)
    assert cli_main(["uninstall"]) == 0
    import tomllib

    assert tomllib.loads(_config(home)) == {"harness": {"overlay": ov}}  # la config queda como estaba


@pytest.mark.parametrize("profile", PROFILES)
def test_settings_con_entradas_ajenas_las_conserva(toy, profile):
    home = toy
    (home / ".claude").mkdir()
    path = home / ".claude" / "settings.json"
    path.write_text(FOREIGN_SETTINGS, encoding="utf-8")
    assert cli_main(["install", "--profile", profile]) == 0
    live = json.loads(path.read_text(encoding="utf-8"))
    cmds = _commands(live)
    assert "mine.exe pre" in cmds and "mine.exe custom" in cmds and live["theme"] == "dark"
    assert any(is_harness_command(c) for c in cmds)
    live["nueva"] = 1  # el usuario cambia settings.json después de instalar
    path.write_text(json.dumps(live, indent=2), encoding="utf-8")
    assert cli_main(["uninstall"]) == 0
    after = json.loads(path.read_text(encoding="utf-8"))
    assert not any(is_harness_command(c) for c in _commands(after))
    assert "mine.exe pre" in _commands(after) and "mine.exe custom" in _commands(after)
    assert after["theme"] == "dark" and after["nueva"] == 1 and after["cleanupPeriodDays"] == 7
    assert "statusLine" not in after


def test_uninstall_conserva_lo_cambiado_despues_y_las_skills_ajenas(toy, capsys):
    home = toy
    mine = home / ".claude" / "skills" / "mia"
    mine.mkdir(parents=True)
    (mine / "SKILL.md").write_text("mía\n", encoding="utf-8")
    assert cli_main(["install"]) == 0
    worker = home / ".claude" / "agents" / "worker-worktree.md"
    worker.write_text("lo cambié\n", encoding="utf-8")
    assert cli_main(["uninstall"]) == 0
    assert worker.read_text(encoding="utf-8") == "lo cambié\n"
    assert (mine / "SKILL.md").read_text(encoding="utf-8") == "mía\n"
    assert sorted(p.name for p in (home / ".claude" / "skills").iterdir()) == ["mia"]
    assert "worker-worktree.md" in capsys.readouterr().out


def test_general_uninstall_projects_igual_que_projects_limpio(toy, tmp_path, monkeypatch, live_overlay):
    home = toy
    assert cli_main(["install", "--profile", "general"]) == 0
    assert cli_main(["uninstall"]) == 0
    assert cli_main(["install", "--profile", "projects"]) == 0

    def snapshot(h: Path, compiled: Path) -> tuple:
        manifest = json.loads((compiled / "manifest.json").read_text(encoding="utf-8"))
        manifest.pop("compiled_at")
        files = {k: v.replace(str(h).encode("utf-8"), b"<home>") for k, v in _files(h).items()}
        rest = {k: v for k, v in _files(compiled).items() if k != "manifest.json"}
        return files, _dirs(h), manifest, rest

    chained = snapshot(home, _compiled(tmp_path, live_overlay))
    assert cli_main(["uninstall"]) == 0
    clean = tmp_path / "limpio"
    (clean / "home").mkdir(parents=True)
    for var in ("USERPROFILE", "HOME"):
        monkeypatch.setenv(var, str(clean / "home"))
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(clean / "state"))
    assert cli_main(["install", "--profile", "projects"]) == 0
    assert snapshot(clean / "home", _compiled(clean, live_overlay)) == chained


@pytest.mark.parametrize("profile", PROFILES)
def test_fallo_en_skills_sale_1_y_restore_backup_deja_el_home_como_antes(toy, tmp_path, live_overlay, monkeypatch,
                                                                         profile, capsys):
    home = toy
    (home / "AGENTS.md").write_text("mío\n", encoding="utf-8")
    (home / ".claude").mkdir()
    (home / ".claude" / "settings.json").write_text(FOREIGN_SETTINGS, encoding="utf-8")
    before_files, before_dirs = _files(home), _dirs(home)
    real = inst._skill_targets

    def one_then_boom(*args, **kwargs):
        gen = real(*args, **kwargs)
        yield next(gen)  # se escribe una skill antes del fallo: también se deshace
        raise RuntimeError("fallo inyectado")

    monkeypatch.setattr(inst, "_skill_targets", one_then_boom)
    assert cli_main(["install", "--profile", profile]) == 1
    err = capsys.readouterr().err
    assert "skills" in err and "fallo inyectado" in err
    assert (home / ".claude" / "skills").is_dir()
    assert cli_main(["uninstall", "--restore-backup"]) == 0
    assert _files(home) == before_files
    assert _dirs(home) == before_dirs
    assert not (_compiled(tmp_path, live_overlay) / "manifest.json").exists()


def test_restore_backup_sin_respaldo_sale_2(toy, capsys):
    assert cli_main(["uninstall", "--restore-backup"]) == 2
    assert "backup" in capsys.readouterr().err


def test_restore_backup_vuelve_a_la_corrida_anterior(toy, tmp_path):
    """Una segunda corrida que cambia algo: `--restore-backup` vuelve a lo de la primera, no al home vacío."""
    home = toy
    assert cli_main(["install"]) == 0
    worker = home / ".claude" / "agents" / "worker-worktree.md"
    deployed = worker.read_bytes()
    worker.write_text("viejo\n", encoding="utf-8")  # la segunda corrida lo vuelve a escribir
    assert cli_main(["install"]) == 0
    assert worker.read_bytes() == deployed
    assert len(_install_backups(tmp_path)) == 2
    assert cli_main(["uninstall", "--restore-backup"]) == 0
    assert worker.read_text(encoding="utf-8") == "viejo\n"
    assert (home / "AGENTS.md").is_file()


# --- el registro install/state.json ---------------------------------------------------------------------------------

def test_uninstall_borra_el_registro_cuando_no_queda_nada_que_devolver(toy, tmp_path):
    home = toy
    (home / "AGENTS.md").write_text("mío\n", encoding="utf-8")
    assert cli_main(["install"]) == 0
    record = _state(tmp_path) / "install"
    assert (record / "state.json").is_file() and list((record / "originals").iterdir())
    assert cli_main(["uninstall"]) == 0
    assert not record.exists()  # ni state.json ni originals/


def test_uninstall_guarda_el_original_que_no_pudo_devolver(toy, tmp_path, capsys):
    home = toy
    (home / "AGENTS.md").write_text("mío\n", encoding="utf-8")
    assert cli_main(["install"]) == 0
    (home / "AGENTS.md").write_text("lo cambié después\n", encoding="utf-8")
    capsys.readouterr()
    assert cli_main(["uninstall"]) == 0
    out = capsys.readouterr().out
    assert (home / "AGENTS.md").read_text(encoding="utf-8") == "lo cambié después\n"
    state = json.loads((_state(tmp_path) / "install" / "state.json").read_text(encoding="utf-8"))
    [entry] = state["files"].values()
    original = _state(tmp_path) / "install" / entry["original"]
    assert original.read_text(encoding="utf-8") == "mío\n" and str(original) in out


# Marca de contenido ajeno y sensible (sin forma de credencial real: la guarda viva niega escribir una).
FOREIGN_MARK = "CONTENIDO-AJENO-Y-SENSIBLE-7f3a9c"


def test_ningun_secreto_ni_contenido_ajeno_acaba_en_la_salida_ni_en_los_registros(toy, tmp_path, capsys):
    """El contenido ajeno (un `~/AGENTS.md` propio, un valor sensible en `settings.json`) solo vive en el respaldo y
    en `originals/`: la salida, `state.json`, los `manifest.json` y cualquier registro del `state_root` llevan rutas
    y sha, nunca contenido."""
    home = toy
    (home / "AGENTS.md").write_text(f"mi nota: {FOREIGN_MARK}\n", encoding="utf-8")
    (home / ".claude").mkdir()
    (home / ".claude" / "settings.json").write_text(
        json.dumps({"env": {"MI_VALOR": FOREIGN_MARK}}, indent=2), encoding="utf-8")
    assert cli_main(["install"]) == 0
    live = json.loads((home / ".claude" / "settings.json").read_text(encoding="utf-8"))
    live["otra"] = 1  # cambiado después: uninstall toma el camino que relee y reescribe settings.json
    (home / ".claude" / "settings.json").write_text(json.dumps(live, indent=2), encoding="utf-8")
    assert cli_main(["uninstall"]) == 0
    assert cli_main(["install"]) == 0
    assert cli_main(["uninstall", "--restore-backup"]) == 0
    captured = capsys.readouterr()
    assert FOREIGN_MARK not in captured.out + captured.err
    by_design = {"files", "originals"}  # copias de los ficheros ajenos, para devolverlos
    leaks = [p for p in _state(tmp_path).rglob("*") if p.is_file() and not by_design & set(p.parts)
             and FOREIGN_MARK.encode() in p.read_bytes()]
    assert leaks == []
    assert json.loads((home / ".claude" / "settings.json").read_text(encoding="utf-8"))["env"] == {
        "MI_VALOR": FOREIGN_MARK}


# --- nada del usuario se pierde -------------------------------------------------------------------------------------

def _settings(home: Path) -> Path:
    return home / ".claude" / "settings.json"


def _edit_settings(home: Path, fn) -> dict:
    data = json.loads(_settings(home).read_text(encoding="utf-8"))
    fn(data)
    _settings(home).write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data


def _write_foreign_settings(home: Path, text: str = FOREIGN_SETTINGS) -> None:
    _settings(home).parent.mkdir(exist_ok=True)
    _settings(home).write_text(text, encoding="utf-8")


def _copies(root: Path, content: str) -> list[Path]:
    return [p for p in root.rglob("*") if p.is_file() and content.encode("utf-8") in p.read_bytes()]


@pytest.fixture()
def recompiles(monkeypatch):
    """La siguiente corrida compila algo distinto: `recompiles("marca")` la añade al `AGENTS.md` compilado."""
    real = cli._install_compile

    def arm(mark: str) -> None:
        def fake(paths, out_dir):
            manifest = real(paths, out_dir)
            with (out_dir / "AGENTS.md").open("a", encoding="utf-8") as f:
                f.write(f"\n{mark}\n")
            return manifest

        monkeypatch.setattr(cli, "_install_compile", fake)

    return arm


def test_lo_que_el_usuario_anade_a_settings_sobrevive_a_otro_install_y_al_uninstall(toy):
    home = toy
    _write_foreign_settings(home)
    assert cli_main(["install"]) == 0

    def user_edit(d: dict) -> None:
        d["permissions"] = {"allow": ["Bash(git:*)"]}
        d["cleanupPeriodDays"] = 3  # clave que fija el arnés: el siguiente `install` la pisa y escribe el fichero
        d["hooks"]["Custom"][0]["hooks"].append({"type": "command", "command": "mine.exe otro"})

    _edit_settings(home, user_edit)
    assert cli_main(["install"]) == 0
    assert json.loads(_settings(home).read_text(encoding="utf-8"))["cleanupPeriodDays"] != 3
    assert cli_main(["uninstall"]) == 0
    expected = json.loads(FOREIGN_SETTINGS)
    user_edit(expected)
    assert json.loads(_settings(home).read_text(encoding="utf-8")) == expected


def test_uninstall_devuelve_las_claves_del_arnes_que_el_usuario_no_toco(toy):
    """Dos `install` con una edición en medio: lo que seguía con el valor del arnés vuelve al de antes del primero."""
    home = toy
    _write_foreign_settings(home)
    assert cli_main(["install"]) == 0
    _edit_settings(home, lambda d: (d.update(nueva=1), d["hooks"].pop("PreToolUse")))
    assert cli_main(["install"]) == 0  # repone su PreToolUse: escribe el fichero
    assert cli_main(["uninstall"]) == 0
    after = json.loads(_settings(home).read_text(encoding="utf-8"))
    assert after == {"theme": "dark", "cleanupPeriodDays": 7, "nueva": 1,
                     "hooks": {"Custom": json.loads(FOREIGN_SETTINGS)["hooks"]["Custom"]}}


@pytest.mark.parametrize("existia", [False, True])
def test_settings_que_queda_vacio_se_borra_solo_si_no_existia(toy, existia):
    home = toy
    if existia:
        _write_foreign_settings(home, "{}\n")
    assert cli_main(["install"]) == 0
    _edit_settings(home, lambda d: d.update(nueva=1))
    assert cli_main(["install"]) == 0
    _edit_settings(home, lambda d: d.pop("nueva"))
    assert cli_main(["uninstall"]) == 0
    if existia:
        assert json.loads(_settings(home).read_text(encoding="utf-8")) == {}
    else:
        assert not _settings(home).exists() and not (home / ".claude").exists()


def test_entradas_del_arnes_de_un_deploy_previo_no_vuelven_con_uninstall(toy):
    home = toy
    assert cli_main(["install"]) == 0
    deployed = _settings(home).read_text(encoding="utf-8")
    assert cli_main(["uninstall"]) == 0
    _write_foreign_settings(home, deployed)  # un home con los hooks puestos y sin registro de `install`
    _edit_settings(home, lambda d: (d.update(theme="dark"), d["hooks"].pop("PreToolUse")))
    assert cli_main(["install"]) == 0
    assert cli_main(["uninstall"]) == 0
    after = json.loads(_settings(home).read_text(encoding="utf-8"))
    assert "hooks" not in after and "statusLine" not in after and after["theme"] == "dark"


def test_uninstall_devuelve_lo_ultimo_que_install_piso(toy, tmp_path, capsys):
    """O1 → install → uninstall que lo conserva → E2 → install → uninstall: queda E2, y O1 sigue donde se dijo."""
    home = toy
    agents = home / "AGENTS.md"
    agents.write_text("O1 propio\n", encoding="utf-8")
    assert cli_main(["install"]) == 0
    agents.write_text("lo edité\n", encoding="utf-8")
    assert cli_main(["uninstall"]) == 0
    agents.write_text("E2 nuevo\n", encoding="utf-8")
    assert cli_main(["install"]) == 0
    assert agents.read_text(encoding="utf-8") != "E2 nuevo\n"
    capsys.readouterr()
    assert cli_main(["uninstall"]) == 0
    assert agents.read_text(encoding="utf-8") == "E2 nuevo\n"
    [o1] = _copies(_state(tmp_path) / "install", "O1 propio")
    assert str(o1) in capsys.readouterr().out
    assert not _copies(_state(tmp_path) / "install", "E2 nuevo")


def test_lo_editado_entre_dos_install_vuelve_con_uninstall(toy, recompiles):
    home = toy
    agents = home / "AGENTS.md"
    assert cli_main(["install"]) == 0
    edited = agents.read_text(encoding="utf-8") + "\nnota del usuario\n"
    agents.write_text(edited, encoding="utf-8", newline="")
    recompiles("otra política")
    assert cli_main(["install"]) == 0
    assert "nota del usuario" not in agents.read_text(encoding="utf-8")
    assert cli_main(["uninstall"]) == 0
    assert agents.read_bytes() == edited.encode("utf-8")


def test_el_original_no_cambia_si_lo_pisado_era_lo_desplegado(toy, recompiles):
    home = toy
    agents = home / "AGENTS.md"
    agents.write_text("O1 propio\n", encoding="utf-8")
    assert cli_main(["install"]) == 0
    recompiles("otra política")
    assert cli_main(["install"]) == 0
    assert "otra política" in agents.read_text(encoding="utf-8")
    assert cli_main(["uninstall"]) == 0
    assert agents.read_text(encoding="utf-8") == "O1 propio\n"


def test_restore_backup_aparta_lo_editado_despues_y_lo_dice(toy, tmp_path, capsys):
    home = toy
    (home / "AGENTS.md").write_text("O1 propio\n", encoding="utf-8")
    _write_foreign_settings(home)
    before = _files(home)
    assert cli_main(["install"]) == 0
    [bkp] = _install_backups(tmp_path)
    _edit_settings(home, lambda d: d.update(permissions={"allow": ["Bash(npm:*)"]}))
    worker = home / ".claude" / "agents" / "worker-worktree.md"  # lo creó `install`: la vuelta atrás lo borra
    worker.write_text("nota del usuario\n", encoding="utf-8")
    capsys.readouterr()
    assert cli_main(["uninstall", "--restore-backup"]) == 0
    out = capsys.readouterr().out
    assert _files(home) == before
    displaced = _state(tmp_path) / "install" / "displaced" / bkp.name
    assert len(_files(displaced)) == 2  # solo lo editado: lo que seguía como se escribió no se aparta
    for content, dest in (("Bash(npm:*)", _settings(home)), ("nota del usuario", worker)):
        [copy] = _copies(displaced, content)
        [line] = [ln for ln in out.splitlines() if str(copy) in ln]
        assert str(dest) in line


# --- un fallo deja el equipo como estaba ----------------------------------------------------------------------------

def _break_step(monkeypatch, step: str) -> None:
    def boom(*_a, **_k):
        raise RuntimeError("fallo inyectado")

    if step == "config":
        real, calls = inst.resolve_paths, []

        def after_write(code_root=None):  # la última resolución de rutas, con la config ya escrita
            if inst.config_file_path().is_file() and "profile" in inst.config_file_path().read_text(encoding="utf-8"):
                calls.append(1)
                boom()
            return real(code_root)

        monkeypatch.setattr(inst, "resolve_paths", after_write)
    elif step == "compile":
        real_compile, real_write = cli._install_compile, inst.write_atomic
        monkeypatch.setattr(cli, "_install_compile", real_compile)

        def half(path, data, **kw):  # parte de lo compilado ya está copiada cuando falla
            if Path(path).name == "manifest.json" and Path(path).parent.name == "compiled":
                boom()
            return real_write(path, data, **kw)

        monkeypatch.setattr(inst, "write_atomic", half)
    else:
        monkeypatch.setattr(dp, "hook_import_target", lambda _python: (None, "fallo inyectado"))


@pytest.mark.parametrize("con_config", [False, True])
@pytest.mark.parametrize("step", ["config", "compile", "hooks"])
def test_fallo_antes_de_escribir_en_el_home_lo_deja_todo_como_estaba(toy, tmp_path, live_overlay, monkeypatch, capsys,
                                                                     step, con_config):
    home = toy
    if con_config:
        (home / ".harness").mkdir()
        (home / ".harness" / "config.toml").write_bytes(b'# m\xc3\xada\r\n[harness]\r\nextra = "x"\r\n')
    before = _files(home), _dirs(home)
    with monkeypatch.context() as m:
        _break_step(m, step)
        assert cli_main(["install"]) == 1
        err = capsys.readouterr().err
        assert f"install failed at step {step}" in err and "fallo inyectado" in err
        assert "back as they were" in err and "--restore-backup" not in err
    assert (_files(home), _dirs(home)) == before
    assert _files(_compiled(tmp_path, live_overlay)) == {}
    assert not (_state(tmp_path) / "install").exists()
    assert cli_main(["install", "--profile", "projects"]) == 0, capsys.readouterr()


def test_fallo_de_la_puerta_en_una_segunda_corrida_conserva_lo_instalado(toy, tmp_path, live_overlay, monkeypatch,
                                                                          recompiles, capsys):
    home = toy
    assert cli_main(["install", "--profile", "projects"]) == 0
    roots = (home, _compiled(tmp_path, live_overlay), _state(tmp_path) / "install")
    before = [_files(r) for r in roots]
    recompiles("otra política")
    monkeypatch.setattr(dp, "hook_import_target", lambda _python: (None, "fallo inyectado"))
    assert cli_main(["install"]) == 1
    assert "--restore-backup" not in capsys.readouterr().err
    assert [_files(r) for r in roots] == before


@pytest.mark.parametrize("escrito", [True, False], ids=["tras_escribir", "antes_de_escribir"])
def test_ctrl_c_al_escribir_settings_se_deshace_con_restore_backup(toy, monkeypatch, escrito):
    """La entrada del manifiesto va antes que el fichero: si el corte cae justo después de escribirlo, se revierte."""
    home = toy
    _write_foreign_settings(home)
    (home / "AGENTS.md").write_text("O1 propio\n", encoding="utf-8")
    before_files, before_dirs = _files(home), _dirs(home)
    real = inst.write_atomic

    def interrupted(path, data, **kw):
        is_settings = Path(path).name == "settings.json"
        if escrito or not is_settings:
            real(path, data, **kw)
        if is_settings:
            raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(inst, "write_atomic", interrupted)
        with pytest.raises(KeyboardInterrupt):
            cli_main(["install"])
    assert (b"_hook_entry" in _settings(home).read_bytes()) is escrito
    assert cli_main(["uninstall", "--restore-backup"]) == 0
    assert (_files(home), _dirs(home)) == (before_files, before_dirs)


def test_todo_lo_que_install_escribe_en_el_home_es_atomico(toy, monkeypatch):
    home = toy
    replaced: set[str] = set()
    real_replace = os.replace

    def spy(src, dst):
        replaced.add(os.path.normcase(str(dst)))
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", spy)
    assert cli_main(["install"]) == 0
    written = {os.path.normcase(str(home / rel)) for rel in _files(home)}
    assert len(written) > 4 and written <= replaced


def test_restaurar_una_corrida_que_no_es_la_primera_deja_el_perfil_y_lo_compilado_de_la_anterior(
        toy, tmp_path, live_overlay, recompiles):
    home = toy
    compiled = _compiled(tmp_path, live_overlay)
    (home / "AGENTS.md").write_text("O1 propio\n", encoding="utf-8")
    start = _files(home), _dirs(home)
    assert cli_main(["install", "--profile", "projects"]) == 0
    roots = (home, compiled, _state(tmp_path) / "install")
    first = [_files(r) for r in roots]
    recompiles("otra política")
    assert cli_main(["install"]) == 0
    manifests = [json.loads((b / "manifest.json").read_text(encoding="utf-8")) for b in _install_backups(tmp_path)]
    assert [(m["profile"], m["profile_before"]) for m in manifests] == [("projects", None), ("projects", "projects")]
    assert [_files(r) for r in roots] != first
    assert cli_main(["uninstall", "--restore-backup"]) == 0
    assert [_files(r) for r in roots] == first
    assert 'profile = "projects"' in _config(home)
    assert cli_main(["uninstall", "--restore-backup"]) == 0  # y la primera, hasta el home de antes
    assert (_files(home), _dirs(home)) == start
    assert _files(compiled) == {} and not (_state(tmp_path) / "install").exists()


def test_restore_backup_tras_uninstall_sale_2_y_no_toca_el_home(toy, tmp_path, live_overlay, capsys):
    """Dos corridas y `uninstall`: restaurar la segunda devolvería los hooks de la primera, ya sin política compilada."""
    home = toy
    _write_foreign_settings(home)
    assert cli_main(["install"]) == 0
    _edit_settings(home, lambda d: d["hooks"].pop("PreToolUse"))
    assert cli_main(["install"]) == 0
    assert cli_main(["uninstall"]) == 0
    backups = _install_backups(tmp_path)
    assert len(backups) == 2  # se conservan, cerrados
    for b in backups:
        manifest = json.loads((b / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["closed_by"] == "uninstall" and manifest["closed_at"]
    roots = (home, _state(tmp_path), _compiled(tmp_path, live_overlay))
    before = _mtimes(*roots)
    capsys.readouterr()
    assert cli_main(["uninstall", "--restore-backup"]) == 2
    err = capsys.readouterr().err
    assert "the last install was already uninstalled; nothing to restore" in err and str(backups[0].parent) in err
    assert _mtimes(*roots) == before


def test_un_install_nuevo_tras_uninstall_se_restaura_sin_llegar_a_los_respaldos_cerrados(toy, tmp_path, capsys):
    home = toy
    _write_foreign_settings(home)
    assert cli_main(["install"]) == 0
    assert cli_main(["uninstall"]) == 0
    before = _files(home), _dirs(home)
    assert cli_main(["install"]) == 0
    assert cli_main(["uninstall", "--restore-backup"]) == 0
    assert (_files(home), _dirs(home)) == before
    capsys.readouterr()
    assert cli_main(["uninstall", "--restore-backup"]) == 2  # el que queda es de antes de aquel `uninstall`
    assert "already uninstalled" in capsys.readouterr().err
    assert (_files(home), _dirs(home)) == before


def test_restaurar_sobre_hooks_de_un_deploy_sin_politica_lo_dice(toy, capsys):
    home = toy
    assert cli_main(["install"]) == 0
    deployed = _settings(home).read_text(encoding="utf-8")
    assert cli_main(["uninstall"]) == 0
    _write_foreign_settings(home, deployed)  # hooks puestos y nada compilado, ya antes de instalar
    before = _files(home), _dirs(home)
    assert cli_main(["install"]) == 0
    capsys.readouterr()
    assert cli_main(["uninstall", "--restore-backup"]) == 0
    assert "no compiled policy" in capsys.readouterr().out
    assert (_files(home), _dirs(home)) == before


def test_restaurar_devuelve_al_registro_el_original_anterior(toy, tmp_path, recompiles):
    """Tras volver a la corrida 1, `uninstall` devuelve lo de antes de la corrida 1, no lo que pisó la 2."""
    home = toy
    agents = home / "AGENTS.md"
    agents.write_text("O1 propio\n", encoding="utf-8")
    _write_foreign_settings(home)
    assert cli_main(["install"]) == 0
    deployed, deployed_settings = agents.read_bytes(), _settings(home).read_bytes()
    agents.write_text("E2 nuevo\n", encoding="utf-8")
    _edit_settings(home, lambda d: d.update(cleanupPeriodDays=3))
    recompiles("otra política")
    assert cli_main(["install"]) == 0
    assert cli_main(["uninstall", "--restore-backup"]) == 0
    assert agents.read_text(encoding="utf-8") == "E2 nuevo\n"
    assert json.loads(_settings(home).read_text(encoding="utf-8"))["cleanupPeriodDays"] == 3
    agents.write_bytes(deployed)
    _settings(home).write_bytes(deployed_settings)
    assert cli_main(["uninstall"]) == 0
    assert agents.read_text(encoding="utf-8") == "O1 propio\n"
    assert json.loads(_settings(home).read_text(encoding="utf-8")) == json.loads(FOREIGN_SETTINGS)


def test_settings_borrado_por_el_usuario_uninstall_dice_donde_esta_su_original(toy, tmp_path, capsys):
    home = toy
    _write_foreign_settings(home)
    assert cli_main(["install"]) == 0
    _settings(home).unlink()
    capsys.readouterr()
    assert cli_main(["uninstall"]) == 0
    [original] = _copies(_state(tmp_path) / "install", "mine.exe custom")
    assert any(str(original) in ln and str(_settings(home)) in ln for ln in capsys.readouterr().out.splitlines())
    assert not _settings(home).exists()
    # Otra vuelta sobre ese registro: el `settings.json` nuevo es solo del arnés y el original sigue a salvo.
    assert cli_main(["install"]) == 0
    assert cli_main(["uninstall"]) == 0
    assert str(original) in capsys.readouterr().out and original.is_file()
    assert not _settings(home).exists()


# --- skills retiradas: un original más ------------------------------------------------------------------------------

OLD_SKILL = {"SKILL.md": "---\r\nname: vieja\r\n---\r\nmía\r\n".encode("utf-8"), "refs/datos.bin": bytes(range(256))}


def _put_skill(home: Path, files: dict[str, bytes] = OLD_SKILL, name: str = "vieja") -> Path:
    root = home / ".claude" / "skills" / name
    for rel, data in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)
    return root


@pytest.fixture()
def retires(monkeypatch):
    """`retires("vieja")`: el plan de skills retira esa carpeta (hoy solo lo declara la capa)."""
    real = inst._skill_plan

    def arm(*names: str, without: str = "") -> None:
        def fake(paths):
            plan = real(paths)
            return dataclasses.replace(plan, retire=tuple(names), names=[n for n in plan.names if n != without])

        monkeypatch.setattr(inst, "_skill_plan", fake)

    return arm


def test_una_skill_retirada_sobrevive_a_la_retencion_y_uninstall_la_devuelve(toy, tmp_path, recompiles, retires):
    home = toy
    skill = _put_skill(home)
    before = _files(home), _dirs(home)
    retires("vieja")
    for i in range(12):
        recompiles(f"política {i}")
        assert cli_main(["install"]) == 0
        assert not skill.exists()
    assert len(_install_backups(tmp_path)) == 10  # la corrida que la retiró ya no tiene respaldo
    assert _files(_state(tmp_path) / "install" / "retired" / "vieja") == OLD_SKILL
    assert cli_main(["uninstall"]) == 0
    assert (_files(home), _dirs(home)) == before
    assert not (_state(tmp_path) / "install").exists()


def test_uninstall_no_pisa_la_skill_que_el_usuario_puso_en_lugar_de_la_retirada(toy, tmp_path, retires, capsys):
    home = toy
    skill = _put_skill(home)
    retires("vieja")
    assert cli_main(["install"]) == 0
    _put_skill(home, {"SKILL.md": b"otra\n"})
    capsys.readouterr()
    assert cli_main(["uninstall"]) == 0
    retired = _state(tmp_path) / "install" / "retired" / "vieja"
    assert any(str(skill) in ln and str(retired) in ln for ln in capsys.readouterr().out.splitlines())
    assert _files(skill) == {"SKILL.md": b"otra\n"} and _files(retired) == OLD_SKILL
    (skill / "SKILL.md").unlink()
    skill.rmdir()
    assert cli_main(["uninstall"]) == 0  # sigue anotada: cuando el sitio queda libre, vuelve
    assert _files(skill) == OLD_SKILL and not (_state(tmp_path) / "install").exists()


def test_dos_retiradas_del_mismo_nombre_vuelve_la_ultima_y_la_otra_se_dice(toy, tmp_path, retires, capsys):
    home = toy
    _put_skill(home)
    retires("vieja")
    assert cli_main(["install"]) == 0
    skill = _put_skill(home, {"SKILL.md": b"segunda\n"})
    assert cli_main(["install"]) == 0
    capsys.readouterr()
    assert cli_main(["uninstall"]) == 0
    assert _files(skill) == {"SKILL.md": b"segunda\n"}
    first = _state(tmp_path) / "install" / "retired" / "vieja"
    assert _files(first) == OLD_SKILL and str(first) in capsys.readouterr().out


def test_restore_backup_devuelve_la_skill_retirada_y_limpia_el_registro(toy, tmp_path, retires):
    home = toy
    _put_skill(home)
    before = _files(home), _dirs(home)
    retires("vieja")
    assert cli_main(["install"]) == 0
    assert cli_main(["uninstall", "--restore-backup"]) == 0
    assert (_files(home), _dirs(home)) == before
    assert not (_state(tmp_path) / "install").exists()


def test_retirar_una_skill_que_puso_el_arnes_no_la_deja_en_el_home_tras_uninstall(toy, retires):
    home = toy
    before = _files(home), _dirs(home)
    assert cli_main(["install"]) == 0
    name = sorted(p.name for p in (home / ".claude" / "skills").iterdir())[0]
    retires(name, without=name)
    assert cli_main(["install"]) == 0
    assert not (home / ".claude" / "skills" / name).exists()
    assert cli_main(["uninstall"]) == 0
    assert (_files(home), _dirs(home)) == before


def _other_volume(monkeypatch) -> None:
    """`retired/` está en otro disco: `os.rename` entre él y el home falla como lo hace el sistema."""
    real = os.rename

    def rename(src, dst):
        if ("retired" in Path(src).parts) != ("retired" in Path(dst).parts):
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return real(src, dst)

    monkeypatch.setattr(os, "rename", rename)


def test_retirar_entre_volumenes_copia_y_vuelve_igual(toy, tmp_path, retires, monkeypatch):
    home = toy
    _put_skill(home)
    before = _files(home), _dirs(home)
    retires("vieja")
    _other_volume(monkeypatch)
    assert cli_main(["install"]) == 0
    assert _files(_state(tmp_path) / "install" / "retired" / "vieja") == OLD_SKILL
    assert cli_main(["uninstall"]) == 0
    assert (_files(home), _dirs(home)) == before


def test_retirar_entre_volumenes_comprueba_la_copia_antes_de_borrar(toy, retires, monkeypatch, capsys):
    home = toy
    skill = _put_skill(home)
    retires("vieja")
    _other_volume(monkeypatch)
    real = inst.shutil.copytree

    def half(src, dst, *a, **kw):
        real(src, dst, *a, **kw)
        if (Path(dst) / "refs").is_dir():  # `copytree` se llama a sí misma con cada subcarpeta
            (Path(dst) / "refs" / "datos.bin").write_bytes(b"a medias")

    monkeypatch.setattr(inst.shutil, "copytree", half)
    assert cli_main(["install"]) == 1
    err = capsys.readouterr().err
    assert "install failed at step skills" in err and "does not match" in err
    assert _files(skill) == OLD_SKILL


def _stuck(monkeypatch, root: Path) -> list[Path]:
    """Borrar `root` quita `SKILL.md` y se para ahí: otro programa tiene abierto lo demás."""
    real, hits = inst.shutil.rmtree, []

    def rmtree(path, *a, **kw):
        if Path(path) != root:
            return real(path, *a, **kw)
        (root / "SKILL.md").unlink(missing_ok=True)
        hits.append(root)
        raise PermissionError(errno.EACCES, "in use", str(root / "refs" / "datos.bin"))

    monkeypatch.setattr(inst.shutil, "rmtree", rmtree)
    return hits


@pytest.mark.parametrize("args", [["uninstall", "--restore-backup"], ["uninstall"]], ids=" ".join)
def test_si_retirar_entre_volumenes_deja_un_resto_se_dice_y_se_puede_terminar(toy, tmp_path, retires, monkeypatch,
                                                                              capsys, args):
    home = toy
    skill = _put_skill(home)
    before = _files(home)
    retires("vieja")
    _other_volume(monkeypatch)
    with monkeypatch.context() as m:
        hits = _stuck(m, skill)
        assert cli_main(["install"]) == 1 and hits
    copy = _state(tmp_path) / "install" / "retired" / "vieja"
    assert _files(copy) == OLD_SKILL and _files(skill) and _files(skill) != OLD_SKILL
    for _ in range(2):  # repetirlo sin quitar el resto dice lo mismo
        capsys.readouterr()
        assert cli_main(args) == 1
        assert any("leftover" in ln and str(skill) in ln and str(copy) in ln for ln in capsys.readouterr().err.splitlines())
        assert _files(copy) == OLD_SKILL
    skill.rename(tmp_path / "apartado")
    assert cli_main(args) == 0, capsys.readouterr()
    assert _files(home) == before and not copy.exists()


def test_si_devolver_entre_volumenes_deja_un_resto_en_retired_la_siguiente_termina(toy, tmp_path, retires, monkeypatch):
    home = toy
    _put_skill(home)
    before = _files(home)
    retires("vieja")
    _other_volume(monkeypatch)
    assert cli_main(["install"]) == 0
    copy = _state(tmp_path) / "install" / "retired" / "vieja"
    with monkeypatch.context() as m:
        hits = _stuck(m, copy)
        assert cli_main(["uninstall"]) == 1 and hits
    assert _files(home) == before and _files(copy)
    assert cli_main(["uninstall"]) == 0
    assert _files(home) == before and not copy.parent.exists()


# --- enlaces simbólicos y permisos ----------------------------------------------------------------------------------

def _symlink(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target)
    except OSError as exc:
        pytest.skip(f"este sistema no deja crear enlaces sin privilegio: {exc}")


@pytest.mark.parametrize("existia", [True, False], ids=["apunta_a_un_fichero", "colgante"])
def test_install_y_uninstall_conservan_un_enlace_del_usuario(toy, tmp_path, existia):
    home = toy
    target = tmp_path / "dotfiles" / "AGENTS.md"
    target.parent.mkdir()
    if existia:
        target.write_text("O1 propio\n", encoding="utf-8")
    _symlink(home / "AGENTS.md", target)
    for args in (["uninstall"], ["uninstall", "--restore-backup"]):
        assert cli_main(["install"]) == 0
        assert (home / "AGENTS.md").is_symlink() and "O1 propio" not in target.read_text(encoding="utf-8")
        assert cli_main(args) == 0
        assert (home / "AGENTS.md").is_symlink()
        assert target.read_text(encoding="utf-8") == "O1 propio\n" if existia else not target.exists()


@pytest.mark.skipif(os.name == "nt", reason="permisos POSIX: en Windows manda la ACL de la carpeta")
def test_lo_escrito_hereda_el_modo_y_las_copias_nacen_en_0600(toy, tmp_path, retires):
    home = toy

    def mode(p: Path) -> int:
        return p.stat().st_mode & 0o777

    _write_foreign_settings(home)
    _settings(home).chmod(0o600)
    (home / "AGENTS.md").write_text("O1 propio\n", encoding="utf-8")
    (home / "AGENTS.md").chmod(0o640)
    skill = _put_skill(home)
    (skill / "SKILL.md").chmod(0o755)
    retires("vieja")
    assert cli_main(["install"]) == 0
    assert mode(_settings(home)) == 0o600 and mode(home / "AGENTS.md") == 0o640
    record = _state(tmp_path) / "install"
    assert mode(record / "retired") == 0o700  # la skill conserva sus modos para volver igual; la carpeta la cierra
    (home / "AGENTS.md").write_text("editado\n", encoding="utf-8")
    assert cli_main(["uninstall", "--restore-backup"]) == 0
    copies = [p for base in (_state(tmp_path) / "deploy_backups").iterdir() for p in (base / "files").iterdir()]
    displaced = [p for p in (record / "displaced").rglob("*") if p.is_file()]
    assert len(copies) >= 2 and len(displaced) == 1
    assert {mode(p) for p in copies + displaced} == {0o600}
    assert mode(_settings(home)) == 0o600 and mode(home / "AGENTS.md") == 0o640 and mode(skill / "SKILL.md") == 0o755
    assert cli_main(["install"]) == 0
    assert {mode(p) for p in (record / "originals").iterdir()} == {0o600}
    _settings(home).unlink()  # sin destino del que heredar, lo restaurado no se abre a otros
    assert cli_main(["uninstall", "--restore-backup"]) == 0
    assert mode(_settings(home)) == 0o600


# --- el registro dañado ---------------------------------------------------------------------------------------------

def _drop(*path: str):
    def fn(raw: bytes) -> bytes:
        data = json.loads(raw)
        node = data
        for key in path[:-1]:
            node = next(iter(node.values())) if key == "*" else node[key]
        del node[path[-1]]
        return json.dumps(data).encode("utf-8")

    return fn


def _put(value, *path: str):
    def fn(raw: bytes) -> bytes:
        data = json.loads(raw)
        node = data
        for key in path[:-1]:
            node = next(iter(node.values())) if key == "*" else node[key]
        node[path[-1]] = value
        return json.dumps(data).encode("utf-8")

    return fn


DAMAGE = {
    "vacio": lambda _raw: b"",
    "a_medias": lambda raw: raw[: len(raw) // 2],
    "no_es_objeto": lambda _raw: b"[]",
    "sin_files": _drop("files"),
    "sin_retired": _drop("retired"),
    "entrada_sin_sha": _drop("files", "*", "sha256"),
    "entrada_sin_original": _drop("files", "*", "original"),
    "no_utf8": lambda raw: raw + b"\xff\xfe",
    "retired_no_es_lista": _put(5, "retired"),
    "superseded_no_es_lista": _put(5, "files", "*", "superseded"),
}


@pytest.mark.parametrize("kind", sorted(DAMAGE))
def test_registro_danado_sale_2_sin_tocar_nada_y_lista_lo_guardado(toy, tmp_path, live_overlay, retires, capsys, kind):
    home = toy
    (home / "AGENTS.md").write_text("O1 propio\n", encoding="utf-8")
    skill = _put_skill(home)
    retires("vieja")
    assert cli_main(["install"]) == 0
    record = _state(tmp_path) / "install"
    (record / "state.json").write_bytes(DAMAGE[kind]((record / "state.json").read_bytes()))
    [o1] = _copies(record / "originals", "O1 propio")
    roots = (home, _state(tmp_path), _compiled(tmp_path, live_overlay))
    before = _mtimes(*roots)
    for args in (["install"], ["uninstall"], ["uninstall", "--restore-backup"]):
        capsys.readouterr()
        assert cli_main(args) == 2, args
        err = capsys.readouterr().err
        assert "damaged" in err and str(record / "state.json") in err
        lines = err.splitlines()
        assert any(str(o1) in ln and str(home / "AGENTS.md") in ln for ln in lines)
        assert any(str(record / "retired" / "vieja") in ln and str(skill) in ln for ln in lines)
        assert _mtimes(*roots) == before


# --- concurrencia ---------------------------------------------------------------------------------------------------

def test_lo_que_cambia_en_settings_mientras_install_corre_no_se_pierde(toy, monkeypatch):
    """El usuario (o Claude Code) escribe `settings.json` después de las puertas y otra vez justo antes del `replace`."""
    home = toy
    _write_foreign_settings(home)
    real_step, real_write, done = inst._adapters_step, inst.write_atomic, []

    def step(*a, **k):
        real_step(*a, **k)
        _edit_settings(home, lambda d: d.update(tras_las_puertas=1))

    def write(path, data, **kw):
        real_write(path, data, **kw)
        if "originals" in Path(path).parts and Path(path).name.endswith("settings.json") and not done:
            done.append(1)
            _edit_settings(home, lambda d: d.update(a_ultima_hora=1))

    monkeypatch.setattr(inst, "_adapters_step", step)
    monkeypatch.setattr(inst, "write_atomic", write)
    assert cli_main(["install"]) == 0
    live = json.loads(_settings(home).read_text(encoding="utf-8"))
    assert done and live["tras_las_puertas"] == 1 and live["a_ultima_hora"] == 1
    assert any(is_harness_command(c) for c in _commands(live))
    assert cli_main(["uninstall"]) == 0
    assert json.loads(_settings(home).read_text(encoding="utf-8")) == {
        **json.loads(FOREIGN_SETTINGS), "tras_las_puertas": 1, "a_ultima_hora": 1}


ALL_COMMANDS = (["install"], ["uninstall"], ["uninstall", "--restore-backup"])


@pytest.mark.parametrize("content", ["vivo", ""], ids=["pid_vivo", "recien_creado_sin_pid"])
def test_con_el_cerrojo_ocupado_sale_2_sin_tocar_nada(toy, tmp_path, capsys, content):
    home = toy
    assert cli_main(["install"]) == 0
    lock = _state(tmp_path) / "install" / "lock"
    with subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE) as other:
        lock.write_text(str(other.pid) if content else "", encoding="utf-8")
        before = _mtimes(home, _state(tmp_path))
        for args in ALL_COMMANDS:
            capsys.readouterr()
            assert cli_main(args) == 2, args
            err = capsys.readouterr().err
            assert "another harness install or uninstall is running" in err and str(lock) in err
            assert (str(other.pid) in err) is bool(content)
        assert _mtimes(home, _state(tmp_path)) == before
        other.stdin.close()


def test_el_cerrojo_de_un_proceso_muerto_se_toma_y_siempre_se_suelta(toy, tmp_path, monkeypatch, capsys):
    home = toy
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    lock = _state(tmp_path) / "install" / "lock"
    lock.parent.mkdir(parents=True)
    lock.write_text(str(dead.pid), encoding="utf-8")
    seen: list[str] = []
    real = cli._install_compile
    monkeypatch.setattr(cli, "_install_compile",
                        lambda *a: (seen.append(lock.read_text(encoding="utf-8")), real(*a))[1])
    assert cli_main(["install"]) == 0, capsys.readouterr()
    assert seen == [str(os.getpid())] and not lock.exists()

    def interrupted(*_a):
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(cli, "_install_compile", interrupted)
        with pytest.raises(KeyboardInterrupt):
            cli_main(["install"])
    assert not lock.exists()
    assert cli_main(["uninstall"]) == 0 and not lock.parent.exists()


def _dead_pid() -> int:
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    return dead.pid


def test_si_el_cerrojo_de_un_muerto_no_se_deja_borrar_sale_2(toy, tmp_path, monkeypatch, capsys):
    home = toy
    lock = _state(tmp_path) / "install" / "lock"
    lock.parent.mkdir(parents=True)
    lock.write_text(str(pid := _dead_pid()), encoding="utf-8")
    real, waits = Path.unlink, []

    def unlink(self, *a, **kw):
        if self == lock:
            raise PermissionError(errno.EACCES, "in use", str(self))
        return real(self, *a, **kw)

    def sleep(_seconds):
        waits.append(1)
        assert len(waits) < 1000, "da vueltas sin fin sobre el cerrojo"

    monkeypatch.setattr(Path, "unlink", unlink)
    monkeypatch.setattr(inst.time, "sleep", sleep)
    for args in ALL_COMMANDS:
        waits.clear()
        capsys.readouterr()
        assert cli_main(args) == 2, args
        err = capsys.readouterr().err
        assert str(lock) in err and str(pid) in err
    assert _files(home) == {} and [f.name for f in lock.parent.iterdir()] == ["lock"]


HOLDS_TAKEOVER = (
    "import sys; from pathlib import Path; from harness.tools import install as I\n"
    "with I._takeover(Path(sys.argv[1])) as ours:\n"
    "    print(ours, flush=True); sys.stdin.read()\n"
)


def test_un_relevo_huerfano_no_bloquea_y_uno_vivo_si(toy, tmp_path, capsys):
    """`lock.takeover` es el turno para quitar el cerrojo de un muerto. Su fichero queda si la corrida se corta ahí."""
    home = toy
    lock = _state(tmp_path) / "install" / "lock"
    takeover = lock.with_name("lock.takeover")
    lock.parent.mkdir(parents=True)
    dead = str(_dead_pid())
    lock.write_text(dead, encoding="utf-8")
    with subprocess.Popen([sys.executable, "-X", "utf8", "-c", HOLDS_TAKEOVER, str(takeover)], cwd=REPO,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as other:
        assert other.stdout.readline().strip() == "True"
        assert cli_main(["install"]) == 2
        assert "another harness install or uninstall is running" in capsys.readouterr().err
        assert lock.read_text(encoding="utf-8") == dead and _files(home) == {}
        other.kill()
        other.wait()
    assert takeover.is_file()
    assert cli_main(["install"]) == 0, capsys.readouterr()
    assert not lock.exists() and not takeover.exists()


def test_quitar_el_cerrojo_de_un_muerto_no_se_lleva_el_que_otra_corrida_acaba_de_crear(toy, tmp_path, monkeypatch):
    """Con el turno en la mano el cerrojo ya no está, y otra corrida crea el suyo justo después de mirarlo."""
    lock = _state(tmp_path) / "install" / "lock"
    lock.parent.mkdir(parents=True)
    lock.write_text(str(_dead_pid()), encoding="utf-8")
    real, looks = inst._lock_owner, []
    with subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE) as other:

        def owner(path):
            looks.append(path)
            if len(looks) != 2:
                return real(path)
            lock.unlink()
            found = real(path)
            lock.write_text(str(other.pid), encoding="utf-8")
            return found

        monkeypatch.setattr(inst, "_lock_owner", owner)
        assert cli_main(["install"]) == 2
        assert len(looks) == 3 and lock.read_text(encoding="utf-8") == str(other.pid)
        other.stdin.close()


# --- el respaldo y su manifiesto ------------------------------------------------------------------------------------

def test_el_manifiesto_es_lo_primero_que_se_escribe_en_el_respaldo(toy, recompiles, monkeypatch):
    assert cli_main(["install"]) == 0
    recompiles("otra política")  # la segunda corrida guarda también lo compilado que reemplaza
    real, writes = inst.write_atomic, []

    def spy(path, data, **kw):
        if "deploy_backups" in Path(path).parts:
            writes.append(Path(path).name)
        return real(path, data, **kw)

    monkeypatch.setattr(inst, "write_atomic", spy)
    assert cli_main(["install"]) == 0
    assert writes[0] == "manifest.json" and len(writes) > 2


@pytest.mark.parametrize("fails", ["manifest.json", "AGENTS.md"])
def test_si_el_respaldo_no_se_puede_crear_se_deshace_solo_y_no_recomienda_restaurar(toy, tmp_path, live_overlay,
                                                                                    recompiles, monkeypatch, capsys,
                                                                                    fails):
    home = toy
    assert cli_main(["install"]) == 0
    recompiles("otra política")
    roots = (home, _state(tmp_path), _compiled(tmp_path, live_overlay))
    before = [_files(r) for r in roots]
    real = inst.write_atomic

    def full_disk(path, data, **kw):
        if "deploy_backups" in Path(path).parts and Path(path).name.endswith(fails):
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(path, data, **kw)

    monkeypatch.setattr(inst, "write_atomic", full_disk)
    capsys.readouterr()
    assert cli_main(["install"]) == 1
    err = capsys.readouterr().err
    assert "No space left" in err and "--restore-backup" not in err and "back as they were" in err
    assert [_files(r) for r in roots] == before


def test_restore_backup_se_niega_si_el_respaldo_mas_reciente_no_tiene_manifiesto(toy, tmp_path, capsys):
    home = toy
    assert cli_main(["install"]) == 0
    broken = _state(tmp_path) / "deploy_backups" / "29990101T000000Z"
    broken.mkdir()
    (broken.parent / "skills-29990101T000000Z").mkdir()  # las de `deploy` nunca llevan: no cuentan
    before = _mtimes(home, _state(tmp_path))
    capsys.readouterr()
    assert cli_main(["uninstall", "--restore-backup"]) == 2
    err = capsys.readouterr().err
    assert str(broken) in err and "manifest" in err and "skills-" not in err
    assert _mtimes(home, _state(tmp_path)) == before
    broken.rmdir()
    assert cli_main(["uninstall", "--restore-backup"]) == 0


# --- errores de E/S, avisos y originales desaparecidos --------------------------------------------------------------

def _locked(monkeypatch, *dests: Path) -> None:
    """Ni escribir ni borrar `dests`: otro programa los tiene abiertos."""
    blocked = {os.path.normcase(str(d)) for d in dests}

    def guard(real):
        def fn(path, *a, **k):
            if os.path.normcase(str(path)) in blocked:
                raise PermissionError(errno.EACCES, "in use", str(path))
            return real(path, *a, **k)

        return fn

    for name in ("write_atomic", "remove_file"):
        wrapped = guard(getattr(dp, name))
        for mod in (dp, inst):
            monkeypatch.setattr(mod, name, wrapped)


@pytest.mark.parametrize("args", ALL_COMMANDS[1:], ids=" ".join)
def test_un_fichero_que_no_se_puede_tocar_no_corta_el_resto(toy, tmp_path, live_overlay, monkeypatch, capsys, args):
    home = toy
    agents, worker = home / "AGENTS.md", home / ".claude" / "agents" / "worker-worktree.md"
    agents.write_text("O1 propio\n", encoding="utf-8")
    _write_foreign_settings(home)
    before = _files(home), _dirs(home)
    assert cli_main(["install"]) == 0
    deployed = agents.read_bytes(), worker.read_bytes()
    capsys.readouterr()
    with monkeypatch.context() as m:
        _locked(m, agents, worker)
        assert cli_main(args) == 1
    captured = capsys.readouterr()
    assert str(agents) in captured.err and str(worker) in captured.err and "in use" in captured.err
    assert "uninstalled" not in captured.out.splitlines()
    assert (agents.read_bytes(), worker.read_bytes()) == deployed
    assert json.loads(_settings(home).read_text(encoding="utf-8")) == json.loads(FOREIGN_SETTINGS)
    assert sorted(_files(home)) == sorted({*before[0], ".claude/agents/worker-worktree.md"})
    assert cli_main(args) == 0  # ya libres, la misma orden termina
    after = _files(home)
    assert json.loads(after.pop(".claude/settings.json")) == json.loads(before[0].pop(".claude/settings.json"))
    assert (after, _dirs(home)) == before
    assert _files(_compiled(tmp_path, live_overlay)) == {} and not (_state(tmp_path) / "install").exists()


@pytest.mark.parametrize("args", ALL_COMMANDS[1:], ids=" ".join)
def test_si_los_hooks_no_se_pueden_quitar_la_politica_compilada_se_queda(toy, tmp_path, live_overlay, monkeypatch,
                                                                         capsys, args):
    home = toy
    assert cli_main(["install", "--profile", "projects"]) == 0
    compiled = _files(_compiled(tmp_path, live_overlay))
    with monkeypatch.context() as m:
        _locked(m, _settings(home))
        assert cli_main(args) == 1
    assert str(_settings(home)) in capsys.readouterr().err
    assert _files(_compiled(tmp_path, live_overlay)) == compiled and 'profile = "projects"' in _config(home)
    assert cli_main(args) == 0
    assert _files(home) == {} and _files(_compiled(tmp_path, live_overlay)) == {}


def test_install_dice_que_piso_un_fichero_ajeno_y_donde_esta_el_original(toy, tmp_path, capsys):
    home = toy
    (home / "AGENTS.md").write_text("O1 propio\n", encoding="utf-8")
    assert cli_main(["install"]) == 0
    out = capsys.readouterr().out
    [o1] = _copies(_state(tmp_path) / "install" / "originals", "O1 propio")
    assert f"replaced existing {home / 'AGENTS.md'}; original kept in {o1}" in out
    assert out.count("replaced existing") == 1  # lo que no existía no se anuncia


def test_si_falta_el_original_uninstall_deja_el_destino_y_lo_dice(toy, tmp_path, capsys):
    home = toy
    (home / "AGENTS.md").write_text("O1 propio\n", encoding="utf-8")
    assert cli_main(["install"]) == 0
    deployed = (home / "AGENTS.md").read_bytes()
    [o1] = _copies(_state(tmp_path) / "install" / "originals", "O1 propio")
    o1.unlink()
    capsys.readouterr()
    assert cli_main(["uninstall"]) == 0
    assert (home / "AGENTS.md").read_bytes() == deployed
    assert any(str(home / "AGENTS.md") in ln and str(o1) in ln and "missing" in ln
               for ln in capsys.readouterr().out.splitlines())


@pytest.mark.parametrize("how", ["falta", "ilegible"])
def test_si_falta_el_original_de_settings_uninstall_avisa_y_no_quita_claves_dudosas(toy, tmp_path, capsys, how):
    """`cleanupPeriodDays` tiene el valor del arnés, pero la persona tenía el suyo y ya no se sabe cuál: se queda."""
    home = toy
    mine = {"type": "command", "command": "mine.exe barra"}
    _write_foreign_settings(home, json.dumps({**json.loads(FOREIGN_SETTINGS), "statusLine": mine}))
    assert cli_main(["install"]) == 0
    days = json.loads(_settings(home).read_text(encoding="utf-8"))["cleanupPeriodDays"]
    assert days != 7
    [original] = [p for p in _copies(_state(tmp_path) / "install" / "originals", "mine.exe barra")]
    if how == "falta":
        original.unlink()
    else:
        original.write_bytes(b"{")
    capsys.readouterr()
    assert cli_main(["uninstall"]) == 0
    assert any(str(_settings(home)) in ln and str(original) in ln and "cleanupPeriodDays" in ln
               for ln in capsys.readouterr().out.splitlines())
    for _ in range(2):  # tampoco las quita otro `uninstall`, ya sin registro
        left = json.loads(_settings(home).read_text(encoding="utf-8"))
        assert left == {**json.loads(FOREIGN_SETTINGS), "cleanupPeriodDays": days}
        assert cli_main(["uninstall"]) == 0


def test_una_clave_del_usuario_con_el_mismo_valor_que_la_del_arnes_sobrevive(toy):
    home = toy
    assert cli_main(["install"]) == 0
    days = json.loads(_settings(home).read_text(encoding="utf-8"))["cleanupPeriodDays"]
    assert cli_main(["uninstall"]) == 0
    _write_foreign_settings(home, json.dumps({"cleanupPeriodDays": days}))
    assert cli_main(["install"]) == 0
    for _ in range(2):
        assert cli_main(["uninstall"]) == 0
        assert json.loads(_settings(home).read_text(encoding="utf-8")) == {"cleanupPeriodDays": days}
