"""C7: `harness privacy scan` e `install-hook`, en repos de juguete. Los valores de prueba se arman por partes: este
fichero pasa el mismo escáner que el resto del árbol."""
from __future__ import annotations

import bz2
import hashlib
import io
import json
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import unicodedata
import zlib
from pathlib import Path
from urllib.parse import quote

import pytest

from harness import __main__ as cli
from harness.governance import privacy_scan as ps

REPO = Path(__file__).resolve().parents[1]
NOREPLY = "1+dev" + "@users.noreply.github.com"
WORD = "zorb" + "lax"  # el dato de la lista privada de juguete
B64 = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASC" + "q8Zt" * 8


def _mail(local: str, domain: str) -> str:
    return local + "@" + domain


def _win(name: str, sep: str = "\\") -> str:
    return "C:" + sep + "Users" + sep + name


def _allow(path: str, data: bytes) -> str:
    return f"{hashlib.sha256(data).hexdigest()} {path}"


def _kinds(text: str, deny: ps.Denylist = ps.NO_DENYLIST) -> set[str]:
    return {f.kind for f in ps.scan_text("f.txt", text, deny)}


# --- patrones genéricos: cada uno con lo que casa y lo que no ---------------------------------------------------------

_SK = "s" + "k-"
_GH = "gh" + "p_"
MATCH = [
    ("api_key", _SK + "a1" * 12),
    ("api_key", _SK + "ant-" + "api03-" + "Zx9_" * 6),
    ("api_key", _SK + "proj-" + "Zx9-" * 6),
    ("github_token", _GH + "a" * 36),
    ("github_token", "github" + "_pat_" + "11AB" * 8),
    ("github_token", 'line\\n' + _GH + "a" * 36),  # texto JSON: el salto de línea escapado no tapa el token
    ("aws_key", "AK" + "IA" + "ABCD1234" * 2),
    ("google_key", "AI" + "za" + "a1B2c" * 7),
    ("slack_token", "xo" + "xb-" + "1234567890-abc"),
    ("private_key", "-----BEGIN " + "PRIVATE KEY-----\n" + B64),
    ("private_key", "-----BEGIN RSA " + "PRIVATE KEY-----\r\nProc-Type: 4,ENCRYPTED\r\nDEK-Info: X,1\r\n\r\n" + B64),
    ("private_key", '{"k": "-----BEGIN ' + "PRIVATE KEY-----" + "\\n" + B64 + '"}'),  # cuenta de servicio en JSON
    ("bearer_token", "Authorization: " + "Bear" + "er " + "a1b2c3d4" * 4),
    ("jwt", "ey" + "J" + "hbGciOiJI" + ".ey" + "J" + "zdWIiOiIx" + "." + "c2lnbmF0dXJl"),
    ("secret_assignment", "pass" + 'word = "' + 'hunter2hunter2"'),
    ("secret_assignment", "DB_PASS" + "WORD: '" + "hunter2hunter2'"),
    ("secret_assignment", '\\"api' + '_key\\": \\"' + 'q1w2e3r4t5y6\\"'),
    ("email", "write to " + _mail("ana.perez", "correo.co")),
    ("email", _mail("noreply.ana", "correo.co")),
    ("email", _mail("git", "git.acme-corp.co") + ":owner/repo.git"),  # dice en qué empresa trabaja alguien
    ("email", _mail("git", "github.com.acme-corp.co") + ":owner/repo.git"),
    ("user_path", _win("ana") + "\\x"),
    ("user_path", _win("ana", "\\\\")),
    ("user_path", _win("ana", "/").lower()),
    ("user_path", "/c/Us" + "ers/ana/x"),
    ("user_path", "/Us" + "ers/ana"),
    ("user_path", "cd /ho" + "me/ana/repo"),
    ("user_path", "C--Us" + "ers-ana-repo"),
    ("user_path", _win("<ana>")),
    # Las mismas rutas como las escriben una URL, un JSON, WSL, Cygwin y las carpetas de Claude Code.
    ("user_path", _win("ana", "%5C")),
    ("user_path", "c%3A%2FUs" + "ers%2Fana"),
    ("user_path", "file:///C%3A/Us" + "ers/ana"),
    ("user_path", "%2Fho" + "me%2Fana%2Fx"),
    ("user_path", "x\\nc:/us" + "ers/ana"),
    ("user_path", "/c/us" + "ers/ana"),
    ("user_path", "/mnt/c/us" + "ers/ana"),
    ("user_path", "/cygdrive/c/Us" + "ers/ana"),
    ("user_path", "/var/ho" + "me/ana"),
    ("user_path", "//wsl.localhost/Ubuntu/ho" + "me/ana"),
    ("user_path", "//wsl$/Ubuntu-24.04/ho" + "me/ana"),
    ("user_path", "vscode-remote://wsl%2Bubuntu/ho" + "me/ana"),
    ("user_path", "\\/Us" + "ers\\/ana"),
    ("user_path", "\\/ho" + "me\\/ana\\/x"),
    ("user_path", "~/.claude/projects/-ho" + "me-ana-repo"),
    ("user_path", "-Us" + "ers-ana-repo"),
    ("user_path", "projects/-Us" + "ers-ana"),
    ("github_token", "token%3D" + _GH + "a" * 36),
    ("github_token", "%22" + _GH + "a" * 36),
    ("github_token", "\\u0022" + _GH + "a" * 36),
    ("private_key", "> -----BEGIN " + "PRIVATE KEY-----\n> " + B64),
    ("private_key", "# -----BEGIN " + "PRIVATE KEY-----\n# " + B64),
    ("private_key", " * -----BEGIN " + "PRIVATE KEY-----\n * " + B64),
    ("secret_assignment", "pass" + 'word = "' + 'correct horse battery"'),
    ("secret_assignment", "pass" + 'word = "' + '$ecr3tValue99"'),
    ("secret_assignment", "pass" + "word = \"" + "it's-hunter2\""),
    ("secret_assignment", "pass" + 'word = "' + 'letmeinplease"'),
    ("secret_assignment", "tok" + 'en = "' + "q8Zt+" * 120 + '"'),
    ("secret_assignment", "api" + '_key = "' + 'qWmZxRtYpLkJhGfD"'),  # sin dígitos, pero no son palabras
]
CLEAN = [
    "ta" + _SK + "a1" * 12,  # trozo de otra palabra
    "https://x.example/a" + _GH + "a" * 36,
    _SK + "fading-circle",
    _GH + "short",
    "XAK" + "IA" + "ABCD1234" * 2,
    "AI" + "za" + "corta",
    "xo" + "xb-1",
    "-----BEGIN " + "PRIVATE KEY-----",  # la cabecera sola no es una clave
    "-----BEGIN " + "PUBLIC KEY-----\n" + B64,
    "the bearer of this letter",
    "ey" + "J" + "hbGciOiJI.foo",
    "pass" + 'word = ""',
    "pass" + 'word = "${DB_PASS}"',
    "api" + '_key = "<your-key-here>"',
    "tokens = 4096",
    _mail("noreply", "anthropic.com"),
    _mail("someone", "example.com"),
    NOREPLY,
    _mail("git", "github.com") + ":owner/repo.git",
    _mail("git", "GitLab.com") + ":owner/repo.git",
    "ssh://" + _mail("git", "ssh.github.com") + ":443/owner/repo.git",
    "actions/checkout@v4",
    "pkg@1.2.3",
    "https://api.site.dev/v1/ho" + "me/ana",
    "docs/ho" + "me/ana",
    r"C:\\Us" + r"ers\\[^\\]+",  # una regex, no un nombre
    _win("%USERNAME%"),
    "/ho" + "me/$USER/x",
    "https://x.example/c/us" + "ers/ana",
    "--ho" + "me-dir x",
    "go to the -ho" + "me page",
    '"input_tok' + 'en": "nextToken"',
    '"tok' + 'en": "cache_read_input_tokens"',
    "pass" + 'word = "$password"',
    "pass" + 'word = "$(cat file.txt)"',
    "pass" + 'word = "$DB_PASS1"',
    "pass" + 'word = "$this->password"',
    '"pass' + 'word": "Enter your password"',
    'input("Pass' + 'word: ", default="")',
    'print("pass' + 'word: " + str(value) + " end")',
]


