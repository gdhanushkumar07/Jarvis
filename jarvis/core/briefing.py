import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from jarvis.core.discovery import lease
from jarvis.core.states import transition
from jarvis.db.models import ApplicationEvent, Notification, Opportunity, RunLog, Score
from jarvis.db.session import utcnow
from jarvis.pipeline.verify import verify


def visible(now):
    return (
        Opportunity.duplicate_of.is_(None),
        Opportunity.status.in_(["new", "shortlisted", "prepared"]),
        (
            Opportunity.deadline_at.is_(None)
            | (Opportunity.deadline_at >= now.astimezone(UTC).isoformat())
        ),
    )


def describe(s, opp):
    score = s.get(Score, opp.current_score_id)
    rule = json.loads(score.rule_breakdown_json)
    fit = json.loads(score.assessment_json or "{}")
    positives = fit.get("reasons_for") or [
        f"{k.replace('_', ' ')} +{v:g}"
        for k, v in sorted(rule.items(), key=lambda kv: -kv[1])
        if v
    ]
    negatives = (
        fit.get("reasons_against")
        or [f"No {k.replace('_', ' ')} points" for k, v in rule.items() if v == 0]
        or ["Eligibility requires owner review"]
    )
    ranking = (
        f"rule {score.rule_score:g} / model {score.llm_score:g} / deadline +{score.deadline_boost:g}"
        if score.llm_score is not None
        else f"rule-only score {score.rule_score:g}"
    )
    related = s.scalar(
        select(func.count())
        .select_from(Opportunity)
        .where(
            Opportunity.fingerprint == opp.fingerprint,
            Opportunity.duplicate_of.is_(None),
        )
    )
    lines = [
        f"#{opp.id} {opp.title} — {opp.company}",
        f"{opp.location or 'Location unknown'} | {opp.stipend_text or 'Stipend unknown'} | Deadline {opp.deadline_text or 'unknown'}",
        f"{opp.current_level} {opp.current_score:g} ({ranking})",
        *positives[:2],
        *negatives[:1],
    ]
    if score.llm_failed:
        lines.append("LLM scoring unavailable")
    if opp.injection_suspected:
        lines.append(
            "Untrusted posting contains instruction-like text. Review the source."
        )
    if related > 1:
        lines.append(f"{related} similar roles at {opp.company}")
    if opp.dismiss_reason:
        lines.append(opp.dismiss_reason)
    lines.append(opp.canonical_url)
    return "\n".join(lines)


def details(rt, oid):
    with Session(rt.db) as s:
        opp = s.get(Opportunity, oid)
        if not opp:
            raise ValueError("Unknown opportunity")
        score = s.get(Score, opp.current_score_id)
        return (
            describe(s, opp)
            + "\nRule breakdown: "
            + str(json.loads(score.rule_breakdown_json))
        )


def listings(rt, status="new", min_score=None):
    with Session(rt.db) as s:
        conditions = [
            Opportunity.duplicate_of.is_(None),
            Opportunity.status == status,
            Opportunity.current_score
            >= (rt.cfg.scoring.min_score_to_show if min_score is None else min_score),
        ]
        if status in {"new", "shortlisted", "prepared"}:
            conditions.extend(visible(datetime.now(UTC)))
        return [
            f"#{o.id} {o.current_score:g} {o.title} — {o.company}"
            for o in s.scalars(
                select(Opportunity)
                .where(*conditions)
                .order_by(Opportunity.current_score.desc(), Opportunity.id)
            )
        ]


def change(rt, oid, state, reason, *, expected=None):
    with Session(rt.db) as s, s.begin():
        opp = s.get(Opportunity, oid)
        if not opp:
            raise ValueError("Unknown opportunity")
        if expected and opp.status != expected:
            return f"#{oid} already {opp.status}"
        if opp.status != state:
            transition(opp, state, reason, "owner")
        return f"#{oid} {state}"


def window(now, start, end):
    clock = now.strftime("%H:%M")
    return start <= clock < end if start <= end else clock >= start or clock < end


def held(now, level, cfg):
    if window(now, cfg.quiet_hours.start, cfg.quiet_hours.end):
        return True
    for b in cfg.focus_blocks:
        day = (
            now - timedelta(days=1)
            if b.start > b.end and now.strftime("%H:%M") < b.end
            else now
        )
        if (
            level != "critical"
            and day.strftime("%a") in b.days
            and window(now, b.start, b.end)
        ):
            return True
    return False


UNCERTAIN = "9999-12-31T23:59:59+00:00"


class DeliveryUncertain(RuntimeError):
    """The remote service may have accepted the message."""


def batches(entries):
    batch = []
    length = 0
    for nid, oid, body in entries:
        # Telegram counts UTF-16 code units, including supplementary characters.
        encoded = body.encode("utf-16-le")
        if len(encoded) > 7800:
            body = encoded[:7798].decode("utf-16-le", errors="ignore") + "…"
        size = len(body.encode("utf-16-le")) // 2
        if batch and length + size + 2 > 4000:
            yield batch
            batch = []
            length = 0
        batch.append((nid, oid, body))
        length += size + 2
    if batch:
        yield batch


def reconcile(rt, oid, received):
    with Session(rt.db) as s, s.begin():
        row = s.scalar(
            select(Notification).where(
                Notification.ref_table == "opportunities",
                Notification.ref_id == oid,
                Notification.held_until == UNCERTAIN,
                Notification.sent_at.is_(None),
            )
        )
        if not row:
            raise ValueError("No uncertain delivery for that opportunity")
        row.held_until = None
        if received:
            row.sent_at = utcnow()


