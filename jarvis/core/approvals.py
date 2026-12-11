import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from jarvis.core.registry import ApprovalRequired, Registry, Tool, payload_hash
from jarvis.core.states import transition
from jarvis.db.models import Application, ApplicationEvent, Approval, Opportunity
from jarvis.pipeline.normalize import normalize_company

PACKAGE_FILES = ("resume.pdf", "cover_letter.pdf", "email_draft.md", "answers.md")
TERMINAL_STAGES = {"rejected", "offer", "withdrawn", "no_response"}
VALID_DECISION_SOURCES = {"telegram", "cli", "dashboard"}


class DuplicateApplicationError(ValueError):
    pass


def _now(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(UTC)
    return now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)


def _resolve_dir(raw_path: str, root: Path | None) -> Path:
    path = Path(raw_path)
    return path if path.is_absolute() or root is None else root / path


def package_artifacts(
    package_dir: Path, expected_files: list[str] | None = None
) -> dict[str, bytes]:
    names = (
        expected_files
        if expected_files is not None
        else [name for name in PACKAGE_FILES if (package_dir / name).is_file()]
    )
    artifacts: dict[str, bytes] = {}
    for name in names:
        file = package_dir / name
        if not file.is_file():
            raise FileNotFoundError(f"Missing package artifact: {name}")
        artifacts[name] = file.read_bytes()
    return artifacts


def cluster_ids(session: Session, opp: Opportunity) -> list[int]:
    primary_id = opp.duplicate_of or opp.id
    return list(
        session.scalars(
            select(Opportunity.id).where(
                (Opportunity.id == primary_id)
                | (Opportunity.duplicate_of == primary_id)
            )
        )
    )


def find_existing_application(session: Session, opp: Opportunity) -> Application | None:
    ids = cluster_ids(session, opp)
    return session.scalar(
        select(Application).where(Application.opportunity_id.in_(ids))
    )


def company_warnings(session: Session, opp: Opportunity) -> list[str]:
    target = normalize_company(opp.company)
    rows = session.execute(
        select(Application, Opportunity)
        .join(Opportunity, Opportunity.id == Application.opportunity_id)
        .where(
            Application.opportunity_id != opp.id,
            Application.stage.notin_(TERMINAL_STAGES),
        )
    ).all()
    warnings = []
    for app, other in rows:
        same_company = (
            opp.company_id is not None and opp.company_id == other.company_id
        ) or normalize_company(other.company) == target
        if same_company:
            warnings.append(
                f"Open application #{app.id} already exists at {other.company} ({other.title}, stage: {app.stage})"
            )
    return warnings


def create_application_for_prepare(
    session: Session, opp: Opportunity, package_dir: str, *, actor: str = "owner"
) -> tuple[Application, list[str]]:
    existing = find_existing_application(session, opp)
    if existing is not None:
        if existing.opportunity_id != opp.id:
            raise DuplicateApplicationError(
                f"Application #{existing.id} already exists for duplicate opportunity #{existing.opportunity_id}"
            )
        raise DuplicateApplicationError(
            f"Application #{existing.id} already exists for #{opp.id} (stage: {existing.stage})"
        )
    if opp.duplicate_of is not None:
        raise DuplicateApplicationError(
            f"Opportunity #{opp.id} is a duplicate of #{opp.duplicate_of}"
        )
    warnings = company_warnings(session, opp)
    if opp.status == "new":
        transition(opp, "shortlisted", "Shortlisted for preparation", actor)
    if opp.status != "shortlisted":
        raise ValueError(f"Opportunity #{opp.id} cannot be prepared from {opp.status}")
    transition(opp, "prepared", "Prepared application package", actor)
    app = Application(
        opportunity_id=opp.id,
        stage="shortlisted",
        package_dir=package_dir,
    )
    session.add(app)
    session.flush()
    transition(app, "prepared", "Prepared application package", actor)
    return app, warnings


def create_package_approval(
    session: Session,
    *,
    application: Any,
    opp: Any,
    package_dir: Path,
    summary: str,
    root: Path | None = None,
    now: datetime | None = None,
) -> Approval:
    current = _now(now)
    artifacts = package_artifacts(package_dir)
    digest = payload_hash("application_package", artifacts)
    expiry = current + timedelta(days=14)
    if opp.deadline_at:
        deadline = datetime.fromisoformat(opp.deadline_at)
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=UTC)
        expiry = min(expiry, deadline.astimezone(UTC))
    stored_dir = str(package_dir.relative_to(root)) if root and package_dir.is_relative_to(root) else str(package_dir)
    approval = Approval(
        type="application_package",
        ref_table="applications",
        ref_id=application.id,
        summary=summary,
        payload_json=json.dumps(
            {
                "package_dir": stored_dir,
                "files": sorted(artifacts),
                "opportunity_id": opp.id,
            }
        ),
        payload_hash=digest,
        status="pending" if expiry > current else "expired",
        created_at=current.isoformat(),
        expires_at=expiry.isoformat(),
    )
    session.add(approval)
    session.flush()
    return approval


