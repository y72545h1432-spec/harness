from __future__ import annotations

import functools
import json
from pathlib import Path

import pytest

from harness.__main__ import main as cli_main
from harness.context.sim import SimEntry, SimStore
from harness.execution.paths import HarnessPaths
from harness.governance.owner import OwnerRequest, OwnerStore, OwnerVeto
from harness.observability.dashboard import build_mando_snapshot, render_mando_html, render_mando_text
from harness.observability import dashboard
from harness.observability.doctor import _declared_extra_checks, run_doctor, select_checks
from harness.observability.telemetry import GuardMetricEvent, TelemetryStore
from harness.tools.events import DecisionKind


def test_telemetry_store_daily_summary_and_budget_breaches(tmp_path: Path) -> None:
    store = TelemetryStore(tmp_path / "logs")
    day = "2026-11-27"
    for i in range(10):
        store.record(
            GuardMetricEvent(
                guard_id="fast_guard",
                decision=DecisionKind.ALLOW,
                duration_ms=2.0 + i * 0.5,
                false_positive=False,
                saved_chars=100,
                day=day,
            )
        )
    for i in range(10):
        store.record(
            GuardMetricEvent(
                guard_id="noisy_slow_guard",
                decision=DecisionKind.DENY,
                duration_ms=80.0 if i == 9 else 10.0,
                false_positive=(i == 0),
                day=day,
            )
        )

    summaries = store.summarize_day(day)
    assert summaries["fast_guard"].calls == 10
    assert summaries["fast_guard"].fp_rate == 0.0
    assert summaries["noisy_slow_guard"].p90_ms == 80.0
    assert summaries["noisy_slow_guard"].fp_rate == 0.10

    breaches = store.detect_budget_breaches(summaries, max_p90_ms=50.0, max_fp_rate=0.05)
    assert len(breaches) == 2
    assert all("noisy_slow_guard" in b for b in breaches)


def _metric(day: str = "2026-12-11") -> GuardMetricEvent:
    return GuardMetricEvent(guard_id="g", decision=DecisionKind.ALLOW, duration_ms=1.0, day=day)


@pytest.mark.parametrize("roto", [b"\x00" * 512, b'{"day": "2026-12-', b"\xff\xfe\x00", b"[1, 2]", b'{"guards": []}', b""],
                         ids=["ceros", "a medias", "no es utf-8", "lista", "guards no es objeto", "vacio"])
def test_un_agregado_ilegible_se_aparta_entero_y_se_sigue_registrando(tmp_path: Path, roto: bytes) -> None:
    """Un apagón dejó el del día lleno de ceros: cada gancho fallaba al leerlo y no se registraba nada más."""
    store = TelemetryStore(tmp_path / "logs")
    daily = tmp_path / "logs" / "daily" / "2026-12-11.json"
    daily.parent.mkdir(parents=True)
    daily.write_bytes(roto)
    store.record(_metric())
    store.record(_metric())
    assert store.summarize_day("2026-12-11")["g"].calls == 2
    (apartado,) = daily.parent.glob("2026-12-11.json.unreadable-*")
    assert apartado.read_bytes() == roto


def test_un_agregado_que_no_se_deja_abrir_no_se_aparta(tmp_path: Path, monkeypatch) -> None:
    """Que otro proceso lo tenga cogido no es que esté roto: apartarlo partiría el día en dos."""
    store = TelemetryStore(tmp_path / "logs")
    store.record(_metric())
    real = Path.read_text

    def ocupado(self, *a, **k):
        if self.name == "2026-12-11.json":
            raise PermissionError("ocupado")
        return real(self, *a, **k)
    with monkeypatch.context() as m:
        m.setattr(Path, "read_text", ocupado)
        with pytest.raises(PermissionError):
            store.record(_metric())
    assert store.summarize_day("2026-12-11")["g"].calls == 1
    assert [f.name for f in (tmp_path / "logs" / "daily").glob("*.unreadable-*")] == []


