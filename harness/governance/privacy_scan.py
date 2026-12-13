"""Escaneo de privacidad (C7): `harness privacy scan` y el hook `pre-push` de `harness privacy install-hook`.

Nunca debe pasar que un valor hallado o un texto de la lista privada salga por la pantalla: la salida es
`ruta:línea: tipo`, las rutas se tachan y ningún error cita lo que leyó. Todo lo que no se puede revisar cuenta como
hallazgo (`unscannable`) o como error (2), nunca como limpio."""

from __future__ import annotations

import hashlib
import html
import os
import re
import shlex
import subprocess
import sys
import unicodedata
import warnings
from bisect import bisect_left
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Iterator

from harness.execution.resources import stream_in_job_object

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_READ_BYTES = 100 * 1024 * 1024  # GitHub no admite un fichero mayor
REMOTE_TIMEOUT_S = 30
LFS_POINTER = b"version https://git-lfs"  # el contenido real viaja aparte y aquí no se ve
ALLOW_FILE = ".privacy-allow"
OVERLAY_DENYLIST = Path("privacy") / "denylist.txt"
HOOK_MARKER = "# harness-privacy-pre-push"
CHAINED_HOOK = "pre-push.local"
REDACTED = "[redacted]"
# Marcadores de documentación; lista cerrada: el usuario actual nunca entra.
USER_MARKERS = frozenset({"<user>", "<username>", "USER", "you", "Public", "Default"})

_Span = tuple[int, int]


class ScanError(Exception):
    """El escaneo no se pudo hacer (salida 2). Su texto se imprime: no lleva rutas, valores ni entradas de la lista."""


@dataclass(frozen=True)
class Finding:
    where: str
    line: int  # 0 = el nombre, la identidad de un commit o el fichero entero
    kind: str
    allow_line: str = ""  # la línea de `.privacy-allow` que exime este `unscannable`


# --- patrones genéricos ----------------------------------------------------------------------------------------------

# Límite a la izquierda: evita trozos de URL. El `\n` escapado de un JSON cuenta como límite, o taparía el token.
_LEFT = r"(?:(?<![A-Za-z0-9_])|(?<=\\[nrt]))"
_NAME = r"(<[^<>\r\n]{1,40}>|\w[\w.~-]*)"
# (trozos en minúscula sin los que no puede casar, patrón)
_USER_PATH = (
    (("users",), re.compile(
        r"(?i)(?:(?:(?<![A-Za-z0-9])|(?<=\\[nrt]))[a-z]:[\\/]{1,8}|\\{1,8})users[\\/]{1,8}" + _NAME)),
    (("\\home",), re.compile(r"(?i)\\{1,8}home\\{1,8}" + _NAME)),
    # `/users/` en minúscula y sin letra de unidad es una ruta de una API, no un disco.
    (("/home/", "/users/"), re.compile(
        r"(?:(?<![\w.-])|(?<=\\[nrt]))(?:(?:/var)?/home|(?:/mnt)?/Users|"
        r"(?i:(?:/mnt|/cygdrive|/host_mnt)?/[a-z]/users))/" + _NAME)),
    (("wsl",), re.compile(
        r"(?i)(?://wsl(?:\.localhost|\$)/[^/\s]{1,64}|\bwsl\+[\w.-]{1,64})/home/" + _NAME)),
    # Carpetas de proyecto de Claude Code, que son la ruta con guiones.
    (("--users-",), re.compile(r"(?i)(?<![A-Za-z0-9])[a-z]--Users-(\w+)")),
    (("-home-", "-users-"), re.compile(r"(?<![\w-])-(?:home|Users)-(\w+)(?=-)")),
    (("-home-", "-users-"), re.compile(r"(?<=[\\/])-(?:home|Users)-(\w+)")),
)
_EMAIL_DOMAIN = re.compile(r"(?<=[\w.%+-])@((?:[A-Za-z0-9-]{1,63}\.){1,8}[A-Za-z]{2,24})(?![A-Za-z0-9-])")
_EMAIL_LOCAL = re.compile(r"[\w.%+-]+$")
# `git@` es el usuario de ssh de estos servicios, no una persona. En otro dominio dice en qué empresa trabaja alguien.
_PUBLIC_GIT_HOSTS = frozenset({"github.com", "ssh.github.com", "gist.github.com", "gitlab.com", "altssh.gitlab.com",
                               "bitbucket.org", "codeberg.org"})
_RESERVED_DOMAIN = re.compile(r"(?i)(?:^|\.)(?:example\.(?:com|org|net)|example|test|invalid|localhost)$")
_KEY_HEADER = re.compile(r"-----BEGIN (?:[A-Z]{2,9} ){0,2}PRIVATE KEY(?: BLOCK)?-----")
_KEY_BODY = re.compile(r"[A-Za-z0-9+/=]{40}")
_ASSIGNMENT = re.compile(
    r"(?i)(password|passwd|secret|token|api[_-]?key)(?:\\?[\"'])?\s{0,8}[:=]\s{0,8}\\?([\"'])"
    r"((?:(?!\\?\2)[^\r\n]){8,4000})\\?\2")
_VARIABLE = r"\$(?:[{(]|env:|[A-Za-z_]+(?:->[A-Za-z_]+)*$|[A-Z][A-Z0-9_]*(?:$|[/\\:@]))"
_PLACEHOLDER = re.compile(r"[<{%*\[]|" + _VARIABLE + r"|.*(?:\.\.\.|…)")
_LETTERS = re.compile(r"[A-Za-z]+(?:[_.-][A-Za-z]+)*")
_HUMP = re.compile(r"[A-Z]?[a-z]+|[A-Z]+")


def _regex(pattern: str) -> Callable[[str], Iterator[_Span]]:
    compiled = re.compile(pattern)
    return lambda text: (m.span() for m in compiled.finditer(text))


