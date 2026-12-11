import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from typer.testing import CliRunner

from jarvis.cli import app
from jarvis.core.approvals import (
    DuplicateApplicationError,
    approve_item,
    follow_up_suggestions,
    list_applications,
    list_approvals,
    mark_applied,
    reject_item,
)
from jarvis.core.briefing import change
from jarvis.core.discovery import Runtime, SavedFeed
from jarvis.core.registry import ApprovalRequired
from jarvis.db.models import Application, ApplicationEvent, Approval, Opportunity
from jarvis.integrations.telegram_bot import OwnerBot
from jarvis.llm.schemas import FactCheckResult, ResumeSelection
from jarvis.prep.cover_letter import fact_check_cover_letter, generate_cover_letter
from jarvis.prep.package import prepare_application
from jarvis.prep.resume import render_resume_pdf, select_resume, validate_selection
from jarvis.settings import ProfileService
from jarvis.sources.base import RawListing
from tests.fakes import FakeLLM

NOW = datetime(2026, 12, 11, 9, tzinfo=UTC)


def _complete_profile(root):
    path = ProfileService(root).path
    text = path.read_text()
    replacements = {
        'name: "TODO"': 'name: "Asha Rao"',
        'email: "TODO"': 'email: "asha@example.org"',
        'phone: "TODO"': 'phone: "+91-9000000000"',
        'github: "TODO"': 'github: "https://github.com/asharao"',
        'linkedin: "TODO"': 'linkedin: "https://linkedin.com/in/asharao"',
        'portfolio: "TODO"': 'portfolio: "https://asharao.dev"',
        'cgpa: "TODO"': 'cgpa: "8.9"',
        'internship_windows: ["TODO e.g. summer 2027"]': 'internship_windows: ["May-July 2027"]',
        'can_start_after: "TODO"': 'can_start_after: "2027-05-01"',
        'summary: "TODO"': 'summary: "Built an offline ML classifier in Python."',
        'tech: ["TODO"]': 'tech: ["Python", "Machine Learning"]',
        'text: "TODO"': 'text: "Trained and evaluated a Python ML pipeline on 10k samples."',
    }
    for old, new in replacements.items():
        text = text.replace(old, new)
    path.write_text(text)


@pytest.fixture
def rt(root):
    _complete_profile(root)
    runtime = Runtime(root)
    yield runtime
    runtime.db.dispose()


def _seed_opportunities(rt, *rows):
    feeds = [
        RawListing(
            source="manual",
            url=url,
            title=title,
            company=company,
            description=desc,
            location="Hyderabad",
            posted_at=NOW,
        )
        for url, title, company, desc in rows
    ]
    asyncio.run(rt.scan([SavedFeed("manual", feeds)]))


def test_incomplete_profile_blocks_prepare(root):
    runtime = Runtime(root)
    try:
        _seed_opportunities(
            runtime,
            (
                "https://jobs.example.org/ai-1",
                "AI/ML Intern",
                "Fixture",
                "Python Machine Learning internship",
            ),
        )
        with pytest.raises(ValueError, match="Fill owner fields"):
            prepare_application(root, runtime.db, FakeLLM(), 1, now=NOW)
    finally:
        runtime.db.dispose()


def test_resume_validator_rejects_unknown_ids_and_skills(rt):
    valid = ResumeSelection(
        summary_line="3rd year CSE student skilled in Python and Machine Learning.",
        project_ids=["purva-netra"],
        bullet_ids=["pn-1"],
        skills_to_emphasise=["Python"],
    )
    validate_selection(valid, rt.profile)

    with pytest.raises(ValueError, match="Unknown bullet id"):
        validate_selection(
            valid.model_copy(update={"bullet_ids": ["invented-99"]}), rt.profile
        )
    with pytest.raises(ValueError, match="Unknown project id"):
        validate_selection(
            valid.model_copy(update={"project_ids": ["fake-proj"]}), rt.profile
        )
    with pytest.raises(ValueError, match="Unsupported skill"):
        validate_selection(
            valid.model_copy(
                update={"summary_line": "Experienced Rust and Kubernetes engineer."}
            ),
            rt.profile,
        )