def test_el_agregado_llega_al_disco_antes_de_cambiar_de_nombre(tmp_path: Path, monkeypatch) -> None:
    """Sin `fsync`, tras un apagón el nombre ya es el nuevo y los datos son ceros."""
    import os
    pasos: list[str] = []
    fsync, replace = os.fsync, Path.replace
    monkeypatch.setattr(os, "fsync", lambda fd: (pasos.append("fsync"), fsync(fd))[1])
    monkeypatch.setattr(Path, "replace", lambda self, dst: (pasos.append("replace"), replace(self, dst))[1])
    TelemetryStore(tmp_path / "logs").record(_metric())
    assert pasos == ["fsync", "replace"]


def test_mando_snapshot_and_xss_safe_html(
    tmp_path: Path, seed_mirror, seed_compiled, live_overlay, monkeypatch
) -> None:
    # `ci=True`: la prueba es hermética y no lee el home de quien la corre; los chequeos de máquina tienen sus
    # propias pruebas con un home de juguete.
    monkeypatch.setattr(dashboard, "run_doctor", functools.partial(run_doctor, ci=True))
    repo_root = Path(__file__).resolve().parents[1]
    paths = HarnessPaths(repo_root, tmp_path / "state", tmp_path / "memory", tmp_path / "data", overlay_root=live_overlay)
    seed_mirror(repo_root, paths.data_root)
    seed_compiled(paths.compiled_dir())
    owner = OwnerStore(paths.state_root / "owner")
    owner.add_veto(OwnerVeto("V1", "<script>alert(1)</script>"))
    owner.add_request(OwnerRequest("B1", "Aprobar corte", "Listo para pasar"))

    sim = SimStore(paths.sim_file())
    sim.append(SimEntry("S1", "governance", "g", "p", "c", "pr", "ob", "old-model", "cuando mejore"))

    snap = build_mando_snapshot(paths, owner_store=owner, sim_store=sim, current_model="gemini-4-neon")
    assert snap["doctor"]["ok"] is True
    assert len(snap["sim_retirement"]["candidates"]) == 1

    txt = render_mando_text(snap)
    assert "(PASS)" in txt and "1 active vetoes" in txt

    html_out = render_mando_html(snap)
    assert "<script>" not in html_out
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_out


def test_cli_deploy_dry_run_and_mando_json(
    monkeypatch, tmp_path: Path, capsys, seed_mirror, seed_compiled, live_overlay
) -> None:
    from harness.execution.paths import resolve_paths

    # `ci=True`: la prueba es hermética y no lee el home de quien la corre; los chequeos de máquina tienen sus
    # propias pruebas con un home de juguete.
    monkeypatch.setattr(dashboard, "run_doctor", functools.partial(run_doctor, ci=True))
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    seed_compiled(resolve_paths().compiled_dir())  # `<copia de la capa>/compiled`, o `<state_root>/compiled` sin capa
    monkeypatch.setenv("HARNESS_MEMORY_ROOT", str(tmp_path / "memory"))
    monkeypatch.setenv("HARNESS_DATA_ROOT", str(tmp_path / "data"))
    seed_mirror(Path(__file__).resolve().parents[1], tmp_path / "data")

    assert cli_main(["deploy", "--dry-run", "--home", str(tmp_path / "fake_home")]) == 0
    out_deploy = capsys.readouterr().out
    # Todo lo que declara el manifiesto del núcleo y, si la config carga una capa, el de ella.
    declared = [e["name"] for d in resolve_paths().adapter_dirs()
                for e in json.loads((d / "manifest.json").read_text(encoding="utf-8"))]
    assert "AGENTS.md" in declared
    assert [name for name in declared if name not in out_deploy] == []

    assert cli_main(["mando", "--json"]) == 0
    snap = json.loads(capsys.readouterr().out)
    assert snap["doctor"]["ok"] is True
    # Tarea 13 (C8): los del núcleo más los opcionales que declara la capa del dueño.
    assert snap["doctor"]["passed"] == len(select_checks(_declared_extra_checks(resolve_paths()), ci=True))
