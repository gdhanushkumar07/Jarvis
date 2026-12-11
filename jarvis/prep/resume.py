import json
import re
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from weasyprint import HTML

from jarvis.config_models import Profile, Project
from jarvis.llm.client import Unavailable, template, version
from jarvis.llm.schemas import ResumeSelection
from jarvis.pipeline.scoring import ALIASES

TEMPLATES = Path(__file__).with_name("templates")

KNOWN_TECH_TERMS = {
    *ALIASES.keys(),
    *ALIASES.values(),
    "rust",
    "golang",
    "kubernetes",
    "terraform",
    "graphql",
    "spark",
    "kafka",
    "django",
    "flask",
    "ruby",
    "php",
    "swift",
    "kotlin",
    "scala",
    "azure",
    "gcp",
    "tensorflow",
    "scikit-learn",
    "pandas",
    "numpy",
    "mongodb",
    "postgresql",
    "redis",
    "next.js",
    "angular",
    "vue",
}


def _env() -> Environment:
    return Environment(
        loader=FileSystemLoader(TEMPLATES),
        autoescape=select_autoescape(["html", "j2"]),
    )


def _norm_skill(term: str) -> str:
    lowered = term.strip().casefold()
    return ALIASES.get(lowered, lowered)


def extract_known_skills(text: str) -> set[str]:
    found: set[str] = set()
    for term in KNOWN_TECH_TERMS:
        if re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", text, re.IGNORECASE):
            found.add(_norm_skill(term))
    return found


def collect_experience_items(profile: Profile) -> list[dict]:
    items: list[dict] = []
    for index, raw in enumerate(profile.experience):
        if isinstance(raw, dict):
            bullets = []
            for b_index, b in enumerate(raw.get("bullets") or []):
                if isinstance(b, dict) and b.get("id") and b.get("text"):
                    bullets.append(
                        {
                            "id": str(b["id"]),
                            "text": str(b["text"]),
                            "tags": list(b.get("tags") or []),
                        }
                    )
                elif isinstance(b, str) and b.strip():
                    bullets.append(
                        {"id": f"exp-{index}-{b_index}", "text": b.strip(), "tags": []}
                    )
            items.append(
                {
                    "id": str(raw.get("id") or f"exp-{index}"),
                    "title": str(raw.get("title") or raw.get("role") or "Experience"),
                    "organization": str(
                        raw.get("organization") or raw.get("company") or ""
                    ),
                    "period": str(raw.get("period") or ""),
                    "bullets": bullets,
                }
            )
    return items


def bullet_bank(profile: Profile) -> tuple[dict[str, Project], dict[str, dict]]:
    projects = {p.id: p for p in profile.projects}
    bullets: dict[str, dict] = {}
    for p in profile.projects:
        for b in p.bullets:
            bullets[b.id] = {
                "id": b.id,
                "text": b.text,
                "tags": list(b.tags),
                "parent_type": "project",
                "parent_id": p.id,
            }
    for exp in collect_experience_items(profile):
        for b in exp["bullets"]:
            bullets[b["id"]] = {
                "id": b["id"],
                "text": b["text"],
                "tags": list(b["tags"]),
                "parent_type": "experience",
                "parent_id": exp["id"],
            }
    return projects, bullets


def profile_skill_inventory(profile: Profile) -> set[str]:
    corpus: list[str] = []
    for group in profile.skills.model_dump().values():
        corpus.extend(group)
    corpus.extend(profile.interests)
    for edu in profile.education:
        corpus.extend([edu.degree, edu.institution])
    for p in profile.projects:
        corpus.extend([p.name, p.summary, *p.tech])
        for b in p.bullets:
            corpus.extend([b.text, *b.tags])
    for item in [*profile.experience, *profile.certifications]:
        corpus.append(json.dumps(item, ensure_ascii=False))
    owned = {_norm_skill(s) for group in profile.skills.model_dump().values() for s in group}
    for p in profile.projects:
        owned.update(_norm_skill(t) for t in p.tech)
    owned.update(extract_known_skills(" ".join(corpus)))
    return owned


def validate_selection(selection: ResumeSelection, profile: Profile) -> None:
    projects, bullets = bullet_bank(profile)
    for pid in selection.project_ids:
        if pid not in projects:
            raise ValueError(f"Unknown project id in selection: {pid}")
    for bid in selection.bullet_ids:
        if bid not in bullets:
            raise ValueError(f"Unknown bullet id in selection: {bid}")
    owned = profile_skill_inventory(profile)
    for skill in selection.skills_to_emphasise:
        if _norm_skill(skill) not in owned:
            raise ValueError(f"Unsupported skill in selection: {skill}")
    for skill in extract_known_skills(selection.summary_line):
        if skill not in owned:
            raise ValueError(f"Unsupported skill in summary_line: {skill}")