def test_resume_renders_single_page_pdf(rt, tmp_path):
    selection, meta = select_resume(
        FakeLLM(
            ResumeSelection(
                summary_line="3rd year CSE student targeting AI/ML Intern roles with Python.",
                project_ids=["purva-netra", "skyguard-ai", "contentiq", "tripzy"],
                bullet_ids=["pn-1", "sg-1", "ciq-1", "tz-1"],
                skills_to_emphasise=["Python", "Machine Learning", "FastAPI"],
            ).model_dump_json()
        ),
        rt.profile,
        "AI/ML Intern using Python and FastAPI",
    )
    assert meta["used_llm"] is True
    out = tmp_path / "resume.pdf"
    rendered = render_resume_pdf(rt.profile, selection, out)
    assert rendered["pages"] == 1
    assert out.read_bytes().startswith(b"%PDF-")


def test_fact_check_catches_invented_claim_and_regenerates(rt):
    invented = "I built QuantumForge and have 5 years of experience in Rust and 9.8 CGPA."
    check = fact_check_cover_letter(None, invented, rt.profile)
    assert check.verdict == "has_unsupported_claims"
    assert any("rust" in c.casefold() for c in check.unsupported_claims)
    assert any("9.8" in c for c in check.unsupported_claims)

    selection = ResumeSelection(
        summary_line="3rd year CSE student skilled in Python.",
        project_ids=["purva-netra"],
        bullet_ids=["pn-1"],
        skills_to_emphasise=["Python"],
    )
    llm = FakeLLM(
        "I built InventedPlatform for this role.",
        FactCheckResult(
            unsupported_claims=["InventedPlatform is not in profile"],
            verdict="has_unsupported_claims",
        ).model_dump_json(),
        "I worked on Purva Netra using Python and Machine Learning.",
        FactCheckResult(unsupported_claims=[], verdict="supported").model_dump_json(),
    )
    res = generate_cover_letter(
        llm,
        rt.profile,
        selection,
        title="AI/ML Intern",
        company="Fixture",
        job_text="AI/ML Intern Python",
    )
    assert res["regenerated"] is True
    assert res["flagged_for_review"] is False
    assert "Purva Netra" in res["text"]

    llm_still_bad = FakeLLM(
        "I built FakeApp.",
        FactCheckResult(
            unsupported_claims=["FakeApp not in profile"],
            verdict="has_unsupported_claims",
        ).model_dump_json(),
        "I still mention FakeApp.",
        FactCheckResult(
            unsupported_claims=["FakeApp not in profile"],
            verdict="has_unsupported_claims",
        ).model_dump_json(),
    )
    flagged = generate_cover_letter(
        llm_still_bad,
        rt.profile,
        selection,
        title="AI/ML Intern",
        company="Fixture",
        job_text="AI/ML Intern Python",
    )
    assert flagged["regenerated"] is True
    assert flagged["flagged_for_review"] is True