@pytest.mark.parametrize(("kind", "text"), MATCH)
def test_generic_pattern_matches(kind, text):
    assert kind in _kinds(text)


@pytest.mark.parametrize("text", CLEAN)
def test_generic_pattern_ignores(text):
    assert _kinds(text) == set()


@pytest.mark.parametrize("marker", ["<user>", "<username>", "USER", "you", "Public", "Default"])
def test_documentation_markers_are_not_findings(marker):
    for text in (_win(marker) + "\\x", "/ho" + f"me/{marker}/x", "/Us" + f"ers/{marker}", _win(marker) + "."):
        assert _kinds(text) == set()


def test_marker_list_is_literal():
    assert _kinds(_win("youssef")) == _kinds(_win("user")) == {"user_path"}


def test_current_user_is_never_a_marker(monkeypatch):
    monkeypatch.setenv("USERNAME", "ana")
    monkeypatch.setenv("USER", "ana")
    assert _kinds(_win("ana")) == {"user_path"}


def test_line_numbers_and_one_finding_per_line_and_kind():
    mail = _mail("ana", "correo.co")
    found = ps.scan_text("a.md", f"one\r\n{mail} {mail}\n\n{_win('ana')}\n", ps.NO_DENYLIST)
    assert [(f.where, f.line, f.kind) for f in found] == [("a.md", 2, "email"), ("a.md", 4, "user_path")]


def test_long_single_line_is_linear():
    """Una línea de 2 MB sin espacios (base64, JSON minificado) no dispara un retroceso cuadrático."""
    for blob in ("aB3" * 660_000, "a-" * 990_000, "-----BEGIN " * 180_000, "password" * 240_000, "a." * 990_000):
        t0 = time.perf_counter()
        ps.scan_text("big", blob, ps.NO_DENYLIST)
        assert time.perf_counter() - t0 < 5


# --- lista privada ---------------------------------------------------------------------------------------------------

def test_denylist_literal_and_regex():
    deny = ps.parse_denylist(f"# comment\n\n  {WORD}  \nre:proj-\\d+\na.b\n")
    assert len(deny) == 3
    assert _kinds(f"x{WORD.upper()}y", deny) == {"denylist"}
    assert _kinds("PROJ-42", deny) == {"denylist"}
    assert _kinds("axb proj-x", deny) == set()  # lo literal no es regex


@pytest.mark.parametrize(("text", "line"), [(f"ok\nre:({WORD}", 2), ("re:", 1), ("ok\n\nre:x*", 3)])
def test_bad_regex_is_usage_error_without_its_text(text, line):
    with pytest.raises(ps.ScanError) as err:
        ps.parse_denylist(text)
    assert f"line {line}" in str(err.value)
    assert WORD not in str(err.value) and "x*" not in str(err.value)


ACCENTED = "pe\u00f1a" + "rrubia"


@pytest.mark.parametrize("entry", [ACCENTED, unicodedata.normalize("NFD", ACCENTED), "re:" + ACCENTED,
                                   "re:" + unicodedata.normalize("NFD", ACCENTED)])
@pytest.mark.parametrize("form", ["plain", "nfd", "upper", "json", "nested json", "url", "nested url", "python", "html"])
def test_denylist_accents_match_in_every_spelling(entry, form):
    text = {
        "plain": ACCENTED,
        "nfd": unicodedata.normalize("NFD", ACCENTED),
        "upper": unicodedata.normalize("NFD", ACCENTED.upper()),
        "json": json.dumps(ACCENTED),
        "nested json": json.dumps(json.dumps(ACCENTED)),
        "url": quote(ACCENTED),
        "nested url": quote(quote(ACCENTED)),
        "python": ascii(ACCENTED),
        "html": ACCENTED.replace("\u00f1", "&ntilde;"),
    }[form]
    found = ps.scan_text("f", f"%0A \\u000a one\n{text}\n", ps.parse_denylist(entry))
    assert [(f.line, f.kind) for f in found] == [(2, "denylist")]  # un salto escapado no mueve las líneas


FULL = ACCENTED + " de la " + WORD
BREAKS = {
    "line break": "\n", "windows line break": "\r\n", "old mac line break": "\r", "blank line": "\n\n", "indent": "\n      ",
    "spaces": "    ", "tab": "\t", "no-break space": "\u00a0", "narrow space": "\u202f", "wide space": "\u3000",
    "zero width": "\u200b", "zero width and space": " \u200b", "soft hyphen and break": "\u00ad\n", "braille blank": "\u2800",
    "filler": "\u3164", "line separator": "\u2028", "escaped break": "\\n", "html": "&nbsp;", "json": "\\u00a0", "url": "%20",
    "quoted": "\n> ", "quoted twice": "\n> > ", "python comment": "\n    # ", "c comment": "\n * ", "c++ comment": "\n// ",
    "sql comment": "\n-- ", "table": "\n| ",
}


@pytest.mark.parametrize("gap", BREAKS.values(), ids=BREAKS.keys())
def test_a_name_of_several_words_matches_however_it_is_broken(gap):
    deny = ps.parse_denylist(FULL)
    found = ps.scan_text("f", "one\nby " + FULL.upper().replace(" ", gap) + " x\n", deny)
    assert (found[0].line, {f.kind for f in found}) == (2, {"denylist"})


@pytest.mark.parametrize("entry", [FULL, WORD])
@pytest.mark.parametrize("hidden", ["\u200b", "\u00ad", "\u2060", "\ufeff", "\u202e", "\ufe0f", "\u034f", "&shy;", "\\u200b"])
def test_an_invisible_character_inside_a_word_hides_nothing(entry, hidden):
    text = "one\n" + entry[:3] + hidden + entry[3:-2] + hidden + entry[-2:]
    assert [(f.line, f.kind) for f in ps.scan_text("f", text, ps.parse_denylist(entry))] == [(2, "denylist")]
    assert [(f.line, f.kind) for f in ps.scan_text("f", text, ps.parse_denylist("re:" + entry))] == [(2, "denylist")]


def test_an_entry_is_read_without_its_own_odd_spaces():
    for entry in (FULL.replace(" ", "\u00a0"), FULL.replace(" ", "  "), FULL.replace("de", "d\u200be")):
        assert _kinds(f"by {FULL}", ps.parse_denylist(entry)) == {"denylist"}
    with pytest.raises(ps.ScanError, match="line 2"):  # vacía, casaría con todo
        ps.parse_denylist("ok\n\u200b\u2060\n")


@pytest.mark.parametrize("text", [
    FULL.replace(" ", ""), FULL.replace(" ", ", "), FULL.replace(" ", ".\n"), FULL.replace("de ", ""), FULL.replace(" ", "\nx ")])
def test_words_that_are_not_together_are_not_the_entry(text):
    assert _kinds(text, ps.parse_denylist(FULL)) == set()


def test_several_words_are_found_in_bytes_and_hidden_in_the_output():
    deny = ps.parse_denylist(FULL)
    broken = FULL.replace(" ", "\r\n")
    for data in (b"\x00" + broken.encode(), b"\x00\x01" + broken.encode("utf-16-le"), b"\x01" + broken.encode("cp1252")):
        assert "denylist" in {f.kind for f in ps.scan_content("f", "f", data, frozenset(), deny)}
    for shown in (broken, FULL.replace(" ", "\u00a0"), FULL.replace("la", "l\u200ba")):
        assert WORD not in ps.redact(f"docs/{shown}.md", deny)


