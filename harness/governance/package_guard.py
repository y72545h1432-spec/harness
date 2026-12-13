"""package_install_guard (SIM-012): un modelo se inventa nombres de paquetes, y alguien puede haber registrado ese nombre con
código malicioso. Instalar uno que el proyecto no declara lo decide la persona.

Solo mira lo que instala en el proyecto o en la máquina. Fuera: lo que descarga y corre de una vez (`npx`, `uvx`, `pipx run`),
los nombres que trae un fichero de requisitos y lo que corre en otra máquina o en un contenedor."""
from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Callable, Iterable, NamedTuple

from harness.governance.guards import (
    _DELETE_TEXT_COMMANDS,
    _PIP_OPTS_WITH_ARG,
    _SELF_PIP,
    _SELF_PYTHON,
    _SHELL_REDIR_BARE,
    _SHELL_REDIR_TOKEN,
    _SHELL_TOOLS,
    _UNSET,
    _DirWalk,
    _first_then,
    _join_lines,
    _self_module_calls,
    _TooComplex,
)
from harness.tools.events import DecisionKind, EventType, GuardDecision, HarnessEvent

_ID = "package_install_guard"
_MANAGER = r"(?:\bpip|\buv\b|npm\b|\byarn\b|\bpoetry\b|\bbun\b)"
_INSTALL = r"(?:\b(?:install|i|add|inject)\b)"


class _Manager(NamedTuple):
    verbs: frozenset[str]
    groups: frozenset[str]  # lo que va antes del verbo: `uv pip install`
    values: frozenset[str]  # opciones que llevan su valor en la palabra siguiente
    folders: frozenset[str]  # las de esas que dicen en qué carpeta está el proyecto
    node: bool = False


def _manager(verbs: str, values: str, folders: str = "", groups: str = "", *, node: bool = False) -> _Manager:
    return _Manager(frozenset(verbs.split()), frozenset(groups.split()), frozenset((*values.split(), *folders.split())),
                    frozenset(folders.split()), node)


# Las opciones sin valor. De una que no esté aquí ni entre las que lo llevan no se sabe, y la palabra que le sigue no cuenta
# como paquete. `--no-…` nunca lo lleva.
_PY_FLAGS = frozenset(
    "-U --upgrade -I --ignore-installed -q --quiet -v --verbose -y --yes -e --editable -n -D --dev -H --user --pre --force "
    "--force-reinstall --reinstall --refresh --break-system-packages --require-hashes --require-virtualenv --isolated --debug "
    "--dry-run --prefer-binary --compile --compile-bytecode --use-pep517 --check-build-dependencies --ignore-requires-python "
    "--disable-pip-version-check --system --strict --exact --frozen --locked --active --raw --raw-sources --workspace --offline "
    "--native-tls --lock --optional --allow-prereleases --ansi --include-deps --include-apps --system-site-packages --global "
    "--fetch-missing --with-dependencies".split())
_NODE_FLAGS = frozenset(
    "-D --save-dev --dev -S --save -P --save-prod -O --save-optional --optional --save-peer --peer -E --save-exact --exact -B "
    "--save-bundle -T --tilde -C --caret -g --global -f --force -d --development -p --production --prod -s --silent -q --quiet "
    "-v --verbose -y --yes --yarn -W -w --workspace-root --ignore-workspace-root-check -ws --workspaces --ignore-workspace "
    "--include-workspace-root -r --recursive --legacy-peer-deps --strict-peer-deps --ignore-scripts --foreground-scripts "
    "--ignore-engines --prefer-offline --offline --package-lock-only --lockfile-only --frozen-lockfile --pure-lockfile "
    "--shamefully-hoist --prefer-dedupe --json --dry-run --audit -A --interactive -i --non-interactive --cached --trust "
    "--only-missing --analyze -a --save-catalog --engine-strict --install-links --allow-build".split())