def test_prepare_approve_edit_invalidation_and_apply(rt):
    _seed_opportunities(
        rt,
        (
            "https://jobs.example.org/ai-1",
            "AI/ML Intern",
            "Fixture",
            "Python Machine Learning FastAPI",
        ),
    )
    res = prepare_application(rt.root, rt.db, None, 1, now=NOW)
    assert res.files == ("resume.pdf", "cover_letter.pdf", "answers.md", "provenance.json")
    for name in res.files:
        assert (res.package_dir / name).is_file()
    prov = json.loads((res.package_dir / "provenance.json").read_text())
    assert prov["opportunity_id"] == 1
    assert prov["resume"]["pages"] == 1

    # Cannot mark applied while still awaiting approval.
    with pytest.raises(ApprovalRequired):
        mark_applied(rt.db, 1, root=rt.root, now=NOW)

    # Approve and verify state moves to approved.
    assert "Approved #" in approve_item(
        rt.db, res.approval_id, via="telegram", root=rt.root, now=NOW
    )
    with Session(rt.db) as s:
        assert s.get(Application, res.application_id).stage == "approved"

    # Mutate resume.pdf after approval -> invalidated and blocked.
    (res.package_dir / "resume.pdf").write_bytes(b"%PDF-tampered")
    with pytest.raises(ApprovalRequired):
        mark_applied(rt.db, 1, root=rt.root, now=NOW)
    with Session(rt.db) as s:
        assert s.get(Approval, res.approval_id).status == "invalidated"


def test_clean_prepare_approve_and_applied_with_followup(rt):
    _seed_opportunities(
        rt,
        (
            "https://jobs.example.org/ai-1",
            "AI/ML Intern",
            "Fixture",
            "Python Machine Learning",
        ),
    )
    res = prepare_application(rt.root, rt.db, None, 1, now=NOW)
    approve_item(rt.db, res.approval_id, via="cli", root=rt.root, now=NOW)
    msg, warnings = mark_applied(rt.db, 1, follow_up_days=7, root=rt.root, now=NOW)
    assert "Marked #1 applied" in msg
    assert warnings == []
    apps = list_applications(rt.db, stage="applied")
    assert len(apps) == 1
    assert apps[0]["follow_up_at"][:10] == "2026-12-18"
    due = follow_up_suggestions(rt.db, now=NOW + timedelta(days=8))
    assert len(due) == 1 and due[0]["due"] is True


def test_expired_and_rejected_approvals_cannot_be_approved(rt):
    _seed_opportunities(
        rt,
        (
            "https://jobs.example.org/ai-1",
            "AI/ML Intern",
            "Fixture",
            "Python Machine Learning",
        ),
        (
            "https://jobs.example.org/ai-2",
            "Backend Intern",
            "OtherCo",
            "Python FastAPI",
        ),
    )
    first = prepare_application(rt.root, rt.db, None, 1, now=NOW)
    with pytest.raises(ValueError, match="expired"):
        approve_item(
            rt.db,
            first.approval_id,
            via="cli",
            root=rt.root,
            now=NOW + timedelta(days=15),
        )
    with Session(rt.db) as s:
        assert s.get(Approval, first.approval_id).status == "expired"

    second = prepare_application(rt.root, rt.db, None, 2, now=NOW)
    assert f"Rejected #{second.approval_id}" == reject_item(
        rt.db, second.approval_id, via="telegram", reason="Skip for now", now=NOW
    )
    with pytest.raises(ValueError, match="rejected"):
        approve_item(rt.db, second.approval_id, via="cli", root=rt.root, now=NOW)
    with Session(rt.db) as s:
        events = s.scalars(
            select(ApplicationEvent).where(
                ApplicationEvent.opportunity_id == 2,
                ApplicationEvent.type == "approval_rejected",
            )
        ).all()
        assert len(events) == 1


def test_duplicate_prevention_and_same_company_warning(rt):
    _seed_opportunities(
        rt,
        (
            "https://jobs.example.org/acme-ml",
            "AI/ML Intern",
            "Acme Labs",
            "Python Machine Learning FastAPI work on neural models",
        ),
        (
            "https://mirror.example.org/acme-ml",
            "AI/ML Intern",
            "Acme Labs Pvt Ltd",
            "Python Machine Learning FastAPI work on neural models",
        ),
        (
            "https://jobs.example.org/acme-be",
            "Backend Developer",
            "Acme Labs",
            "Build distributed FastAPI backend APIs and SQL services",
        ),
    )
    with Session(rt.db) as s:
        opps = s.scalars(select(Opportunity).order_by(Opportunity.id)).all()
        assert opps[1].duplicate_of == opps[0].id
        assert opps[2].duplicate_of is None

    first = prepare_application(rt.root, rt.db, None, 1, now=NOW)
    assert first.warnings == []

    with pytest.raises(DuplicateApplicationError):
        prepare_application(rt.root, rt.db, None, 2, now=NOW)
    with pytest.raises(DuplicateApplicationError):
        mark_applied(rt.db, 2, root=rt.root, now=NOW)

    # A different role at the same company is allowed and emits a warning.
    second = prepare_application(rt.root, rt.db, None, 3, now=NOW)
    assert any("Acme Labs" in w for w in second.warnings)