def test_broken_names_take_linear_time():
    deny = ps.parse_denylist(f"a b\n{FULL}\nde la cruz")
    for blob in ("a" + " " * 2_000_000, "a \n > " * 300_000, "a" + "\n # " * 500_000, "a\u200b" * 900_000, "de la " * 330_000,
                 "a" + "\\" * 2_000_000, "a\n" + "-" * 2_000_000):
        t0 = time.perf_counter()
        ps.scan_text("big", blob, deny)
        assert time.perf_counter() - t0 < 5


def test_names_are_compared_in_one_unicode_form(repo, tmp_path, capsys):
    _commit(repo, unicodedata.normalize("NFD", ACCENTED) + ".md", "x")
    deny = tmp_path / "d.txt"
    deny.write_text(ACCENTED, encoding="utf-8")
    rc, out, err = _scan(capsys, "--denylist", deny)
    assert rc == 1 and len(out) == 1 and out[0].endswith(":0: denylist")
    assert "rrubia" not in out[0] + err


def test_names_that_are_not_utf8_are_read_too(repo, tmp_path, capsys):
    """En el árbol, en la historia y, si el contenido ya estaba, en la lista de nombres nuevos."""
    _commit(repo, "a.md", "x")
    row = b"100644 " + _blob(repo, b"x").encode() + b"\t" + ACCENTED.encode("cp1252") + b".md\0"
    subprocess.run(["git", "update-index", "-z", "--index-info"], cwd=repo, input=row, check=True)
    _git(repo, "commit", "-m", "x")
    deny = tmp_path / "d.txt"
    deny.write_text(ACCENTED, encoding="utf-8")
    assert len(_scan(capsys, "--denylist", deny)[1]) == 1
    assert len(_scan(capsys, "--denylist", deny, "--history")[1]) == 2


@pytest.mark.parametrize("encoding", ["utf-8", "cp1252", "cp850"])
def test_one_invalid_byte_does_not_change_how_the_rest_is_read(encoding):
    data = "line one\n".encode() + ACCENTED.encode(encoding) + b"\n\xff tail\n"
    found = ps.scan_content("f", "f", data, frozenset(), ps.parse_denylist(ACCENTED))
    assert [(f.line, f.kind) for f in found] == [(2, "denylist")]


@pytest.mark.parametrize("eol", ["\n", "\r\n", "\r"])
def test_regex_anchors_work_by_line(eol):
    deny = ps.parse_denylist(f"re:^{WORD}$")
    assert [f.line for f in ps.scan_text("f", eol.join(["one", WORD, "three"]), deny)] == [2]
    assert ps.scan_text("f", eol.join(["one", WORD + "x", "x" + WORD]), deny) == []
    with pytest.raises(ps.ScanError, match="empty"):
        ps.parse_denylist("re:^$")


@pytest.mark.parametrize("data", [(WORD + "\n").encode("utf-16-le"), (WORD + "\n").encode("utf-16"),
                                  f"{WORD}\rother".encode(), f"ok\n\ufeff{WORD}".encode(), f"{WORD}\x08".encode()])
def test_badly_encoded_denylist_is_a_usage_error(repo, tmp_path, capsys, data):
    """Cargada a medias no casaría con nada y el escaneo daría limpio."""
    _commit(repo, "a.md", WORD)
    deny = tmp_path / "d.txt"
    deny.write_bytes(data)
    rc, out, err = _scan(capsys, "--denylist", deny)
    assert (rc, out) == (2, []) and WORD not in err and "UTF-8" in err


def test_empty_denylist_is_an_error():
    with pytest.raises(ps.ScanError, match="no entries"):
        ps.parse_denylist("# only a comment\n")


# --- CLI sobre un repo de juguete ------------------------------------------------------------------------------------

def _git(cwd: Path, *args: str, check: bool = True, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, env={**os.environ, **env}, capture_output=True, text=True,
                          encoding="utf-8", check=check)


@pytest.fixture(autouse=True)
def _no_overlay(monkeypatch):
    monkeypatch.setenv("HARNESS_OVERLAY", "none")
    for var in [v for v in os.environ if v.startswith("GIT_")]:
        monkeypatch.delenv(var)


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-b", "main")
    _git(work, "config", "user.email", NOREPLY)
    _git(work, "config", "user.name", "dev")
    _git(work, "config", "core.autocrlf", "false")
    monkeypatch.chdir(work)
    return work


@pytest.fixture()
def denylist(tmp_path):
    f = tmp_path / "private" / "denylist.txt"
    f.parent.mkdir()
    f.write_text(f"# owner\n{WORD}\n", encoding="utf-8")
    return f


def _commit(work: Path, name: str, content: str | bytes, msg: str = "change", **env: str) -> str:
    path = work / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    _git(work, "add", "-A")
    _git(work, "commit", "-m", msg, **env)
    return _git(work, "rev-parse", "HEAD").stdout.strip()


def _scan(capsys, *args: object) -> tuple[int, list[str], str]:
    capsys.readouterr()
    try:
        rc = cli.main(["privacy", "scan", *map(str, args)])
    except SystemExit as exc:
        rc = int(exc.code or 0)
    out = capsys.readouterr()
    return rc, out.out.splitlines(), out.err


def test_scan_tree_reports_place_and_kind_never_the_value(repo, denylist, capsys):
    mail = _mail("ana", "correo.co")
    _commit(repo, "a.md", f"hi\n{mail}\n")
    _commit(repo, f"docs/{WORD}.md", f"about {WORD}\n")
    (repo / "untracked.md").write_text(mail, encoding="utf-8")
    rc, out, err = _scan(capsys, "--denylist", denylist)
    assert rc == 1
    assert out == ["a.md:2: email", "docs/[redacted].md:0: denylist", "docs/[redacted].md:1: denylist"]
    assert mail not in err and WORD not in err
    rc, out, _ = _scan(capsys)  # sin lista: solo lo genérico
    assert (rc, out) == (1, ["a.md:2: email"])


def test_scan_works_from_a_subfolder_and_reads_the_working_tree(repo, monkeypatch, capsys):
    _commit(repo, "a.md", "clean\n")
    _commit(repo, "sub/b.md", "clean\n")
    assert _scan(capsys)[0] == 0
    (repo / "a.md").write_text(_mail("ana", "correo.co"), encoding="utf-8")
    monkeypatch.chdir(repo / "sub")
    assert _scan(capsys)[:2] == (1, ["a.md:1: email"])


def test_tracked_file_missing_on_disk_is_read_from_the_index(repo, capsys):
    _commit(repo, "a.md", _mail("ana", "correo.co"))
    (repo / "a.md").unlink()
    assert _scan(capsys)[:2] == (1, ["a.md:1: email"])


def test_scan_tree_reads_what_would_be_published(repo, denylist, capsys):
    """El disco puede no ser lo que hay en `HEAD`: limpio sin confirmar, o dos nombres que Windows junta en uno."""
    _commit(repo, "a.md", f"one\n{WORD}\n")
    (repo / "a.md").write_text("clean\n", encoding="utf-8")
    assert _scan(capsys, "--denylist", denylist)[:2] == (1, ["HEAD:a.md:2: denylist"])
    _git(repo, "add", "a.md")
    assert _scan(capsys, "--denylist", denylist)[:2] == (1, ["HEAD:a.md:2: denylist"])
    _git(repo, "commit", "-m", "clean")
    (repo / "a.md").write_text(f"{WORD}\n", encoding="utf-8")
    _git(repo, "add", "a.md")
    (repo / "a.md").write_text("clean\n", encoding="utf-8")
    assert _scan(capsys, "--denylist", denylist)[:2] == (1, ["index:a.md:1: denylist"])
    _git(repo, "commit", "-m", "dirty")
    _git(repo, "rm", "--cached", "-f", "a.md")
    assert _scan(capsys, "--denylist", denylist)[:2] == (1, ["HEAD:a.md:1: denylist"])
    _git(repo, "commit", "-m", "gone")
    assert _scan(capsys, "--denylist", denylist)[0] == 0