def _private_keys(text: str) -> Iterator[_Span]:
    """Cabecera seguida de material de clave, con saltos reales o escapados. La cabecera sola no es un secreto."""
    for m in _KEY_HEADER.finditer(text):
        tail = text[m.end():m.end() + 2000].replace("\\r", "").replace("\\n", "\n")
        for raw in tail.split("\n")[:12]:
            line = raw.strip(" \t\r\"'+>#*;\\")  # citada en un correo, en un comentario o en una cadena
            if _KEY_BODY.match(line):
                yield m.span()
                break
            if line and ":" not in line:
                break


def _emails(text: str) -> Iterator[_Span]:
    for m in _EMAIL_DOMAIN.finditer(text):
        local = _EMAIL_LOCAL.search(text, max(0, m.start() - 64), m.start())
        domain = m.group(1).lower()
        name = local.group().lower() if local is not None else ""
        if name in {"", "noreply", "no-reply"} or name == "git" and domain in _PUBLIC_GIT_HOSTS:
            continue
        if domain == "users.noreply.github.com" or _RESERVED_DOMAIN.search(domain):
            continue
        if re.match(r"\d(?:\.\d)?x\.", domain):  # `icon@2x.png`
            continue
        yield local.start(), m.end()


def _user_paths(text: str) -> Iterator[_Span]:
    lowered = text.lower()
    for needles, pattern in _USER_PATH:
        for m in pattern.finditer(text) if any(n in lowered for n in needles) else ():
            name = m.group(1)
            if name not in USER_MARKERS and name.rstrip(".-_~") not in USER_MARKERS:
                yield m.span(1)


def _looks_secret(key: str, value: str) -> bool:
    if _PLACEHOLDER.match(value):
        return False
    if key[0] in "pP" or key.lower() == "secret":
        if not re.search(r"\s", value):
            return True
        # Una frase puede ser la clave; el código entre dos cadenas, o el texto de un campo que la pide, no.
        asks = re.search(r"(?i)passw|contraseña|secret", value) and not re.search(r"\d", value)
        return re.fullmatch(r"[^\s,;:.+)\]}&|?].*\S", value) is not None and not asks
    if re.search(r"\s", value):  # un token no lleva espacios
        return False
    # `"token": "nextToken"` son palabras; un token de solo letras cambia de mayúscula cada poco.
    return not (_LETTERS.fullmatch(value) and len(_HUMP.findall(value)) * 3 <= len(value))


def _assignments(text: str) -> Iterator[_Span]:
    return (m.span(3) for m in _ASSIGNMENT.finditer(text) if _looks_secret(m.group(1), m.group(3)))


