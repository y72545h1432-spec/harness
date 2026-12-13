"""Los textos que ve quien usa o aporta al núcleo están en inglés y no llevan datos de una persona (Tarea 22).

Alcance: `README.md`, `AGENTS.md`, la guía de la sesión líder, el encargo del revisor de PR, los `SPEC.md` de las capas, los `.md` de `adapters/` y de
`skills/`. Los comentarios y docstrings del paquete quedan fuera (Non-Goals de la spec), también el resto de `docs/`. El detector es una lista corta de marcas,
no un identificador de idioma: una frase corta en español sin tildes ni estas palabras se le escapa."""

from __future__ import annotations

import argparse
import ast
import json
import re
from pathlib import Path

import pytest

from harness import LAYERS

REPO = Path(__file__).resolve().parents[1]

# Sin las que también son inglesas («con», «sin», «no», «a», «has», «me», «solo», «hay», «se», «todo» por TODO, «usa»):
# darían falsos avisos.
_SPANISH_WORDS = (
    "que", "para", "los", "las", "del", "una", "unas", "unos", "por", "como", "cuando", "donde", "pero", "esta", "este",
    "esto", "cada", "porque", "aunque", "según", "desde", "hasta", "entre", "sobre", "también", "nunca", "siempre",
    "antes", "después", "dueño", "fichero", "prueba", "regla", "capa", "capas",
    "el", "ella", "ellos", "su", "sus", "es", "muy", "ya", "luego", "ahora", "entonces", "mientras", "todos", "toda",
    "todas", "ninguno", "ninguna", "nada", "otro", "otra", "otros", "otras", "mismo", "misma", "quien", "cual", "cuyo",
    "puede", "pueden", "debe", "deben", "tiene", "tienen", "hace", "hacer", "corre", "falla", "instala", "escribe",
    "guarda", "guardas", "ficha", "archivo", "carpeta", "cambio", "mensaje", "clave", "orden", "perfil", "reglas", "pruebas",
)
_SPANISH_RE = re.compile(r"(?<![\w/.-])(?:" + "|".join(_SPANISH_WORDS) + r")(?![\w/-])|[áéíóúüñ¿¡«»]", re.IGNORECASE)

# Formas genéricas de dato personal o de registro privado; la lista de una persona concreta vive en su capa, no aquí.
_PRIVATE_RES = {
    "id de una decisión de la capa": re.compile(r"\bDEC-\d+\b"),
    "ruta de un usuario concreto": re.compile(r"(?:[A-Z]:[\\/]Users[\\/]|/(?:c/Users|home|Users)/)(?![<%{$])[\w.-]+", re.IGNORECASE),
    "correo": re.compile(r"\b[\w.+-]+@(?!example\.(?:com|org)\b)[\w-]+\.[a-z]{2,}\b", re.IGNORECASE),
}


def _public_texts() -> list[Path]:
    files = [REPO / "README.md", REPO / "AGENTS.md", REPO / "docs" / "review" / "pr-review-agent.md",
             REPO / "docs" / "guides" / "lead-orchestrator.md"]
    files += [REPO / "harness" / layer / "SPEC.md" for layer in LAYERS]
    files += sorted((REPO / "adapters").rglob("*.md")) + sorted((REPO / "skills").rglob("*.md"))
    return files


def _hits(rx: re.Pattern[str], text: str) -> list[str]:
    return [f"{n}: {m.group(0)!r} in {line.strip()[:80]!r}"
            for n, line in enumerate(text.splitlines(), start=1) for m in [rx.search(line)] if m]


TEXTS = _public_texts()
_IDS = [p.relative_to(REPO).as_posix() for p in TEXTS]


def test_the_scan_covers_every_kind_of_public_text():
    """Una carpeta movida o un glob vacío no puede dejar las demás pruebas en verde sin mirar nada."""
    assert all(p.is_file() for p in TEXTS)
    kinds = {kind: sum(i.startswith(kind) for i in _IDS) for kind in ("harness/", "adapters/", "skills/")}
    assert kinds["harness/"] == len(LAYERS) and kinds["adapters/"] >= 1
    skill_dirs = {p.name for p in (REPO / "skills").iterdir() if p.is_dir()}
    assert {i.split("/")[1] for i in _IDS if i.startswith("skills/")} == skill_dirs and skill_dirs


