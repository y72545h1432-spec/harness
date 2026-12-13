"""El catálogo de `recombine-parts`: piezas descritas por la forma del problema, que se encuentran desde otra área."""

from __future__ import annotations

import importlib.util
import json

import pytest
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "skills" / "recombine-parts" / "scripts" / "catalog.py"
spec = importlib.util.spec_from_file_location("recombine_catalog", SCRIPT)
cat = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cat)

CACHE = {
    "name": "Keep the result under the fingerprint of its recipe",
    "kind": "mechanism",
    "shape": "redoing the whole when only one part changed, or redoing what was already done the same way before",
    "gives": "what was already made comes back at once if the recipe did not change",
    "needs": "a recipe that fully describes the result",
    "costs": "disk space; a stale result if the recipe forgets something",
    "domain": "editing programs",
    "ref": "https://en.wikipedia.org/wiki/Memoization",
    "evidence": "tested",
    "license": "idea",
}
SMED = {
    "name": "Prepare away from the machine what does not need the machine stopped",
    "kind": "mechanism",
    "shape": "a wait in series where part of the work could be done earlier, while something else runs",
    "gives": "the stopped time drops to what really needs stopping",
    "needs": "telling apart the steps that need a stop from those that do not",
    "costs": "planning ahead; more steps to coordinate",
    "domain": "factories",
    "ref": "https://en.wikipedia.org/wiki/Single-minute_exchange_of_die",
    "evidence": "cited",
    "license": "idea",
}


def _add(tmp: Path, *pieces: dict) -> tuple[int, Path]:
    src, catalog = tmp / "new.jsonl", tmp / "catalog.jsonl"
    src.write_text("".join(json.dumps(p, ensure_ascii=False) + "\n" for p in pieces), encoding="utf-8")
    return cat.main(["add", str(src), "--catalog", str(catalog)]), catalog


def test_a_complete_piece_enters_and_gets_an_id(tmp_path: Path) -> None:
    code, catalog = _add(tmp_path, CACHE)
    assert code == 0
    rows = cat.load(catalog)
    assert len(rows) == 1 and rows[0]["id"].startswith("mechanism:") and rows[0]["uses"] == []


def test_a_piece_without_its_fields_or_with_a_wrong_kind_is_rejected(tmp_path: Path, capsys) -> None:
    code, catalog = _add(tmp_path, CACHE | {"needs": ""}, SMED | {"kind": "trick"})
    assert code == 1
    out = capsys.readouterr().out
    assert "(needs)" in out and "(kind)" in out
    assert cat.load(catalog) == []


def test_the_labels_of_a_reader_that_answers_in_spanish_read_as_their_english_pair(tmp_path: Path) -> None:
    # Un lector que contesta en español escribe `mecanismo` y `citado`: valen como `mechanism` y `cited`.
    code, catalog = _add(tmp_path, SMED | {"kind": "mecanismo", "evidence": "leído"})
    assert code == 0
    row = cat.load(catalog)[0]
    assert row["kind"] == "mechanism" and row["evidence"] == "read" and row["id"].startswith("mechanism:")


def test_a_shape_that_speaks_the_words_of_its_own_area_is_rejected(tmp_path: Path, capsys) -> None:
    code, _ = _add(tmp_path, SMED | {"shape": "the machine in the factory stops while they change the mould"})
    assert code == 1
    assert "words of its own area" in capsys.readouterr().out


def test_adding_the_same_piece_again_updates_it_instead_of_duplicating(tmp_path: Path) -> None:
    _add(tmp_path, CACHE)
    _, catalog = _add(tmp_path, CACHE | {"evidence": "cited"})
    rows = cat.load(catalog)
    assert len(rows) == 1 and rows[0]["evidence"] == "cited"


def test_search_finds_by_shape_in_other_words_and_puts_far_areas_first(tmp_path: Path, capsys) -> None:
    near = CACHE | {"name": "Keep the preview already made", "domain": "video editing"}
    far = CACHE | {"name": "Reuse what was compiled if nothing changed", "domain": "compilers"}
    _, catalog = _add(tmp_path, near, far, SMED)
    capsys.readouterr()
    assert cat.main(["search", "everything is redone even when only one part changed", "--catalog", str(catalog),
                     "--from-domain", "video editing"]) == 0
    lines = [x for x in capsys.readouterr().out.splitlines() if x.strip()]
    # La misma forma, dos áreas: la lejana va primero; la de fábricas no tiene esa forma y no sale.
    assert "compilers" in lines[0] and "video editing" in lines[1]
    assert not any("factories" in x for x in lines)