def _expire_stale_pending(session: Session, current: datetime) -> None:
    rows: Any = session.scalars(
        select(Approval).where(Approval.status == "pending")
    ).all()
    for row in rows:
        if datetime.fromisoformat(row.expires_at) <= current:
            row.status = "expired"


def list_approvals(
    db, *, status: str | None = "pending", now: datetime | None = None
) -> list[dict]:
    current = _now(now)
    with Session(db) as s, s.begin():
        _expire_stale_pending(s, current)
        query = select(Approval).order_by(Approval.id.desc())
        if status:
            query = query.where(Approval.status == status)
        rows = s.scalars(query).all()
        return [
            {
                "id": r.id,
                "type": r.type,
                "ref_table": r.ref_table,
                "ref_id": r.ref_id,
                "summary": r.summary,
                "status": r.status,
                "created_at": r.created_at,
                "expires_at": r.expires_at,
                "decided_at": r.decided_at,
                "decided_via": r.decided_via,
                "payload": json.loads(r.payload_json or "{}"),
            }
            for r in rows
        ]


def _verify_package_row(
    row: Any, *, root: Path | None, current: datetime
) -> str | None:
    if datetime.fromisoformat(row.expires_at) <= current:
        return "expired"
    if row.type == "application_package" and row.payload_json:
        meta = json.loads(row.payload_json)
        pkg_dir = _resolve_dir(meta["package_dir"], root)
        try:
            artifacts = package_artifacts(pkg_dir, meta.get("files"))
        except FileNotFoundError:
            return "invalidated"
        if payload_hash(row.type, artifacts) != row.payload_hash:
            return "invalidated"
    return None


def approve_item(
    db,
    approval_id: int,
    *,
    via: str,
    root: Path | None = None,
    now: datetime | None = None,
) -> str:
    if via not in VALID_DECISION_SOURCES:
        raise ValueError(f"Invalid approval source: {via}")
    current = _now(now)
    with Session(db) as s:
        row: Any = s.get(Approval, approval_id)
        if not row:
            raise ValueError(f"Unknown approval #{approval_id}")
        if row.status != "pending":
            raise ValueError(f"Approval #{approval_id} is {row.status}")
        failure = _verify_package_row(row, root=root, current=current)
        if failure:
            row.status = failure
            s.commit()
            if failure == "expired":
                raise ValueError(f"Approval #{approval_id} has expired")
            raise ValueError(
                f"Approval #{approval_id} invalidated: package artifacts changed"
            )
        row.status = "approved"
        row.decided_at = current.isoformat()
        row.decided_via = via
        if row.ref_table == "applications" and row.ref_id:
            app = s.get(Application, row.ref_id)
            if app and app.stage == "prepared":
                transition(app, "approved", f"Approved #{approval_id} via {via}", "owner")
        s.commit()
        return f"Approved #{approval_id} ({row.summary or row.type})"


def reject_item(
    db,
    approval_id: int,
    *,
    via: str,
    reason: str = "Owner rejected",
    now: datetime | None = None,
) -> str:
    if via not in VALID_DECISION_SOURCES:
        raise ValueError(f"Invalid approval source: {via}")
    current = _now(now)
    with Session(db) as s:
        row: Any = s.get(Approval, approval_id)
        if not row:
            raise ValueError(f"Unknown approval #{approval_id}")
        if row.status != "pending":
            raise ValueError(f"Approval #{approval_id} is {row.status}")
        if datetime.fromisoformat(row.expires_at) <= current:
            row.status = "expired"
            s.commit()
            raise ValueError(f"Approval #{approval_id} has expired")
        row.status = "rejected"
        row.decided_at = current.isoformat()
        row.decided_via = via
        if row.ref_table == "applications" and row.ref_id:
            app = s.get(Application, row.ref_id)
            if app:
                s.add(
                    ApplicationEvent(
                        application_id=app.id,
                        opportunity_id=app.opportunity_id,
                        type="approval_rejected",
                        actor="owner",
                        detail=reason,
                        created_at=current.isoformat(),
                    )
                )
        s.commit()
        return f"Rejected #{approval_id}"


def verify_package_approval(
    db,
    approval_id: int,
    *,
    root: Path | None = None,
    now: datetime | None = None,
) -> dict[str, bytes]:
    current = _now(now)
    with Session(db) as s:
        row: Any = s.get(Approval, approval_id)
        if not row or row.type != "application_package":
            raise ApprovalRequired(f"Owner approval required (id {approval_id})")
        if row.status != "approved":
            raise ApprovalRequired(
                f"Approval #{approval_id} is {row.status}, not approved"
            )
        meta = json.loads(row.payload_json or "{}")
        pkg_dir = _resolve_dir(meta["package_dir"], root)
        try:
            artifacts = package_artifacts(pkg_dir, meta.get("files"))
        except FileNotFoundError:
            row.status = "invalidated"
            s.commit()
            raise ApprovalRequired(
                f"Approval #{approval_id} invalidated: missing artifact"
            ) from None
        reg = Registry(db)
        reg.register(
            Tool(
                name="application_package",
                description=row.summary or "Application package",
                permission="approval_required",
                side_effects="local_write",
                run=lambda snap: dict(snap),
            )
        )
        # Reuses Registry's expiry + hash validation on a fresh check.
        if datetime.fromisoformat(row.expires_at) <= current:
            row.status = "expired"
            s.commit()
            raise ApprovalRequired(f"Approval #{approval_id} expired")
        return reg.invoke("application_package", artifacts, approval_id=approval_id)  # type: ignore[return-value]