async def digest(rt, send=None, now=None, urgent=False):
    now = (now or datetime.now(rt.zone)).astimezone(rt.zone)
    async with lease(rt.db, "digest"):
        with Session(rt.db) as s:
            today = (
                now.replace(hour=0, minute=0, second=0, microsecond=0)
                .astimezone(UTC)
                .isoformat()
            )
            used = s.scalar(
                select(func.count())
                .select_from(Notification)
                .where(
                    Notification.ref_table == "opportunities",
                    (
                        (Notification.sent_at >= today)
                        | (Notification.held_until == UNCERTAIN)
                    ),
                )
            )
            slots = max(0, rt.cfg.notifications.max_digest_items - used)
            query = (
                select(Notification, Opportunity)
                .join(Opportunity, Opportunity.id == Notification.ref_id)
                .where(
                    Notification.sent_at.is_(None),
                    (
                        Notification.held_until.is_(None)
                        | (Notification.held_until <= now.astimezone(UTC).isoformat())
                    ),
                    Notification.ref_table == "opportunities",
                    *visible(now),
                )
                .order_by(Opportunity.current_score.desc(), Opportunity.id)
            )
            entries = [
                (n.id, o.id, describe(s, o))
                for n, o in s.execute(query)
                if not held(now, n.level, rt.cfg.notifications)
                and (not urgent or n.level in {"critical", "high"})
            ][:slots]
        if send:
            for batch in batches(entries):
                ids = [nid for nid, _, _ in batch]
                # Telegram has no idempotency token. Preserve ambiguous deliveries across a crash.
                with Session(rt.db) as s, s.begin():
                    s.execute(
                        update(Notification)
                        .where(Notification.id.in_(ids))
                        .values(held_until=UNCERTAIN)
                    )
                try:
                    mid = await send([(oid, body) for _, oid, body in batch])
                except DeliveryUncertain:
                    raise
                except Exception:
                    with Session(rt.db) as s, s.begin():
                        s.execute(
                            update(Notification)
                            .where(Notification.id.in_(ids))
                            .values(held_until=None)
                        )
                    raise
                with Session(rt.db) as s, s.begin():
                    s.execute(
                        update(Notification)
                        .where(Notification.id.in_(ids))
                        .values(
                            held_until=None,
                            sent_at=now.astimezone(UTC).isoformat(),
                            telegram_message_id=mid,
                        )
                    )
        return [body for _, _, body in entries]


async def verify_active(rt):
    async with lease(rt.db, "verify"):
        now = datetime.now(UTC)
        with Session(rt.db) as s:
            rows = [
                (o.id, o.canonical_url, o.title)
                for o in s.scalars(
                    select(Opportunity).where(
                        Opportunity.status.in_(["new", "prepared", "shortlisted"]),
                        Opportunity.duplicate_of.is_(None),
                    )
                )
                if now - datetime.fromisoformat(o.last_verified_at or o.first_seen_at)
                >= timedelta(
                    hours=rt.cfg.verification.unknown_retry_hours
                    if o.verify_state == "unknown"
                    else rt.cfg.verification.recheck_after_hours
                )
            ]
        for oid, url, title in rows:
            state, evidence = await verify(rt.http, url, title)
            with Session(rt.db) as s, s.begin():
                opp = s.get(Opportunity, oid)
                if opp.status not in {"new", "shortlisted", "prepared"}:
                    continue
                since = now.isoformat()
                if opp.verify_state == "unknown":
                    since = json.loads(opp.verify_evidence)["since"]
                opp.verify_evidence = json.dumps(
                    {
                        "evidence": evidence,
                        "since": since if state == "unknown" else now.isoformat(),
                    }
                )
                opp.verify_state, opp.last_verified_at = state, utcnow()
                if state == "expired":
                    transition(opp, "expired", evidence, "system")
                elif (
                    state == "unknown"
                    and opp.status == "new"
                    and now - datetime.fromisoformat(since)
                    >= timedelta(days=rt.cfg.verification.expire_after_unknown_days)
                ):
                    transition(opp, "archived", "stale-unverifiable", "system")
        return len(rows)


def status(rt):
    with Session(rt.db) as s:
        run = s.scalar(
            select(RunLog)
            .where(RunLog.workflow == "discovery")
            .order_by(RunLog.id.desc())
            .limit(1)
        )
        report = (
            f"Last scan: {run.status} {run.finished_at or run.started_at} {run.summary or ''}"
            if run
            else "No discovery runs yet"
        )
        cutoff = (datetime.now(UTC) - timedelta(days=7)).isoformat()
        deliveries = set(
            s.scalars(
                select(Notification.ref_id).where(
                    Notification.ref_table == "opportunities",
                    Notification.sent_at >= cutoff,
                )
            )
        )
        shortlisted = set(
            s.scalars(
                select(ApplicationEvent.opportunity_id).where(
                    ApplicationEvent.opportunity_id.in_(deliveries),
                    ApplicationEvent.created_at >= cutoff,
                    ApplicationEvent.actor == "owner",
                    ApplicationEvent.type == "shortlisted",
                )
            )
        )
        report += f"\nLast 7 days: {len(deliveries)} digest items delivered, {len(shortlisted)} shortlisted by owner."
        pending = s.scalars(
            select(Notification.ref_id).where(Notification.held_until == UNCERTAIN)
        ).all()
        if pending:
            report += "\nCheck Telegram for uncertain deliveries: " + ", ".join(
                map(str, pending)
            )
        return report