def test_search_also_reads_the_mechanisms_of_the_intake_book_without_copying_them(tmp_path: Path, capsys) -> None:
    _, catalog = _add(tmp_path, SMED)
    book = tmp_path / "ledger.jsonl"
    book.write_text(
        json.dumps({"id": "mec:x/y@1:v2:3", "type": "mechanism", "source": "gh:x/y", "state": "new",
                    "title": "x/y: cache by content fingerprint",
                    "detail": "Reuses the result when the input did not change", "ref": "research/x.md"}) + "\n"
        + json.dumps({"id": "crea:z", "type": "finding", "title": "result that did not change"}) + "\n",
        encoding="utf-8")
    capsys.readouterr()
    assert cat.main(["search", "reuse the result if the input did not change", "--catalog", str(catalog),
                     "--intake", str(book)]) == 0
    out = capsys.readouterr().out
    assert "mec:x/y@1:v2:3" in out and "crea:z" not in out
    assert len(cat.load(catalog)) == 1


def test_a_reuse_is_recorded_with_its_result_and_counted(tmp_path: Path, capsys) -> None:
    _, catalog = _add(tmp_path, CACHE, SMED)
    pid = cat.load(catalog)[0]["id"]
    assert cat.main(["use", pid, "--catalog", str(catalog), "--where", "app export",
                     "--result", "worked", "--note", "went from 57 s to 1 s"]) == 0
    assert cat.main(["use", "mechanism:does-not-exist", "--catalog", str(catalog), "--where", "x",
                     "--result", "worked", "--note", "y"]) == 1
    assert cat.load(catalog)[0]["uses"][0]["result"] == "worked"
    capsys.readouterr()
    assert cat.main(["stats", "--catalog", str(catalog)]) == 0
    out = capsys.readouterr().out
    assert "2 pieces" in out and "factories" in out and "1 reuse" in out and "1 reuses" not in out


