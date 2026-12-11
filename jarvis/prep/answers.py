from pathlib import Path

from jarvis.config_models import Profile
from jarvis.llm.schemas import ResumeSelection


def generate_answers_md(
    profile: Profile,
    selection: ResumeSelection,
    *,
    title: str,
    company: str,
    url: str,
    reasons_for: list[str],
    output_path: Path,
) -> dict:
    edu = profile.education[0]
    projects_by_id = {p.id: p for p in profile.projects}
    chosen_bullets = set(selection.bullet_ids)
    highlighted_projects = []
    for pid in selection.project_ids[:2]:
        proj = projects_by_id.get(pid)
        if not proj:
            continue
        bullets = [b.text for b in proj.bullets if b.id in chosen_bullets][:2]
        detail = f"- **{proj.name}** ({', '.join(proj.tech)}): {proj.summary}"
        if bullets:
            detail += "\n  - " + "\n  - ".join(bullets)
        highlighted_projects.append(detail)

    fit_summary = (
        "; ".join(reasons_for[:2])
        if reasons_for
        else f"alignment with {', '.join(selection.skills_to_emphasise[:4] or profile.skills.strong[:4])}"
    )

    lines = [
        f"# Application Answers — {title} at {company}",
        "",
        f"Source URL: {url}",
        "",
        "## Why this role and company?",
        (
            f"I am applying for {title} at {company} based on {fit_summary}. "
            f"My core background is in {', '.join((selection.skills_to_emphasise or profile.skills.strong)[:5])}."
        ),
        "",
        "## Most relevant projects",
        *(highlighted_projects or ["- See attached resume for project details."]),
        "",
        "## Education & Academic Details",
        f"- Degree: {edu.degree}",
        f"- Institution: {edu.institution}",
        f"- Stage / Graduation Year: {edu.stage}, {edu.graduation_year}",
        f"- CGPA: {edu.cgpa}",
        "",
        "## Availability & Location",
        f"- Current location: {profile.identity.location}",
        f"- Internship windows: {', '.join(profile.availability.internship_windows)}",
        f"- Earliest start: {profile.availability.can_start_after}",
        f"- Notice period: {profile.availability.notice_period}",
        "",
        "## Links",
        f"- GitHub: {profile.identity.links.github}",
        f"- LinkedIn: {profile.identity.links.linkedin}",
        f"- Portfolio: {profile.identity.links.portfolio}",
    ]
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines) + "\n")
    return {
        "projects_referenced": selection.project_ids[:2],
        "skills_referenced": selection.skills_to_emphasise or profile.skills.strong,
    }
