"""Typed configuration matching the four distributed YAML templates."""

from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, NonNegativeInt, PositiveInt, field_validator


class ConfigModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, hide_input_in_errors=True
    )


class Provider(ConfigModel):
    base_url: str
    api_key_env: str | None


class Links(ConfigModel):
    github: str
    linkedin: str
    portfolio: str


class Identity(ConfigModel):
    name: str
    email: str
    phone: str
    location: str
    links: Links


class Education(ConfigModel):
    degree: str
    institution: str
    graduation_year: PositiveInt
    stage: str
    cgpa: str


class Targets(ConfigModel):
    roles: list[str]
    secondary_roles: list[str]
    job_types: list[str]
    locations: list[str]
    remote_ok: bool
    min_stipend_inr_per_month: NonNegativeInt | None


class Availability(ConfigModel):
    internship_windows: list[str]
    can_start_after: str
    notice_period: str


class Skills(ConfigModel):
    strong: list[str]
    working: list[str]
    learning: list[str]


class Bullet(ConfigModel):
    id: str
    text: str
    tags: list[str]


class Project(ConfigModel):
    id: str
    name: str
    summary: str
    tech: list[str]
    bullets: list[Bullet]


class Rules(ConfigModel):
    dismiss_if: list[str]
    prefer: list[str]


class WritingRules(ConfigModel):
    email_tone: str
    cover_letter_tone: str


class Profile(ConfigModel):
    version: PositiveInt
    identity: Identity
    education: list[Education]
    targets: Targets
    availability: Availability
    skills: Skills
    interests: list[str]
    projects: list[Project]
    experience: list[Any]
    certifications: list[Any]
    rules: Rules
    writing_rules: WritingRules


class Route(ConfigModel):
    provider: str
    model: str


class Routing(ConfigModel):
    fast: list[Route]
    quality: list[Route]


class MaxInputChars(ConfigModel):
    local: NonNegativeInt
    hosted: NonNegativeInt


class Privacy(ConfigModel):
    local_only_tasks: list[str]


class Llm(ConfigModel):
    providers: dict[str, Provider]
    routing: Routing
    json_mode: Literal["auto"]
    max_input_chars: MaxInputChars
    privacy: Privacy
    max_calls_per_day: NonNegativeInt
    max_concurrency: NonNegativeInt
    request_timeout_seconds: NonNegativeInt


class Schedule(ConfigModel):
    discovery: str
    verify_active: str
    daily_digest: str
    weekly_summary: str
    catchup_if_older_than_hours: NonNegativeInt
    misfire_grace_hours: NonNegativeInt


class Telegram(ConfigModel):
    enabled: bool
    mode: Literal["polling"]


class QuietHours(ConfigModel):
    start: str
    end: str


class FocusBlock(ConfigModel):
    days: list[str]
    start: str
    end: str


class Levels(ConfigModel):
    critical_score: NonNegativeInt
    high_score: NonNegativeInt
    medium_score: NonNegativeInt


class Notifications(ConfigModel):
    telegram: Telegram
    quiet_hours: QuietHours
    focus_blocks: list[FocusBlock]
    max_digest_items: NonNegativeInt
    levels: Levels
    critical_deadline_days: NonNegativeInt


class Weights(ConfigModel):
    rule: float
    llm: float


class RuleWeights(ConfigModel):
    role_title: NonNegativeInt
    skill_overlap: NonNegativeInt
    location: NonNegativeInt
    recency: NonNegativeInt
    watchlist: NonNegativeInt
    stipend_present: NonNegativeInt


class DeadlineBoost(ConfigModel):
    within_days_3: NonNegativeInt
    within_days_7: NonNegativeInt


class Scoring(ConfigModel):
    weights: Weights
    rule_weights: RuleWeights
    deadline_boost: DeadlineBoost
    min_score_to_show: NonNegativeInt


class FirstRun(ConfigModel):
    notify_top_n: NonNegativeInt


class Verification(ConfigModel):
    recheck_after_hours: NonNegativeInt
    unknown_retry_hours: NonNegativeInt
    expire_after_unknown_days: NonNegativeInt


class RetentionDays(ConfigModel):
    llm_calls: NonNegativeInt
    run_steps: NonNegativeInt
    notifications: NonNegativeInt


class Politeness(ConfigModel):
    default_delay_seconds: NonNegativeInt
    user_agent: str


class Settings(ConfigModel):
    timezone: str
    db_path: Path
    ram_gb: PositiveInt
    llm: Llm
    schedule: Schedule
    notifications: Notifications
    scoring: Scoring
    first_run: FirstRun
    verification: Verification
    retention_days: RetentionDays
    politeness: Politeness

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("unknown timezone") from exc
        return value


class Company(ConfigModel):
    name: str
    ats: Literal["greenhouse", "lever", "ashby"]
    board: str


class Watchlist(ConfigModel):
    companies: list[Company]


class Search(ConfigModel):
    term: str
    location: str
    sites: list[str]
    hours_old: NonNegativeInt


class Queries(ConfigModel):
    searches: list[Search]