def _ssh_keygen() -> str:
    """El de git, si no está en el `PATH`."""
    found = shutil.which("ssh-keygen")
    if found is None and os.name == "nt":
        core = subprocess.run(["git", "--exec-path"], capture_output=True, text=True, check=True).stdout.strip()
        found = str(Path(core).parents[2] / "usr" / "bin" / "ssh-keygen.exe")
    return found or "ssh-keygen"


def _blob(work: Path, data: bytes) -> str:
    return subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=work, input=data, capture_output=True,
                          check=True).stdout.decode().strip()


def test_scan_tree_sees_names_that_collide(repo, denylist, capsys):
    _commit(repo, "a.md", "clean\n")
    _git(repo, "update-index", "--add", "--cacheinfo", f"100644,{_blob(repo, WORD.encode())},A.md")
    _git(repo, "commit", "-m", "case")
    _git(repo, "config", "core.protectNTFS", "false")
    rows = b"".join(b"100644 " + _blob(repo, body).encode() + b"\t" + name + b"\0"
                    for name, body in ((b"\xfe.txt", WORD.encode()), (b"\xff.txt", b"ok")))
    subprocess.run(["git", "update-index", "-z", "--index-info"], cwd=repo, input=rows, check=True)
    _git(repo, "commit", "-m", "not UTF-8")
    rc, out, _ = _scan(capsys, "--denylist", denylist)
    assert rc == 1 and sorted(ln.rsplit(":", 2)[1:] for ln in out) == [["1", " denylist"]] * 2


def test_the_same_line_twice_in_a_file_is_two_findings(repo, capsys):
    _commit(repo, "a.md", f"{_mail('ana', 'correo.co')}\n" * 2)
    assert _scan(capsys)[:2] == (1, ["a.md:1: email", "a.md:2: email"])


def test_scan_tree_before_the_first_commit(repo, capsys):
    (repo / "a.md").write_text(_mail("ana", "correo.co"), encoding="utf-8")
    _git(repo, "add", "a.md")
    assert _scan(capsys)[:2] == (1, ["a.md:1: email"])


def test_allow_line_is_the_one_of_the_published_bytes(repo, capsys):
    """Con `autocrlf`, el disco tiene otros saltos que el objeto: la línea tiene que servir también en el CI y en el hook."""
    body = b"x\n" * (1024 * 1024 + 1)
    _commit(repo, "big.txt", body)
    (repo / "big.txt").write_bytes(body.replace(b"\n", b"\r\n"))
    rc, out, err = _scan(capsys)
    assert (rc, out) == (1, ["big.txt:0: unscannable"]) and _allow("big.txt", body) in err


def test_unscannable_and_privacy_allow(repo, capsys):
    _commit(repo, "data.zip", b"PK\x00\x01")
    _commit(repo, "big.txt", "x" * (2 * 1024 * 1024 + 1))
    _commit(repo, "limit.txt", "x" * (2 * 1024 * 1024))
    rc, out, err = _scan(capsys)
    assert (rc, out) == (1, ["big.txt:0: unscannable", "data.zip:0: unscannable"])
    lines = [ln.strip() for ln in err.splitlines() if re.match(r" +[0-9a-f]{64} ", ln)]  # lo que hay que copiar
    assert lines == [_allow("big.txt", (repo / "big.txt").read_bytes()), _allow("data.zip", b"PK\x00\x01")]
    _commit(repo, ".privacy-allow", f"# reviewed\n{lines[1]}\n")
    assert _scan(capsys)[:2] == (1, ["big.txt:0: unscannable"])
    _commit(repo, ".privacy-allow", "\n".join(lines))
    assert _scan(capsys)[0] == 0


def test_privacy_allow_is_for_one_version_of_one_file(repo, capsys):
    """Una versión nueva, u otro fichero, no los ha revisado nadie. Una ruta sin huella tampoco vale."""
    one = _allow("data.zip", b"PK\x00\x01")
    _commit(repo, ".privacy-allow", one + "\nother.zip\n")
    _commit(repo, "data.zip", b"PK\x00\x01")
    assert _scan(capsys)[0] == 0
    _commit(repo, "data.zip", b"PK\x00\x02")
    _commit(repo, "other.zip", b"PK\x00\x01")
    assert _scan(capsys)[:2] == (1, ["data.zip:0: unscannable", "other.zip:0: unscannable"])


def test_every_new_version_of_a_binary_is_reported(repo, capsys):
    """Si la segunda versión se callara por repetida, quien revisa solo vería la huella de la primera."""
    for body in (b"\x00one", b"\x00two"):
        _commit(repo, "data.bin", body)
    _, out, err = _scan(capsys, "--history")
    assert len([ln for ln in out if re.fullmatch(r"[0-9a-f]{10}:data\.bin:0: unscannable", ln)]) == 2
    assert all(_allow("data.bin", body) in err for body in (b"\x00one", b"\x00two"))


def test_git_lfs_pointer_is_unscannable(repo, capsys):
    _commit(repo, "v.mp4", "version https://git-lfs.github.com/spec/v1\noid sha256:00\nsize 9\n")
    assert _scan(capsys)[:2] == (1, ["v.mp4:0: unscannable"])


def test_privacy_allow_never_silences_a_value(repo, denylist, capsys):
    """También lo legible dentro de un fichero exento: en ASCII, en UTF-8 y en UTF-16, en cualquier alineación."""
    mail = _mail("ana.perez", "correo.co")
    big = "x\n" * (1024 * 1024) + mail
    bodies = {
        "text.md": (mail.encode(), ":1: email"),
        "big.txt": (big.encode(), f":{1024 * 1024 + 1}: email"),
        "zero.bin": (b"\x00\x01" + mail.encode(), ":0: email"),
        "le.bin": (mail.encode("utf-16"), ":0: email"),
        "be.bin": (b"\x00\x01\x02" + mail.encode("utf-16-be"), ":0: email"),
        "deny.bin": (b"\x00" + WORD.upper().encode(), ":0: denylist"),
        "deny16.bin": (b"\x01" + WORD.encode("utf-16-le"), ":0: denylist"),
        "deny16be.bin": (b"\x01\x02" + WORD.encode("utf-16-be"), ":0: denylist"),
    }
    _commit(repo, ".privacy-allow", "\n".join(_allow(name, body) for name, (body, _) in bodies.items()))
    for name, (body, _) in bodies.items():
        _commit(repo, name, body)
    assert _scan(capsys, "--denylist", denylist)[:2] == (1, sorted(name + want for name, (_, want) in bodies.items()))


def _pdf(text: bytes) -> bytes:
    return (b"%PDF-1.4\n1 0 obj<</Filter/FlateDecode>>stream\n" + zlib.compress(text) + b"\nendstream endobj\n%%EOF\n")