def fallback_resume_selection(profile: Profile, job_text: str) -> ResumeSelection:
    lowered = job_text.casefold()
    job_skills = extract_known_skills(job_text)

    def _score_terms(terms: list[str]) -> int:
        return sum(
            1
            for t in terms
            if _norm_skill(t) in job_skills or t.casefold() in lowered
        )

    ranked_projects = sorted(
        profile.projects,
        key=lambda p: (
            -_score_terms([p.name, p.summary, *p.tech, *(t for b in p.bullets for t in b.tags)]),
            p.id,
        ),
    )
    chosen_projects = ranked_projects[: min(4, len(ranked_projects))]
    chosen_project_ids = [p.id for p in chosen_projects]

    candidate_bullets = []
    for p in chosen_projects:
        for b in p.bullets:
            candidate_bullets.append((p.id, b))
    ranked_bullets = sorted(
        candidate_bullets,
        key=lambda item: (
            -_score_terms([item[1].text, *item[1].tags]),
            chosen_project_ids.index(item[0]),
            item[1].id,
        ),
    )
    chosen_bullet_ids = [b.id for _, b in ranked_bullets[:10]]
    all_skills = [
        *profile.skills.strong,
        *profile.skills.working,
        *profile.skills.learning,
    ]
    matched_skills = [
        s for s in all_skills if _norm_skill(s) in job_skills or s.casefold() in lowered
    ]
    emphasise = (matched_skills or profile.skills.strong)[:10]
    edu = profile.education[0]
    role = profile.targets.roles[0] if profile.targets.roles else "Software Engineering"
    summary = (
        f"{edu.stage} {edu.degree} student (Class of {edu.graduation_year}) "
        f"targeting {role}; skilled in {', '.join(profile.skills.strong[:4])}."
    )[:220]
    return ResumeSelection(
        summary_line=summary,
        project_ids=chosen_project_ids,
        bullet_ids=chosen_bullet_ids,
        skills_to_emphasise=emphasise,
    )


def select_resume(llm, profile: Profile, job_text: str) -> tuple[ResumeSelection, dict]:
    projects_map, bullets_map = bullet_bank(profile)
    used_llm = False
    if llm is not None:
        system = template("system")
        user = template("resume_select").format(
            bullet_bank=json.dumps(list(bullets_map.values()), ensure_ascii=False),
            projects=json.dumps(
                [
                    {
                        "id": p.id,
                        "name": p.name,
                        "summary": p.summary,
                        "tech": p.tech,
                    }
                    for p in projects_map.values()
                ],
                ensure_ascii=False,
            ),
            skills=json.dumps(profile.skills.model_dump(), ensure_ascii=False),
            job_text=job_text,
        )
        try:
            selection = llm.complete_json(
                "resume_select", system, user, ResumeSelection, tier="quality"
            )
            used_llm = True
        except Unavailable:
            selection = fallback_resume_selection(profile, job_text)
    else:
        selection = fallback_resume_selection(profile, job_text)
    validate_selection(selection, profile)
    return selection, {
        "used_llm": used_llm,
        "prompt_version": version("resume_select") if used_llm else None,
    }


def _build_render_context(
    profile: Profile, selection: ResumeSelection, bullet_ids: list[str]
) -> dict:
    selected_set = set(bullet_ids)
    projects_by_id = {p.id: p for p in profile.projects}
    ordered_project_ids = list(selection.project_ids)
    for p in profile.projects:
        if p.id not in ordered_project_ids and any(b.id in selected_set for b in p.bullets):
            ordered_project_ids.append(p.id)
    rendered_projects = []
    for pid in ordered_project_ids:
        project = projects_by_id[pid]
        bullets = [b for b in project.bullets if b.id in selected_set]
        rendered_projects.append(
            {
                "id": project.id,
                "name": project.name,
                "summary": project.summary,
                "tech": project.tech,
                "bullets": bullets,
            }
        )
    rendered_experience = []
    for exp in collect_experience_items(profile):
        bullets = [b for b in exp["bullets"] if b["id"] in selected_set]
        if bullets or not bullet_ids:
            rendered_experience.append({**exp, "bullets": bullets})
    return {
        "identity": profile.identity,
        "education": profile.education,
        "skills": profile.skills,
        "skills_to_emphasise": selection.skills_to_emphasise,
        "summary_line": selection.summary_line,
        "projects": rendered_projects,
        "experience": rendered_experience,
    }


def render_resume_pdf(
    profile: Profile, selection: ResumeSelection, output_path: Path
) -> dict:
    validate_selection(selection, profile)
    tmpl = _env().get_template("resume.html.j2")
    kept_bullets = list(selection.bullet_ids)
    doc = None
    while True:
        html = tmpl.render(**_build_render_context(profile, selection, kept_bullets))
        doc = HTML(string=html).render()
        if len(doc.pages) <= 1 or not kept_bullets:
            break
        kept_bullets.pop()
    if len(doc.pages) != 1:
        raise ValueError("Resume overflows one page")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(doc.write_pdf())
    return {
        "pages": len(doc.pages),
        "project_ids": list(selection.project_ids),
        "bullet_ids": kept_bullets,
    }
