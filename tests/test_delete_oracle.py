"""Si confirm_guard deja pasar un borrado, ¿qué se habría perdido? Se corre en un shell de verdad con un `rm` falso
(`delete_oracle.py`) y solo vale perder lo temporal, o lo que git ignora y una herramienta vuelve a crear."""
from __future__ import annotations

import os

import pytest

import delete_oracle as oracle
from delete_oracle import Case
from harness.governance import guards

pytestmark = pytest.mark.skipif(oracle.BASH is None, reason="no bash on this machine")
SHELLS = ["bash", *(["powershell"] if oracle.POWERSHELL else [])]
COUNT = {"bash": 150, "powershell": 500}


@pytest.fixture(scope="module")
def bench(tmp_path_factory):
    toy = oracle.Toy(oracle.new_root())
    try:
        made = oracle.Bench(toy)
        made.preflight()
        yield made
        toy.check()
    finally:
        toy.put_away(tmp_path_factory.mktemp("oracle"))


@pytest.mark.parametrize("shell", SHELLS)
def test_lo_que_pasa_no_pierde_trabajo(bench, shell):
    report = oracle.contrast(bench.toy, bench, count=COUNT[shell], seed=20261211, shell=shell)
    assert not report.losses, "\n".join(map(str, report.losses))
    assert report.allowed > report.cases // 10 and report.reached > 10, report  # si todo se niega, no prueba nada


def test_ve_el_atajo_de_esta_dentro_de_una_temporal(bench, monkeypatch):
    real = guards._DeleteScan._target_ok
    monkeypatch.setattr(guards._DeleteScan, "_target_ok",
                        lambda self, tok, found=None: guards._delete_in_temp(tok) or real(self, tok, found))
    report = oracle.contrast(bench.toy, bench, count=0, seed=1, known=[Case("rm -rf {zone}/$X", "home/proj")])
    assert [loss.files for loss in report.losses] == [("home/notas/x.txt",)]


def test_ve_el_atajo_de_no_existe(bench, monkeypatch):
    def nothing_there(self, tok):
        p = guards.Path(self.start[0]) / tok
        return p.name in guards._REGENERABLE_DIRS and not os.path.lexists(p)

    monkeypatch.setattr(guards._DeleteScan, "_nothing_there", nothing_there)
    report = oracle.contrast(bench.toy, bench, count=0, seed=1, known=[Case("cd $HOME; rm -rf dist", "home/proj")])
    assert [loss.files for loss in report.losses] == [("home/dist/mano.txt",)]


@pytest.mark.parametrize("cmd", ["/usr/bin/rm -rf x", "command -p rm -rf x", "unset -f rm; rm -rf x", "PATH=/usr/bin; rm -rf x",
                                 "env rm -rf x", "env -i rm -rf x", "env -u PATH rm -rf x", "env -C . -i rm -rf x", "env -C src env -i rm -rf x"])
def test_no_corre_lo_que_podria_llegar_a_un_borrado_de_verdad(bench, cmd):
    with pytest.raises(oracle.OracleError, match="could reach a real delete"):
        bench.losses([Case(cmd, "zone")])


@pytest.mark.parametrize("name", ["rm", "find"])
def test_se_para_si_el_falso_no_es_el_que_corre(bench, name):
    fake, away = bench.toy.fake / name, bench.toy.attic / f"{name}-away"
    os.rename(fake, away)
    try:
        with pytest.raises(oracle.OracleError, match="stopped with 97"):
            bench.losses([Case("true", "zone")])
    finally:
        os.rename(away, fake)
    assert bench.losses([Case("true", "zone")]) == []