# Ninguno lleva un NUL en los primeros 8 KB: antes pasaban por texto limpio.
OPAQUE = {
    "pdf": _pdf(WORD.encode()),
    "pdf, all ASCII": b"%PDF-1.4\nstream\n" + b"9jqo^BlbD-BleB1DJ+*+F(f,q\n" * 9,
    "bz2": bz2.compress(b"abc" + WORD.encode()).replace(b"\x00", b"\x01"),
    "gzip header": b"\x1f\x8b\x08 looks like text",
    "control character": b"a line\nzor\x08b\n",
    "escape sequence": b"zor\x1b[0mb\n",
    "utf-16 tail": b"a line of ascii\n" * 600 + (WORD + "\r\n").encode("utf-16-le"),
    "nul at the end": b"a line of ascii\n" * 600 + b"\x00",
    "no text encoding": b"a line\n" * 20 + b"\x81\x8d\x8f",
    "mostly high bytes": "Привет, мир".encode("cp1251"),
}


@pytest.mark.parametrize("name", OPAQUE)
def test_what_cannot_be_read_is_never_clean(name):
    assert "unscannable" in {f.kind for f in ps.scan_bytes("f", "f", OPAQUE[name], frozenset(), ps.NO_DENYLIST)}


@pytest.mark.parametrize("body", ["tab\tform\ffeed\r\n", "\ufeffbom", "日本語 and ñandú", "the %PDF- signature"])
def test_plain_text_is_scannable(body):
    assert ps.scan_bytes("f", "f", body.encode(), frozenset(), ps.NO_DENYLIST) == []


def test_random_bytes_give_no_false_value():
    """Un binario revisado con un falso aviso dentro no tendría salida: nadie puede editarlo."""
    data = random.Random(7).randbytes(8 * 1024 * 1024)
    allow = ps.parse_allow(_allow("f", data).encode())
    assert ps.scan_bytes("f", "f", data, allow, ps.parse_denylist(WORD)) == []


def test_file_over_the_hard_limit_cannot_be_exempted(repo, monkeypatch, capsys):
    monkeypatch.setattr(ps, "MAX_READ_BYTES", 10)
    (repo / "tree").mkdir()
    (repo / "tree" / "huge.txt").write_text("x" * 11)
    (repo / "tree" / ".privacy-allow").write_text("")
    _, out, err = _scan(capsys, "--dir", repo / "tree")
    assert out == ["huge.txt:0: unscannable"] and "cannot be exempted" in err


def test_non_utf8_text_is_still_scanned(repo, tmp_path, capsys):
    _commit(repo, "latin.txt", "Peñaranda\n".encode("cp1252"))
    deny = tmp_path / "d.txt"
    deny.write_text("peñaranda\n", encoding="utf-8")
    assert _scan(capsys, "--denylist", deny)[:2] == (1, ["latin.txt:1: denylist"])


def test_scan_dir_outside_git(tmp_path, monkeypatch, capsys):
    tree = tmp_path / "tree"
    (tree / "sub").mkdir(parents=True)
    (tree / "sub" / "a.md").write_text("x\n" + _mail("ana", "correo.co"), encoding="utf-8")
    (tree / ".hidden").write_bytes(b"\x00")
    monkeypatch.chdir(tmp_path)
    assert _scan(capsys, "--dir", tree)[:2] == (1, [".hidden:0: unscannable", "sub/a.md:2: email"])
    (tree / ".privacy-allow").write_text(_allow(".hidden", b"\x00"), encoding="utf-8")
    (tree / "sub" / "a.md").unlink()
    assert _scan(capsys, "--dir", tree)[0] == 0


def test_scan_history_finds_what_the_tree_no_longer_has(repo, capsys):
    _commit(repo, "a.md", "top\n" + _mail("ana", "correo.co"))
    _commit(repo, "a.md", "clean\n")
    assert _scan(capsys)[0] == 0
    rc, out, _ = _scan(capsys, "--history")
    assert rc == 1 and len(out) == 1
    assert re.fullmatch(r"[0-9a-f]{10}:a\.md:2: email", out[0])


def test_scan_history_from_a_base_reads_only_what_is_new(repo, denylist, capsys):
    """Lo que ya estaba en la base no lo trae el PR; lo que entra y sale en dos de sus commits, sí."""
    _commit(repo, "old.md", _mail("ana", "correo.co"))
    _commit(repo, "old.md", "clean\n", GIT_AUTHOR_EMAIL=_mail("ana", "correo.co"))
    _git(repo, "branch", "base")
    _commit(repo, "a.md", f"{WORD}\n")
    assert _scan(capsys, "--history", "--metadata", "--base", "base", "--generic")[:2] == (0, [])
    _commit(repo, "a.md", "clean\n")
    _commit(repo, f"{WORD}.md", "clean\n")
    _git(repo, "rm", "-q", f"{WORD}.md")
    _git(repo, "commit", "-m", "gone")
    assert _scan(capsys, "--denylist", denylist)[0] == 0
    rc, out, _ = _scan(capsys, "--history", "--base", "base", "--denylist", denylist)
    assert rc == 1 and len(out) == 2 and {ln.rsplit(":", 2)[1] for ln in out} == {"0", "1"}


def test_base_is_checked(repo, capsys):
    _commit(repo, "a.md", "x\n")
    for args in (("--history", "--base=nowhere"), ("--history", "--base=--all"), ("--history", "--base="), ("--base=HEAD",)):
        rc, out, err = _scan(capsys, *args)
        assert (rc, out) == (2, []) and "--base" in err, args


def test_scan_metadata_accepts_only_github_noreply(repo, capsys):
    _commit(repo, "a.md", "x\n")
    assert _scan(capsys, "--metadata")[0] == 0
    sha = _commit(repo, "a.md", "y\n", GIT_AUTHOR_EMAIL=_mail("ana", "correo.co"))
    rc, out, err = _scan(capsys, "--metadata")
    assert (rc, out) == (1, [f"commit:{sha[:10]}:0: commit_email"])
    assert "git config user.email" in err
    sha = _commit(repo, "a.md", "z\n", GIT_COMMITTER_EMAIL=_mail("dev", "example.com"))
    assert f"commit:{sha[:10]}:0: commit_email" in _scan(capsys, "--metadata")[1]


def test_denylist_is_searched_in_the_noreply_address(repo, denylist, capsys):
    sha = _commit(repo, "a.md", "x\n", GIT_AUTHOR_EMAIL=f"1+{WORD}@users.noreply.github.com")
    assert _scan(capsys, "--metadata", "--denylist", denylist)[:2] == (1, [f"commit:{sha[:10]}:0: denylist"])
    assert _scan(capsys, "--metadata", "--generic")[0] == 0


def test_scan_metadata_reads_names_and_messages(repo, denylist, capsys):
    one = _commit(repo, "a.md", "x\n", GIT_AUTHOR_NAME=WORD)
    two = _commit(repo, "a.md", "y\n", msg=f"title\n\nabout {WORD}")
    out = _scan(capsys, "--metadata", "--denylist", denylist)[1]
    assert sorted(out) == sorted([f"commit:{one[:10]}:0: denylist", f"commit:{two[:10]}:3: denylist"])


# --- errores de uso: 2, y sin texto privado --------------------------------------------------------------------------

def test_usage_errors_exit_2_without_private_text(repo, tmp_path, denylist, monkeypatch, capsys):
    _commit(repo, "a.md", "x\n")
    bad = tmp_path / "private" / f"{WORD}.txt"
    cases = [("--denylist", bad), ("--dir", tmp_path / WORD), ("--denylist", denylist, "--generic"),
             ("--dir", repo, "--history"), ("--dir", repo, "--metadata")]
    bad_utf8 = tmp_path / "private" / "bad.txt"
    bad_utf8.write_bytes(WORD.encode() + b"\xff\xfe")
    bad_regex = tmp_path / "private" / "regex.txt"
    bad_regex.write_text(f"ok-entry\nre:({WORD}\n", encoding="utf-8")
    cases += [("--denylist", bad_utf8), ("--denylist", bad_regex), ("--denylist", tmp_path / "private")]
    for case in cases:
        rc, out, err = _scan(capsys, *case)
        assert (rc, out) == (2, []), case
        assert WORD not in err and err.strip(), case
    assert "line 2" in _scan(capsys, "--denylist", bad_regex)[2]
    monkeypatch.chdir(tmp_path)
    assert _scan(capsys)[0] == 2  # no es un repo


