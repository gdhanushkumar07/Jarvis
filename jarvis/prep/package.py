import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.orm import Session

from jarvis.core.approvals import (
    DuplicateApplicationError,
    company_warnings,
    create_application_for_prepare,
    create_package_approval,
    find_existing_application,
)
from jarvis.db.models import Opportunity, Score
from jarvis.db.session import utcnow
from jarvis.prep.answers import generate_answers_md
from jarvis.prep.cover_letter import generate_cover_letter, render_cover_letter_files
from jarvis.prep.resume import render_resume_pdf, select_resume
from jarvis.settings import ProfileService


@dataclass(frozen=True)
class PrepareResult:
    opportunity_id: int
    application_id: int
    approval_id: int
    package_dir: Path
    files: tuple[str, ...]
    warnings: list[str]
    flagged_for_review: bool


def prepare_application(
    root: Path,
    db,
    llm,
    opportunity_id: int,
    *,
    actor: str = "owner",
    now: datetime | None = None,
) -> PrepareResult:
    service = ProfileService(root)
    profile = service.load(require_complete=True)
    current = now.astimezone(UTC) if now and now.tzinfo else (now or datetime.now(UTC))

    with Session(db) as s:
        opp = s.get(Opportunity, opportunity_id)
        if not opp:
            raise ValueError(f"Unknown opportunity #{opportunity_id}")
        if opp.duplicate_of is not None:
            raise DuplicateApplicationError(
                f"Opportunity #{opp.id} is a duplicate of #{opp.duplicate_of}"
            )
        existing = find_existing_application(s, opp)
        if existing is not None:
            raise DuplicateApplicationError(
                f"Application #{existing.id} already exists for #{existing.opportunity_id} (stage: {existing.stage})"
            )
        if opp.status in {"dismissed", "expired", "archived", "applied", "prepared"}:
            raise ValueError(
                f"Opportunity #{opp.id} cannot be prepared from status {opp.status}"
            )
        if opp.deadline_at:
            deadline = datetime.fromisoformat(opp.deadline_at)
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=UTC)
            if deadline.astimezone(UTC) <= current:
                raise ValueError(f"Opportunity #{opp.id} is past its deadline")

        score = s.get(Score, opp.current_score_id) if opp.current_score_id else None
        assessment = json.loads(score.assessment_json or "{}") if score else {}
        reasons_for = list(assessment.get("reasons_for") or [])
        title = opp.title
        company = opp.company
        url = opp.canonical_url
        job_text = f"{opp.title} at {opp.company}\nLocation: {opp.location or 'Unknown'}\n\n{opp.description or ''}"
        warnings = company_warnings(s, opp)

    package_dir = root / "data/outputs" / str(opportunity_id)
    package_dir.mkdir(parents=True, exist_ok=True)

    selection, resume_meta = select_resume(llm, profile, job_text)
    resume_pdf = package_dir / "resume.pdf"
    resume_render = render_resume_pdf(profile, selection, resume_pdf)

    cover = generate_cover_letter(
        llm,
        profile,
        selection,
        title=title,
        company=company,
        job_text=job_text,
    )
    cover_md = package_dir / "cover_letter.md"
    cover_pdf = package_dir / "cover_letter.pdf"
    render_cover_letter_files(
        profile,
        role_title=title,
        company=company,
        body=cover["text"],
        flagged_for_review=cover["flagged_for_review"],
        unsupported_claims=cover["fact_check"]["unsupported_claims"],
        md_path=cover_md,
        pdf_path=cover_pdf,
    )

    answers_md = package_dir / "answers.md"
    answers_meta = generate_answers_md(
        profile,
        selection,
        title=title,
        company=company,
        url=url,
        reasons_for=reasons_for,
        output_path=answers_md,
    )

    artifact_paths = (resume_pdf, cover_pdf, cover_md, answers_md)
    hashes = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in artifact_paths
    }

    with Session(db) as s, s.begin():
        profile_version = service.snapshot(s.connection())
        provenance = {
            "opportunity_id": opportunity_id,
            "title": title,
            "company": company,
            "url": url,
            "created_at": utcnow(),
            "profile_version": profile_version,
            "selection": selection.model_dump(),
            "resume": {**resume_meta, **resume_render},
            "cover_letter": {
                "used_llm": cover["used_llm"],
                "regenerated": cover["regenerated"],
                "flagged_for_review": cover["flagged_for_review"],
                "fact_check": cover["fact_check"],
                "prompt_versions": cover["prompt_versions"],
            },
            "answers": answers_meta,
            "files": hashes,
        }
        (package_dir / "provenance.json").write_text(
            json.dumps(provenance, indent=2, ensure_ascii=False) + "\n"
        )

        opp = s.get(Opportunity, opportunity_id)
        assert opp is not None
        rel_dir = str(package_dir.relative_to(root))
        app, warnings = create_application_for_prepare(
            s, opp, rel_dir, actor=actor
        )
        summary = f"Application package for #{opp.id} {opp.title} — {opp.company}"
        if cover["flagged_for_review"]:
            summary += " [review cover letter]"
        approval = create_package_approval(
            s,
            application=app,
            opp=opp,
            package_dir=package_dir,
            summary=summary,
            root=root,
            now=current,
        )
        return PrepareResult(
            opportunity_id=opp.id,
            application_id=app.id,
            approval_id=approval.id,
            package_dir=package_dir,
            files=("resume.pdf", "cover_letter.pdf", "answers.md", "provenance.json"),
            warnings=warnings,
            flagged_for_review=cover["flagged_for_review"],
        )
