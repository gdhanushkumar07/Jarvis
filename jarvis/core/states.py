from sqlalchemy import update
from sqlalchemy.orm import object_session

from jarvis.db.models import Application, ApplicationEvent, Opportunity
from jarvis.db.session import utcnow

OPPORTUNITY = {
    "new": {"shortlisted", "dismissed", "expired", "archived"},
    "shortlisted": {"prepared", "dismissed", "expired", "applied"},
    "prepared": {"applied", "dismissed", "expired"},
    "dismissed": {"shortlisted"},
}
APPLICATION = {
    "shortlisted": {"prepared", "withdrawn"},
    "prepared": {"approved", "withdrawn"},
    "approved": {"applied", "withdrawn"},
    "applied": {"replied", "interview", "rejected", "withdrawn", "no_response"},
    "replied": {"interview", "rejected", "offer", "withdrawn"},
    "interview": {"offer", "rejected", "withdrawn"},
}


class InvalidTransition(ValueError):
    pass


def transition(entity, to_state, reason, actor):
    session = object_session(entity)
    if session is None or actor not in {"system", "owner"} or not reason.strip():
        raise InvalidTransition(
            "A persisted entity, reason and valid actor are required"
        )
    if isinstance(entity, Opportunity):
        column, allowed = Opportunity.status, OPPORTUNITY
        refs = {"opportunity_id": entity.id}
    elif isinstance(entity, Application):
        column, allowed = Application.stage, APPLICATION
        refs = {"application_id": entity.id, "opportunity_id": entity.opportunity_id}
    else:
        raise InvalidTransition("Unknown entity")
    previous = getattr(entity, column.key)
    if to_state not in allowed.get(previous, ()) or (
        previous == "dismissed" and actor != "owner"
    ):
        raise InvalidTransition(f"{previous} -> {to_state} by {actor}")
    now = utcnow()
    changes = {column.key: to_state}
    if isinstance(entity, Application):
        changes["last_event_at"] = now
        if to_state == "applied":
            changes["applied_at"] = now
    elif to_state == "dismissed" or previous == "dismissed":
        changes["dismiss_reason"] = reason if to_state == "dismissed" else None
    result = session.execute(
        update(type(entity))
        .where(type(entity).id == entity.id, column == previous)
        .values(**changes)
    )
    if not result.rowcount:
        raise InvalidTransition("State changed concurrently")
    session.add(
        ApplicationEvent(
            **refs, type=to_state, actor=actor, detail=reason, created_at=now
        )
    )