def test_internal_failure_exits_2_without_the_value(repo, monkeypatch, capsys):
    _commit(repo, "a.md", "x\n")

    def boom(*_a, **_k):
        raise RuntimeError(f"failed near {WORD}")

    monkeypatch.setattr(ps, "scan_text", boom)
    rc, out, err = _scan(capsys)
    assert (rc, out) == (2, [])
    assert WORD not in err and "RuntimeError" in err and "Traceback" not in err


def test_overlay_denylist_is_the_default(repo, tmp_path, monkeypatch, capsys):
    _commit(repo, "a.md", f"{WORD}\n")
    ov = tmp_path / "overlay"
    ov.mkdir()
    (ov / "overlay.toml").write_text("", encoding="utf-8")
    monkeypatch.setenv("HARNESS_OVERLAY", str(ov))
    rc, _, err = _scan(capsys)
    assert rc == 2 and "--generic" in err  # una capa sin lista no pasa por «limpio»
    (ov / "privacy").mkdir()
    (ov / "privacy" / "denylist.txt").write_text(WORD, encoding="utf-8")
    assert _scan(capsys)[:2] == (1, ["a.md:1: denylist"])
    assert _scan(capsys, "--generic")[0] == 0


def test_output_survives_a_narrow_console(repo, monkeypatch):
    _commit(repo, "ñandú-日本.md", _mail("ana", "correo.co"))
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="ascii"))
    assert cli.main(["privacy", "scan"]) == 1
    sys.stdout.flush()
    assert raw.getvalue().endswith(b".md:1: email" + os.linesep.encode())


# --- hook pre-push ---------------------------------------------------------------------------------------------------

@pytest.fixture()
def rig(repo, tmp_path, monkeypatch):
    """Repo con remoto desnudo local y un primer commit ya subido, antes de poner el hook."""
    bare = tmp_path / "remote.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(bare))
    _git(repo, "remote", "add", "origin", str(bare))
    _commit(repo, "a.md", "clean\n")
    _git(repo, "push", "origin", "main")
    return repo


def _install(*args: object) -> int:
    return cli.main(["privacy", "install-hook", *map(str, args)])


def _push(work: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return _git(work, "push", "origin", *args, check=False)


def _blocked(proc: subprocess.CompletedProcess[str], *kinds: str) -> None:
    text = proc.stdout + proc.stderr
    assert proc.returncode != 0, text
    assert WORD not in text
    for kind in kinds:
        assert f": {kind}" in text, text


def _passes(proc: subprocess.CompletedProcess[str]) -> None:
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_prepush_hook_blocks(rig, denylist):
    assert _install("--denylist", denylist) == 0
    _commit(rig, "a.md", "still clean\n")
    _passes(_push(rig, "main"))
    _commit(rig, "a.md", f"{WORD}\n")
    _commit(rig, "a.md", "removed later\n")  # quitarlo después no basta: el commit viaja igual
    _blocked(_push(rig, "main"), "denylist")


def test_prepush_new_branch_and_tag(rig, denylist):
    assert _install("--denylist", denylist) == 0
    _git(rig, "switch", "-c", "feat")
    _commit(rig, "b.md", "clean\n")
    _passes(_push(rig, "feat"))
    _commit(rig, "b.md", f"{WORD}\n")
    _blocked(_push(rig, "feat:other"), "denylist")
    _git(rig, "switch", "main")
    _git(rig, "tag", "-a", "v1", "-m", f"release {WORD}")
    _blocked(_push(rig, "v1"), "denylist")
    _blocked(_push(rig, f"main:refs/heads/x-{WORD}"), "denylist")  # el nombre de la rama también se publica


def test_prepush_branch_delete(rig, denylist):
    _git(rig, "push", "origin", f"main:{WORD}")
    assert _install("--denylist", denylist) == 0
    _passes(_push(rig, "--delete", WORD))


def test_prepush_force_push(rig, denylist):
    assert _install("--denylist", denylist) == 0
    _commit(rig, "a.md", "two\n")
    _passes(_push(rig, "main"))
    _git(rig, "reset", "--hard", "HEAD~1")
    _commit(rig, "a.md", f"{WORD}\n")
    _blocked(_push(rig, "--force", "main"), "denylist")
    _git(rig, "reset", "--hard", "HEAD~1")
    _commit(rig, "a.md", "three\n")
    _passes(_push(rig, "--force", "main"))


def test_prepush_ignores_stale_tracking_refs(rig, tmp_path, denylist):
    """`origin` repuntado a otro repo: las refs `origin/*` dicen «ya subido» y ese remoto no tiene nada."""
    _commit(rig, "a.md", f"{WORD}\n")
    _commit(rig, "a.md", "clean again\n")
    _push(rig, "main")
    fresh = tmp_path / "public.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(fresh))
    _git(rig, "remote", "set-url", "origin", str(fresh))
    assert _install("--denylist", denylist) == 0
    _blocked(_push(rig, "main"), "denylist")


def test_prepush_sees_renames_merges_and_binaries(rig, denylist):
    assert _install("--denylist", denylist) == 0
    start = _git(rig, "rev-parse", "HEAD").stdout.strip()
    _git(rig, "mv", "a.md", f"{WORD}.md")
    _git(rig, "commit", "-m", "rename")
    _blocked(_push(rig, "main"), "denylist")

    _git(rig, "reset", "--hard", start)
    _git(rig, "switch", "-c", "side")
    _commit(rig, "s.md", "side\n")
    _git(rig, "switch", "main")
    _commit(rig, "m.md", "main\n")
    _git(rig, "merge", "--no-ff", "--no-commit", "side")
    _commit(rig, "a.md", f"{WORD}\n", msg="evil merge")  # lo nuevo solo está en la unión
    _blocked(_push(rig, "main"), "denylist")
    _git(rig, "reset", "--hard", "HEAD~1")
    _git(rig, "merge", "--no-ff", "--no-commit", "side")
    _git(rig, "mv", "a.md", f"{WORD}.md")  # y un nombre, también
    _git(rig, "commit", "-m", "evil rename")
    _blocked(_push(rig, "main"), "denylist")

    _git(rig, "reset", "--hard", start)
    _commit(rig, "data.bin", b"\x00\x01")
    _blocked(_push(rig, "main"), "unscannable")
    _commit(rig, ".privacy-allow", _allow("data.bin", b"\x00\x01"))
    _passes(_push(rig, "main"))


def test_the_git_settings_of_the_user_do_not_change_what_is_read(repo, tmp_path, denylist, capsys):
    """Con `log.showSignature`, git mete el nombre de quien firmó delante del primer fichero de cada commit; con
    `diff.ignoreSubmodules`, calla el nombre de un submódulo."""
    key = tmp_path / "key"
    subprocess.run([_ssh_keygen(), "-q", "-t", "ed25519", "-N", "", "-C", "x", "-f", str(key)], check=True)
    signer = _mail("ana", "correo.co")
    (tmp_path / "allowed").write_text(f"{signer} {key.with_suffix('.pub').read_text()}", encoding="utf-8")
    for name, value in {"gpg.format": "ssh", "user.signingkey": f"{key.as_posix()}.pub", "commit.gpgsign": "true",
                        "gpg.ssh.allowedSignersFile": (tmp_path / "allowed").as_posix(), "log.showSignature": "true",
                        "diff.ignoreSubmodules": "all"}.items():
        _git(repo, "config", name, value)
    head = _commit(repo, "a.md", "clean\n")
    assert signer in _git(repo, "log", "-1").stdout  # el control: aquí git sí lo enseña
    _git(repo, "mv", "a.md", "b.md")
    _git(repo, "commit", "-m", "rename")
    assert _scan(capsys, "--history")[:2] == (0, [])
    _git(repo, "update-index", "--add", "--cacheinfo", f"160000,{head},{WORD}")
    _git(repo, "commit", "-m", "submodule")
    _git(repo, "rm", "--cached", "-q", WORD)
    _git(repo, "commit", "-m", "without it")
    assert _scan(capsys, "--history", "--denylist", denylist)[:2] == (1, ["[redacted]:0: denylist"])


def test_prepush_can_publish_the_removal_of_a_name(rig, denylist):
    _commit(rig, f"{WORD}.md", "clean\n")
    _push(rig, "main")
    assert _install("--denylist", denylist) == 0
    _git(rig, "rm", f"{WORD}.md")
    _git(rig, "commit", "-m", "remove file")
    _passes(_push(rig, "main"))


def test_prepush_reads_the_objects_that_travel_not_their_replacements(rig, denylist):
    assert _install("--denylist", denylist) == 0
    dirty = _commit(rig, "a.md", f"{WORD}\n")
    clean = _git(rig, "commit-tree", "HEAD~1^{tree}", "-p", "HEAD~1", "-m", "clean").stdout.strip()
    _git(rig, "replace", dirty, clean)
    _blocked(_push(rig, "main"), "denylist")


def test_prepush_checks_commit_email(rig, denylist):
    assert _install("--denylist", denylist) == 0
    _commit(rig, "a.md", "x\n", GIT_AUTHOR_EMAIL=_mail("ana", "correo.co"))
    _blocked(_push(rig, "main"), "commit_email")


def test_prepush_fails_closed(rig, tmp_path, denylist):
    assert _install("--denylist", denylist) == 0
    _commit(rig, "a.md", "clean change\n")
    kept = denylist.read_bytes()
    denylist.unlink()
    proc = _push(rig, "main")
    _blocked(proc)
    assert "privacy install-hook" in proc.stderr
    denylist.write_bytes(kept)
    hook = rig / ".git" / "hooks" / "pre-push"
    text = hook.read_text(encoding="utf-8")
    hook.write_text(text.replace(Path(sys.executable).as_posix(), "/no/such/python"), encoding="utf-8", newline="\n")
    proc = _push(rig, "main")
    _blocked(proc)
    assert "privacy install-hook" in proc.stderr
    hook.write_text(text, encoding="utf-8", newline="\n")
    _passes(_push(rig, "main"))


def test_prepush_missing_object_is_an_error(rig, monkeypatch, capsys):
    """Un clon parcial no puede decir que está limpio lo que no tiene."""
    _commit(rig, "b.md", "only here\n")
    blob = _git(rig, "rev-parse", "HEAD:b.md").stdout.strip()
    sha = _commit(rig, "b.md", "later\n")
    stored = rig / ".git" / "objects" / blob[:2] / blob[2:]
    stored.chmod(0o666)
    stored.unlink()
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"refs/heads/main {sha} refs/heads/main {'0' * 40}\n"))
    rc, out, err = _scan(capsys, "--pre-push", "origin", rig.parent / "remote.git")
    assert (rc, out) == (2, []) and "error: " in err


