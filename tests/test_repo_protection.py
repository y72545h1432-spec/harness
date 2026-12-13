"""C6: `harness repo protect` y `check-protection`, con las respuestas de la API de GitHub grabadas y sin red.

La forma de las respuestas es la de rulesets públicos leídos el 2026-12-11; las cuentas son inventadas."""
from __future__ import annotations

import copy
import json

import pytest

from harness import __main__ as cli
from harness.governance import repo_protection as prot
from harness.governance import review_pr as rp

REPO = "Acme/Widget"
LIST = f"repos/{REPO}/rulesets?includes_parents=false&per_page=100"
OWNERS = f"repos/{REPO}/codeowners/errors"


def _ruleset(**over) -> dict:
    """Un ruleset completo, tal como lo devuelve GitHub: con campos que nadie pidió."""
    full = {
        "id": 77, "name": prot.RULESET_NAME, "target": "branch", "source_type": "Repository", "source": REPO,
        "enforcement": "active", "conditions": {"ref_name": {"exclude": [], "include": ["~DEFAULT_BRANCH"]}},
        "rules": [
            {"type": "deletion"}, {"type": "non_fast_forward"},
            {"type": "pull_request", "parameters": {
                "required_approving_review_count": 1, "dismiss_stale_reviews_on_push": True, "required_reviewers": [],
                "require_code_owner_review": True, "require_last_push_approval": False,
                "required_review_thread_resolution": False, "allowed_merge_methods": ["merge", "squash", "rebase"]}},
            {"type": "required_status_checks", "parameters": {
                "strict_required_status_checks_policy": True, "do_not_enforce_on_create": False,
                "required_status_checks": [{"context": "windows", "integration_id": 15368}]}},
        ],
        "node_id": "RRS_x", "created_at": "2026-12-11T10:00:00.000-05:00", "updated_at": "2026-12-11T10:00:00.000-05:00",
        "bypass_actors": [{"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "pull_request"}],
        "current_user_can_bypass": "pull_requests_only", "_links": {"self": {"href": "https://api.github.com/x"}},
    }
    return {**full, **over}


class GitHub:
    """La API en memoria. `sent` son las llamadas que escriben."""

    def __init__(self, *rulesets: dict) -> None:
        self.rulesets = {r["id"]: r for r in rulesets}
        self.sent: list[tuple[str, str, dict]] = []
        self.broken: dict[str, tuple[bytes, str]] = {}
        self.owners: tuple[bytes, str] = (b'{"errors":[]}', "")
        self.ignores_writes = False

    def __call__(self, tool: str, *args: str, stdin: bytes = b"") -> tuple[bytes, str]:
        assert (tool, args[0]) == ("gh", "api")
        path = args[1]
        if path in self.broken:
            return self.broken[path]
        if "--method" in args:
            body, method = json.loads(stdin), args[args.index("--method") + 1]
            self.sent.append((method, path, body))
            number = 77 if method == "POST" else int(path.rsplit("/", 1)[1])
            if not self.ignores_writes:
                self.rulesets[number] = {**_ruleset(), "id": number, **body}
            return json.dumps(self.rulesets.get(number, {})).encode(), ""
        if path == LIST:
            brief = ("id", "name", "target", "source_type", "source", "enforcement")
            return json.dumps([{k: r[k] for k in brief} for r in self.rulesets.values()]).encode(), ""
        if path == OWNERS:
            return self.owners
        return json.dumps(self.rulesets[int(path.rsplit("/", 1)[1])]).encode(), ""


@pytest.fixture()
def github(monkeypatch, tmp_path) -> GitHub:
    monkeypatch.setenv("HARNESS_OVERLAY", "none")
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path))
    fake = GitHub(_ruleset())
    monkeypatch.setattr(rp, "_try", fake)
    return fake


def _check(capsys) -> tuple[int, str]:
    code = cli.main(["repo", "check-protection", "-R", REPO])
    out = capsys.readouterr()
    return code, out.out + out.err