_NPM_VALUES = "--registry --tag --cache --loglevel --omit --include --userconfig --before --install-strategy"
_MANAGERS = {
    "pip": _Manager(frozenset({"install"}), frozenset(), _PIP_OPTS_WITH_ARG, frozenset()),
    "pipx": _manager("install inject", "--python --index-url -i --pip-args --suffix --preinstall"),
    "uv": _manager("install add", " ".join(_PIP_OPTS_WITH_ARG) + " -p --group --optional --extra --index --default-index --package"
                   " --branch --rev --tag --exclude-newer --resolution --prerelease --link-mode --color --config-file"
                   " --keyring-provider --index-strategy --marker -m", "--directory --project", "pip tool"),
    "poetry": _manager("add", "-G --group -E --extras --python --platform --source --markers", "-C --directory -P --project"),
    "npm": _manager("install i add", _NPM_VALUES + " -w --workspace", "--prefix -C", node=True),
    "pnpm": _manager("install i add", _NPM_VALUES + " -F --filter --store-dir", "-C --dir --prefix", node=True),
    "yarn": _manager("add", "--registry --modules-folder --cache-folder", "--cwd", "global", node=True),
    "bun": _manager("install i add", "--registry --backend --cache-dir --omit", "--cwd", node=True),
}
_TOOLING = frozenset({"pip", "setuptools", "wheel"})  # actualizar las herramientas de empaquetado no trae nada nuevo
_LOCAL = re.compile(r"(?i)^(?:\.{1,2}(?:$|[/\\\[])|[/\\~]|[a-z]:[/\\]|(?:file|link|portal|workspace):)")
_REMOTE = re.compile(r"(?i)^(?:[a-z]+\+)?(?!file:)[a-z]+://|^git@")
_ARCHIVE = re.compile(r"(?i)\.(?:whl|zip|tgz|tar\.gz)$")
_DEPENDENCY_KEYS = frozenset({"dependencies", "dev-dependencies", "extra-dependencies"})
_MAX_MANIFEST = 1 << 20
_PROBLEM = "Models sometimes make up package names, and someone may have registered that name with malicious code"


def _is_flag(opt: str, manager: _Manager) -> bool:
    """¿Se sabe que el valor de `opt` no va en la palabra siguiente? Vale también un grupo de letras, `-qU`, y `-rlista.txt`."""
    flags = _NODE_FLAGS if manager.node else _PY_FLAGS
    return opt in flags or opt.startswith("--no-") or not opt.startswith("--") and (
        opt[:2] in manager.values or all(f"-{c}" in flags for c in opt[1:]))


def _package(spec: str, node: bool) -> str:
    """El nombre de `@acme/ui@2` o `Zope.Interface[test]>=6`."""
    if node:
        return spec[:1] + spec[1:].partition("@")[0]
    return re.sub(r"[-_.]+", "-", re.split(r"[\[=<>!~;@\s]", spec, maxsplit=1)[0]).lower()


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace") if path.stat().st_size <= _MAX_MANIFEST else ""
    except OSError:
        return ""


def _strings(node: object) -> Iterable[str]:
    """Las cadenas de una lista, o de cada lista de una tabla de grupos."""
    for part in node.values() if isinstance(node, dict) else [node]:
        yield from (one for one in part if isinstance(one, str)) if isinstance(part, list) else ()