@pytest.mark.parametrize("path", TEXTS, ids=_IDS)
def test_public_text_is_english(path: Path):
    assert _hits(_SPANISH_RE, path.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize("path", TEXTS, ids=_IDS)
def test_public_text_has_no_private_data(path: Path):
    text = path.read_text(encoding="utf-8")
    assert {name: hits for name, rx in _PRIVATE_RES.items() if (hits := _hits(rx, text))} == {}


def _card_texts() -> list[str]:
    fields = ("problem", "change_summary", "prediction", "observed_outcome", "retire_when")
    cards = map(json.loads, (REPO / "knowledge" / "guards" / "sim.jsonl").read_text(encoding="utf-8").splitlines())
    return [f"{card['id']} {f}: {card[f]}" for card in cards for f in fields]


def _bank_texts() -> list[str]:
    files = sorted((REPO / "benchmarks" / "fp_bank").rglob("*.json"))
    cases = [c for p in files for c in json.loads(p.read_text(encoding="utf-8"))["cases"]]
    return [f"{c['id']}: {c['title']} | {c['source']}" for c in cases]


@pytest.mark.parametrize("texts", [_card_texts, _bank_texts], ids=["cards", "fp_bank"])
def test_the_evidence_of_the_guards_is_english(texts):
    """El `event` de un caso es entrada, no texto para leer: puede ser un prompt en español."""
    found = texts()
    assert len(found) > 50 and [t[:120] for t in found if _CODE_RE.search(t)] == []


@pytest.mark.parametrize("bad", [
    "Lee el plan para empezar", "QUE NO FALTE", "una regla", "acción", "¿seguro?", "los dos.",
    "Instala todo y luego corre el doctor sin capas", "Ninguna guarda entra sin ficha y falla cerrado",
    "Corre las pruebas", "No hace nada", "Escribe otro mensaje",
])
def test_the_spanish_detector_fires(bad: str):
    assert _hits(_SPANISH_RE, bad)


@pytest.mark.parametrize("good", [
    "Pros and cons of a sin", "as per the spec, no change", "para-virtualized", "a solo project",
    "TODO: make hay of it per se", "x, y and z", "users in the USA",
])
def test_the_spanish_detector_leaves_english_alone(good: str):
    assert _hits(_SPANISH_RE, good) == []


# Armados por partes, como los secretos falsos: el escáner de privacidad del árbol público no ve aquí una ruta
# ni un correo de verdad.
@pytest.mark.parametrize("bad", ["see DEC-055", "C:\\Users\\" + "someone\\x", "/c/Users/" + "someone/x",
                                 "/home/" + "someone/x", "a.b" + "@mail.net"])
def test_the_private_data_detector_fires(bad: str):
    assert any(rx.search(bad) for rx in _PRIVATE_RES.values())


@pytest.mark.parametrize("good", [r"C:\Users\<user>\x", "~/harness-memory", "%LOCALAPPDATA%\\harness", "you@example.com", "BASE-001"])
def test_the_private_data_detector_leaves_placeholders_alone(good: str):
    assert not any(rx.search(good) for rx in _PRIVATE_RES.values())


def _cli_texts(parser: argparse.ArgumentParser) -> list[str]:
    """`description`, `epilog` y `help` del parser y de todos sus subcomandos."""
    out = [f"{parser.prog}: {t}" for t in (parser.description, parser.epilog) if t]
    for action in parser._actions:
        if action.help and action.help is not argparse.SUPPRESS:
            out.append(f"{parser.prog} {'/'.join(action.option_strings) or action.dest}: {action.help}")
        if isinstance(action, argparse._SubParsersAction):
            out += [f"{parser.prog} {c.dest}: {c.help}" for c in action._choices_actions if c.help]
            for child in action.choices.values():
                out += _cli_texts(child)
    return out


def _cli_parser(monkeypatch: pytest.MonkeyPatch) -> argparse.ArgumentParser:
    """El parser que arma `main`, capturado antes de que lea los argumentos."""
    from harness.__main__ import main

    seen: list[argparse.ArgumentParser] = []

    def _capture(self, *_a, **_k):
        seen.append(self)
        raise SystemExit(0)

    monkeypatch.setenv("HARNESS_OVERLAY", "none")
    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", _capture)
    with pytest.raises(SystemExit):
        main([])
    return seen[0]


def test_the_cli_scan_reads_subcommands(monkeypatch: pytest.MonkeyPatch):
    texts = _cli_texts(_cli_parser(monkeypatch))
    assert any("--profile" in t for t in texts) and any(t.startswith("harness policy") for t in texts)


def test_cli_help_is_english(monkeypatch: pytest.MonkeyPatch):
    bad = [t for t in _cli_texts(_cli_parser(monkeypatch)) if _SPANISH_RE.search(t)]
    assert bad == []


# ---------------------------------------------------------------- las cadenas del código (Tarea 22b)

# Español que no es un mensaje: vocabulario que se reconoce en lo que escribe una persona o en lo que ya está en disco.
# «fichero:constante»; lo demás que esté en español en ese fichero sí falla.
SPANISH_ON_PURPOSE = frozenset({
    "harness/context/cierres.py:_PLANTILLAS",              # frases ya escritas en los cierres del disco
    "harness/context/continuity.py:_TRIVIAL_PROMPTS",
    "harness/context/continuity.py:clean",                 # quita tildes antes de buscar
    "harness/governance/guards.py:_QUESTION_OPENING",
    "harness/governance/guards.py:_SPANISH_WORDS",
    "harness/governance/resilience_guards.py:_SPEC_LIMIT_WORDS",
    "skills/optimize-system/scripts/inventory.py:EVIDENCE_ALIASES",  # lo que escribe un lector que contesta en español
    "skills/recombine-parts/scripts/catalog.py:ALIASES",  # lo que escribe un lector que contesta en español
    "skills/recombine-parts/scripts/catalog.py:STOP",  # palabras vacías en español: un lector puede escribir la forma en español
})

# En un mensaje del código también delatan las palabras cortas que en prosa inglesa darían falsos avisos.
_CODE_WORDS = (
    "de", "la", "en", "y", "un", "al", "lo", "le", "se", "si", "sin", "con", "hay", "son", "más", "usa", "solo", "falta", "faltan",
    "cambios", "caso", "casos", "ficheros", "tarea", "tareas", "turnos", "ramas", "rama", "corrida", "corridas", "sesiones",
    "aviso", "avisos", "dice", "existe", "sale", "queda", "nuevo", "nueva", "lista", "motivo", "desconocido", "desconocida",
    "invalido", "repetido", "encontrado", "encontrada", "bloqueado", "omitido", "omitidos", "guardado", "revisa", "añade",
    "hecho", "lectura", "escritura", "salida", "entrada", "resultado", "verde", "rojo", "gris", "indica", "mejora", "memoria", "o",
)
_CODE_RE = re.compile(_SPANISH_RE.pattern + r"|(?<![\w/.<{$'-])(?:" + "|".join(_CODE_WORDS)
                      + r"|[a-z]{2,}(?:ciones|idades|mente|ad[ao]s?|id[ao]s?|and[oa]|iendo)"
                      + r")(?![\w/.-])", re.IGNORECASE)  # `'`, por `lang='en'`


def _literals(source: str) -> list[tuple[int, str, str]]:
    """`(línea, constante a la que se asigna, texto)` de cada cadena del módulo que puede llegar a verse: fuera los
    docstrings, los patrones de `re` y las palabras sueltas sin tilde (claves, ids, opciones)."""
    tree = ast.parse(source)
    skip: set[int] = set()
    owner: dict[int, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                skip.add(id(first.value))
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "re" and node.args):
            skip |= {id(n) for n in ast.walk(node.args[0])}
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            target = node.targets[0] if isinstance(node, ast.Assign) else node.target
            if isinstance(target, ast.Name):
                for n in ast.walk(node.value):
                    owner.setdefault(id(n), target.id)
        if isinstance(node, ast.JoinedStr):
            skip |= {id(v) for v in node.values if isinstance(v, ast.Constant)}
    out = []
    for node in ast.walk(tree):
        if id(node) in skip:
            continue
        if isinstance(node, ast.JoinedStr):
            text = "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value
        else:
            continue
        if re.search(r"\s|[^\x00-\x7f]", text.strip()) or (isinstance(node, ast.JoinedStr) and re.search(r"[a-z]{3}", text)):
            out.append((node.lineno, owner.get(id(node), ""), text))
    return out


def _code_hits(rel: str, source: str) -> list[str]:
    return [f"{line}: {m.group(0)!r} in {' '.join(text.split())[:90]!r}" for line, name, text in _literals(source)
            for m in [_CODE_RE.search(text)] if m and f"{rel}:{name}" not in SPANISH_ON_PURPOSE]


# Los guiones de las skills también hablan con quien las usa: sus mensajes cuentan como los del paquete.
CODE = {p.relative_to(REPO).as_posix(): p for root in ("harness", "skills") for p in sorted((REPO / root).rglob("*.py"))
        if "__pycache__" not in p.parts}


@pytest.mark.parametrize("rel", sorted(CODE))
def test_code_messages_are_english(rel: str):
    assert _code_hits(rel, CODE[rel].read_text(encoding="utf-8")) == []


def test_the_exemptions_are_still_needed():
    """Una constante que ya no está sale de la lista: si no, taparía un mensaje nuevo."""
    found = {f"{rel}:{name}" for rel, p in CODE.items() for _l, name, text in _literals(p.read_text(encoding="utf-8"))
             if _CODE_RE.search(text)}
    assert SPANISH_ON_PURPOSE - found == set()


@pytest.mark.parametrize("bad", [
    'print("falta el archivo")', 'raise ValueError(f"no existe {x}")', 'print(f"{n} casos")', 'x = {"why": "sin datos"}',
    'MSG = "Guarda apagada"', 'print("listo para " "el dueño")', 'p.add_argument("--x", help="Ruta de salida")',
])
def test_a_spanish_message_in_the_code_fails(bad: str):
    assert _code_hits("harness/x.py", bad)


@pytest.mark.parametrize("good", [
    '"""Docstring en español."""', 'RX = re.compile(r"hazlo|de acuerdo")', 'row["peticiones"]', 'print("3 passed, 0 failed")',
    '# comentario en español\nx = "ready to go"',
])
def test_code_that_is_not_a_spanish_message_passes(good: str):
    assert _code_hits("harness/x.py", good) == []