def test_prepush_malformed_ref_line_is_an_error(rig, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO("refs/heads/main abc\n"))
    assert _scan(capsys, "--pre-push", "origin", "url")[0] == 2


def test_prepush_unreachable_remote_scans_everything(rig, monkeypatch, capsys):
    _commit(rig, "a.md", _mail("ana", "correo.co"))
    sha = _commit(rig, "a.md", "clean\n")
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"HEAD^{{/some text}} {sha} refs/heads/new {'0' * 40}\n"))
    rc, out, _ = _scan(capsys, "--pre-push", "origin", str(rig / "nowhere"))
    assert rc == 1 and out[0].endswith(":a.md:1: email")


def test_prepush_cuts_off_a_remote_that_never_answers(rig, monkeypatch, capsys):
    """Matar solo a `git` deja vivo a su `git-remote-http`, que tiene la salida abierta: el tope no se cumplía."""
    monkeypatch.setattr(ps, "REMOTE_TIMEOUT_S", 2)
    _commit(rig, "a.md", _mail("ana", "correo.co"))
    sha = _commit(rig, "a.md", "clean\n")
    with socket.create_server(("127.0.0.1", 0)) as server:
        server.settimeout(30)
        accepted: list[socket.socket] = []
        thread = threading.Thread(target=lambda: accepted.append(server.accept()[0]))
        thread.start()
        monkeypatch.setattr(sys, "stdin", io.StringIO(f"refs/heads/main {sha} refs/heads/new {'0' * 40}\n"))
        t0 = time.perf_counter()
        rc, out, _ = _scan(capsys, "--pre-push", "origin", f"http://127.0.0.1:{server.getsockname()[1]}/x.git")
        assert time.perf_counter() - t0 < 20
        thread.join()
    with accepted[0] as peer:  # el hijo que tenía la conexión también murió
        peer.settimeout(10)
        try:
            while peer.recv(65536):
                pass
        except ConnectionError:
            pass
    assert rc == 1 and out[0].endswith(":a.md:1: email")  # sin saber qué tiene el remoto, se mira todo


def test_prepush_many_tags_take_the_same_processes_as_one(rig, denylist, monkeypatch, capsys):
    head = _git(rig, "rev-parse", "HEAD").stdout.strip()
    stdin = "".join(f"tag v{i}\nfrom {head}\ntagger dev <{NOREPLY}> 1 +0000\ndata 1\nx\n" for i in range(200))
    subprocess.run(["git", "fast-import", "--quiet"], cwd=rig, input=stdin.encode(), check=True)
    _git(rig, "tag", "-a", "-m", f"about {WORD}", "w1")
    refs = _git(rig, "for-each-ref", "--format=%(refname) %(objectname)", "refs/tags").stdout.splitlines()
    started: list[object] = []

    class Counting(subprocess.Popen):
        def __init__(self, *args, **kwargs):
            started.append(args)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", Counting)
    monkeypatch.setattr(sys, "stdin", io.StringIO("".join(f"{r} {r.split()[0]} {'0' * 40}\n" for r in refs)))
    rc, out, _ = _scan(capsys, "--denylist", denylist, "--pre-push", "origin", rig.parent / "remote.git")
    assert rc == 1 and [ln.split(":", 2)[2] for ln in out] == ["1: denylist"]
    assert len(refs) == 201 and len(started) < 15


def test_prepush_checks_the_tagger_email(rig, denylist):
    assert _install("--denylist", denylist) == 0
    _git(rig, "tag", "-a", "-m", "release", "v1", GIT_COMMITTER_EMAIL=_mail("ana", "correo.co"))
    _blocked(_push(rig, "v1"), "commit_email")


def test_prepush_tag_of_a_file_or_a_folder(rig, denylist):
    assert _install("--denylist", denylist) == 0
    _git(rig, "tag", "file", _blob(rig, b"clean"))
    _git(rig, "tag", "-a", "-m", "folder", "folder", "HEAD^{tree}")
    _passes(_push(rig, "file", "folder"))
    _git(rig, "tag", "dirty", _blob(rig, WORD.encode()))
    _blocked(_push(rig, "dirty"), "denylist")


