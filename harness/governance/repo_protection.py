"""`harness repo protect` y `check-protection` (C6): el ruleset de GitHub que guarda la rama por defecto.

Nunca debe pasar que un «no pude leer» salga verde (todo fallo es salida 2), que `protect` escriba sin `--apply`, ni que
afloje algo que alguien puso más estricto.

La API y lo que significa cada campo, leído el 2026-12-11:
- https://docs.github.com/en/rest/repos/rules: `bypass_actors` solo llega a quien puede escribir en el repo; el modo
  `pull_request` deja saltar las reglas solo al unir un PR, y `exempt` las salta sin dejar rastro.
- https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/about-rulesets:
  hay rulesets en repos públicos con cualquier plan, y en privados desde GitHub Pro o Team.
- https://docs.github.com/en/rest/repos/repos#list-codeowners-errors"""

from __future__ import annotations

import json
import sys

from harness.execution.config import load_config
from harness.governance import review_pr as rp

RULESET_NAME = "harness: default branch"
ACTIONS_APP_ID = 15368  # GitHub Actions: `gh api apps/github-actions`
# El rol de administrador. La documentación de la API no da los números; salen de la del proveedor de Terraform de GitHub.
ADMIN = {"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "pull_request"}
CHECK = {"context": rp.REQUIRED_CHECK, "integration_id": ACTIONS_APP_ID}
ALL_OF_IT = ("~DEFAULT_BRANCH", "~ALL")
PLAIN_RULES = {"non_fast_forward": "force pushes are allowed", "deletion": "the branch can be deleted"}


def _bad_shape(what: str) -> rp.ReviewError:
    return rp.ReviewError(f"cannot understand the answer of GitHub about {what}")


def _read(path: str, what: str):
    try:
        return json.loads(rp._run("gh", "api", path))
    except ValueError:
        raise _bad_shape(what) from None


def _need(ok: bool, what: str) -> None:
    if not ok:
        raise _bad_shape(what)


def read_ruleset(repo: str) -> dict | None:
    """El nuestro, entero y con la forma comprobada, o None si el repo no lo tiene."""
    found = _read(f"repos/{repo}/rulesets?includes_parents=false&per_page=100", "the rulesets")
    _need(isinstance(found, list) and all(isinstance(r, dict) and isinstance(r.get("name"), str) and type(r.get("id")) is int
                                          for r in found), "the rulesets")
    ours = [r["id"] for r in found if r["name"] == RULESET_NAME]
    if not ours:
        return None
    if len(ours) > 1:
        raise rp.ReviewError(f"there are {len(ours)} rulesets called `{RULESET_NAME}`: delete all but one")
    ruleset = _read(f"repos/{repo}/rulesets/{ours[0]}", "the ruleset")
    _need(isinstance(ruleset, dict) and ruleset.get("id") == ours[0], "the ruleset")
    if "bypass_actors" not in ruleset:
        raise rp.ReviewError("GitHub does not show who can skip the rules: log in to `gh` with write access to the repository")
    _need(all(isinstance(ruleset.get(k), str) for k in ("enforcement", "target")), "the ruleset")
    names = (ruleset.get("conditions") or {}).get("ref_name") or {}
    _need(all(isinstance(names.get(k), list) for k in ("include", "exclude")), "the branches of the ruleset")
    for key in ("rules", "bypass_actors"):
        _need(isinstance(ruleset[key] if key in ruleset else None, list)
              and all(isinstance(x, dict) for x in ruleset[key]), f"the {key} of the ruleset")
    kinds = [r.get("type") for r in ruleset["rules"]]
    _need(all(isinstance(k, str) for k in kinds) and len(set(kinds)) == len(kinds), "the rules of the ruleset")
    for rule in ruleset["rules"]:
        params = rule.get("parameters")
        if rule["type"] == "pull_request":
            _need(isinstance(params, dict) and type(params.get("required_approving_review_count")) is int, "the reviews")
        elif rule["type"] == "required_status_checks":
            checks = params.get("required_status_checks") if isinstance(params, dict) else None
            _need(isinstance(checks, list) and all(isinstance(c, dict) for c in checks), "the required checks")
    return ruleset


def _params(ruleset: dict) -> dict[str, dict]:
    return {r["type"]: r.get("parameters") or {} for r in ruleset["rules"]}


def _actor(actor: dict) -> tuple:
    return tuple(actor.get(k) for k in ADMIN)


def differences(ruleset: dict | None) -> list[str]:
    """Lo que le falta o le sobra para proteger la rama. Algo más estricto no es una diferencia."""
    if ruleset is None:
        return [f"there is no ruleset called `{RULESET_NAME}`"]
    out = []
    if ruleset["enforcement"] != "active":
        out.append(f"the ruleset is `{ruleset['enforcement']}`, not `active`: GitHub does not enforce it")
    if ruleset["target"] != "branch":
        out.append(f"target: the ruleset is about a `{ruleset['target']}`, not a branch")
    names = ruleset["conditions"]["ref_name"]
    if not any(name in names["include"] for name in ALL_OF_IT):
        out.append("the ruleset does not cover the default branch by name (`~DEFAULT_BRANCH`)")
    if names["exclude"]:
        out.append(f"branches are excluded from the ruleset: {', '.join(map(str, names['exclude']))}")

    rules = _params(ruleset)
    if "pull_request" not in rules:
        out.append("pull_request: nobody has to open a pull request")
    else:
        review = rules["pull_request"]
        if review["required_approving_review_count"] < 1:
            out.append("required_approving_review_count: no approval is required")
        if review.get("require_code_owner_review") is not True:
            out.append("require_code_owner_review: the review does not have to come from a code owner")
        if review.get("dismiss_stale_reviews_on_push") is not True:
            out.append("dismiss_stale_reviews_on_push: an approval survives a later push")
    if "required_status_checks" not in rules:
        out.append("required_status_checks: no check is required")
    else:
        ci = rules["required_status_checks"]
        apps = [c.get("integration_id") for c in ci["required_status_checks"] if c.get("context") == CHECK["context"]]
        if not apps:
            out.append(f"the check `{CHECK['context']}` is not required")
        elif ACTIONS_APP_ID not in apps:
            whose = "any app" if None in apps else f"app {apps[0]}, not from GitHub Actions"
            out.append(f"the check `{CHECK['context']}` is accepted from {whose}")
        if ci.get("strict_required_status_checks_policy") is not True:
            out.append("strict_required_status_checks_policy: a pull request can be merged without the latest default branch")
    out += [f"{kind}: {why}" for kind, why in PLAIN_RULES.items() if kind not in rules]

    admins = [a for a in ruleset["bypass_actors"] if _actor(a)[:2] == _actor(ADMIN)[:2]]
    if not admins:
        out.append("there is no exception for the administrators, so the owner cannot merge their own pull requests")
    out += [f"the administrators can skip the rules in `{a.get('bypass_mode')}` mode, not only when they merge a pull request"
            for a in admins if a.get("bypass_mode") != ADMIN["bypass_mode"]]
    out += [f"one exception too many: {a.get('actor_type')} {a.get('actor_id') or ''}".rstrip() + f" (`{a.get('bypass_mode')}`)"
            for a in ruleset["bypass_actors"] if a not in admins]
    return out


def codeowners_problem(repo: str) -> str | None:
    """Por qué la revisión de CODEOWNERS no obligaría a nadie. GitHub se salta en silencio la línea que nombra a quien no
    puede escribir en el repo: es como queda el fichero en un fork que no lo cambió."""
    raw, failure = rp._try("gh", "api", f"repos/{repo}/codeowners/errors")
    if failure.endswith("(HTTP 404)"):
        return "there is no CODEOWNERS file, so no change has a code owner"
    if failure:
        raise rp.ReviewError(failure)
    try:
        errors = json.loads(raw)["errors"]
        lines = sorted({int(e["line"]) for e in errors})
    except (ValueError, KeyError, TypeError):
        raise _bad_shape("CODEOWNERS") from None
    if lines:
        return (f"GitHub ignores {len(lines)} line(s) of CODEOWNERS (line {', '.join(map(str, lines))}): a typo, or an account "
                "that cannot write to this repository")
    return None


def wanted(current: dict | None) -> dict:
    """El ruleset que se manda: el contrato más lo que el actual ya tenga de estricto."""
    rules = _params(current) if current else {}
    review, ci = rules.get("pull_request", {}), rules.get("required_status_checks", {})
    others = [c for c in ci.get("required_status_checks", []) if c.get("context") != CHECK["context"]]
    rules |= {kind: rules.get(kind, {}) for kind in PLAIN_RULES}
    rules["pull_request"] = {
        "require_last_push_approval": False, "required_review_thread_resolution": False, **review,
        "required_approving_review_count": max(1, review.get("required_approving_review_count", 0)),
        "require_code_owner_review": True, "dismiss_stale_reviews_on_push": True}
    rules["required_status_checks"] = {**ci, "strict_required_status_checks_policy": True,
                                       "required_status_checks": [*others, CHECK]}
    include = current["conditions"]["ref_name"]["include"] if current else []
    return {
        "name": RULESET_NAME, "target": "branch", "enforcement": "active", "bypass_actors": [ADMIN],
        "conditions": {"ref_name": {"include": list(dict.fromkeys(["~DEFAULT_BRANCH", *include])), "exclude": []}},
        "rules": [{"type": kind, **({"parameters": params} if params else {})} for kind, params in rules.items()],
    }


def _repo(explicit: str | None) -> str:
    overlay = load_config().overlay
    repo, source = rp.resolve_repo(explicit, overlay.public_repo.repo if overlay else None)
    rp._say(f"repository {repo} (from {source})")
    return repo


def _report(found: list[str]) -> int:
    if not found:
        rp._say(f"the ruleset `{RULESET_NAME}` is in place")
        return 0
    rp._say("the default branch is not fully protected:\n" + "\n".join(f"- {d}" for d in found))
    return 1


def check(explicit: str | None) -> int:
    repo = _repo(explicit)
    found = [*differences(read_ruleset(repo)), codeowners_problem(repo)]
    return _report([d for d in found if d])


def protect(explicit: str | None, *, apply: bool) -> int:
    repo = _repo(explicit)
    current = read_ruleset(repo)
    found = differences(current)
    if found:
        body = wanted(current)
        if not apply:
            rp._say(f"would {'update' if current else 'create'} the ruleset `{RULESET_NAME}`, because:\n"
                    + "\n".join(f"- {d}" for d in found) + f"\n\nit would send:\n{json.dumps(body, indent=2)}\n\n"
                    "nothing was changed; run it again with --apply")
            return 0
        where = ("PUT", f"repos/{repo}/rulesets/{current['id']}") if current else ("POST", f"repos/{repo}/rulesets")
        rp._run("gh", "api", where[1], "--method", where[0], "--input", "-", stdin=json.dumps(body).encode())
        rp._say(f"{'updated' if current else 'created'} the ruleset `{RULESET_NAME}`; reading it again")
        found = differences(read_ruleset(repo))
    return _report([d for d in [*found, codeowners_problem(repo)] if d])


def run(args) -> int:
    """0 protegida (o plan enseñado), 1 con diferencias, 2 no se pudo saber."""
    try:
        return protect(args.repo, apply=args.apply) if args.repo_cmd == "protect" else check(args.repo)
    except (rp.ReviewError, ValueError) as exc:  # `ConfigError` es un `ValueError`
        message = str(exc)
    except Exception as exc:  # noqa: BLE001 - lo inesperado tampoco es «protegida»
        message = f"unexpected failure ({type(exc).__name__})"
    rp._say(f"error: {message}. Nobody knows if the repository is protected", sys.stderr)
    return 2