def _protect(capsys, *extra: str) -> tuple[int, str]:
    code = cli.main(["repo", "protect", "-R", REPO, *extra])
    out = capsys.readouterr()
    return code, out.out + out.err


def _without(kind: str) -> list[dict]:
    return [r for r in _ruleset()["rules"] if r["type"] != kind]


def _params(kind: str, **over) -> dict:
    """El ruleset completo con esos parámetros cambiados en una regla."""
    rs = _ruleset()
    next(r for r in rs["rules"] if r["type"] == kind)["parameters"].update(over)
    return rs


def test_un_ruleset_completo_sale_0(github, capsys):
    code, text = _check(capsys)
    assert code == 0 and REPO in text and not github.sent


BAD = {
    "pull_request": _ruleset(rules=_without("pull_request")),
    "required_status_checks": _ruleset(rules=_without("required_status_checks")),
    "non_fast_forward": _ruleset(rules=_without("non_fast_forward")),
    "deletion": _ruleset(rules=_without("deletion")),
    "require_code_owner_review": _params("pull_request", require_code_owner_review=False),
    "dismiss_stale_reviews_on_push": _params("pull_request", dismiss_stale_reviews_on_push=False),
    "required_approving_review_count": _params("pull_request", required_approving_review_count=0),
    "strict_required_status_checks_policy": _params("required_status_checks", strict_required_status_checks_policy=False),
    # el check con otro nombre, de otra aplicación o de cualquiera
    "check `windows`": _params("required_status_checks", required_status_checks=[{"context": "ubuntu", "integration_id": 15368}]),
    "GitHub Actions": _params("required_status_checks", required_status_checks=[{"context": "windows", "integration_id": 9}]),
    "any app": _params("required_status_checks", required_status_checks=[{"context": "windows"}]),
    "`evaluate`": _ruleset(enforcement="evaluate"),
    "`disabled`": _ruleset(enforcement="disabled"),
    "target": _ruleset(target="tag"),
    "excluded": _ruleset(conditions={"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": ["refs/heads/m*"]}}),
    "default branch": _ruleset(conditions={"ref_name": {"include": ["refs/heads/dev"], "exclude": []}}),
    "no exception": _ruleset(bypass_actors=[]),
    "User 12": _ruleset(bypass_actors=[*_ruleset()["bypass_actors"],
                                       {"actor_id": 12, "actor_type": "User", "bypass_mode": "pull_request"}]),
    "DeployKey": _ruleset(bypass_actors=[*_ruleset()["bypass_actors"],
                                         {"actor_id": None, "actor_type": "DeployKey", "bypass_mode": "always"}]),
    "`always`": _ruleset(bypass_actors=[{"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "always"}]),
    "`exempt`": _ruleset(bypass_actors=[{"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "exempt"}]),
}


@pytest.mark.parametrize("name", BAD)
def test_cada_diferencia_sale_1_con_su_nombre(github, capsys, name):
    github.rulesets = {77: copy.deepcopy(BAD[name])}
    code, text = _check(capsys)
    assert code == 1 and name in text, text
    assert text.count("\n- ") == 1, f"una sola diferencia, la suya:\n{text}"
    # y `protect --apply` la arregla
    assert _protect(capsys, "--apply")[0] == 0 and [m for m, *_ in github.sent] == ["PUT"]
    assert _check(capsys)[0] == 0


def test_varias_diferencias_salen_todas(github, capsys):
    github.rulesets = {77: _ruleset(enforcement="disabled", rules=[], bypass_actors=[])}
    code, text = _check(capsys)
    assert code == 1
    for name in ("`disabled`", "pull_request", "required_status_checks", "non_fast_forward", "deletion", "no exception"):
        assert name in text


def test_sin_ruleset_o_con_otro_nombre_sale_1(github, capsys):
    github.rulesets = {1: _ruleset(id=1, name="main")}
    code, text = _check(capsys)
    assert code == 1 and prot.RULESET_NAME in text


def test_lo_mas_estricto_tambien_vale(github, capsys):
    rs = _params("pull_request", required_approving_review_count=2, require_last_push_approval=True)
    rs["rules"].append({"type": "required_signatures"})
    rs["conditions"]["ref_name"]["include"] = ["~ALL"]
    github.rulesets = {77: rs}
    assert _check(capsys)[0] == 0


@pytest.mark.parametrize("answer, name", [
    ((b'{"message":"Not Found"}', "`gh api` failed (exit 1): gh: Not Found (HTTP 404)"), "CODEOWNERS"),
    ((b'{"errors":[{"line":2,"kind":"Unknown owner","message":"m","path":".github/CODEOWNERS","column":3}]}', ""), "CODEOWNERS"),
])
def test_codeowners_que_no_obliga_a_nadie_sale_1(github, capsys, answer, name):
    """Sin ese fichero, o con una cuenta que no puede escribir en el repo, la regla de CODEOWNERS no pide nada: es lo que
    le pasa a un fork que no lo cambia."""
    github.owners = answer
    code, text = _check(capsys)
    assert code == 1 and name in text


DETAIL = f"repos/{REPO}/rulesets/77"


@pytest.mark.parametrize("path, answer", [
    (LIST, (b"", "`gh api` failed (exit 1): error connecting to api.github.com")),
    (LIST, (b"", "`gh api` failed (exit 1): gh: Not Found (HTTP 404)")),
    (LIST, (b"", "`gh api` failed (exit 1): gh: Upgrade to GitHub Pro or make this repository public (HTTP 403)")),
    (LIST, (b"<html>", "")), (LIST, (b"{}", "")), (LIST, (b"[3]", "")), (LIST, (b'[{"name": 3, "id": 1}]', "")),
    (LIST, (json.dumps([{"name": prot.RULESET_NAME, "id": "77", "source_type": "Repository"}]).encode(), "")),
    (DETAIL, (b"", "`gh api` failed (exit 1): gh: Not Found (HTTP 404)")),
    (DETAIL, (b"[]", "")), (DETAIL, (b"{}", "")),
    (OWNERS, (b"", "`gh api` failed (exit 1): gh: Server Error (HTTP 500)")), (OWNERS, (b"{}", "")),
])
def test_lo_que_no_se_puede_leer_sale_2(github, capsys, path, answer):
    github.broken[path] = answer
    code, text = _check(capsys)
    assert code == 2 and "is in place" not in text
    if path != OWNERS:
        assert _protect(capsys, "--apply")[0] == 2 and not github.sent  # sin saber qué hay no se cambia nada


@pytest.mark.parametrize("over", [
    {"rules": None}, {"rules": [{"parameters": {}}]}, {"rules": ["deletion"]}, {"enforcement": None}, {"conditions": None},
    {"conditions": {"ref_name": {"include": "~DEFAULT_BRANCH", "exclude": []}}}, {"conditions": {"ref_name": {"include": ["~ALL"]}}},
    {"bypass_actors": None}, {"bypass_actors": [5]}, {"rules": [*_ruleset()["rules"], {"type": "pull_request", "parameters": {}}]},
    {"rules": [{"type": "pull_request"}]}, {"rules": [{"type": "pull_request", "parameters": {"required_approving_review_count": "1"}}]},
    {"rules": [{"type": "required_status_checks", "parameters": {"required_status_checks": ["windows"]}}]},
])
def test_un_ruleset_con_forma_rara_sale_2(github, capsys, over):
    github.rulesets = {77: _ruleset(**over)}
    assert _check(capsys)[0] == 2


def test_sin_permiso_para_ver_las_excepciones_sale_2(github, capsys):
    """GitHub no manda `bypass_actors` a quien no puede escribir en el repo: sin verlas no se sabe si sobra una."""
    rs = _ruleset()
    del rs["bypass_actors"]
    github.rulesets = {77: rs}
    code, text = _check(capsys)
    assert code == 2 and "write access" in text


def test_dos_con_el_mismo_nombre_no_se_adivina(github, capsys):
    github.rulesets = {77: _ruleset(), 78: _ruleset(id=78)}
    assert _check(capsys)[0] == 2
    assert _protect(capsys, "--apply")[0] == 2 and not github.sent


def test_protect_sin_apply_solo_ensena(github, capsys):
    github.rulesets = {}
    code, text = _protect(capsys)
    assert code == 0 and not github.sent and "--apply" in text and "would create" in text and "nothing was changed" in text
    github.rulesets = {77: _ruleset(enforcement="disabled")}
    code, text = _protect(capsys)
    assert code == 0 and not github.sent and "would update" in text and "`disabled`" in text


def test_protect_crea_uno_y_la_segunda_vez_no_toca_nada(github, capsys):
    github.rulesets = {}
    assert _protect(capsys, "--apply")[0] == 0 and _protect(capsys, "--apply")[0] == 0
    assert [(m, p) for m, p, _ in github.sent] == [("POST", f"repos/{REPO}/rulesets")] and len(github.rulesets) == 1
    assert _check(capsys)[0] == 0


def test_protect_no_afloja_lo_que_alguien_puso_mas_estricto(github, capsys):
    rs = _params("pull_request", required_approving_review_count=2, require_last_push_approval=True,
                 require_code_owner_review=False)
    rs["rules"].append({"type": "required_signatures"})
    checks = next(r for r in rs["rules"] if r["type"] == "required_status_checks")["parameters"]["required_status_checks"]
    checks.append({"context": "lint", "integration_id": 9})
    github.rulesets = {77: rs}
    assert _protect(capsys, "--apply")[0] == 0
    ((_, path, body),) = github.sent
    rules = {r["type"]: r.get("parameters") for r in body["rules"]}
    assert path == DETAIL and "required_signatures" in rules
    assert rules["pull_request"]["required_approving_review_count"] == 2
    assert rules["pull_request"]["require_last_push_approval"] is True
    assert rules["pull_request"]["require_code_owner_review"] is True
    assert {c["context"] for c in rules["required_status_checks"]["required_status_checks"]} == {"lint", "windows"}


def test_protect_relee_y_no_se_fia_de_que_el_cambio_entro(github, capsys):
    github.rulesets, github.ignores_writes = {77: _ruleset(enforcement="disabled")}, True
    code, text = _protect(capsys, "--apply")
    assert code == 1 and "`disabled`" in text


def test_protect_avisa_de_codeowners(github, capsys):
    """No lo puede arreglar él: es un fichero del repo."""
    github.rulesets, github.owners = {}, (b"", "`gh api` failed (exit 1): gh: Not Found (HTTP 404)")
    code, text = _protect(capsys, "--apply")
    assert code == 1 and "CODEOWNERS" in text and len(github.sent) == 1


def test_sin_permiso_para_escribir_sale_2(github, capsys):
    github.rulesets = {}
    github.broken[f"repos/{REPO}/rulesets"] = (b"", "`gh api` failed (exit 1): gh: Not Found (HTTP 404)")
    assert _protect(capsys, "--apply")[0] == 2


def test_un_fallo_inesperado_nunca_sale_verde(github, capsys, monkeypatch):
    monkeypatch.setattr(prot, "differences", lambda *_: 1 / 0)
    assert _check(capsys)[0] == 2 and _protect(capsys, "--apply")[0] == 2


def test_el_repo_sale_de_la_capa_y_sin_el_es_error(github, capsys, monkeypatch, tmp_path):
    assert cli.main(["repo", "check-protection"]) == 2
    layer = tmp_path / "layer"
    layer.mkdir()
    (layer / "overlay.toml").write_text(f'[public_repo]\nrepo = "{REPO}"\n', encoding="utf-8")
    monkeypatch.setenv("HARNESS_OVERLAY", str(layer))
    assert cli.main(["repo", "check-protection"]) == 0
    assert "overlay.toml" in capsys.readouterr().out
