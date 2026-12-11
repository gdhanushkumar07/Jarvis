"""SQLAlchemy mappings for the application tables in revision 0001."""

from sqlalchemy import (
    REAL,
    Column,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    desc,
    text,
)
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class Source(Base):
    __tablename__ = "sources"
    id = Column(Integer, primary_key=True)
    name = Column(Text, nullable=False)
    kind = Column(Text, nullable=False)
    enabled = Column(Integer, nullable=False, server_default=text("1"))
    paused_until = Column(Text)
    config_json = Column(Text)
    __table_args__ = (UniqueConstraint("name"),)


class RunLog(Base):
    __tablename__ = "run_log"
    id = Column(Integer, primary_key=True)
    workflow = Column(Text, nullable=False)
    started_at = Column(Text, nullable=False)
    finished_at = Column(Text)
    status = Column(Text, nullable=False, server_default=text("'running'"))
    summary = Column(Text)


class RunStep(Base):
    __tablename__ = "run_steps"
    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("run_log.id"), nullable=False)
    step = Column(Text, nullable=False)
    idempotency_key = Column(Text)
    status = Column(Text, nullable=False, server_default=text("'pending'"))
    error = Column(Text)
    attempt = Column(Integer, nullable=False, server_default=text("1"))
    started_at = Column(Text)
    finished_at = Column(Text)
    __table_args__ = (UniqueConstraint("run_id", "step", "idempotency_key"),)


class Lock(Base):
    __tablename__ = "locks"
    name = Column(Text, primary_key=True)
    owner_pid = Column(Integer, nullable=False)
    acquired_at = Column(Text, nullable=False)
    expires_at = Column(Text, nullable=False)


class SourceRun(Base):
    __tablename__ = "source_runs"
    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("run_log.id"))
    source_id = Column(Integer, ForeignKey("sources.id"), nullable=False)
    started_at = Column(Text)
    finished_at = Column(Text)
    found = Column(Integer, server_default=text("0"))
    new = Column(Integer, server_default=text("0"))
    error = Column(Text)


class ProfileSnapshot(Base):
    __tablename__ = "profile_snapshots"
    version = Column(Text, primary_key=True)
    created_at = Column(Text, nullable=False)
    yaml = Column(Text, nullable=False)


class Company(Base):
    __tablename__ = "companies"
    id = Column(Integer, primary_key=True)
    name = Column(Text, nullable=False)
    norm_name = Column(Text, nullable=False)
    website = Column(Text)
    careers_url = Column(Text)
    ats = Column(Text)
    ats_board = Column(Text)
    watchlist = Column(Integer, nullable=False, server_default=text("0"))
    notes = Column(Text)
    __table_args__ = (UniqueConstraint("norm_name"),)


class Opportunity(Base):
    __tablename__ = "opportunities"
    id = Column(Integer, primary_key=True)
    canonical_url = Column(Text, nullable=False)
    fingerprint = Column(Text, nullable=False)
    duplicate_of = Column(Integer, ForeignKey("opportunities.id"))
    company_id = Column(Integer, ForeignKey("companies.id"))
    title = Column(Text, nullable=False)
    company = Column(Text, nullable=False)
    location = Column(Text)
    is_remote = Column(Integer, nullable=False, server_default=text("0"))
    employment_type = Column(Text)
    stipend_text = Column(Text)
    stipend_inr_month = Column(Integer)
    deadline_at = Column(Text)
    deadline_text = Column(Text)
    posted_at = Column(Text)
    description = Column(Text)
    description_hash = Column(Text)
    skills_json = Column(Text)
    status = Column(Text, nullable=False, server_default=text("'new'"))
    dismiss_reason = Column(Text)
    injection_suspected = Column(Integer, nullable=False, server_default=text("0"))
    verify_state = Column(Text, nullable=False, server_default=text("'unchecked'"))
    verify_evidence = Column(Text)
    last_verified_at = Column(Text)
    current_score_id = Column(Integer)
    current_score = Column(REAL)
    current_level = Column(Text)
    notified_at = Column(Text)
    first_seen_at = Column(Text, nullable=False)
    last_seen_at = Column(Text, nullable=False)
    __table_args__ = (
        Index("idx_opp_fp", "fingerprint"),
        Index("idx_opp_deadline", "deadline_at"),
        Index("idx_opp_status", "status", desc("current_score")),
        UniqueConstraint("canonical_url"),
    )


class OpportunitySource(Base):
    __tablename__ = "opportunity_sources"
    id = Column(Integer, primary_key=True)
    opportunity_id = Column(Integer, ForeignKey("opportunities.id"), nullable=False)
    source_id = Column(Integer, ForeignKey("sources.id"), nullable=False)
    url = Column(Text, nullable=False)
    source_ref = Column(Text)
    seen_at = Column(Text, nullable=False)
    __table_args__ = (UniqueConstraint("source_id", "url"),)


