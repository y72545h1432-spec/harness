from __future__ import annotations

import os
from pathlib import Path

import pytest

from harness.tools import deploy as dp
from harness.tools.deploy import AdapterTarget, deploy_targets, rollback_deploy, sha256_file


def test_deploy_backup_and_rollback_handles_existing_and_new_files(tmp_path: Path) -> None:
    src_dir = tmp_path / "src"
    dst_dir = tmp_path / "dst"
    bkp_dir = tmp_path / "backups"
    src_dir.mkdir()
    dst_dir.mkdir()

    src_existing = src_dir / "AGENTS.md"
    src_new = src_dir / "claude-code.md"
    src_existing.write_text("# v2 AGENTS\n", encoding="utf-8")
    src_new.write_text("# v2 Claude\n", encoding="utf-8")

    dst_existing = dst_dir / "AGENTS.md"
    dst_existing.write_text("# v1 ORIGINAL\n", encoding="utf-8")
    orig_sha = sha256_file(dst_existing)
    dst_new = dst_dir / "sub" / "claude-code.md"

    targets = [
        AdapterTarget("AGENTS.md", src_existing, dst_existing),
        AdapterTarget("claude-code.md", src_new, dst_new),
    ]
    statuses = deploy_targets(targets, backup_dir=bkp_dir)
    assert all(s.state == "in_sync" for s in statuses)
    assert dst_existing.read_text(encoding="utf-8") == "# v2 AGENTS\n"
    assert dst_new.is_file()

    actions = rollback_deploy(bkp_dir)
    by_dst = {a["destination"]: a for a in actions}
    assert by_dst[str(dst_existing)]["action"] == "restored"
    assert sha256_file(dst_existing) == orig_sha
    assert by_dst[str(dst_new)]["action"] == "removed"
    assert not dst_new.exists()


def test_write_atomic_y_remove_file_van_al_destino_del_enlace(tmp_path, monkeypatch):
    """Lo mismo sin crear enlaces, que en Windows piden privilegio: el sistema dice que `link` apunta a `real`."""
    link, real = tmp_path / "link.md", tmp_path / "dotfiles" / "real.md"
    link.write_bytes(b"el enlace")
    real.parent.mkdir()
    real.write_bytes(b"antes")
    is_link, realpath = os.path.islink, os.path.realpath
    monkeypatch.setattr(os.path, "islink", lambda p: Path(p) == link or is_link(p))
    monkeypatch.setattr(os.path, "realpath", lambda p, **kw: str(real) if Path(p) == link else realpath(p, **kw))
    dp.write_atomic(link, b"nuevo")
    assert real.read_bytes() == b"nuevo" and link.read_bytes() == b"el enlace"
    assert sorted(p.name for p in real.parent.iterdir()) == ["real.md"]
    dp.remove_file(link)
    assert not real.exists() and link.exists()


def test_rollback_deploy_es_atomico_y_no_toca_el_destino_si_el_respaldo_no_cuadra(tmp_path, monkeypatch):
    src, dst = tmp_path / "src.md", tmp_path / "dst.md"
    src.write_text("nuevo\n", encoding="utf-8")
    dst.write_text("viejo\n", encoding="utf-8")
    dp.deploy_targets([dp.AdapterTarget("dst.md", src, dst)], backup_dir=tmp_path / "bkp")
    [copy] = [p for p in (tmp_path / "bkp").rglob("*dst.md")]
    good = copy.read_bytes()
    copy.write_text("dañado\n", encoding="utf-8")
    with pytest.raises(RuntimeError):
        dp.rollback_deploy(tmp_path / "bkp")
    assert dst.read_text(encoding="utf-8") == "nuevo\n"
    copy.write_bytes(good)
    replaced: list[str] = []
    real = os.replace
    monkeypatch.setattr(os, "replace", lambda a, b: (replaced.append(str(b)), real(a, b))[1])
    dp.rollback_deploy(tmp_path / "bkp")
    assert dst.read_text(encoding="utf-8") == "viejo\n" and replaced == [str(dst)]


def test_rollback_deploy_con_errors_sigue_con_los_demas(tmp_path, monkeypatch):
    targets = []
    for name in ("a.md", "b.md"):
        (tmp_path / f"src_{name}").write_text("nuevo\n", encoding="utf-8")
        (tmp_path / name).write_text("viejo\n", encoding="utf-8")
        targets.append(AdapterTarget(name, tmp_path / f"src_{name}", tmp_path / name))
    deploy_targets(targets, backup_dir=tmp_path / "bkp")
    seen: list[str] = []

    def before(item):
        seen.append(item["name"])
        if item["name"] == "a.md":
            raise PermissionError("en uso")

    errors: list[tuple[str, str]] = []
    done = rollback_deploy(tmp_path / "bkp", before=before, errors=errors)
    assert seen == ["a.md", "b.md"] and errors == [(str(tmp_path / "a.md"), "en uso")]
    assert [d["destination"] for d in done] == [str(tmp_path / "b.md")]
    assert (tmp_path / "a.md").read_text(encoding="utf-8") == "nuevo\n"
    with pytest.raises(PermissionError):
        rollback_deploy(tmp_path / "bkp", before=before)
