"""Catálogo canónico único de skills (SKILL.md) y presupuesto de listado."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence


@dataclass(frozen=True)
class SkillMeta:
    """Metadatos mínimos de una skill canónica."""

    name: str
    description: str
    path: Path
    body_lines: int
    desc_bytes: int


@dataclass(frozen=True)
class SkillsAuditReport:
    """Resultado de auditar un catálogo de skills contra su presupuesto."""

    ok: bool
    total_skills: int
    total_desc_bytes: int
    issues: tuple[str, ...]


def _parse_skill_frontmatter(skill_md: Path) -> tuple[str, str, int]:
    raw = skill_md.read_text(encoding="utf-8")
    lines = raw.splitlines()
    if not lines or lines[0].strip() != "---":
        return "", "", len(lines)
    end_idx = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end_idx is None:
        return "", "", len(lines)
    fm_lines = lines[1:end_idx]
    meta: dict[str, str] = {}
    i = 0
    while i < len(fm_lines):
        line = fm_lines[i]
        if ":" not in line or line[0].isspace():
            i += 1
            continue
        k, v = line.split(":", 1)
        key = k.strip()
        val = v.strip()
        if val in (">", ">-", "|", "|-"):
            block: list[str] = []
            i += 1
            while i < len(fm_lines) and (not fm_lines[i].strip() or fm_lines[i][0].isspace()):
                if fm_lines[i].strip():
                    block.append(fm_lines[i].strip())
                i += 1
            sep = "\n" if val.startswith("|") else " "
            meta[key] = sep.join(block)
            continue
        meta[key] = val.strip("\"'")
        i += 1
    body_text = "\n".join(lines[end_idx + 1 :]).strip()
    body_lines = len(body_text.splitlines()) if body_text else 0
    return meta.get("name", ""), meta.get("description", ""), body_lines


def discover_skills(skills_root: Path) -> tuple[list[SkillMeta], list[str]]:
    """Escanea subcarpetas inmediatas buscando SKILL.md con frontmatter válido."""
    root = Path(skills_root)
    if not root.is_dir():
        return [], [f"the skills folder does not exist: {root}"]

    found: list[SkillMeta] = []
    issues: list[str] = []
    for sub in sorted(root.iterdir()):
        if not sub.is_dir() or sub.name.startswith("."):
            continue
        meta = _skill_meta(sub)
        if isinstance(meta, str):
            issues.append(meta)
        else:
            found.append(meta)
    return found, issues


def _skill_meta(sub: Path) -> SkillMeta | str:
    """Metadatos de la skill de la carpeta `sub`, o el problema que impide leerla."""
    skill_md = sub / "SKILL.md"
    if not skill_md.is_file():
        return f"a folder without SKILL.md: {sub.name}"
    name, desc, body_lines = _parse_skill_frontmatter(skill_md)
    if not name or not desc:
        return f"incomplete frontmatter in {sub.name}/SKILL.md"
    return SkillMeta(name=name, description=desc, path=skill_md, body_lines=body_lines,
                     desc_bytes=len(desc.encode("utf-8")))


def plan_skills(plan, core_dir: Path, *, include_stubs: bool = False) -> tuple[list[SkillMeta], list[str]]:
    """Las skills de un plan de `deploy` (`load_skill_plan`: núcleo del perfil más la capa), cada una leída de su
    carpeta canónica (`plan.canon`, o `core_dir`). Sin `include_stubs`, solo las que `deploy` instala."""
    found: list[SkillMeta] = []
    issues: list[str] = []
    for name in plan.names:
        if name in plan.stubs and not include_stubs:
            continue
        meta = _skill_meta(Path(plan.canon.get(name, core_dir)) / name)
        if isinstance(meta, str):
            issues.append(meta)
        else:
            found.append(meta)
    return found, issues


def audit_skills_budget(
    skills_root: Path | Sequence[SkillMeta],
    *,
    max_total_desc_bytes: int = 12000,
    max_total_bytes: int | None = None,
    max_single_desc_bytes: int = 500,
) -> SkillsAuditReport:
    """Audita integridad de carpetas y presupuesto total/individual de descriptions."""
    if isinstance(skills_root, (str, Path)):
        skills, issues = discover_skills(Path(skills_root))
    else:
        skills, issues = list(skills_root), []
    limit_total = max_total_desc_bytes if max_total_bytes is None else max_total_bytes
    for sk in skills:
        if sk.desc_bytes > max_single_desc_bytes:
            issues.append(
                f"description over its limit ({sk.desc_bytes} B > {max_single_desc_bytes} B): {sk.name}"
            )
    total_bytes = sum(sk.desc_bytes for sk in skills)
    if total_bytes > limit_total:
        issues.append(
            f"the skills are over their total limit: {total_bytes} B > {limit_total} B"
        )
    return SkillsAuditReport(
        ok=not issues,
        total_skills=len(skills),
        total_desc_bytes=total_bytes,
        issues=tuple(issues),
    )


def search_skills(skills: Sequence[SkillMeta], query: str, limit: int = 5) -> list[SkillMeta]:
    """Búsqueda bajo demanda sobre nombre y descripción (evita cargar todas en turno)."""
    tokens = [t for t in query.lower().split() if t]
    if not tokens:
        return list(skills)[:limit]
    scored: list[tuple[SkillMeta, int]] = []
    for sk in skills:
        name_l = sk.name.lower()
        desc_l = sk.description.lower()
        score = sum(3 for t in tokens if t in name_l) + sum(1 for t in tokens if t in desc_l)
        if score > 0:
            scored.append((sk, score))
    scored.sort(key=lambda pair: (-pair[1], pair[0].name))
    return [pair[0] for pair in scored[:limit]]


def filter_active_skills(
    skills: Sequence[SkillMeta],
    retired_skills: Iterable[str],
) -> list[SkillMeta]:
    """Excluye del catálogo activo cualquier skill retirada por nombre."""
    retired_set = {s.strip().lower() for s in retired_skills if str(s).strip()}
    if not retired_set:
        return list(skills)
    return [sk for sk in skills if sk.name.lower() not in retired_set]