# (tipo, trozos en minúscula sin los que no puede casar, buscador). Los trozos ahorran pasar cada regex por todo el árbol.
_RULES: tuple[tuple[str, tuple[str, ...], Callable[[str], Iterable[_Span]]], ...] = (
    ("api_key", ("sk-",), _regex(
        _LEFT + r"sk-(?:[A-Za-z0-9]{20,}|(?:ant|proj|live|test|svcacct|admin|or)-[A-Za-z0-9_-]{16,})")),
    ("github_token", ("gh", "github_pat_"), _regex(
        _LEFT + r"(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("aws_key", ("akia", "asia"), _regex(_LEFT + r"(?:AKIA|ASIA)[0-9A-Z]{16}(?![0-9A-Za-z])")),
    ("google_key", ("aiza",), _regex(_LEFT + r"AIza[0-9A-Za-z_-]{35}")),
    ("slack_token", ("xox",), _regex(_LEFT + r"xox[abeoprs]-[A-Za-z0-9-]{10,}")),
    ("private_key", ("private key",), _private_keys),
    ("bearer_token", ("bearer",), _regex(
        r"(?i)(?<![a-z0-9_])bearer[ \t]{1,4}(?=[a-z._~+/=-]{0,60}[0-9])[a-z0-9._~+/=-]{20,}")),
    ("jwt", (".eyj",), _regex(_LEFT + r"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    ("secret_assignment", ("passw", "secret", "token", "api"), _assignments),
    ("email", ("@",), _emails),
    ("user_path", ("users", "home"), _user_paths),
)


# --- formas de escribir un mismo texto ---------------------------------------------------------------------------------

# Empieza por una clase de caracteres, y no por una alternativa, para que `re` salte de una a otra: diez veces más rápido.
_ESCAPE = re.compile(
    r"[%\\&](?:(?<=%)(?P<percent>[0-9A-Fa-f]{2}(?:%[0-9A-Fa-f]{2})*)"
    r"|(?<=\\)\\{0,15}(?:(?P<bytes>x[0-9A-Fa-f]{2}(?:\\{1,16}x[0-9A-Fa-f]{2})*)|u(?P<unit>[0-9A-Fa-f]{4})|(?P<slash>/))"
    r"|(?<=&)(?:#[0-9]{1,7}|#[xX][0-9A-Fa-f]{1,6}|[A-Za-z][A-Za-z0-9]{1,31});)")
_ESCAPE_DEPTH = 3  # un JSON o una URL dentro de otro


def _unescape_one(m: re.Match[str]) -> str:
    if m["percent"] or m["bytes"]:
        raw = bytes.fromhex(re.sub(r"[%\\x]", "", m[0]))
        text = _decode(raw)
    elif m["unit"]:
        text = chr(int(m["unit"], 16))
    else:
        text = m["slash"] or html.unescape(m[0])
    return re.sub(r"[\r\n]", " ", text)  # los números de línea no se mueven


# Lo que no se ve al leer: formato, selectores de variante y rellenos en blanco.
_INVISIBLE = re.compile("[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e\u2060-\u206f\u2800\u3164"
                        "\ufe00-\ufe0f\ufeff\uffa0\ufff9-\ufffb\U0001d173-\U0001d17a\U000e0000-\U000e0fff]+")


def _views(text: str) -> list[str]:
    """`text` en NFC y, si los lleva, también sin escapes (`%5C`, `\\u00f1`, `\\/`, `&ntilde;`) y sin caracteres invisibles:
    quitados, por si parten una palabra, y como espacios, por si separan dos. Mismas líneas en todas."""
    text = unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))
    plain = text
    for _ in range(_ESCAPE_DEPTH):
        before, plain = plain, _ESCAPE.sub(_unescape_one, plain)
        if plain == before:
            break
    views = [text] if plain == text else [text, unicodedata.normalize("NFC", plain)]
    if _INVISIBLE.search(plain):
        views += [unicodedata.normalize("NFC", _INVISIBLE.sub(gap, plain)) for gap in ("", " ")]
    return views


def _fold(text: str) -> str:
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", text).casefold())


# --- lista privada ---------------------------------------------------------------------------------------------------

# Lo que puede ir entre dos palabras de una entrada: espacios, saltos, también escritos `\n`, y la marca de cita, comentario
# o tabla con que empieza la línea siguiente. Cada trozo empieza distinto y no se devuelve (`+`): el tiempo es lineal.
_GAP = r"(?:[^\S\n]++|\n[\s>#*/|;%-]*+|\\++[nrt])++"


class _Literal:
    """Una entrada literal, ya plegada."""

    __slots__ = ("words", "pattern")

    def __init__(self, entry: str) -> None:
        self.words = tuple(entry.split())
        self.pattern = re.compile(_GAP.join(map(re.escape, self.words)), re.IGNORECASE)

    def decomposed(self) -> _Literal:
        return _Literal(unicodedata.normalize("NFD", " ".join(self.words)))

    def find(self, folded: str) -> list[int]:
        if len(self.words) == 1:
            return _find_all(folded, self.words[0])
        return [m.start() for m in self.pattern.finditer(folded)] if all(w in folded for w in self.words) else []


class Denylist:
    """Entradas literales y regex de la lista privada. Sin `repr`: un traceback no debe enseñarla."""

    __slots__ = ("_literals", "_patterns")

    def __init__(self, literals: Iterable[_Literal] = (), patterns: Iterable[re.Pattern[str]] = ()) -> None:
        self._literals = tuple(literals)
        self._patterns = tuple(patterns)

    def __len__(self) -> int:
        return len(self._literals) + len(self._patterns)

    def lines(self, text: str, folded: str) -> Iterator[int]:
        """Líneas con una entrada. `text` sale de `_views` y `folded` de `_fold`, que conserva los saltos de línea."""
        for lit in self._literals:
            yield from _line_numbers(folded, lit.find(folded))
        for pat in self._patterns:
            yield from _line_numbers(text, [m.start() for m in pat.finditer(text)])

    def matches(self, text: str) -> bool:
        return any(True for view in _views(text) for _ in self.lines(view, _fold(view)))

    def in_bytes(self, text: str) -> bool:
        """Como `matches`, para la lectura a ciegas de un binario: normalizar megas de azar tarda minutos."""
        folded = text.casefold()
        return (any(form.find(folded) for lit in self._literals for form in (lit, lit.decomposed()))
                or any(pat.search(text) for pat in self._patterns))

    def redact(self, text: str) -> str:
        for lit in self._literals:
            text = lit.pattern.sub(REDACTED, text)
        for pat in self._patterns:
            text = pat.sub(REDACTED, text)
        return text


NO_DENYLIST = Denylist()


def _find_all(text: str, needle: str) -> list[int]:
    out, pos = [], text.find(needle)
    while pos != -1:
        out.append(pos)
        pos = text.find(needle, pos + len(needle))
    return out


def _line_numbers(text: str, starts: list[int]) -> Iterator[int]:
    if starts:
        newlines = _find_all(text, "\n")
        for start in starts:
            yield bisect_left(newlines, start) + 1


def parse_denylist(text: str) -> Denylist:
    literals: list[_Literal] = []
    patterns: list[re.Pattern[str]] = []
    for number, raw in enumerate(text.split("\n"), 1):
        entry = raw.strip()
        if not entry or entry.startswith("#"):
            continue
        if not entry.startswith("re:"):
            literals.append(_Literal(_fold(_INVISIBLE.sub("", entry))))
            if not literals[-1].words:
                raise ScanError(f"denylist line {number}: the entry has no visible text")
            continue
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                pattern = re.compile(unicodedata.normalize("NFC", entry[3:].strip()), re.IGNORECASE | re.MULTILINE)
        except (re.error, OverflowError, RecursionError):
            pattern = None
        if pattern is None:
            raise ScanError(f"denylist line {number}: invalid regular expression")
        if pattern.search(""):
            raise ScanError(f"denylist line {number}: the regular expression matches empty text")
        patterns.append(pattern)
    if not literals and not patterns:
        raise ScanError("the denylist has no entries")
    return Denylist(literals, patterns)


# Restos de un UTF-16 sin marca, de dos ficheros pegados o de saltos solo CR: esas entradas no casarían nunca.
_BAD_DENYLIST = re.compile(r"[^\t\n\f\r -\U0010ffff]|[\x7f-\x9f\ufeff\ufffd]|\r(?!\n)")


def load_denylist(path: Path) -> Denylist:
    try:
        text = Path(path).read_bytes().decode("utf-8-sig")
    except OSError as exc:
        reason = type(exc).__name__
    except UnicodeDecodeError:
        reason = "it is not valid UTF-8"
    else:
        if not _BAD_DENYLIST.search(text):
            return parse_denylist(text)
        reason = "it has control characters or odd line breaks; save it as UTF-8 text, one entry per line"
    raise ScanError(f"cannot read the denylist ({reason})")


# --- escaneo de un texto ---------------------------------------------------------------------------------------------

def scan_text(where: str, text: str, deny: Denylist) -> list[Finding]:
    """Hallazgos de `text`, uno por línea y tipo."""
    hits: set[tuple[int, str]] = set()
    for view in _views(text):
        folded = _fold(view)
        for kind, needles, find in _RULES:
            if any(n in folded for n in needles):
                hits.update((line, kind) for line in _line_numbers(view, [start for start, _ in find(view)]))
        hits.update((line, "denylist") for line in deny.lines(view, folded))
    return [Finding(where, line, kind) for line, kind in sorted(hits)]


def scan_name(where: str, name: str, deny: Denylist) -> list[Finding]:
    """Hallazgos en un nombre (ruta, rama): también se publica. Línea 0."""
    return [Finding(where, 0, f.kind) for f in scan_text(where, name, deny)]


def redact(text: str, deny: Denylist) -> str:
    """`text` sin ningún valor que el escáner reconozca."""
    spans = sorted(span for _, _, find in _RULES for span in find(text))
    out, pos = [], 0
    for start, end in spans:
        if start >= pos:
            out += [text[pos:start], REDACTED]
        pos = max(pos, end)
    clean = deny.redact("".join(out) + text[pos:])
    return REDACTED if scan_text("", clean, deny) else clean


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _readings(data: bytes) -> list[str]:
    """Las lecturas posibles de un texto, todas con las mismas líneas. Un solo byte inválido no dice en qué codificación
    está el resto: se busca en UTF-8 y en las dos de Windows en español (la consola escribe en cp850)."""
    try:
        return [data.decode("utf-8-sig")]
    except UnicodeDecodeError:
        return [data.decode(codec, "replace") for codec in ("utf-8-sig", "cp1252", "cp850")]


# Formatos que pueden ir enteros en caracteres imprimibles, o casi: los demás binarios los delata un byte de control.
_OPAQUE_MAGIC = re.compile(
    rb"(?:\xef\xbb\xbf)?\s{0,64}(?:%PDF-|%!PS|\{\\rtf|PK[\x03\x05]|\x1f\x8b|BZh[1-9]1AY&SY|\xfd7zXZ|7z\xbc\xaf|"
    rb"\x28\xb5\x2f\xfd|Rar!\x1a|\x89PNG|\xff\xd8\xff|GIF8[79]a)")
_CONTROL = re.compile(rb"[^\t\n\f\r -~\x80-\xff]")
_ASCII_BYTES = bytes(range(128))
_CP1252_HOLES = re.compile(rb"[\x81\x8d\x8f\x90\x9d]")
# Los buscadores genéricos solo miran tramos largos: un correo de 6 letras aparece por azar cada pocos MB de bytes.
_ASCII_RUN = re.compile(rb"[\t\n\r -~]{10,}")
_UTF16_RUN = re.compile(rb"(?:[\t\n\r -~]\x00){10,}|(?:\x00[\t\n\r -~]){10,}")


def _is_opaque(data: bytes) -> bool:
    """Si `data` no es un texto que se pueda leer entero: binario, comprimido, UTF-16 o de codificación desconocida."""
    if _OPAQUE_MAGIC.match(data) or _CONTROL.search(data):
        return True
    try:
        data.decode("utf-8")
        return False
    except UnicodeDecodeError:
        high = len(data.translate(None, _ASCII_BYTES))
        return high * 3 > len(data) or _CP1252_HOLES.search(data) is not None


def _opaque_kinds(data: bytes, deny: Denylist) -> set[str]:
    """Lo que se lee en los bytes crudos: la lista en cualquier codificación y los patrones en los tramos de texto."""
    runs = [r.decode("ascii") for r in _ASCII_RUN.findall(data)]
    runs += [r.replace(b"\0", b"").decode("ascii") for r in _UTF16_RUN.findall(data)]
    kinds = {f.kind for f in scan_text("", "\n".join(runs), deny)}
    readings = (bytes(data[skip:]).decode(codec, "replace") for skip, codec in (
        (0, "utf-8"), (0, "cp1252"), (0, "utf-16-le"), (1, "utf-16-le"), (0, "utf-16-be"), (1, "utf-16-be")))
    if len(deny) and any(deny.in_bytes(text) for text in readings):
        kinds.add("denylist")
    return kinds


def scan_content(where: str, path: str, data: bytes | None, allow: frozenset[str], deny: Denylist) -> list[Finding]:
    """Hallazgos del contenido de un fichero. `data` None = no se pudo leer o pasa de `MAX_READ_BYTES`.

    Estar en `allow` solo quita el `unscannable`: lo que se lee dentro se sigue buscando."""
    if data is None:
        return [Finding(where, 0, "unscannable")]
    found: list[Finding] = []
    opaque = _is_opaque(data)
    if opaque or len(data) > MAX_FILE_BYTES or data.startswith(LFS_POINTER):
        line = f"{hashlib.sha256(data).hexdigest()} {path}"
        if line not in allow:
            found.append(Finding(where, 0, "unscannable", line))
    if opaque:
        return found + [Finding(where, 0, kind) for kind in sorted(_opaque_kinds(data, deny))]
    hits = {f for text in _readings(data) for f in scan_text(where, text, deny)}
    return found + sorted(hits, key=lambda f: (f.line, f.kind))


def scan_bytes(where: str, path: str, data: bytes | None, allow: frozenset[str], deny: Denylist) -> list[Finding]:
    """Hallazgos de un fichero: su nombre y su contenido."""
    return scan_name(where, path, deny) + scan_content(where, path, data, allow, deny)


def _new_findings(seen: set[tuple[str, str, bytes]], where: str, path: str, data: bytes | None, allow: frozenset[str],
                  deny: Denylist) -> list[Finding]:
    """Hallazgos de una versión de `path` que no estaban en las anteriores: la misma línea vuelve en cada una."""
    found: list[Finding] = []
    keys: set[tuple[str, str, bytes]] = set()
    lines: list[bytes] | None = None
    for f in scan_bytes(where, path, data, allow, deny):
        if f.line:
            lines = lines if lines is not None else data.replace(b"\r\n", b"\n").replace(b"\r", b"\n").split(b"\n")
            key = (path, f.kind, lines[f.line - 1])
        else:
            key = (path, f.kind, f.allow_line.encode("utf-8", "replace"))
        keys.add(key)
        if key not in seen:
            found.append(f)
    seen |= keys
    return found


_ALLOW_LINE = re.compile(r"([0-9a-f]{64}) [ *]?(\S.*)")


def parse_allow(data: bytes) -> frozenset[str]:
    """Líneas `<sha256> <ruta>` de `.privacy-allow` (la forma de `sha256sum`). La huella ata el permiso a la versión que
    alguien revisó; una línea sin ella no exime de nada."""
    lines = (_ALLOW_LINE.fullmatch(ln.strip()) for ln in _decode(data).split("\n"))
    return frozenset(f"{m.group(1)} {m.group(2)}" for m in lines if m)


# --- git -------------------------------------------------------------------------------------------------------------

def _git_env() -> dict[str, str]:
    """Sin objetos reemplazados (`git replace`): lo que sube un push son los originales. Sin preguntar credenciales."""
    return {**os.environ, "GIT_NO_REPLACE_OBJECTS": "1", "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}


def _git_raw(root: Path, *args: str, stdin: bytes = b"") -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(["git", *args], cwd=root, input=stdin, capture_output=True, env=_git_env())
    except OSError as exc:
        reason = type(exc).__name__
    raise ScanError(f"cannot run git ({reason})")


def _git(root: Path, *args: str, stdin: bytes = b"") -> bytes:
    """Salida de git; si falla, `ScanError` sin su stderr, que puede citar rutas o refs."""
    proc = _git_raw(root, *args, stdin=stdin)
    if proc.returncode != 0:
        name = next((a for a in args if not a.startswith("-") and "=" not in a), "")
        raise ScanError(f"git {name} failed (exit {proc.returncode}); run it by hand to see why")
    return proc.stdout


def _repo_root(folder: Path | None = None) -> Path:
    proc = _git_raw(folder or Path.cwd(), "rev-parse", "--show-toplevel")
    if proc.returncode != 0:
        raise ScanError("this folder is not inside a git work tree; use --dir to scan a plain folder")
    return Path(proc.stdout.decode("utf-8").rstrip("\r\n"))


def _read_objects(root: Path, shas: Iterable[str], *, missing_ok: bool = False) -> Iterator[bytes]:
    """Contenido de cada objeto, en orden, con un solo `git cat-file --batch`. Uno que falta es un error, o vacío."""
    proc = subprocess.Popen(["git", "cat-file", "--batch"], cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, env=_git_env())
    assert proc.stdin is not None and proc.stdout is not None
    try:
        for sha in shas:
            proc.stdin.write(sha.encode() + b"\n")
            proc.stdin.flush()
            header = proc.stdout.readline().split()
            if missing_ok and header[-1:] == [b"missing"]:
                yield b""
                continue
            if len(header) != 3 or not header[2].isdigit():
                raise ScanError("git cat-file could not read an object")
            size = int(header[2])
            data = proc.stdout.read(size + 1)
            if len(data) != size + 1:
                raise ScanError("git cat-file ended early")
            yield data[:size]
    finally:
        proc.stdin.close()
        proc.stdout.close()
        proc.wait()


# --- alcances --------------------------------------------------------------------------------------------------------

def scan_dir(top: Path, deny: Denylist) -> list[Finding]:
    """Todo fichero de una carpeta, también los ocultos. No sigue enlaces: mira adónde apuntan."""
    if not top.is_dir():
        raise ScanError("--dir is not a folder")
    allow_file = top / ALLOW_FILE
    allow = parse_allow(allow_file.read_bytes()) if allow_file.is_file() else frozenset()
    found: list[Finding] = []

    def _fail(exc: OSError) -> None:
        raise exc

    for base, dirs, files in os.walk(top, onerror=_fail):
        links = [d for d in dirs if _is_link(Path(base) / d)]
        for name in files + links:
            path = Path(base) / name
            rel = path.relative_to(top).as_posix()
            found += scan_bytes(rel, rel, _read_file(path), allow, deny)
    return sorted(found, key=lambda f: (f.where, f.line, f.kind))


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _read_file(path: Path) -> bytes | None:
    """Contenido (de un enlace, su destino); None si pasa del tope o no se puede leer."""
    try:
        if _is_link(path):
            return os.readlink(path).encode("utf-8", "replace")
        return path.read_bytes() if path.stat().st_size <= MAX_READ_BYTES else None
    except (FileNotFoundError, NotADirectoryError):
        raise
    except OSError:
        return None


def _tree_rows(listing: bytes) -> Iterator[tuple[bytes, str, bool]]:
    """(ruta en bytes, objeto, es submódulo) de la salida `-z` de `ls-tree` o de `ls-files -s`."""
    for row in listing.split(b"\0"):
        if row:
            meta, _, raw = row.partition(b"\t")
            mode, *fields = meta.decode().split()
            yield raw, next(f for f in fields if len(f) >= 40), mode == "160000"


def _same_text(a: bytes, b: bytes) -> bool:
    return a == b or a.replace(b"\r\n", b"\n") == b.replace(b"\r\n", b"\n")


def scan_tree(root: Path, deny: Denylist) -> list[Finding]:
    """Los ficheros que sigue git: en `HEAD`, que es lo que se publica, en el índice y en el disco.

    `HEAD:` o `index:` delante de la ruta dicen que el disco tiene otra cosa. Las rutas se llevan en bytes: dos que no
    son UTF-8, o que solo cambian de mayúsculas, son ficheros distintos aunque el disco los junte."""
    versions: dict[bytes, dict[str, str]] = {}  # ruta -> objeto -> dónde está
    modules: set[bytes] = set()
    index = _git(root, "ls-files", "-s", "-z")
    head = _git_raw(root, "rev-parse", "--verify", "--quiet", "HEAD^{commit}").returncode == 0
    tree = _git(root, "ls-tree", "-r", "-z", "--full-tree", "HEAD") if head else b""
    for origin, listing in (("index", index), ("HEAD", tree)):
        for raw, sha, is_module in _tree_rows(listing):
            versions.setdefault(raw, {})
            if is_module:  # aquí solo viaja su commit
                modules.add(raw)
            else:
                versions[raw][sha] = origin
    tracked = {raw for raw, _, _ in _tree_rows(index)} - modules
    allow_file = root / ALLOW_FILE
    allow = parse_allow(allow_file.read_bytes()) if allow_file.is_file() else frozenset()
    found: list[Finding] = []
    objects = _read_objects(root, [sha for raw in sorted(versions) for sha in versions[raw]])
    for raw in sorted(versions):
        path = _decode(raw)
        blobs = [(origin, next(objects)) for origin in versions[raw].values()]
        seen: set[tuple[str, str, bytes]] = set()
        found += _new_findings(seen, path, path, b"", allow, deny)  # el nombre, también el de un submódulo
        missing, disk = False, None
        if raw in tracked:
            try:
                disk = _read_file(root / os.fsdecode(raw))
            except (FileNotFoundError, NotADirectoryError, UnicodeDecodeError):
                missing = True
            if not missing and (disk is None or not any(_same_text(disk, data) for _, data in blobs)):
                found += _new_findings(seen, path, path, disk, allow, deny)
        for origin, data in blobs:
            plain = missing or disk is not None and _same_text(disk, data)
            found += _new_findings(seen, path if plain else f"{origin}:{path}", path, data, allow, deny)
    return found


_IDENTITY = re.compile(r"(?m)^ ?(?:author|committer|tagger) (.*?) ?<([^<>\n]*)> -?\d+ [+-]\d+$")
_GITHUB_NOREPLY = re.compile(r"(?i)[^@\s]+@users\.noreply\.github\.com|noreply@github\.com")


def scan_commit_object(where: str, raw: str, deny: Denylist) -> list[Finding]:
    """Un commit o una etiqueta tal como los guarda git: identidades (solo el noreply de GitHub) y mensaje."""
    head, _, message = raw.partition("\n\n")
    found = scan_name(where, _IDENTITY.sub(r"\1", head), deny)
    if deny.matches(head):  # con los correos: el `noreply` de GitHub lleva el nombre de la cuenta
        found.append(Finding(where, 0, "denylist"))
    if any(not _GITHUB_NOREPLY.fullmatch(m.group(2)) for m in _IDENTITY.finditer(head)):
        found.append(Finding(where, 0, "commit_email"))
    return found + scan_text(where, message, deny)


def scan_commits(root: Path, include: Iterable[str], exclude: Iterable[str], allow: frozenset[str], deny: Denylist, *,
                 content: bool, metadata: bool) -> list[Finding]:
    """Lo que alcanzan `include` y no `exclude`: cada fichero y nombre nuevos (`content`), y cada commit y etiqueta
    (`metadata`). Se miran los objetos y no `git log -p`, que no enseña lo que solo entra en una unión."""
    include, not_in = list(include), "".join(f"^{x}\n" for x in exclude)
    listing = _git(root, "rev-list", "--objects", "--stdin", stdin=("\n".join(include) + "\n" + not_in).encode())
    typed = _git(root, "cat-file", "--batch-check=%(objecttype) %(objectname) %(rest)", stdin=listing)
    blobs: list[tuple[str, str]] = []
    heads: list[tuple[str, str]] = []
    for row in typed.split(b"\n"):
        kind, _, rest = row.decode("ascii", "replace").partition(" ")
        sha = rest.partition(" ")[0]
        if kind == "blob":
            blobs.append((sha, _decode(row.split(b" ", 2)[2]).rstrip("\r")))
        elif kind in ("commit", "tag"):
            heads.append((kind, sha))
        elif kind not in ("tree", ""):
            raise ScanError("git does not have every object to scan (shallow or partial clone?)")
    found: list[Finding] = []
    if metadata:
        for (kind, sha), raw in zip(heads, _read_objects(root, [s for _, s in heads])):
            for text in _readings(raw):
                found += scan_commit_object(f"{kind}:{sha[:10]}", text, deny)
        found = list(dict.fromkeys(found))
    if content:
        seen: set[tuple[str, str, bytes]] = set()
        for (sha, path), data in zip(blobs, _read_objects(root, [s for s, _ in blobs])):
            found += _new_findings(seen, f"{sha[:10]}:{path}", path, data, allow, deny)
        # Un fichero renombrado sin cambios no trae contenido nuevo, pero su nombre sí es nuevo. Sin los borrados: si
        # contaran, no se podría subir el commit que quita un nombre ya publicado.
        commits = _known_commits(root, include)  # una etiqueta puede ser de un fichero, y `git log` no la admite
        names = b""
        if commits:
            # Lo explícito gana a los ajustes del usuario: la firma se mezclaría con las rutas y un submódulo se callaría.
            names = _git(root, "-c", "log.showRoot=true", "log", "--format=", "--name-only", "-z", "--no-renames", "-c",
                         "--diff-filter=d", "--no-show-signature", "--ignore-submodules=none", "--stdin",
                         stdin=("\n".join(commits) + "\n" + not_in).encode())
        for path in sorted({_decode(n.strip(b"\n")) for n in names.split(b"\0")} - {""}):
            found += [f for f in scan_name(path, path, deny) if (path, f.kind, b"") not in seen]
    return found


def _remote_commits(root: Path, url: str) -> set[str]:
    """Lo que el remoto dice tener ahora. No se usan las refs `<remoto>/*` del clon: si `origin` apuntaba antes a un
    repo privado, dan por subido lo que el público nunca vio. Si no contesta, vacío: se revisa la historia entera."""
    lines: list[str] = []
    try:
        # Con el árbol de procesos entero: `git` deja la red a un hijo que, si sobrevive, retiene la salida sin tope.
        code, _ = stream_in_job_object(["git", "ls-remote", "--heads", "--tags", "--", url], stdin_file=Path(os.devnull),
                                       on_line=lines.append, timeout_s=REMOTE_TIMEOUT_S, cwd=root, env=_git_env())
    except subprocess.TimeoutExpired:
        return set()
    return {line.split("\t")[0] for line in lines if "\t" in line} if code == 0 else set()


def _known_commits(root: Path, shas: Iterable[str]) -> list[str]:
    rows = "".join(f"{s}^{{commit}}\n" for s in sorted(shas)).encode()
    out = _git(root, "cat-file", "--batch-check", stdin=rows).decode("utf-8", "replace")
    return [ln.split()[0] for ln in out.splitlines() if ln.split()[1:2] == ["commit"]]


def scan_push(root: Path, url: str, refs_text: str, deny: Denylist) -> list[Finding]:
    """Lo que sube un `git push`, leído de la entrada estándar del hook `pre-push`."""
    updates: list[tuple[str, str, str]] = []
    for line in refs_text.splitlines():
        if not line.strip():
            continue
        parts = line.rsplit(" ", 3)  # la ref local puede llevar espacios (`HEAD^{/texto}`)
        if len(parts) != 4 or not all(re.fullmatch(r"[0-9a-f]{40,64}", parts[i]) for i in (1, 3)):
            raise ScanError("cannot parse the refs that git sent to the pre-push hook")
        if parts[1].strip("0"):  # un borrado de rama no sube nada
            updates.append((parts[1], parts[2], parts[3]))
    if not updates:
        return []
    remote = {r for _, _, r in updates if r.strip("0")} | _remote_commits(root, url)
    exclude = _known_commits(root, remote) if remote else []
    found = [f for _, remote_ref, _ in updates for f in scan_name("ref", remote_ref, deny)]
    tips = sorted({sha for sha, _, _ in updates})
    # Todas las refs de una vez, con las exenciones de todas: cada una vale para un contenido, venga de donde venga.
    allow = frozenset().union(*(parse_allow(data) for data in _read_objects(
        root, [f"{sha}:{ALLOW_FILE}" for sha in tips], missing_ok=True)))
    found += scan_commits(root, tips, exclude, allow, deny, content=True, metadata=True)
    return list(dict.fromkeys(found))


# --- hook pre-push ---------------------------------------------------------------------------------------------------

# Corre `harness` solo si es el de la carpeta con que se instaló el hook, y sin enseñar rutas si no arranca. Sin comillas
# simples: va entre ellas en el guion de sh.
_LAUNCHER = """\
import os, runpy, sys
home = os.path.join(sys.argv.pop(1), "harness")
if not os.path.isdir(home):
    why = "the harness this hook was installed with is not there (moved or deleted?)"
else:
    try:
        import harness
        why = "Python loads another harness, not the one this hook was installed with"
        if os.path.samefile(os.path.dirname(harness.__file__ or home), home):
            why = "the scanner ended without a result"
            runpy.run_module("harness", run_name="__main__", alter_sys=True)
    except Exception as exc:
        why = f"the scanner could not start ({type(exc).__name__})"
print(f"harness: {why}", file=sys.stderr)
sys.exit(2)
"""


def hook_script(code_root: Path, denylist: Path | None) -> str:
    source = f"--denylist {shlex.quote(denylist.as_posix())}" if denylist is not None else "--generic"
    root = shlex.quote(code_root.as_posix())
    # Lo que git haría con él: el de POSIX se salta un hook sin permiso de ejecución; en Windows no hay tal permiso, lo que
    # falta es la línea `#!`, y git frena el push.
    unusable = (f'echo "harness: git cannot run {CHAINED_HOOK}: it has no #! line. Push blocked." >&2\n  exit 1'
                if os.name == "nt" else f'echo "harness: {CHAINED_HOOK} is not executable; skipped" >&2')
    # `-P`: el repo que se sube puede traer su propio paquete `harness` y no debe ser él quien se revise.
    return f"""#!/bin/sh
{HOOK_MARKER}
# Written by `harness privacy install-hook`. It holds private paths: never commit it.
refs=$(cat)
feed() {{ [ -z "$refs" ] || printf '%s\\n' "$refs"; }}
chained="$(dirname "$0")/{CHAINED_HOOK}"
if [ -x "$chained" ]; then
  feed | "$chained" "$@" || exit $?
elif [ -e "$chained" ]; then
  {unusable}
fi
feed | PYTHONPATH={root} {shlex.quote(Path(sys.executable).as_posix())} \\
  -P -X utf8 -c '{_LAUNCHER}' {root} privacy scan {source} --pre-push "$1" "$2"
rc=$?
[ "$rc" -eq 0 ] && exit 0
echo "harness: push blocked by the privacy scan (exit $rc)." >&2
if [ "$rc" -eq 1 ]; then
  echo "  Rewrite the commits listed above; deleting the data in a later commit is not enough." >&2
else
  echo "  The scan could not run. Fix the cause and run \\`harness privacy install-hook\\` again." >&2
fi
exit 1
"""


def _hook_dirs(root: Path) -> tuple[Path, Path]:
    """La carpeta común de git y la de los hooks que git corre, que `core.hooksPath` puede mover."""
    common, hooks = (Path(_git(root, "rev-parse", "--path-format=absolute", *what).decode("utf-8").rstrip("\r\n"))
                     .resolve() for what in (("--git-common-dir",), ("--git-path", "hooks")))
    return common, hooks


def _pushes_to(root: Path, repo: str) -> bool:
    """Si `origin` lee de `repo` (`owner/name`) o sube a él. Vale cualquier servidor: un alias de ssh no dice cuál es."""
    urls = b"\n".join(_git_raw(root, "remote", "get-url", *push, "--all", "origin").stdout for push in ((), ("--push",)))
    address = re.compile(r"(?im)^(?:[a-z][a-z+]*://[^/\r\n]+/|[^/:\r\n]{2,}:/?)" + re.escape(repo) + r"(?:\.git)?/?\r?$")
    return address.search(_decode(urls)) is not None


def hook_problem(folder: Path, public_repo: str | None) -> str | None:
    """Por qué un push del repo de `folder` saldría sin escanear, o None. Sin el hook instalado solo importa si su
    `origin` es `public_repo`: ahí, no poder comprobarlo también es un problema."""
    if not any((p / ".git").exists() for p in (folder, *folder.parents)):
        return None
    try:
        root = _repo_root(folder)
        common, hooks = _hook_dirs(root)
        target = hooks / "pre-push"
        installed, active = (path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
                             for path in (common / "hooks" / "pre-push", target))
        if "privacy scan" in active and "--pre-push" in active and os.access(target, os.X_OK):
            return None
        if public_repo and _pushes_to(root, public_repo):
            return "missing"
    except (ScanError, OSError):
        return "unreadable" if public_repo else None
    return "shut off" if HOOK_MARKER in installed else None


def install_hook(code_root: Path, denylist: Path | None, *, chain: bool) -> Path:
    """Escribe `.git/hooks/pre-push`. Uno ajeno no se pisa: con `chain` pasa a `pre-push.local` y corre primero."""
    root = _repo_root()
    if denylist is not None and denylist.is_relative_to(root.resolve()):
        raise ScanError("the denylist lives inside this repository; keep it outside so it can never be pushed")
    common, hooks = _hook_dirs(root)
    if not hooks.is_relative_to(common):
        raise ScanError("core.hooksPath points outside this repository's git folder; the hook would be shared or "
                        "committed. Unset it, or call `harness privacy scan --pre-push` from your own hook")
    target, saved = hooks / "pre-push", hooks / CHAINED_HOOK
    hooks.mkdir(parents=True, exist_ok=True)
    if target.exists() and HOOK_MARKER not in target.read_text(encoding="utf-8", errors="replace"):
        if not chain:
            raise ScanError("this repository already has a pre-push hook; pass --chain to keep it and run it first")
        if saved.exists():
            raise ScanError(f"{CHAINED_HOOK} already exists; move it away before using --chain")
        if os.name == "nt" and target.read_bytes()[:2] not in (b"#!", b"MZ"):
            raise ScanError("git cannot run the pre-push hook of this repository: its first line has to name its interpreter, "
                            "such as #!/bin/sh. Fix it before using --chain")
        target.rename(saved)
    target.write_text(hook_script(code_root, denylist), encoding="utf-8", newline="\n")
    target.chmod(0o755)
    return target


# --- CLI -------------------------------------------------------------------------------------------------------------

def _emit(text: str, stream) -> None:
    """Sin caracteres de control ni fallos de codificación: un nombre de fichero raro no puede romper el informe."""
    safe = "".join(c if c.isprintable() else c.encode("unicode_escape", "surrogatepass").decode() for c in text)
    encoding = getattr(stream, "encoding", None) or "utf-8"
    print(safe.encode(encoding, "backslashreplace").decode(encoding), file=stream)


def _denylist_path(explicit: str | None, generic: bool) -> Path | None:
    """La lista de `--denylist`, o la de la capa; None = solo patrones genéricos."""
    if explicit is not None:
        return Path(explicit).expanduser().resolve()
    if generic:
        return None
    from harness.execution.config import ConfigError, load_config

    try:
        overlay = load_config().overlay_root
    except ConfigError:
        overlay = False
    if overlay is False:
        raise ScanError("invalid harness config; run `harness config check`")
    if overlay is None:
        return None
    path = overlay / OVERLAY_DENYLIST
    if not path.is_file():
        raise ScanError(f"your overlay has no {OVERLAY_DENYLIST.as_posix()}; create it, or pass --generic to use only "
                        "the built-in patterns")
    return path


def _commit_of(root: Path, name: str) -> str:
    proc = _git_raw(root, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{name}^{{commit}}")
    if proc.returncode != 0:
        raise ScanError("git does not know the commit of --base; fetch it first")
    return proc.stdout.decode("ascii").strip()


def _run_scan(args) -> int:
    if args.dir is not None and (args.history or args.metadata or args.pre_push):
        raise ScanError("--dir cannot be combined with --history, --metadata or --pre-push")
    if args.base is not None and (args.pre_push or not (args.history or args.metadata)):
        raise ScanError("--base needs --history or --metadata")
    path = _denylist_path(args.denylist, args.generic)
    deny = load_denylist(path) if path is not None else NO_DENYLIST
    if args.dir is not None:
        found = scan_dir(Path(args.dir), deny)
    elif args.pre_push:
        found = scan_push(_repo_root(), args.pre_push[1], sys.stdin.read(), deny)
    else:
        root = _repo_root()
        found = scan_tree(root, deny)
        if args.history or args.metadata:
            allow_file = root / ALLOW_FILE
            allow = parse_allow(allow_file.read_bytes()) if allow_file.is_file() else frozenset()
            base = () if args.base is None else (_commit_of(root, args.base),)
            found += scan_commits(root, ["HEAD"], base, allow, deny, content=args.history, metadata=args.metadata)
    for f in found:
        _emit(f"{redact(f.where, deny)}:{f.line}: {f.kind}", sys.stdout)
    source = f"generic patterns and {len(deny)} denylist entries" if len(deny) else "generic patterns only"
    _emit(f"privacy scan: {len(found)} findings ({source})", sys.stderr)
    kinds = {f.kind for f in found}
    if "commit_email" in kinds:
        _emit("  commit_email: run `git config user.email <id>+<login>@users.noreply.github.com` and rewrite those "
              "commits", sys.stderr)
    if "unscannable" in kinds:
        _emit(f"  unscannable: binary, compressed, over 2 MB or in an unknown encoding. Once a person has reviewed the "
              f"file, add its line to {ALLOW_FILE}; a new version needs a new line:", sys.stderr)
        for line in dict.fromkeys(f.allow_line or "(unreadable or over 100 MB: cannot be exempted)"
                                  for f in found if f.kind == "unscannable"):
            _emit(f"    {redact(line, deny)}", sys.stderr)
    return 1 if found else 0


def _run_install(args, code_root: Path) -> int:
    path = _denylist_path(args.denylist, args.generic)
    if path is None and not args.generic:
        raise ScanError("no denylist: pass --denylist <file>, or --generic to use only the built-in patterns")
    if path is not None:
        load_denylist(path)
    install_hook(code_root, path, chain=args.chain)
    _emit(f"pre-push hook installed ({'generic patterns only' if path is None else 'with your denylist'})", sys.stdout)
    return 0


def run(args, code_root: Path) -> int:
    """Salida 0 limpio, 1 hallazgos, 2 no se pudo escanear. Ningún error cita el texto que lo causó."""
    try:
        return _run_scan(args) if args.privacy_cmd == "scan" else _run_install(args, code_root)
    except ScanError as exc:
        message = str(exc)
    except Exception as exc:  # noqa: BLE001 - un traceback enseñaría valores o rutas
        message = f"the scan failed ({type(exc).__name__})"
    _emit(f"error: {message}", sys.stderr)
    return 2