def test_a_piece_is_broken_into_parts_that_are_pieces_of_their_own(tmp_path: Path, capsys) -> None:
    _, catalog = _add(tmp_path, CACHE)
    parent = cat.load(catalog)[0]["id"]
    recipe = CACHE | {"name": "Describe the result by its full recipe", "kind": "idea", "part_of": parent,
                      "shape": "knowing whether two results are equal without making them"}
    orphan = SMED | {"part_of": "mechanism:does-not-exist"}
    code, _ = _add(tmp_path, recipe, orphan)
    assert code == 1
    assert "(part_of)" in capsys.readouterr().out
    capsys.readouterr()
    assert cat.main(["tree", parent, "--catalog", str(catalog)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert "Keep the result" in out[0] and "Describe the result" in out[1] and out[1].startswith("  ")
    capsys.readouterr()
    cat.main(["search", "knowing whether two results are equal", "--catalog", str(catalog)])
    assert "part of " + parent in capsys.readouterr().out


def test_a_part_can_name_its_whole_by_name_instead_of_by_id(tmp_path: Path) -> None:
    part = CACHE | {"name": "Describe the result by its recipe", "kind": "idea",
                    "part_of": "Keep the result under the fingerprint of its recipe",
                    "shape": "knowing whether two results are equal without making them"}
    code, catalog = _add(tmp_path, CACHE, part)
    assert code == 0
    rows = {r["id"]: r for r in cat.load(catalog)}
    assert rows["idea:describe-the-result-by-its-recipe"]["part_of"] == \
        "mechanism:keep-the-result-under-the-fingerprint-of-its-recipe"


def test_two_different_pieces_with_the_same_name_do_not_overwrite_each_other(tmp_path: Path, capsys) -> None:
    long = "Move to the preparation everything that does not need to stop the line while the work shift changes "
    a = SMED | {"name": long + "A", "domain": "factories"}
    b = SMED | {"name": long + "B with something else", "domain": "logistics"}
    c = a | {"domain": "logistics"}   # mismo nombre que a, otra área
    code, catalog = _add(tmp_path, a, b)
    assert code == 0 and len(cat.load(catalog)) == 2
    code, _ = _add(tmp_path, c)
    assert code == 1 and "another piece" in capsys.readouterr().out


def test_the_book_is_a_folder_its_last_state_wins_and_discarded_ones_do_not_come_back(tmp_path: Path, capsys) -> None:
    _, catalog = _add(tmp_path, SMED)
    book = tmp_path / "intake"
    (book / "book").mkdir(parents=True)
    mech = {"type": "mechanism", "source": "gh:x/y", "state": "new", "title": "x/y",
            "detail": {"title": "Cache by content fingerprint", "what_it_does": "Reuses the result if the input did not change",
                       "why_it_helps": "avoids redoing"}}
    (book / "ledger.jsonl").write_text(json.dumps(mech | {"id": "mec:alive"}) + "\n" + json.dumps(mech | {"id": "mec:dead"}) + "\n",
                                       encoding="utf-8")
    (book / "book" / "0001.jsonl").write_text(
        json.dumps({"id": "mec:dead", "state": "useless"}) + "\n" + json.dumps(mech | {"id": "mec:other"}) + "\n",
        encoding="utf-8")
    capsys.readouterr()
    assert cat.main(["search", "reuse the result if the input did not change", "--catalog", str(catalog),
                     "--intake", str(book)]) == 0
    out = capsys.readouterr().out
    assert "mec:alive" in out and "mec:other" in out and "mec:dead" not in out


def test_a_book_written_with_spanish_keys_is_read_the_same_way(tmp_path: Path, capsys) -> None:
    # Un libro de entrada escrito antes en español: mismas entradas con las claves y estados de entonces.
    _, catalog = _add(tmp_path, SMED)
    book = tmp_path / "intake"
    (book / "libro").mkdir(parents=True)
    mech = {"tipo": "mecanismo", "fuente": "gh:x/y", "estado": "nuevo", "titulo": "x/y",
            "detalle": {"titulo": "Cache by content fingerprint", "que_hace": "Reuses the result if the input did not change",
                        "por_que_nos_sirve": "avoids redoing"}}
    (book / "ledger.jsonl").write_text(json.dumps(mech | {"id": "mec:alive"}) + "\n" + json.dumps(mech | {"id": "mec:dead"}) + "\n",
                                       encoding="utf-8")
    (book / "libro" / "0001.jsonl").write_text(json.dumps({"id": "mec:dead", "estado": "no_sirve"}) + "\n",
                                               encoding="utf-8")
    capsys.readouterr()
    assert cat.main(["search", "reuse the result if the input did not change", "--catalog", str(catalog),
                     "--intake", str(book)]) == 0
    out = capsys.readouterr().out
    assert "mec:alive" in out and "mec:dead" not in out


def test_the_area_filter_compares_whole_words(tmp_path: Path, capsys) -> None:
    good = SMED | {"domain": "emergency medicine", "shape": "a measurement that arrives late makes everyone wait"}
    bad = SMED | {"name": "Other", "domain": "factories", "shape": "the factory stops while one part is changed"}
    code, catalog = _add(tmp_path, good, bad)
    out = capsys.readouterr().out
    assert code == 1 and ":2:" in out and ":1:" not in out
    assert len(cat.load(catalog)) == 1


def test_an_empty_search_says_why(tmp_path: Path, capsys) -> None:
    _, catalog = _add(tmp_path, SMED)
    capsys.readouterr()
    cat.main(["search", "mould", "--catalog", str(catalog)])
    assert "--min" in capsys.readouterr().out


def test_the_catalog_lock_waits_for_a_live_holder_and_frees_when_the_holder_dies(tmp_path: Path) -> None:
    catalog = tmp_path / "catalog.jsonl"
    holder = cat._Lock(catalog, wait_s=0.3)
    holder.__enter__()
    try:
        with pytest.raises(SystemExit, match="busy"):
            with cat._Lock(catalog, wait_s=0.3):
                pass
    finally:
        holder.f.close()   # el proceso que lo tenía muere sin soltarlo: el sistema lo suelta
    with cat._Lock(catalog, wait_s=0.3):
        pass


def test_the_same_area_written_another_way_is_the_same_area(tmp_path: Path, capsys) -> None:
    code, catalog = _add(tmp_path, SMED)
    again = SMED | {"domain": SMED["domain"].upper()}
    code, _ = _add(tmp_path, again)
    assert code == 0 and len(cat.load(catalog)) == 1


def test_a_reader_holding_the_file_for_a_moment_does_not_make_the_writer_fail(tmp_path: Path, monkeypatch) -> None:
    # En Windows, replace falla mientras otro proceso tiene el catálogo abierto para leerlo.
    real = Path.replace
    fails = {"n": 2}

    def flaky(self, target):
        if fails["n"]:
            fails["n"] -= 1
            raise PermissionError(13, "another process has it open")
        return real(self, target)

    monkeypatch.setattr(Path, "replace", flaky)
    code, catalog = _add(tmp_path, SMED)
    assert code == 0 and len(cat.load(catalog)) == 1