def _of_tools(node: object) -> Iterable[str]:
    """Las dependencias que declara `[tool.*]`, a cualquier profundidad: una lista, una tabla de grupos con una lista cada uno, o
    (en Poetry) una tabla con los nombres por clave."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in _DEPENDENCY_KEYS:
                yield from _strings(value)
                if isinstance(value, dict):
                    yield from (name for name, how in value.items()
                                if not isinstance(how, list) or not any(isinstance(one, str) for one in how))
            else:
                yield from _of_tools(value)


def _of_pyproject(text: str) -> Iterable[str]:
    try:
        data = tomllib.loads(text)
    except ValueError:
        return
    for table, key in (("project", "dependencies"), ("project", "optional-dependencies"), ("build-system", "requires")):
        yield from _strings(data[table].get(key)) if isinstance(data.get(table), dict) else ()
    yield from _strings(data.get("dependency-groups"))
    yield from _of_tools(data.get("tool"))


def _declared(folder: Path, node: bool) -> set[str]:
    if node:
        try:
            data = json.loads(_read(folder / "package.json") or "{}")
        except ValueError:
            return set()
        blocks = [data.get(f"{kind}ependencies") for kind in ("d", "devD", "peerD", "optionalD")] if isinstance(data, dict) else []
        return {str(name) for block in blocks if isinstance(block, dict) for name in block}
    found = set(_of_pyproject(_read(folder / "pyproject.toml")))
    try:
        files = sorted(folder.glob("requirements*.txt"))[:20]
    except OSError:
        files = []
    for line in (line for f in files for line in _read(f).splitlines()):
        found.add(line.partition("#")[0].strip())
    return {_package(name, node) for name in found if not name.startswith("-")} - {""}


class _InstallScan(_DirWalk):
    """Los paquetes que una orden instala y ningún manifiesto declara, en `undeclared`."""

    HINT = re.compile("(?i)" + _first_then(_MANAGER, r"\n;&|", _INSTALL))
    TEXT_COMMANDS = _DELETE_TEXT_COMMANDS | frozenset({"ssh", "docker", "podman", "kubectl"})
    ANY_SHELL_RUNS_BODIES = False

    def __init__(self, cwd: str) -> None:
        super().__init__(cwd)
        self.undeclared: list[str] = []
        self.known: dict[tuple[str, bool], set[str]] = {}

    def _visit(self, words: list[str], k: int, name: str, posix: bool) -> str | None:
        args = words[k + 1:]
        if _SELF_PYTHON.match(name):
            name, args = next(iter(_self_module_calls(words[k:])), ("", []))
        if _SELF_PIP.match(name):
            name = "pip"
        else:
            for ext in (".cmd", ".ps1", ".bat"):
                if name.endswith(ext):
                    name = name[: -len(ext)]
                    break
        manager = _MANAGERS.get(name)
        if manager is not None:
            self._spend(len(args))
            self._install(manager, args)
        return None

    def _install(self, manager: _Manager, args: list[str]) -> None:
        dirs, verb, i = self.base, "", 0
        packages: list[str] = []
        while i < len(args):
            w = args[i]
            i += 1
            if w in (")", "}") or w.startswith("#"):
                break
            if _SHELL_REDIR_TOKEN.match(w):
                i += _SHELL_REDIR_BARE.fullmatch(w) is not None
            elif w.startswith("-") and w != "-":
                opt, has_value, value = w.partition("=")
                if not has_value and opt in manager.values and i < len(args):
                    value, i = args[i], i + 1
                elif not has_value and i < len(args) and not _is_flag(opt, manager) and not args[i].startswith("-") and (
                        verb or args[i].lower() not in manager.verbs | manager.groups):
                    i += 1
                if opt in manager.folders:
                    dirs = self._dirs(value, dirs)
            elif verb:
                packages.append(w)
                if w in ("(", "`"):
                    break  # `$(cat lista)`: los nombres no se saben
            elif w.lower() in manager.verbs:
                verb = w.lower()
            elif w.lower() not in manager.groups:
                return
        for raw in packages[verb == "inject":]:
            values = self._expand(raw)
            for spec in [s for v in values for s in v.replace(_UNSET, "").split()] if values else [raw]:
                if not self._is_fine(spec, manager.node, dirs):
                    self.undeclared.append(spec)

    def _is_fine(self, spec: str, node: bool, dirs: tuple[str, ...] | None) -> bool:
        if not _REMOTE.match(spec) and (
                _LOCAL.match(spec) or _ARCHIVE.search(spec) or (not node and re.search(r"[/\\]", spec.partition("@")[0]))):
            return True
        name = _package(spec, node)
        if not node and name in _TOOLING:
            return True
        return bool(dirs) and all(name in self._known(d, node) for d in dirs)

    def _known(self, folder: str, node: bool) -> set[str]:
        """Lo que declaran los manifiestos de `folder` y de las de encima, hasta la raíz del repo; sin repo, solo la de encima."""
        key = (folder, node)
        if key not in self.known:
            self._spend(300)
            chain = [] if folder.replace("\\", "/").startswith("//") else [Path(folder), *Path(folder).parents][:40]
            top = next((i for i, d in enumerate(chain) if (d / ".git").exists()), 1)
            self.known[key] = {name for d in chain[: top + 1] for name in _declared(d, node)}
        return self.known[key]


def make_package_install_guard(undeclared: str = "ask") -> Callable[[HarnessEvent], GuardDecision]:
    """La guarda; `undeclared` es qué hacer con un paquete sin declarar: `ask`, o `deny` si la capa lo pide."""
    kind = DecisionKind(undeclared)

    def guard(event: HarnessEvent) -> GuardDecision:
        if event.event_type is not EventType.PRE_TOOL or event.tool_name not in _SHELL_TOOLS:
            return GuardDecision(_ID, DecisionKind.ALLOW)
        posix = event.tool_name != "PowerShell"
        cmd = _join_lines(str(event.tool_input.get("command") or ""), posix)
        if not _InstallScan.HINT.search(cmd):
            return GuardDecision(_ID, DecisionKind.ALLOW)
        walk = _InstallScan(event.cwd or "")
        try:
            walk.scan(cmd, posix)
        except _TooComplex:
            return GuardDecision(_ID, kind, "The command is too long or tangled to check which packages it installs. "
                                            f"{_PROBLEM}. Install them in a command of their own")
        if not walk.undeclared:
            return GuardDecision(_ID, DecisionKind.ALLOW)
        names = list(dict.fromkeys(spec[:80] for spec in walk.undeclared))
        shown = ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
        return GuardDecision(_ID, kind, f"This project does not declare: {shown}. {_PROBLEM}. Check that it is the package you "
                                        "want, or add it to the project's dependency file first")

    return guard


package_install_guard = make_package_install_guard()