def test_applied_without_prepared_package(rt):
    _seed_opportunities(
        rt,
        (
            "https://jobs.example.org/direct",
            "Python Developer",
            "DirectCo",
            "Python FastAPI",
        ),
    )
    assert change(rt, 1, "shortlisted", "Owner shortlist") == "#1 shortlisted"
    msg, _ = mark_applied(rt.db, 1, root=rt.root, now=NOW)
    assert "Marked #1 applied" in msg
    apps = list_applications(rt.db, stage="applied")
    assert len(apps) == 1 and apps[0]["package_dir"] is None


def test_cli_and_telegram_phase2_commands(rt, monkeypatch):
    _seed_opportunities(
        rt,
        (
            "https://jobs.example.org/cli-1",
            "AI/ML Intern",
            "CliCo",
            "Python Machine Learning",
        ),
        (
            "https://jobs.example.org/tg-2",
            "Backend Developer",
            "TgCo",
            "Python FastAPI",
        ),
    )
    monkeypatch.chdir(rt.root)
    runner = CliRunner()
    res = runner.invoke(app, ["prepare", "1"])
    assert res.exit_code == 0, res.output
    assert "Approval #1 pending" in res.output
    assert runner.invoke(app, ["approvals"]).exit_code == 0
    assert "Approved #1" in runner.invoke(app, ["approve", "1"]).output
    assert "Marked #1 applied" in runner.invoke(app, ["applied", "1"]).output
    assert "CliCo" in runner.invoke(app, ["applications"]).output

    bot = OwnerBot(rt)
    bot.owner = "123"
    replies = []

    async def reply_text(text, **kwargs):
        replies.append((text, kwargs.get("reply_markup")))

    def msg_update(chat_id, text):
        return SimpleNamespace(
            effective_chat=SimpleNamespace(type="private", id=chat_id),
            message=SimpleNamespace(text=text, reply_text=AsyncMock(side_effect=reply_text)),
        )

    def ctx(text):
        return SimpleNamespace(args=text.split()[1:])

    # Unauthorized chat is ignored.
    asyncio.run(bot.command(msg_update(999, "/prepare 2"), ctx("/prepare 2")))
    assert replies == []

    # Authorized owner prepares, inspects pending, approves, and marks applied.
    asyncio.run(bot.command(msg_update(123, "/prepare 2"), ctx("/prepare 2")))
    assert "Prepared #2" in replies[-1][0] and replies[-1][1] is not None
    asyncio.run(bot.command(msg_update(123, "/pending"), ctx("/pending")))
    assert "#2" in replies[-1][0]

    cb_answers = []

    async def cb_answer(text):
        cb_answers.append(text)

    cb = SimpleNamespace(
        effective_chat=SimpleNamespace(type="private", id=123),
        callback_query=SimpleNamespace(
            data="ap:2", answer=AsyncMock(side_effect=cb_answer), message=None
        ),
    )
    asyncio.run(bot.callback(cb, None))
    assert "Approved #2" in cb_answers[-1]
    assert len(list_approvals(rt.db, status="pending")) == 0
    asyncio.run(bot.command(msg_update(123, "/applied 2"), ctx("/applied 2")))
    assert "Marked #2 applied" in replies[-1][0]