class Score(Base):
    __tablename__ = "scores"
    id = Column(Integer, primary_key=True)
    opportunity_id = Column(Integer, ForeignKey("opportunities.id"), nullable=False)
    profile_version = Column(Text, ForeignKey("profile_snapshots.version"))
    prompt_version = Column(Text)
    text_hash = Column(Text)
    rule_score = Column(REAL, nullable=False)
    rule_breakdown_json = Column(Text)
    llm_score = Column(REAL)
    deadline_boost = Column(REAL, nullable=False, server_default=text("0"))
    final_score = Column(REAL, nullable=False)
    level = Column(Text, nullable=False)
    assessment_json = Column(Text)
    filter_reasons_json = Column(Text)
    llm_failed = Column(Integer, nullable=False, server_default=text("0"))
    created_at = Column(Text, nullable=False)
    __table_args__ = (Index("idx_scores_opp", "opportunity_id", desc("created_at")),)


class Application(Base):
    __tablename__ = "applications"
    id = Column(Integer, primary_key=True)
    opportunity_id = Column(Integer, ForeignKey("opportunities.id"), nullable=False)
    stage = Column(Text, nullable=False, server_default=text("'shortlisted'"))
    package_dir = Column(Text)
    applied_at = Column(Text)
    follow_up_at = Column(Text)
    last_event_at = Column(Text)
    notes = Column(Text)
    __table_args__ = (UniqueConstraint("opportunity_id"),)


class ApplicationEvent(Base):
    __tablename__ = "application_events"
    id = Column(Integer, primary_key=True)
    application_id = Column(Integer, ForeignKey("applications.id"))
    opportunity_id = Column(Integer, ForeignKey("opportunities.id"))
    type = Column(Text, nullable=False)
    actor = Column(Text, nullable=False)
    detail = Column(Text)
    created_at = Column(Text, nullable=False)


class Contact(Base):
    __tablename__ = "contacts"
    id = Column(Integer, primary_key=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False)
    name = Column(Text)
    role = Column(Text)
    email = Column(Text)
    source_url = Column(Text, nullable=False)
    contacted_at = Column(Text)
    notes = Column(Text)


class EmailDraft(Base):
    __tablename__ = "email_drafts"
    id = Column(Integer, primary_key=True)
    application_id = Column(Integer, ForeignKey("applications.id"))
    contact_id = Column(Integer, ForeignKey("contacts.id"))
    subject = Column(Text)
    body = Column(Text)
    gmail_draft_id = Column(Text)
    thread_id = Column(Text)
    status = Column(Text, nullable=False, server_default=text("'drafted'"))
    created_at = Column(Text, nullable=False)
    __table_args__ = (UniqueConstraint("gmail_draft_id"),)


class Approval(Base):
    __tablename__ = "approvals"
    id = Column(Integer, primary_key=True)
    type = Column(Text, nullable=False)
    ref_table = Column(Text)
    ref_id = Column(Integer)
    summary = Column(Text)
    payload_json = Column(Text)
    payload_hash = Column(Text, nullable=False)
    status = Column(Text, nullable=False, server_default=text("'pending'"))
    created_at = Column(Text, nullable=False)
    expires_at = Column(Text, nullable=False)
    decided_at = Column(Text)
    decided_via = Column(Text)
    __table_args__ = (Index("idx_appr_status", "status", "expires_at"),)


class Notification(Base):
    __tablename__ = "notifications"
    id = Column(Integer, primary_key=True)
    level = Column(Text, nullable=False)
    title = Column(Text, nullable=False)
    body = Column(Text)
    ref_table = Column(Text)
    ref_id = Column(Integer)
    created_at = Column(Text, nullable=False)
    held_until = Column(Text)
    sent_at = Column(Text)
    telegram_message_id = Column(Integer)
    dedupe_key = Column(Text, nullable=False)
    __table_args__ = (UniqueConstraint("dedupe_key"),)


class MemoryFact(Base):
    __tablename__ = "memory_facts"
    id = Column(Integer, primary_key=True)
    category = Column(Text)
    text = Column(Text, nullable=False)
    source = Column(Text)
    created_at = Column(Text, nullable=False)
    updated_at = Column(Text)


class LLMCache(Base):
    __tablename__ = "llm_cache"
    key = Column(Text, primary_key=True)
    response_json = Column(Text, nullable=False)
    created_at = Column(Text, nullable=False)


class LLMCall(Base):
    __tablename__ = "llm_calls"
    id = Column(Integer, primary_key=True)
    task = Column(Text)
    provider = Column(Text)
    model = Column(Text)
    tokens_in = Column(Integer)
    tokens_out = Column(Integer)
    latency_ms = Column(Integer)
    cache_hit = Column(Integer, nullable=False, server_default=text("0"))
    error = Column(Text)
    created_at = Column(Text, nullable=False)
    __table_args__ = (Index("idx_llm_calls_day", "created_at"),)