def test_prepush_reads_privacy_allow_from_what_is_pushed(rig, denylist):
    """No de la rama que esté puesta, que puede tener una exención que el PR no trae."""
    assert _install("--denylist", denylist) == 0
    _git(rig, "switch", "-c", "feat")
    _commit(rig, "data.bin", b"\x00\x01")
    _git(rig, "switch", "main")
    _commit(rig, ".privacy-allow", _allow("data.bin", b"\x00\x01"))
    _blocked(_push(rig, "feat"), "unscannable")
    _git(rig, "switch", "feat")
    _commit(rig, ".privacy-allow", _allow("data.bin", b"\x00\x01"))
    _git(rig, "switch", "--orphan", "other")
    _passes(_push(rig, "feat"))


def test_hook_runs_from_another_repo_with_its_own_harness_package(rig, denylist):
    """El repo que se sube puede traer un paquete `harness` distinto: el hook usa el suyo, no el del `cwd`."""
    assert _install("--denylist", denylist) == 0
    _commit(rig, "harness/__init__.py", "")
    _commit(rig, "harness/__main__.py", "print('fake')\n")
    _commit(rig, "a.md", f"{WORD}\n")
    _blocked(_push(rig, "main"), "denylist")


def test_hook_only_trusts_the_harness_it_was_installed_with(rig, tmp_path, denylist):
    """Si su carpeta ya no está, `import harness` puede dar con otra copia del equipo, de otra versión."""
    code = tmp_path / "code"
    shutil.copytree(REPO / "harness", code / "harness", ignore=shutil.ignore_patterns("__pycache__"))
    ps.install_hook(code, denylist, chain=False)
    _commit(rig, "a.md", "clean change\n")
    other = code.rename(tmp_path / "moved")
    proc = _push(rig, "main")
    _blocked(proc)
    assert "moved or deleted" in proc.stderr and "privacy install-hook" in proc.stderr
    assert "Findings listed above" not in proc.stderr
    other.rename(code)

    module = code / "harness" / "governance" / "privacy_scan.py"
    source = module.read_bytes()
    module.write_bytes(b"def broken(:\n")
    proc = _push(rig, "main")
    _blocked(proc)
    assert "could not start (SyntaxError)" in proc.stderr and "privacy install-hook" in proc.stderr
    assert "Traceback" not in proc.stderr and str(tmp_path / "code") not in proc.stderr
    module.write_bytes(source)

    init = code / "harness" / "__init__.py"
    source = init.read_bytes()
    init.write_bytes(b"def broken(:\n")  # está donde estaba: decir que se movió manda a buscar lo que no es
    proc = _push(rig, "main")
    _blocked(proc)
    assert "could not start (SyntaxError)" in proc.stderr and "moved or deleted" not in proc.stderr
    init.write_bytes(source)
    _passes(_push(rig, "main"))


def test_hook_says_when_python_loads_another_harness(rig, tmp_path, denylist):
    """Una carpeta sin `__init__.py` pierde ante un paquete entero que venga después en la ruta de Python."""
    code = tmp_path / "code"
    (code / "harness").mkdir(parents=True)
    (code / "sitecustomize.py").write_text(f"import sys\nsys.path.append({str(REPO)!r})\n", encoding="utf-8")
    ps.install_hook(code, denylist, chain=False)
    _commit(rig, "a.md", "clean change\n")
    proc = _push(rig, "main")
    _blocked(proc)
    assert "moved or deleted" not in proc.stderr and "another harness" in proc.stderr


def test_install_hook_refuses_a_foreign_hook_unless_chained(rig, denylist, capsys):
    hook = rig / ".git" / "hooks" / "pre-push"
    hook.write_text('#!/bin/sh\ncat > seen.txt\necho "$1" >> seen.txt\n[ ! -f stop ]\n', encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    before = hook.read_bytes()
    assert _install("--denylist", denylist) == 2
    assert hook.read_bytes() == before and "--chain" in capsys.readouterr().err
    assert _install("--denylist", denylist, "--chain") == 0
    assert (hook.parent / "pre-push.local").read_bytes() == before
    _commit(rig, "a.md", "clean change\n")
    (rig / "stop").write_text("")
    assert _push(rig, "main").returncode != 0  # el previo sigue pudiendo frenar
    (rig / "stop").unlink()
    _passes(_push(rig, "main"))
    seen = (rig / "seen.txt").read_text(encoding="utf-8")
    assert "refs/heads/main" in seen and seen.rstrip().endswith("origin")
    _commit(rig, "a.md", f"{WORD}\n")
    _blocked(_push(rig, "main"), "denylist")
    assert _install("--denylist", denylist) == 0  # reinstalar el propio no pide --chain ni pierde el encadenado
    assert (hook.parent / "pre-push.local").read_bytes() == before


def test_chain_treats_a_hook_without_an_interpreter_line_as_git_does(rig, denylist, capsys):
    """Sin `#!`, git de Windows no puede correrlo y frena el push, y el de POSIX se lo da a `sh`. Encadenarlo no puede
    convertirlo en un hook que se salta con un aviso."""
    hooks = rig / ".git" / "hooks"
    hook, saved = hooks / "pre-push", hooks / "pre-push.local"
    body = b"echo ran > ran.txt\nexit 1\n"
    hook.write_bytes(body)
    hook.chmod(0o755)
    _commit(rig, "a.md", "clean change\n")
    assert _push(rig, "main").returncode != 0  # el control: git solo, con el hook ajeno
    ran_by_git = (rig / "ran.txt").exists()
    assert ran_by_git == (os.name != "nt")
    if ran_by_git:
        assert _install("--denylist", denylist, "--chain") == 0
        (rig / "ran.txt").unlink()
        assert _push(rig, "main").returncode != 0 and (rig / "ran.txt").exists()
        return
    capsys.readouterr()
    assert _install("--denylist", denylist, "--chain") == 2
    assert "#!" in capsys.readouterr().err and hook.read_bytes() == body and not saved.exists()
    hook.unlink()
    assert _install("--denylist", denylist) == 0
    saved.write_bytes(body)  # alguien lo cambia después, o venía de una versión que no lo miraba
    proc = _push(rig, "main")
    assert proc.returncode != 0 and "pre-push.local" in proc.stderr


def test_install_hook_chain_never_overwrites_a_saved_hook(rig, denylist):
    hooks = rig / ".git" / "hooks"
    for name in ("pre-push", "pre-push.local"):
        (hooks / name).write_text(f"#!/bin/sh\n# {name}\n", encoding="utf-8")
    assert _install("--denylist", denylist, "--chain") == 2
    assert "# pre-push.local" in (hooks / "pre-push.local").read_text(encoding="utf-8")


def test_install_hook_needs_a_valid_list_or_generic(rig, tmp_path, denylist, capsys):
    hook = rig / ".git" / "hooks" / "pre-push"
    assert _install() == 2 and "--generic" in capsys.readouterr().err
    assert _install("--denylist", tmp_path / "missing.txt") == 2
    assert not hook.exists()
    assert _install("--generic") == 0
    _commit(rig, "a.md", _mail("ana", "correo.co"))
    _blocked(_push(rig, "main"), "email")


def test_install_hook_refuses_a_hooks_folder_outside_git_dir(rig, denylist, capsys):
    """`core.hooksPath` en el árbol (husky) publicaría la ruta de la lista; uno global tocaría todos los repos."""
    _git(rig, "config", "core.hooksPath", ".husky")
    assert _install("--denylist", denylist) == 2
    assert "core.hooksPath" in capsys.readouterr().err
    assert not (rig / ".husky").exists()


def test_install_hook_from_a_worktree(rig, tmp_path, denylist, monkeypatch):
    wt = tmp_path / "wt"
    _git(rig, "worktree", "add", "-b", "wt", str(wt))
    monkeypatch.chdir(wt)
    assert _install("--denylist", denylist) == 0
    assert (rig / ".git" / "hooks" / "pre-push").is_file()
    _commit(wt, "w.md", f"{WORD}\n")
    _blocked(_push(wt, "wt"), "denylist")
