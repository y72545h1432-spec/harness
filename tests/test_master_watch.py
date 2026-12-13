"""Aviso de cambios en la rama principal (SIM-031), con repos de git de verdad: un remoto pelado, la copia principal,
 un worktree de trabajo y otro clon desde el que entran los cambios. Nada toca la red ni los repos de la máquina."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from harness.context import cierres, master_watch as mw
from harness.execution.config import WatchConfig
from harness.governance import bridge
from harness.governance.bridge import handle_runtime_event
from harness.governance.registry import GuardRegistry
from harness.tools.events import EventType

ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
       "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def git(d: Path, *a: str) -> str:
    r = subprocess.run(["git", "-C", str(d), *a], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, (a, r.stderr)
    return r.stdout.strip()


def commit(d: Path, fichero: str, texto: str, titulo: str) -> str:
    p = d / fichero
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(texto, encoding="utf-8")
    git(d, "add", "--", fichero)
    git(d, "commit", "-q", "-m", titulo)
    return git(d, "rev-parse", "HEAD")


class Mundo:
    def __init__(self, raiz: Path, nombre: str = "app") -> None:
        self.nombre, self.github = nombre, raiz / f"{nombre}.git"
        self.principal, self.otro, self.wt = raiz / nombre, raiz / f"{nombre}-otro", raiz / f"{nombre}-wt"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "master", str(self.github)], check=True)
        subprocess.run(["git", "clone", "-q", str(self.github), str(self.otro)], check=True, capture_output=True)
        git(self.otro, "checkout", "-q", "-B", "master")
        commit(self.otro, "a.txt", "uno\n", "inicio")
        git(self.otro, "push", "-q", "origin", "master")
        subprocess.run(["git", "clone", "-q", str(self.github), str(self.principal)], check=True, capture_output=True)
        git(self.principal, "worktree", "add", "-q", "-b", "claude/x", str(self.wt))

    def entra(self, fichero: str, texto: str, titulo: str) -> str:
        sha = commit(self.otro, fichero, texto, titulo)
        git(self.otro, "push", "-q", "origin", "master")
        return sha

    def mirar(self) -> None:
        git(self.principal, "fetch", "-q", "origin")

    def repo(self) -> dict:
        return {"nombre": self.nombre, "carpeta": str(self.principal), "comun": str(self.principal / ".git"),
                "defecto": "master"}


@pytest.fixture
def mundo(tmp_path, monkeypatch):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    m = Mundo(tmp_path)
    _vigila(m)
    return m


VIGILADOS: list[Path] = []


def _vigila(*mundos: Mundo) -> None:
    """Los repos de `[watch] repos` para `_aviso` y `_refrescar`."""
    VIGILADOS[:] = [m.principal for m in mundos]


def _refrescar(state: Path, cwd: str = "") -> dict:
    return mw.refrescar(state, cwd, vigilados=tuple(VIGILADOS))


class Lanza:
    def __init__(self) -> None:
        self.n = 0

    def __call__(self) -> None:
        self.n += 1


def _aviso(tmp_path, evento, cwd, sesion="s1", orden="", lanzar=None, **kw) -> str:
    watch = WatchConfig(repos=tuple(VIGILADOS), rule_files=("AGENTS.md", "RULES.md"))
    return mw.aviso(evento, str(cwd), sesion, orden, state_root=tmp_path / "state", watch=watch, lanzar=lanzar or Lanza(), **kw)


# ------------------------------------------------------------------ la sesión abierta se entera

def test_una_sesion_abierta_se_entera_una_sola_vez(tmp_path, mundo):
    assert _aviso(tmp_path, "inicio", mundo.wt) == ""
    assert _aviso(tmp_path, "herramienta", mundo.wt) == ""
    mundo.entra("b.txt", "dos\n", "Entra el tablero")
    mundo.mirar()
    t = _aviso(tmp_path, "herramienta", mundo.wt)
    assert "Entra el tablero" in t and "1 change landed in origin/master" in t and "git merge origin/master" in t
    assert _aviso(tmp_path, "herramienta", mundo.wt) == ""
    assert _aviso(tmp_path, "mensaje", mundo.wt) == ""


def test_cada_sesion_recibe_su_aviso(tmp_path, mundo):
    for s in ("s1", "s2"):
        _aviso(tmp_path, "inicio", mundo.wt, s)
    mundo.entra("b.txt", "dos\n", "Entra el tablero")
    mundo.mirar()
    assert "Entra el tablero" in _aviso(tmp_path, "herramienta", mundo.wt, "s1")
    assert "Entra el tablero" in _aviso(tmp_path, "mensaje", mundo.wt, "s2")


def test_quien_ya_lo_tiene_lo_sabe_y_no_se_le_manda_unir(tmp_path, mundo):
    _aviso(tmp_path, "inicio", mundo.wt)
    mundo.entra("b.txt", "dos\n", "Entra el tablero")
    mundo.mirar()
    git(mundo.wt, "merge", "-q", "origin/master")
    t = _aviso(tmp_path, "herramienta", mundo.wt)
    assert "Entra el tablero" in t and "This folder already has them" in t and "git merge" not in t


def test_dos_herramientas_en_paralelo_dan_un_solo_aviso(tmp_path, mundo):
    from concurrent.futures import ThreadPoolExecutor
    _aviso(tmp_path, "inicio", mundo.wt)
    for i in range(5):
        mundo.entra("b.txt", "%d\n" % i, "Entra %d" % i)
        mundo.mirar()
        with ThreadPoolExecutor(4) as ej:
            textos = list(ej.map(lambda _: _aviso(tmp_path, "herramienta", mundo.wt), range(4)))
        assert sum(("Entra %d" % i) in x for x in textos) == 1


def test_si_otro_gancho_de_la_sesion_lo_esta_avisando_este_calla(tmp_path, mundo):
    _aviso(tmp_path, "inicio", mundo.wt)
    mundo.entra("b.txt", "dos\n", "Entra el tablero")
    mundo.mirar()
    ruta = mw._ruta_vistos(tmp_path / "state", "s1")
    cerrojo = ruta.with_name(ruta.name + ".lock")
    cerrojo.write_text("", encoding="utf-8")
    assert _aviso(tmp_path, "herramienta", mundo.wt) == ""
    cerrojo.unlink()                          # el otro murió sin avisar: el cambio no se pierde
    assert "Entra el tablero" in _aviso(tmp_path, "herramienta", mundo.wt)


def test_al_abrir_dice_cuanto_le_falta_a_la_rama(tmp_path, mundo):
    mundo.entra("b.txt", "dos\n", "uno mas")
    mundo.entra("c.txt", "tres\n", "dos mas")
    mundo.mirar()
    t = _aviso(tmp_path, "inicio", mundo.wt)
    assert "2 changes behind origin/master" in t and "git merge origin/master" in t


def test_las_reglas_que_cambian_se_nombran(tmp_path, mundo):
    _aviso(tmp_path, "inicio", mundo.wt)
    mundo.entra("AGENTS.md", "regla\n", "regla nueva")
    mundo.entra("RULES.md", "otra\n", "otra regla")        # una de `watch.rule_files`
    mundo.mirar()
    t = _aviso(tmp_path, "herramienta", mundo.wt)
    assert "git show origin/master:AGENTS.md" in t and "git show origin/master:RULES.md" in t


def test_otro_proyecto_tambien_avisa_sin_mandar_a_unir(tmp_path, mundo):
    web = Mundo(tmp_path, "web")
    _vigila(mundo, web)
    _aviso(tmp_path, "inicio", mundo.wt)
    web.entra("b.txt", "dos\n", "Portada nueva")
    web.mirar()
    t = _aviso(tmp_path, "herramienta", mundo.wt)
    assert t == "[web] 1 change landed: Portada nueva"


def test_el_repo_de_la_sesion_avisa_aunque_no_se_vigile(tmp_path, mundo):
    _vigila()
    _aviso(tmp_path, "inicio", mundo.wt)
    mundo.entra("b.txt", "dos\n", "Entra algo")
    mundo.mirar()
    assert "Entra algo" in _aviso(tmp_path, "herramienta", mundo.wt)


def test_dos_carpetas_vigiladas_con_el_mismo_nombre_no_se_pisan(tmp_path, mundo):
    otro = Mundo(tmp_path / "b")
    _vigila(mundo, otro)
    _aviso(tmp_path, "inicio", mundo.wt)
    otro.entra("b.txt", "dos\n", "Del otro")
    assert _refrescar(tmp_path / "state")["copias"] == {"b/app": {"faltan": 1, "rama": "master"}}
    assert _aviso(tmp_path, "herramienta", mundo.wt) == "[b/app] 1 change landed: Del otro"


def test_una_carpeta_vigilada_que_no_existe_se_salta(tmp_path, mundo):
    VIGILADOS.append(tmp_path / "no-existe")
    assert _refrescar(tmp_path / "state")["fallos"] == {}
    assert _aviso(tmp_path, "inicio", mundo.wt) == ""


def test_fuera_de_un_repo_no_falla(tmp_path, mundo):
    fuera = tmp_path / "fuera"
    fuera.mkdir()
    assert _aviso(tmp_path, "inicio", fuera) == ""


def test_sin_cambios_no_lanza_git(tmp_path, mundo, monkeypatch):
    _aviso(tmp_path, "inicio", mundo.wt)
    monkeypatch.setattr(mw, "_git", lambda *a, **k: pytest.fail("git sin que nada se moviera"))
    assert _aviso(tmp_path, "herramienta", mundo.wt) == ""


def test_punta_lee_packed_refs_y_manda_el_suelto(mundo):
    comun = mundo.principal / ".git"
    git(mundo.principal, "pack-refs", "--all")
    viejo = git(mundo.principal, "rev-parse", "origin/master")
    assert mw.punta(comun, "refs/remotes/origin/master") == viejo
    nuevo = mundo.entra("b.txt", "dos\n", "x")
    mundo.mirar()
    assert mw.punta(comun, "refs/remotes/origin/master") == nuevo
    assert mw.punta(comun, "refs/remotes/origin/nada") is None


# ------------------------------------------------------------------ cuándo se mira GitHub

def test_se_mira_al_abrir_al_unir_y_cada_diez_minutos(tmp_path, mundo):
    z, t0 = Lanza(), 1_000_000.0
    _aviso(tmp_path, "inicio", mundo.wt, lanzar=z, ahora=t0)
    assert z.n == 1
    _aviso(tmp_path, "herramienta", mundo.wt, orden="git status", lanzar=z, ahora=t0 + 60)
    assert z.n == 1
    _aviso(tmp_path, "herramienta", mundo.wt, orden="gh pr merge 42 --merge", lanzar=z, ahora=t0 + 61)
    assert z.n == 2
    _aviso(tmp_path, "herramienta", mundo.wt, orden="cd x && git -C y push origin master", lanzar=z, ahora=t0 + 62)
    assert z.n == 3
    _aviso(tmp_path, "herramienta", mundo.wt, lanzar=z, ahora=t0 + 62 + mw.CADA_S - 1)
    assert z.n == 3
    _aviso(tmp_path, "mensaje", mundo.wt, lanzar=z, ahora=t0 + 62 + mw.CADA_S + 1)
    assert z.n == 4


def test_un_lanzador_roto_no_rompe_el_aviso(tmp_path, mundo):
    def malo():
        raise OSError("sin procesos")
    assert _aviso(tmp_path, "inicio", mundo.wt, lanzar=malo) == ""


# ------------------------------------------------------------------ refrescar: mira GitHub y no toca las copias

def _estado(tmp_path) -> dict:
    return json.loads((tmp_path / "state" / "master_watch" / "estado.json").read_text(encoding="utf-8"))


def test_refrescar_mira_github_y_no_toca_la_copia(tmp_path, mundo):
    antes = git(mundo.principal, "rev-parse", "HEAD")
    (mundo.principal / "a.txt").write_text("sin guardar\n", encoding="utf-8")
    (mundo.principal / "n.txt").write_text("preparado\n", encoding="utf-8")
    git(mundo.principal, "add", "--", "n.txt")
    foto = git(mundo.principal, "status", "--porcelain")
    sha = mundo.entra("a.txt", "de ellos\n", "cambia a")
    _refrescar(tmp_path / "state")
    assert git(mundo.principal, "rev-parse", "origin/master") == sha
    assert git(mundo.principal, "rev-parse", "HEAD") == antes
    assert git(mundo.principal, "status", "--porcelain") == foto
    assert (mundo.principal / "a.txt").read_text(encoding="utf-8") == "sin guardar\n"
    assert not (tmp_path / "state" / "master_watch" / "cerrojo").exists()


def test_solo_usa_ordenes_que_no_tocan_archivos(tmp_path, mundo, monkeypatch):
    usadas, real = set(), mw._git
    monkeypatch.setattr(mw, "_git", lambda c, *a, **k: (usadas.add(a[0]), real(c, *a, **k))[1])
    _aviso(tmp_path, "inicio", mundo.wt)
    mundo.entra("AGENTS.md", "x\n", "suyo")
    _refrescar(tmp_path / "state")
    _aviso(tmp_path, "herramienta", mundo.wt)
    _aviso(tmp_path, "inicio", mundo.wt)
    assert usadas <= {"ls-remote", "fetch", "rev-list", "log", "diff", "merge-base"}


def test_al_abrir_se_dice_que_copias_van_atrasadas(tmp_path, mundo):
    mundo.entra("b.txt", "dos\n", "suyo")
    _refrescar(tmp_path / "state")
    t = _aviso(tmp_path, "inicio", mundo.wt)
    assert "[checkouts] Behind: app (1 change)" in t
    assert "[checkouts]" not in _aviso(tmp_path, "herramienta", mundo.wt)
    git(mundo.principal, "merge", "-q", "--ff-only", "origin/master")
    assert "[checkouts]" not in _aviso(tmp_path, "inicio", mundo.wt)


def test_un_commit_local_no_calla_que_la_copia_va_atrasada(tmp_path, mundo):
    mundo.entra("b.txt", "dos\n", "suyo")
    _refrescar(tmp_path / "state")
    commit(mundo.principal, "local.txt", "x\n", "solo de aquí")
    assert "Behind: app (1 change)" in _aviso(tmp_path, "inicio", mundo.wt)


def test_si_nada_cambio_en_github_no_se_hace_fetch(tmp_path, mundo, monkeypatch):
    usadas, real = [], mw._git
    monkeypatch.setattr(mw, "_git", lambda c, *a, **k: (usadas.append(a), real(c, *a, **k))[1])
    _refrescar(tmp_path / "state")
    assert not [a for a in usadas if a[0] == "fetch"]
    mundo.entra("b.txt", "dos\n", "suyo")
    _refrescar(tmp_path / "state")
    fetch = [a for a in usadas if a[0] == "fetch"]
    assert len(fetch) == 1 and "--no-auto-maintenance" in fetch[0]   # sin reempaquetar el repo por detrás


def test_un_tropiezo_con_otro_fetch_no_es_un_fallo(tmp_path, mundo, monkeypatch):
    sha, real, veces = mundo.entra("b.txt", "dos\n", "suyo"), mw._git, []
    monkeypatch.setattr(mw, "REINTENTO_S", 0)

    def git_(c, *a, **k):
        if a[0] == "fetch":
            veces.append(1)
            if len(veces) == 1:
                return mw.subprocess.CompletedProcess(a, 1, "", "cannot lock ref")
        return real(c, *a, **k)
    monkeypatch.setattr(mw, "_git", git_)
    assert _refrescar(tmp_path / "state")["fallos"] == {}
    assert git(mundo.principal, "rev-parse", "origin/master") == sha


def test_el_fallo_de_un_repo_que_ya_no_se_mira_no_se_avisa(tmp_path, mundo):
    d = tmp_path / "state" / "master_watch"
    d.mkdir(parents=True)
    (d / "estado.json").write_text(json.dumps({"copias": {}, "fallos": {"retirado": "no existe"}}), encoding="utf-8")
    assert "Could not look" not in _aviso(tmp_path, "inicio", mundo.wt)


@pytest.mark.parametrize("roto", ['{"copias": ["x"], "fallos": ["y"]}', '{"copias": {"app": "x"}, "fallos": {"app": 3}}', "[]", "{"])
def test_un_estado_con_forma_rara_no_revienta(tmp_path, mundo, roto):
    d = tmp_path / "state" / "master_watch"
    d.mkdir(parents=True)
    (d / "estado.json").write_text(roto, encoding="utf-8")
    _aviso(tmp_path, "inicio", mundo.wt)
    assert _refrescar(tmp_path / "state")["fallos"] == {}


def test_la_otra_vuelta_mira_tambien_el_repo_de_quien_la_pidio(tmp_path, mundo, monkeypatch):
    fuera = Mundo(tmp_path / "fuera", "suelto")          # no se vigila
    real, vueltas = mw._mirar, []

    def mirar(repos, estado):
        vueltas.append([r["carpeta"] for r in repos])
        if len(vueltas) == 1:
            _refrescar(tmp_path / "state", str(fuera.principal))
        return real(repos, estado)
    monkeypatch.setattr(mw, "_mirar", mirar)
    _refrescar(tmp_path / "state", str(mundo.principal))
    assert len(vueltas) == 2 and any(Path(c) == fuera.principal for c in vueltas[1])


def test_una_copia_en_otra_rama_tambien_se_dice(tmp_path, mundo):
    git(mundo.principal, "checkout", "-q", "-b", "claude/otra")
    mundo.entra("b.txt", "dos\n", "suyo")
    _refrescar(tmp_path / "state")
    assert "app (1 change; it is on claude/otra)" in _aviso(tmp_path, "inicio", mundo.wt)


def test_sin_github_se_dice_una_vez_y_se_calla_al_volver(tmp_path, mundo):
    _aviso(tmp_path, "inicio", mundo.wt)
    git(mundo.principal, "remote", "set-url", "origin", str(tmp_path / "no-hay.git"))
    _refrescar(tmp_path / "state")
    assert "Could not look at the remote of app" in _aviso(tmp_path, "herramienta", mundo.wt)
    assert _aviso(tmp_path, "herramienta", mundo.wt) == ""
    git(mundo.principal, "remote", "set-url", "origin", str(mundo.github))
    _refrescar(tmp_path / "state")
    assert _estado(tmp_path)["fallos"] == {}
    assert _aviso(tmp_path, "herramienta", mundo.wt) == ""


def test_dos_refrescar_a_la_vez_no_y_el_primero_da_otra_vuelta(tmp_path, mundo, monkeypatch):
    real, vueltas = mw._mirar, []

    def mirar(repos, estado):
        vueltas.append(1)
        if len(vueltas) == 1:                 # llega otro mientras este corre: no entra, pero deja el encargo
            sha = mundo.entra("b.txt", "dos\n", "recién unido")
            assert _refrescar(tmp_path / "state") == {}
            git(mundo.principal, "update-ref", "refs/remotes/origin/master", git(mundo.principal, "rev-parse", "HEAD"))
            mirar.sha = sha
            return estado
        return real(repos, estado)
    monkeypatch.setattr(mw, "_mirar", mirar)
    _refrescar(tmp_path / "state")
    assert len(vueltas) == 2
    assert git(mundo.principal, "rev-parse", "origin/master") == mirar.sha


def test_un_cerrojo_muerto_no_lo_para_para_siempre(tmp_path, mundo):
    d = tmp_path / "state" / "master_watch"
    d.mkdir(parents=True)
    (d / "cerrojo").write_text("", encoding="utf-8")
    assert _refrescar(tmp_path / "state") == {}
    viejo = (d / "cerrojo").stat().st_mtime - mw.CERROJO_VIEJO_S - 1
    os.utime(d / "cerrojo", (viejo, viejo))
    assert "copias" in _refrescar(tmp_path / "state")


# ------------------------------------------------------------------ el puente

def _puente(evento, payload, aviso, monkeypatch):
    monkeypatch.setattr(bridge, "is_non_interactive_session", lambda: False)
    _c, r = handle_runtime_event("claude-code", evento, payload, GuardRegistry(), master_watch=aviso)
    return str((r.get("hookSpecificOutput") or {}).get("additionalContext") or "")


def test_el_puente_pasa_el_aviso_con_la_orden(tmp_path, monkeypatch):
    visto = []
    p = {"cwd": str(tmp_path), "session_id": "s1", "tool_name": "Bash", "tool_input": {"command": "gh pr merge 4"},
         "tool_response": {}}
    t = _puente(EventType.POST_TOOL, p, lambda *a: visto.append(a) or "[main] hola", monkeypatch)
    assert "[main] hola" in t
    assert visto == [(EventType.POST_TOOL, str(tmp_path), "s1", "gh pr merge 4")]


def test_un_subagente_no_gasta_el_aviso(tmp_path, monkeypatch):
    p = {"cwd": str(tmp_path), "session_id": "s1", "agent_id": "a1", "tool_name": "Bash", "tool_input": {"command": "ls"},
         "tool_response": {}}
    assert _puente(EventType.POST_TOOL, p, lambda *a: pytest.fail("no debía llamarse"), monkeypatch) == ""


def test_un_aviso_roto_no_cambia_la_respuesta(tmp_path, monkeypatch):
    def roto(*a):
        raise RuntimeError("x")
    p = {"cwd": str(tmp_path), "session_id": "s1", "prompt": "hola"}
    assert _puente(EventType.PRE_PROMPT, p, roto, monkeypatch) == ""


def test_refrescar_suelto_lee_los_repos_de_la_capa(tmp_path, mundo, monkeypatch, capsys):
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("HARNESS_OVERLAY", str(_capa(tmp_path, "")))
    assert mw.main(["refrescar"]) == 2 and "[watch]" in capsys.readouterr().err
    mundo.entra("b.txt", "dos\n", "suyo")
    monkeypatch.setenv("HARNESS_OVERLAY", str(_capa(tmp_path, "[watch]\nrepos = [%s]\n" % json.dumps(str(mundo.principal)))))
    assert mw.main(["refrescar"]) == 0
    assert json.loads(capsys.readouterr().out)["copias"] == {"app": {"faltan": 1, "rama": "master"}}


def _capa(tmp_path, toml: str) -> Path:
    d = tmp_path / "capa"
    d.mkdir(exist_ok=True)
    (d / "overlay.toml").write_text(toml, encoding="utf-8")
    return d


def test_el_gancho_real_avisa(tmp_path, mundo, monkeypatch, capsys):
    import io

    from harness import hook_cli
    monkeypatch.setenv("HARNESS_OVERLAY", str(_capa(tmp_path, "[watch]\n")))
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")

    def gancho(evento, **extra):
        p = {"session_id": "s-real", "cwd": str(mundo.wt), "hook_event_name": evento, **extra}
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(p)))
        assert hook_cli._cmd_hook("claude-code", evento) == 0
        return capsys.readouterr()[0]

    gancho("SessionStart")
    mundo.entra("b.txt", "dos\n", "Entra el tablero")
    mundo.mirar()
    assert "Entra el tablero" in gancho("PostToolUse", tool_name="Bash", tool_input={"command": "ls"}, tool_response={})
    assert cierres.donde(str(mundo.wt))["rama"] == "claude/x"
