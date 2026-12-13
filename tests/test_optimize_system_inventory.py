"""El inventario de `optimize-system`: ninguna función queda sin mirar sin que se diga."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "skills" / "optimize-system" / "scripts" / "inventory.py"
spec = importlib.util.spec_from_file_location("optimize_inventory", SCRIPT)
inv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inv)

PY = '''import subprocess
X = [i for i in range(3)]


class A:
    def slow(self, rows):
        for r in rows:
            subprocess.run(["x", r])

    def fast(self):
        return 1


def loose():
    def inner():
        return 2
    return inner()
'''
JS = '''const a = 1;
function paint(x) {
  // a stray } in a comment and "another }" in a string
  setInterval(() => x, 10);
}
const pick = async (y) => {
  return y;
};
'''


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "m.py").write_text(PY, encoding="utf-8")
    (tmp_path / "src" / "ui.js").write_text(JS, encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "z.js").write_text("function no() {}\n", encoding="utf-8")
    return tmp_path


def _scan(project: Path) -> dict[str, dict]:
    ledger = project / "ledger.jsonl"
    inv.main(["scan", str(project), "--ledger", str(ledger)])
    return inv.load(ledger)


def test_every_line_of_code_belongs_to_some_row(project: Path) -> None:
    rows = _scan(project)
    assert set(rows) == {
        "src/m.py:A.slow", "src/m.py:A.fast", "src/m.py:loose", "src/m.py:<module>",
        "src/ui.js:paint", "src/ui.js:pick", "src/ui.js:<module>",
    }
    assert "process" in rows["src/m.py:A.slow"]["signals"]
    assert "process_in_loop" in rows["src/m.py:A.slow"]["signals"]
    assert rows["src/ui.js:paint"]["end"] == 5
    assert "timer" in rows["src/ui.js:paint"]["signals"]


def test_a_reviewed_function_is_reopened_only_if_it_changed(project: Path) -> None:
    ledger = project / "ledger.jsonl"
    _scan(project)
    parts = project / "parts"
    parts.mkdir()
    (parts / "verdicts-01.jsonl").write_text(
        "\n".join(json.dumps({"id": i, "verdict": "ok", "why": f"read by hand: {i}"})
                  for i in ("src/m.py:A.slow", "src/m.py:A.fast")), encoding="utf-8")
    assert inv.main(["merge", str(parts), "--ledger", str(ledger)]) == 1     # the others are missing
    src = project / "src" / "m.py"
    src.write_text("# a line above changes nothing\n" + PY.replace("return 1", "return 9"), encoding="utf-8")
    rows = _scan(project)
    assert rows["src/m.py:A.slow"]["verdict"] == "ok"
    assert rows["src/m.py:A.fast"]["verdict"] == "pending"


def test_merge_rejects_unknown_ids_and_verdicts_without_a_reason(project: Path, capsys) -> None:
    ledger = project / "ledger.jsonl"
    _scan(project)
    parts = project / "parts"
    parts.mkdir()
    (parts / "verdicts-01.jsonl").write_text(
        '{"id": "src/m.py:ghost", "verdict": "ok", "why": "x"}\n'
        '{"id": "src/m.py:loose", "verdict": "ok", "why": ""}\n'
        'this is not json\n', encoding="utf-8")
    assert inv.main(["merge", str(parts), "--ledger", str(ledger)]) == 1
    out = capsys.readouterr().out
    assert "ghost" in out and "loose" in out and "verdicts-01.jsonl:3" in out
    assert inv.load(ledger)["src/m.py:loose"]["verdict"] == "pending"


def test_split_covers_every_pending_row_once(project: Path) -> None:
    ledger = project / "ledger.jsonl"
    rows = _scan(project)
    parts = project / "parts"
    inv.main(["split", str(parts), "--ledger", str(ledger), "--lines", "5"])
    seen = [line.split(" | ")[0] for f in sorted(parts.glob("part-*.txt"))
            for line in f.read_text(encoding="utf-8").splitlines()]
    assert sorted(seen) == sorted(rows)


def test_a_file_that_does_not_parse_is_kept_as_a_whole(tmp_path: Path) -> None:
    (tmp_path / "bad.py").write_text("def x(:\n", encoding="utf-8")
    assert set(_scan(tmp_path)) == {"bad.py:<file>"}


def test_sample_only_offers_functions_said_to_be_ok_and_repeats_with_its_seed(project: Path, capsys) -> None:
    ledger = project / "ledger.jsonl"
    rows = _scan(project)
    for i, r in enumerate(rows.values()):
        r["verdict"] = "finding" if i == 0 else "ok" if i < 4 else "pending"
    inv.save(ledger, rows)
    ok = {r["id"] for r in rows.values() if r["verdict"] == "ok"}

    def draw(seed: str) -> list[str]:
        capsys.readouterr()
        assert inv.main(["sample", "--ledger", str(ledger), "--count", "9", "--seed", seed]) == 0
        return [x.split(" | ")[0] for x in capsys.readouterr().out.splitlines()]

    first = draw("1")
    assert set(first) == ok and len(first) == len(ok)
    assert draw("1") == first


def test_findings_come_out_by_seconds_and_one_without_evidence_is_rejected(project: Path, capsys) -> None:
    ledger = project / "ledger.jsonl"
    rows = _scan(project)
    parts = project / "parts"
    parts.mkdir()
    (parts / "verdicts-01.jsonl").write_text(
        "\n".join(json.dumps({"id": i, "verdict": "ok", "why": f"read by hand: {i}"}) for i in rows), encoding="utf-8")
    full = dict.fromkeys(inv.FIELDS, "x") | {"evidence": "estimated", "id": "src/m.py:loose"}
    lines = [full | {"title": "small", "seconds": 1}, full | {"title": "large", "seconds": 40}]
    out = parts / "findings-01.jsonl"
    out.write_text("\n".join(map(json.dumps, lines)), encoding="utf-8")
    assert inv.main(["merge", str(parts), "--ledger", str(ledger)]) == 0
    text = capsys.readouterr().out
    assert text.index("large") < text.index("small")
    out.write_text(json.dumps(full | {"title": "by eye", "evidence": "i think", "seconds": 9}), encoding="utf-8")
    assert inv.main(["merge", str(parts), "--ledger", str(ledger)]) == 1
    assert "rejected (evidence) findings-01.jsonl:1" in capsys.readouterr().out


def _rows(n: int) -> dict[str, dict]:
    return {f"src/a.py:f{i}": {"id": f"src/a.py:f{i}", "verdict": "pending", "why": ""} for i in range(n)}


def test_many_ok_verdicts_with_the_same_reason_count_as_not_looked(tmp_path: Path, capsys) -> None:
    rows = _rows(14)
    lines = [{"id": f"src/a.py:f{i}", "verdict": "ok", "why": "small helper with no relevant cost"} for i in range(12)]
    lines += [{"id": "src/a.py:f12", "verdict": "ok", "why": "reads a number from the card"},
              {"id": "src/a.py:f13", "verdict": "ok", "why": "reads the card and stores it"}]
    (tmp_path / "verdicts-01.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    assert inv._merge(tmp_path, rows) is False
    assert "mold" in capsys.readouterr().out
    assert sum(r["verdict"] == "pending" for r in rows.values()) == 12
    assert rows["src/a.py:f12"]["verdict"] == "ok" and rows["src/a.py:f13"]["verdict"] == "ok"


def test_ok_verdicts_each_with_its_own_reason_are_kept(tmp_path: Path) -> None:
    rows = _rows(14)
    words = ["opens", "closes", "adds", "subtracts", "paints", "erases", "stores", "reads", "copies", "measures", "sorts",
             "filters", "mixes", "splits"]
    lines = [{"id": f"src/a.py:f{i}", "verdict": "ok", "why": f"{w} the list only once"} for i, w in enumerate(words)]
    (tmp_path / "verdicts-01.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    assert inv._merge(tmp_path, rows) is True
    assert all(r["verdict"] == "ok" for r in rows.values())


def test_scan_fails_when_a_zone_matches_no_file(project: Path, capsys) -> None:
    ledger = project / "ledger.jsonl"
    assert inv.main(["scan", str(project), "--only", "srcc", "--ledger", str(ledger)]) == 2
    assert "srcc" in capsys.readouterr().out and not ledger.exists()
    assert inv.main(["scan", str(project), "--only", "src\\m.py", "--ledger", str(ledger)]) == 0
    assert "src/m.py:A.slow" in inv.load(ledger)


def test_other_code_is_kept_whole_and_generated_folders_are_named(project: Path, capsys) -> None:
    (project / "src" / "core.rs").write_text("fn main() {}\n", encoding="utf-8")
    (project / "src" / "view.tsx").write_text("export function View() {\n  return 1;\n}\n", encoding="utf-8")
    (project / "build").mkdir()
    (project / "build" / "out.js").write_text("function gen() {}\n", encoding="utf-8")
    rows = _scan(project)
    assert "src/core.rs:<file>" in rows and "src/view.tsx:View" in rows
    assert not any(i.startswith("build/") for i in rows)
    assert "build" in capsys.readouterr().out


def test_scanning_another_zone_keeps_the_verdicts_of_the_first(project: Path) -> None:
    ledger = project / "ledger.jsonl"
    inv.main(["scan", str(project), "--only", "src/m.py", "--ledger", str(ledger)])
    rows = inv.load(ledger)
    rows["src/m.py:loose"].update(verdict="ok", why="returns what the inner function computes")
    inv.save(ledger, rows)
    inv.main(["scan", str(project), "--only", "src/ui.js", "--ledger", str(ledger)])
    rows = inv.load(ledger)
    assert rows["src/m.py:loose"]["verdict"] == "ok" and "src/ui.js:paint" in rows


def test_a_finding_verdict_without_its_finding_does_not_count(tmp_path: Path, capsys) -> None:
    rows = _rows(2)
    (tmp_path / "verdicts-01.jsonl").write_text(
        json.dumps({"id": "src/a.py:f0", "verdict": "finding", "why": "finding 1"}) + "\n"
        + json.dumps({"id": "src/a.py:f1", "verdict": "finding", "why": "finding 2"}) + "\n", encoding="utf-8")
    full = dict.fromkeys(inv.FIELDS, "x") | {"id": "src/a.py:f0", "evidence": "read", "seconds": 3}
    (tmp_path / "findings-01.jsonl").write_text(json.dumps(full) + "\n", encoding="utf-8")
    assert inv._merge(tmp_path, rows) is False
    assert "src/a.py:f1" in capsys.readouterr().out
    assert rows["src/a.py:f0"]["verdict"] == "finding" and rows["src/a.py:f1"]["verdict"] == "pending"


def test_reasons_that_differ_only_in_numbers_or_are_too_short_do_not_count(tmp_path: Path) -> None:
    rows = _rows(13)
    lines = [{"id": f"src/a.py:f{i}", "verdict": "ok", "why": f"Small helper {i}."} for i in range(12)]
    lines.append({"id": "src/a.py:f12", "verdict": "ok", "why": "Text"})
    (tmp_path / "verdicts-01.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    assert inv._merge(tmp_path, rows) is False
    assert all(r["verdict"] == "pending" for r in rows.values())


def test_seconds_must_be_a_number_of_zero_or_more(tmp_path: Path, capsys) -> None:
    rows = _rows(1)
    (tmp_path / "verdicts-01.jsonl").write_text(
        json.dumps({"id": "src/a.py:f0", "verdict": "finding", "why": "finding 1"}) + "\n", encoding="utf-8")
    full = dict.fromkeys(inv.FIELDS, "x") | {"id": "src/a.py:f0", "evidence": "read"}
    (tmp_path / "findings-01.jsonl").write_text(
        json.dumps(full | {"seconds": -50}) + "\n" + json.dumps(full | {"seconds": True}) + "\n", encoding="utf-8")
    assert inv._merge(tmp_path, rows) is False
    assert capsys.readouterr().out.count("(seconds)") == 2


TS = '''export default function () {
  return 1;
}
class Box {
  static make(a = {}) {
    if (a) {
      return new Box();
    }
  }
  get size(): number {
    return 2;
  }
  handle = (e: Event): void => {
    e.stopPropagation();
  };
}
const typed = (x: number): number => {
  return x * 2;
};
function dflt(a = {}) {
  return a;
}
'''


def test_javascript_methods_typed_arrows_and_default_parameters_get_their_own_row(tmp_path: Path) -> None:
    (tmp_path / "box.ts").write_text(TS, encoding="utf-8")
    rows = _scan(tmp_path)
    names = {i.split(":", 1)[1] for i in rows}
    assert {"default", "Box.make", "Box.size", "Box.handle", "typed", "dflt"} <= names
    assert (rows["box.ts:dflt"]["start"], rows["box.ts:dflt"]["end"]) == (20, 22)
    assert (rows["box.ts:Box.make"]["start"], rows["box.ts:Box.make"]["end"]) == (5, 9)


def test_python_functions_inside_with_for_and_match_get_their_own_row(tmp_path: Path) -> None:
    (tmp_path / "w.py").write_text(
        "with open('x') as f:\n    def a():\n        return 1\nfor i in []:\n    def b():\n        return 2\n"
        "match 1:\n    case 1:\n        def c():\n            return 3\n", encoding="utf-8")
    assert {"w.py:a", "w.py:b", "w.py:c"} <= set(_scan(tmp_path))


def test_an_earlier_finding_is_not_reopened_by_a_later_merge(tmp_path: Path) -> None:
    rows = _rows(2)
    rows["src/a.py:f0"].update(verdict="finding", why="hallazgo 1")
    (tmp_path / "verdicts-02.jsonl").write_text(
        json.dumps({"id": "src/a.py:f1", "verdict": "ok", "why": "reads the card and stores it"}) + "\n", encoding="utf-8")
    assert inv._merge(tmp_path, rows) is True
    assert rows["src/a.py:f0"]["verdict"] == "finding"


def test_reasons_that_change_only_a_name_or_the_last_word_are_a_mold(tmp_path: Path) -> None:
    rows = _rows(20)
    names = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]
    lines = [{"id": f"src/a.py:f{i}", "verdict": "ok", "why": f"simple getter that returns field_{chr(97 + i)}"}
             for i in range(10)]
    lines += [{"id": f"src/a.py:f{10 + i}", "verdict": "ok", "why": f"number that gets counted {n}"}
              for i, n in enumerate(names)]
    (tmp_path / "verdicts-01.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    assert inv._merge(tmp_path, rows) is False
    assert all(r["verdict"] == "pending" for r in rows.values())


def test_seconds_must_be_finite(tmp_path: Path, capsys) -> None:
    rows = _rows(1)
    (tmp_path / "verdicts-01.jsonl").write_text(
        json.dumps({"id": "src/a.py:f0", "verdict": "finding", "why": "finding 1"}) + "\n", encoding="utf-8")
    full = dict.fromkeys(inv.FIELDS, "x") | {"id": "src/a.py:f0", "evidence": "read"}
    (tmp_path / "findings-01.jsonl").write_text(
        json.dumps(full | {"seconds": float("nan")}) + "\n" + json.dumps(full | {"seconds": float("inf")}) + "\n",
        encoding="utf-8")
    assert inv._merge(tmp_path, rows) is False
    assert capsys.readouterr().out.count("(seconds)") == 2


def test_a_zone_that_names_a_generated_folder_is_read_and_suffixes_ignore_case(tmp_path: Path) -> None:
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "make.JS").write_text("function gen() {\n  return 1;\n}\n", encoding="utf-8")
    (tmp_path / "run.bat").write_text("echo hello\n", encoding="utf-8")
    ledger = tmp_path / "ledger.jsonl"
    assert inv.main(["scan", str(tmp_path), "--only", "build", "--ledger", str(ledger)]) == 0
    assert "build/make.JS:gen" in inv.load(ledger)
    assert "run.bat:<file>" in _scan(tmp_path)


def test_honest_twins_that_name_their_own_function_are_kept(tmp_path: Path) -> None:
    fields = ["name", "age", "city", "phone", "email", "street", "country", "height", "weight", "color", "size", "kind"]
    rows = {f"src/p.py:Person.{f}": {"id": f"src/p.py:Person.{f}", "verdict": "pending", "why": ""} for f in fields}
    lines = [{"id": f"src/p.py:Person.{f}", "verdict": "ok", "why": f"Trivial getter: returns self.{f}."} for f in fields]
    (tmp_path / "verdicts-01.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    assert inv._merge(tmp_path, rows) is True
    assert all(r["verdict"] == "ok" for r in rows.values())


def test_evidence_written_in_spanish_is_read_as_its_english_label(tmp_path: Path) -> None:
    rows = _rows(3)
    (tmp_path / "verdicts-01.jsonl").write_text("".join(
        json.dumps({"id": f"src/a.py:f{i}", "verdict": "finding", "why": f"finding {i}"}) + "\n" for i in range(3)),
        encoding="utf-8")
    full = dict.fromkeys(inv.FIELDS, "x") | {"seconds": 1}
    lines = [full | {"id": f"src/a.py:f{i}", "evidence": e} for i, e in enumerate(("medido", "estimado", "leido"))]
    (tmp_path / "findings-01.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    assert inv._merge(tmp_path, rows) is True