def mark_applied(
    db,
    opportunity_id: int,
    *,
    follow_up_days: int = 7,
    root: Path | None = None,
    now: datetime | None = None,
) -> tuple[str, list[str]]:
    current = _now(now)
    follow_up_at = (current + timedelta(days=follow_up_days)).isoformat()
    with Session(db) as s:
        opp = s.get(Opportunity, opportunity_id)
        if not opp:
            raise ValueError(f"Unknown opportunity #{opportunity_id}")
        existing = find_existing_application(s, opp)
        if existing and existing.opportunity_id != opp.id:
            raise DuplicateApplicationError(
                f"Application #{existing.id} already exists for duplicate opportunity #{existing.opportunity_id}"
            )
        warnings = company_warnings(s, opp)
        if existing is not None:
            if existing.stage == "prepared":
                raise ApprovalRequired(
                    f"Approve the prepared package for #{opportunity_id} before marking applied"
                )
            if existing.stage == "approved":
                appr = s.scalar(
                    select(Approval)
                    .where(
                        Approval.ref_table == "applications",
                        Approval.ref_id == existing.id,
                        Approval.type == "application_package",
                    )
                    .order_by(Approval.id.desc())
                )
                if appr is None:
                    raise ApprovalRequired("Missing package approval record")
                # Commit happens only after verification; verify_package_approval uses a separate session.
                approval_id = appr.id
            else:
                approval_id = None
        else:
            approval_id = None

    if approval_id is not None:
        verify_package_approval(db, approval_id, root=root, now=current)

    with Session(db) as s, s.begin():
        target_opp: Any = s.get(Opportunity, opportunity_id)
        assert target_opp is not None
        tracked: Any = find_existing_application(s, target_opp)
        if tracked is not None:
            transition(tracked, "applied", "Owner submitted application manually", "owner")
            tracked.follow_up_at = follow_up_at
            transition(target_opp, "applied", "Owner submitted application manually", "owner")
            return (
                f"Marked #{opportunity_id} applied; follow up on {follow_up_at[:10]}",
                warnings,
            )
        if target_opp.duplicate_of is not None:
            raise DuplicateApplicationError(
                f"Opportunity #{target_opp.id} is a duplicate of #{target_opp.duplicate_of}"
            )
        transition(target_opp, "applied", "Owner applied without prepared package", "owner")
        app = Application(
            opportunity_id=target_opp.id,
            stage="applied",
            applied_at=current.isoformat(),
            follow_up_at=follow_up_at,
            last_event_at=current.isoformat(),
            notes="Applied without prepared package",
        )
        s.add(app)
        s.flush()
        s.add(
            ApplicationEvent(
                application_id=app.id,
                opportunity_id=target_opp.id,
                type="applied",
                actor="owner",
                detail="Owner applied without prepared package",
                created_at=current.isoformat(),
            )
        )
        return (
            f"Marked #{opportunity_id} applied; follow up on {follow_up_at[:10]}",
            warnings,
        )


def list_applications(db, *, stage: str | None = None) -> list[dict]:
    with Session(db) as s:
        query = (
            select(Application, Opportunity)
            .join(Opportunity, Opportunity.id == Application.opportunity_id)
            .order_by(Application.id.desc())
        )
        if stage:
            query = query.where(Application.stage == stage)
        return [
            {
                "id": app.id,
                "opportunity_id": app.opportunity_id,
                "title": opp.title,
                "company": opp.company,
                "stage": app.stage,
                "package_dir": app.package_dir,
                "applied_at": app.applied_at,
                "follow_up_at": app.follow_up_at,
            }
            for app, opp in s.execute(query).all()
        ]


def follow_up_suggestions(db, *, now: datetime | None = None) -> list[dict]:
    current = _now(now).isoformat()
    with Session(db) as s:
        rows = s.execute(
            select(Application, Opportunity)
            .join(Opportunity, Opportunity.id == Application.opportunity_id)
            .where(
                Application.stage == "applied",
                Application.follow_up_at.is_not(None),
            )
            .order_by(Application.follow_up_at.asc())
        ).all()
        return [
            {
                "application_id": app.id,
                "opportunity_id": opp.id,
                "title": opp.title,
                "company": opp.company,
                "follow_up_at": app.follow_up_at,
                "due": app.follow_up_at <= current,
            }
            for app, opp in rows
        ]
