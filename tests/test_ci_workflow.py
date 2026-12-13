"""C6 y Tarea 23: `ci.yml` y los ficheros de aporte, leídos como texto (el proyecto no depende de PyYAML)."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
CI = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
CODE = "\n".join(ln for ln in CI.splitlines() if not ln.lstrip().startswith("#"))


def _job(name: str) -> str:
    m = re.search(rf"(?ms)^  {name}:\n(.*?)(?=^  \w+:\n|\Z)", CODE)
    assert m, f"no job {name}"
    return m.group(1)


def _steps(name: str) -> str:
    return _job(name).split("    steps:\n", 1)[1].strip()


def test_runs_on_pull_request_without_secrets_or_write_access():
    assert re.findall(r"(?m)^on:.*$", CODE) == ["on: pull_request"]
    assert "pull_request_target" not in CODE and "workflow_run" not in CODE
    assert re.findall(r"(?m)^ *permissions:.*$", CODE) == ["permissions:"]
    assert re.search(r"(?m)^permissions:\n  contents: read\n\n", CODE)
    assert "secrets." not in CODE and "github.token" not in CODE and "GITHUB_TOKEN" not in CODE
    assert CODE.count("persist-credentials: false") == CODE.count("actions/checkout@") == 2


def test_windows_blocks_and_ubuntu_informs_with_the_same_steps():
    assert re.findall(r"(?m)^  (\w+):$", CODE.split("\njobs:\n", 1)[1]) == ["windows", "ubuntu"]
    assert "runs-on: windows-latest" in _job("windows") and "runs-on: ubuntu-latest" in _job("ubuntu")
    assert "continue-on-error" not in _job("windows") and "    continue-on-error: true" in _job("ubuntu")
    assert _steps("windows") == _steps("ubuntu")


def test_gate_order():
    steps = _steps("windows")
    order = ['gitleaks" git', "harness privacy scan --generic", "-m pytest", "harness policy compile",
             "harness policy verify", "harness doctor --ci", "harness knowledge lint"]
    at = [steps.index(cmd) for cmd in order]
    assert at == sorted(at)
    assert "|| true" not in steps and "--exit-code" not in steps and "\n        if:" not in steps



def test_the_knowledge_step_scans_it_for_personal_data():
    # CUJ 4: knowledge/README.md promises this scan to whoever opens a pull request with knowledge. It exits 1 on a
    # finding (tests/test_privacy_scan.py), so the step goes red without any extra check.
    script = _steps("windows").split("- name: Knowledge\n", 1)[1].split("- name:", 1)[0]
    assert "harness knowledge lint" in script
    assert "harness privacy scan --dir knowledge --generic" in script
    assert "harness privacy scan --dir knowledge --generic" in (REPO / "knowledge" / "README.md").read_text(encoding="utf-8")

def _script(step: str) -> str:
    m = re.search(rf"(?ms)^ +- name: {step}\n +run: (?:\|\n)?(.*?)(?=^ +- name:)", _steps("windows") + "\n")
    assert m, f"no {step} step"
    return textwrap.dedent(m.group(1))


def _bash() -> str:
    """El de git: en Windows, el primero del `PATH` puede ser el de WSL."""
    if os.name != "nt":
        return "bash"
    core = subprocess.run(["git", "--exec-path"], capture_output=True, text=True, check=True).stdout.strip()
    return str(Path(core).parents[2] / "bin" / "bash.exe")


class _PullRequest:
    """Un PR de juguete como lo deja `actions/checkout`: la rama base en `origin/main` y la del PR puesta."""

    def __init__(self, top: Path) -> None:
        self.runner, self.repo = top / "runner", top / "repo"
        self.runner.mkdir()
        self.repo.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "GITLEAKS_"))}
        self.env |= {"RUNNER_TEMP": str(self.runner), "GITHUB_BASE_REF": "main"}
        self.git("init", "-b", "main")
        self.commit("a.txt", "clean\n")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("switch", "-c", "pr")

    def git(self, *args: str) -> str:
        return subprocess.run(["git", "-c", "user.name=dev", "-c", "user.email=dev@example.com", *args], cwd=self.repo,
                              env=self.env, capture_output=True, text=True, check=True).stdout.strip()

    def commit(self, name: str, text: str) -> str:
        (self.repo / name).write_text(text, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-m", name)
        return self.git("rev-parse", "HEAD")

    def step(self, name: str) -> subprocess.CompletedProcess[str]:
        """Corre ese paso de `ci.yml` tal como está escrito."""
        return subprocess.run([_bash(), "-eo", "pipefail", "-c", _script(name)], cwd=self.repo, env=self.env,
                              capture_output=True, text=True, encoding="utf-8")


@pytest.fixture()
def pull_request(tmp_path: Path) -> _PullRequest:
    return _PullRequest(tmp_path)


TOKEN = "gh" + "p_" + "aB3dE5fG7hJ9kL1mN2pQ4rS6tU8vW0xY3zA5"


def _secrets_step(pr: _PullRequest) -> int:
    """La salida del paso, que tiene que haber leído todos los commits."""
    shutil.rmtree(pr.runner / "rules", ignore_errors=True)
    done = pr.step("Secrets")
    scanned = re.search(r"(\d+) commits scanned", done.stdout + done.stderr)
    assert scanned and scanned[1] == pr.git("rev-list", "--count", "--all"), done.stdout + done.stderr
    return done.returncode


@pytest.fixture()
def with_gitleaks(pull_request: _PullRequest) -> _PullRequest:
    installed = Path(os.environ.get("RUNNER_TEMP", "")) / "gitleaks"
    exe = shutil.which("gitleaks", path=str(installed)) or shutil.which("gitleaks")
    if exe is None:
        pytest.skip("gitleaks is not installed")
    (pull_request.runner / "gitleaks").mkdir()
    shutil.copy(exe, pull_request.runner / "gitleaks")
    return pull_request


def test_a_pull_request_cannot_silence_gitleaks(with_gitleaks: _PullRequest):
    """Corre el paso de verdad: ni el `.gitleaks.toml`, ni el `.gitleaksignore`, ni los comentarios del PR callan nada."""
    pr = with_gitleaks
    assert _secrets_step(pr) == 0
    sha = pr.commit("s.py", f'k = "{TOKEN}"  # gitleaks:allow\n')
    pr.commit(".gitleaks.toml", "[allowlist]\npaths = ['.*']\n")
    ignored = pr.commit(".gitleaksignore", f"{sha}:s.py:github-pat:1\n")
    assert _secrets_step(pr) == 1
    pr.git("update-ref", "refs/remotes/origin/main", ignored)  # el de la rama base, que ya revisó alguien, sí vale
    assert _secrets_step(pr) == 0


def test_gitleaks_reads_the_commits_in_between(with_gitleaks: _PullRequest):
    with_gitleaks.commit("s.py", f'k = "{TOKEN}"\n')
    with_gitleaks.commit("s.py", "k = 1\n")
    assert _secrets_step(with_gitleaks) == 1


@pytest.mark.parametrize(("count", "code"), [("0", 1), ("10", 0), ("7", 0)])
def test_reading_no_commit_is_not_a_green_secrets_step(pull_request: _PullRequest, count: str, code: int):
    """Si git falla (una carpeta de otro dueño, por ejemplo), gitleaks 8.28 dice que leyó cero commits y sale 0."""
    fake = pull_request.runner / "gitleaks" / "gitleaks"
    fake.parent.mkdir()
    fake.write_text(f"#!/bin/sh\nprintf 'INF \\033[1m{count} commits scanned.\\033[0m\\nINF no leaks found\\n' >&2\n",
                    encoding="utf-8", newline="\n")
    fake.chmod(0o755)
    assert pull_request.step("Secrets").returncode == code


def test_the_privacy_scan_reads_the_commits_in_between(pull_request: _PullRequest):
    """Lo que entra en un commit y sale en otro del mismo PR queda en la historia pública al unirlo."""
    pr, mail = pull_request, "ana" + "@" + "correo.co"
    pr.env |= {"PATH": str(Path(sys.executable).parent) + os.pathsep + pr.env["PATH"], "PYTHONPATH": str(REPO),
               "HARNESS_OVERLAY": "none"}
    if shutil.which("python", path=pr.env["PATH"]) is None:
        pytest.skip("there is no `python` next to this interpreter")
    assert pr.step("Privacy scan").returncode == 0
    pr.commit("b.txt", f"{mail}\n")
    pr.commit("b.txt", "clean\n")
    done = pr.step("Privacy scan")
    assert done.returncode == 1 and done.stdout.rstrip().endswith(":b.txt:1: email") and mail not in done.stdout + done.stderr
    pr.git("update-ref", "refs/remotes/origin/main", "HEAD")  # lo que ya está en la base no lo trae el PR
    assert pr.step("Privacy scan").returncode == 0


def test_third_party_code_is_pinned():
    uses = re.findall(r"uses: (\S+)(.*)", CI)
    assert len(uses) == 4
    for ref, comment in uses:
        assert re.fullmatch(r"actions/[\w-]+@[0-9a-f]{40}", ref), ref
        assert re.fullmatch(r" # v\d+\.\d+\.\d+", comment), comment
    for job, system in (("windows", "windows"), ("ubuntu", "linux")):
        archive = re.search(r"GITLEAKS_ARCHIVE: gitleaks_([\d.]+)_(\w+)_x64\.", _job(job))
        assert archive and archive.group(2) == system
        assert f"/download/v{archive.group(1)}/" in _steps(job)
        assert re.search(r"GITLEAKS_SHA256: [0-9a-f]{64}\n", _job(job))
    steps = _steps("windows")
    assert steps.index("curl ") < steps.index("sha256sum -c") < steps.index("unpack_archive")


def test_no_expression_reaches_a_shell():
    """`${{ … }}` dentro de un `run:` mete texto de quien abre el PR en la orden."""
    assert "${{" not in _steps("windows")


def test_codeowners_covers_everything():
    rules = [ln for ln in (REPO / ".github" / "CODEOWNERS").read_text(encoding="utf-8").splitlines()
             if ln and not ln.startswith("#")]
    assert len(rules) == 1 and re.fullmatch(r"\* @[\w-]+", rules[0])


def test_privacy_allow_has_no_stale_lines():
    """Cada línea es la huella de un fichero que está en el repo: una mal escrita, o de otra versión, no exime nada."""
    from harness.governance.privacy_scan import parse_allow

    data = (REPO / ".privacy-allow").read_bytes()
    allow = parse_allow(data)
    assert len(allow) == sum(1 for ln in data.splitlines() if ln.strip() and not ln.startswith(b"#"))
    for line in allow:
        digest, path = line.split(" ", 1)
        assert hashlib.sha256((REPO / path).read_bytes()).hexdigest() == digest, path


def test_contribution_files():
    read = {n: (REPO / n).read_text(encoding="utf-8") for n in ("LICENSE", "CONTRIBUTING.md", "SECURITY.md")}
    assert read["LICENSE"].startswith("MIT License\n\nCopyright (c) 2026 ")
    assert "knowledge/TEMPLATE.md" in read["CONTRIBUTING.md"] and "MIT" in read["CONTRIBUTING.md"]
    assert "security/advisories/new" in read["SECURITY.md"]


def test_docs_say_when_a_green_check_proves_nothing():
    """Un PR corre su propia copia del CI. Los documentos nombran lo mismo que `review-pr` marca en su comentario."""
    from harness.governance import review_pr as rp

    labels = [f"{folder}/" for folder in rp._GATE_FOLDERS] + [label for label, _ in rp._GATE_FILES] + [rp.ROOT_LABEL, "tests/"]
    for name in ("CONTRIBUTING.md", "SECURITY.md"):
        text = " ".join((REPO / name).read_text(encoding="utf-8").split())
        assert "runs its own copy of CI" in text, name
        assert [label for label in labels if label not in text] == [], name
