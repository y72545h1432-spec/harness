"""La suite no depende de lo instalado en la máquina: cada prueba corre con `HARNESS_OWNER_VETOS` apuntando a un buzón que
no existe (N5: sin los vetos vivos del dueño), también los subprocesos que copian el entorno. Las pruebas que lo
necesitan lo ponen a mano. Lo mismo con el tablero (`TABLERO_DIR`, `TABLERO_CIERRES`, `TABLERO_ARCHIVO`)."""
from __future__ import annotations

from pathlib import Path

import pytest

_SLOW_LIST = Path(__file__).with_name("slow_tests.txt")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Marca `slow` a las pruebas de `slow_tests.txt` (>= 1 s en serie). Día a día: `pytest -m "not slow" -n 4`;
    cierre de lote: la suite entera. Regenerar la lista: `tests/slow_tests.py`."""
    if not _SLOW_LIST.is_file():
        return
    slow = {ln.strip() for ln in _SLOW_LIST.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")}
    for item in items:
        if item.nodeid in slow:
            item.add_marker(pytest.mark.slow)


@pytest.fixture(scope="session")
def _foto_ajena(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Carpeta con la foto de contrato del tablero, cuyos repos (`d:\\work\\...`) no casan con ninguna carpeta
    de prueba: con una capa que tenga `[board]`, el brief de SessionStart sale vacío y nunca regenera la foto."""
    d = tmp_path_factory.mktemp("tablero_foto_ajena")
    (d / "foto.json").write_bytes((Path(__file__).parent / "fixtures" / "foto_v1.json").read_bytes())
    return d


@pytest.fixture(autouse=True)
def _sin_estado_de_la_maquina(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, _foto_ajena: Path) -> None:
    monkeypatch.setenv("HARNESS_OWNER_VETOS", str(tmp_path / "buzon_inexistente" / "vetos.json"))
    monkeypatch.delenv("CLAUDE_CODE_ENTRYPOINT", raising=False)  # la suite corrida desde `claude -p` no apaga la continuidad
    monkeypatch.setenv("HARNESS_PLUGIN_CACHE_DIR", str(tmp_path / "plugin_cache_inexistente"))  # el doctor no mide la caché real en las pruebas
    # Tablero: ni la foto ni cierres.jsonl reales, tampoco en los subprocesos de los ganchos.
    monkeypatch.setenv("TABLERO_DIR", str(_foto_ajena))
    monkeypatch.setenv("TABLERO_CIERRES", str(tmp_path / "tablero_cierres.jsonl"))
    monkeypatch.setenv("TABLERO_ARCHIVO", str(tmp_path / "tablero_archivo"))
    monkeypatch.setenv("HARNESS_MASTER_WATCH", "0")  # ningún gancho de prueba mira un remoto de verdad


@pytest.fixture()
def seed_compiled():
    """`seed_compiled(compiled_dir, code_root=<repo>)`: compila las capas de `resolve_paths(code_root)` (la base de
    `code_root` y, si la config la carga, la capa del dueño) en `compiled_dir`, con su `AGENTS.md` dentro (como
    `HarnessPaths.compiled_dir()`). Lo compilado ya no vive en el árbol: las pruebas que esperan la política viva la
    compilan a su `state_root` temporal."""
    from harness.execution.paths import resolve_paths
    from harness.governance.policy import compile_policy

    def _seed(compiled_dir: Path, code_root: Path | None = None) -> Path:
        root = Path(code_root) if code_root is not None else Path(__file__).resolve().parents[1]
        paths = resolve_paths(root)
        out = Path(compiled_dir)
        compile_policy(paths.decision_layers(), out, profile=paths.profile, agents_md_path=out / "AGENTS.md")
        return out

    return _seed


@pytest.fixture()
def live_overlay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path | None:
    """Copia temporal de la capa que carga la config (`overlay.toml`, `policy/decisions.json` y `plugins/`), con
    `HARNESS_OVERLAY` apuntando a ella; `None` (y sin capa) si la config no carga ninguna.

    Desde la Fase 2 la política del dueño vive en su capa: las pruebas que esperan la política viva (doctor en VERDE,
    sondas de conducta) la leen de esta copia, y lo que compilan cae en `<copia>/compiled`, nunca en la capa real.
    Sin capa, la política viva es la de la base."""
    import shutil

    from harness.execution.config import load_config

    real = load_config().overlay_root
    if real is None:
        monkeypatch.setenv("HARNESS_OVERLAY", "none")
        return None
    dst = tmp_path / "live_overlay"
    (dst / "policy").mkdir(parents=True)
    shutil.copy2(real / "overlay.toml", dst / "overlay.toml")
    ledger = real / "policy" / "decisions.json"
    if ledger.is_file():
        shutil.copy2(ledger, dst / "policy" / "decisions.json")
    if (real / "plugins").is_dir():  # los `[[plugins]]` de la copia apuntan aquí: sin ellos el hook los vería rotos
        shutil.copytree(real / "plugins", dst / "plugins", ignore=shutil.ignore_patterns("__pycache__"))
    for sub in ("adapters", "skills"):  # Tarea 12: las reglas del dueño y sus skills viven en la capa
        if (real / sub).is_dir():
            shutil.copytree(real / sub, dst / sub, ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.setenv("HARNESS_OVERLAY", str(dst))
    return dst.resolve()


@pytest.fixture()
def live_compiled(tmp_path: Path, seed_compiled) -> Path:
    """La política del ledger vivo del repo compilada a un directorio temporal; devuelve ese directorio."""
    return seed_compiled(tmp_path / "live_compiled")


@pytest.fixture()
def toy_compiled(tmp_path: Path) -> Path:
    """La base del repo más una capa de juguete que declara los temas que la base no trae (roles de modelos, RAM,
    edición de pruebas y retirados), compiladas a un directorio temporal; devuelve ese directorio.

    Para probar el mecanismo con cualquier capa. Los valores son inventados y distintos de los de por defecto del
    código; los de una persona se prueban en su capa."""
    import json

    from harness.execution.paths import resolve_paths
    from harness.governance.policy import compile_policy

    def _role(model: str, read: int | None = None, out: int | None = None) -> dict:
        caps = {"max_read_tokens": read, "max_output_tokens": out}
        return {"provider": "toy-cloud", "model_id": model, **{k: v for k, v in caps.items() if v is not None}}

    topics = [
        ("model", "model.roles", "active", {
            "builder": _role("toy-medium", 20000, 3000), "clerk": _role("toy-small", 9000, 1000),
            "architect": _role("toy-large", 40000), "bare": _role("toy-medium")}, []),
        ("budget", "budget.ram_limits", "active",
         {"min_free_gb": 3.0, "parallel_min_free_gb": 6.0, "max_parallel_sessions": 5}, []),
        ("permission", "perm.edit_tests", "active", {"mode": "toy_mode"}, []),
        ("project", "project.toyproj", "retired", {}, ["toyproj"]),
        ("service", "service.toysvc", "retired", {}, ["toysvc", "toy service"]),
        ("service", "service.alive", "active", {}, []),
        ("veto", "veto.toy_gone", "retired", {"text": "t", "pattern": "zork", "legacy_id": "V900"}, []),
        ("veto", "veto.toy_kept", "active", {"text": "t", "pattern": "plugh", "legacy_id": "V901"}, []),
    ]
    rows = [{"id": f"DEC-{i:03d}", "topic_key": key, "domain": domain, "title": key, "status": status, "spec": spec,
             "reason": "juguete", "source": "test", "decided_at": "2026-01-01T00:00:00+00:00",
             "retired_at": "2026-01-02T00:00:00+00:00" if status == "retired" else "", "ghost_tokens": ghosts}
            for i, (domain, key, status, spec, ghosts) in enumerate(topics, start=1)]
    ledger = tmp_path / "toy_layer" / "policy" / "decisions.json"
    ledger.parent.mkdir(parents=True)
    ledger.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    out = tmp_path / "toy_compiled"
    base = resolve_paths(Path(__file__).resolve().parents[1]).decision_layers()[0]
    compile_policy([base, ("overlay", ledger)], out, profile="general", agents_md_path=out / "AGENTS.md")
    return out


@pytest.fixture()
def seed_mirror():
    """Siembra `<data_root>/harness.git` como espejo del repo git de `code_root` (o crea uno mínimo si `code_root` no es repo).

    Así las pruebas que esperan el doctor en VERDE no dependen del espejo real de la máquina (U23)."""
    import subprocess

    from harness.tools.mirror import MirrorError, git_common_dir, mirror_path, sync_mirror

    def _seed(code_root: Path, data_root: Path) -> None:
        try:
            origin = git_common_dir(code_root)
        except MirrorError:
            subprocess.run(["git", "init", "-b", "main"], cwd=str(code_root), check=True, capture_output=True)
            for key, val in (("user.email", "t@example.com"), ("user.name", "T")):
                subprocess.run(["git", "config", key, val], cwd=str(code_root), check=True, capture_output=True)
            subprocess.run(["git", "commit", "--allow-empty", "-m", "init"], cwd=str(code_root), check=True, capture_output=True)
            origin = git_common_dir(code_root)
        sync_mirror(origin, mirror_path(data_root))

    return _seed


@pytest.fixture(scope="session")
def git_template(tmp_path_factory: pytest.TempPathFactory):
    """Repos git de prueba construidos UNA vez por proceso y copiados a cada prueba (crear uno cuesta 10-20 git).

    `git_template(clave, construir, destino)`: la primera vez llama `construir(raiz)` en una carpeta de plantilla;
    luego copia esa carpeta entera a `destino` y reescribe en cada `config` de git la ruta de la plantilla por la
    del destino (remoto `origin`, `core.hooksPath`). Si queda alguna ruta a la plantilla, falla: un push a la
    plantilla contaminaría las pruebas siguientes sin avisar."""
    import shutil

    roots: dict[str, Path] = {}

    def _variants(p: Path) -> list[str]:
        s = str(p)  # orden fijo: la forma escapada primero, para no reescribir a medias una ruta con \\
        return [s.replace("\\", "\\\\"), s, p.as_posix()]

    def _clone(key: str, build, dest: Path) -> Path:
        if key not in roots:
            root = tmp_path_factory.mktemp(f"gittpl_{key}")
            build(root)
            roots[key] = root
        src = roots[key]
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dest, dirs_exist_ok=True)
        for cfg in [*dest.rglob(".git/config"), *(c for c in dest.glob("*/config") if (c.parent / "HEAD").is_file())]:
            text = cfg.read_text(encoding="utf-8")
            for old, new in zip(_variants(src), _variants(dest)):
                text = text.replace(old, new)
            if any(v in text for v in _variants(src)):
                raise AssertionError(f"{cfg} sigue apuntando a la plantilla {src}")
            cfg.write_text(text, encoding="utf-8")
        return dest

    return _clone
