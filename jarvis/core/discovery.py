import asyncio
import json
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from jarvis.config_models import Queries, Watchlist
from jarvis.core import locks
from jarvis.db.models import (
    Notification,
    Opportunity,
    RunLog,
    RunStep,
    Source,
    SourceRun,
)
from jarvis.db.session import engine_for, utcnow
from jarvis.llm.client import LLMClient
from jarvis.pipeline.normalize import normalize_company
from jarvis.pipeline.store import save_job
from jarvis.settings import ProfileService, load_yaml, settings
from jarvis.sources.ats import Board
from jarvis.sources.base import RawListing
from jarvis.sources.http import PublicHTTP, SourceBlocked


@asynccontextmanager
async def lease(db, name):
    token = locks.acquire(db, name)
    if token is None:
        raise ValueError(f"{name} already running")

    async def heartbeat():
        while True:
            await asyncio.sleep(300)
            locks.renew(db, token)

    task = asyncio.create_task(heartbeat())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        locks.release(db, token)


class SavedFeed:
    def __init__(self, name, rows):
        self.name, self.rows = name, rows

    async def fetch(self):
        return self.rows


class Runtime:
    def __init__(self, root):
        self.root = Path(root)
        self.cfg = settings(self.root)
        self.db = engine_for(self.root / self.cfg.db_path)
        service = ProfileService(self.root)
        self.profile = service.load()
        with self.db.begin() as c:
            self.profile_version = service.snapshot(c)
        self.llm = LLMClient(self.root, self.cfg.llm, self.db, self.profile_version)
        self.http = PublicHTTP(self.cfg.politeness)
        self.watch = load_yaml(self.root / "config/companies.yaml", Watchlist).companies
        self.watched = {normalize_company(c.name) for c in self.watch}
        self.zone = ZoneInfo(self.cfg.timezone)

    def close(self):
        for client in self.llm.clients.values():
            client.close()
        self.db.dispose()

    def connectors(self):
        boards = []
        with Session(self.db) as s:
            for company in self.watch:
                if company.board in {"examplecompany", "exampleco", "examplelabs"}:
                    continue
                row = s.scalar(
                    select(Source).where(
                        Source.name == f"{company.ats}:{company.board}"
                    )
                )
                boards.append(
                    Board(
                        company,
                        self.http,
                        json.loads(row.config_json) if row and row.config_json else {},
                    )
                )
        from jarvis.sources.jobspy_source import Aggregator

        queries = load_yaml(self.root / "config/searches.yaml", Queries).searches
        return [
            *boards,
            *(Aggregator(site, q, self.http) for q in queries for site in q.sites),
        ]

    async def scan(self, feeds=None, source=None):
        feeds = self.connectors() if feeds is None else feeds
        if source:
            feeds = [f for f in feeds if source in {f.name, f.name.split(":")[0]}]
        if not feeds:
            raise ValueError(
                "No matching sources. Configure watched boards in config/companies.yaml."
            )
        workflow = "manual" if all(f.name == "manual" for f in feeds) else "discovery"
        async with lease(self.db, "discovery"):
            profile = ProfileService(self.root)
            self.profile = profile.load()
            with self.db.begin() as c:
                self.profile_version = profile.snapshot(c)
            self.llm.version = self.profile_version
            now = datetime.now(self.zone)
            with Session(self.db) as s, s.begin():
                stale = s.scalars(
                    select(RunLog).where(
                        RunLog.workflow == workflow, RunLog.status == "running"
                    )
                ).all()
                completed = set()
                for row in stale:
                    row.status = "interrupted"
                    row.finished_at = utcnow()
                    completed.update(
                        s.scalars(
                            select(RunStep.idempotency_key).where(
                                RunStep.run_id == row.id, RunStep.status == "ok"
                            )
                        )
                    )
                first = (
                    s.scalar(
                        select(RunLog.id)
                        .where(
                            RunLog.workflow == workflow,
                            RunLog.status.in_(["ok", "partial"]),
                        )
                        .limit(1)
                    )
                    is None
                )
                run = RunLog(workflow=workflow, started_at=utcnow())
                s.add(run)
                s.flush()
                run_id = run.id
            counts = {"sources": 0, "found": 0, "new": 0, "failed": 0, "skipped": 0}
            for feed in feeds:
                with Session(self.db) as s, s.begin():
                    src = s.scalar(select(Source).where(Source.name == feed.name))
                    if not src:
                        src = Source(
                            name=feed.name,
                            kind="ats"
                            if isinstance(feed, Board)
                            else "manual"
                            if feed.name == "manual"
                            else "aggregator",
                        )
                        s.add(src)
                        s.flush()
                    if hasattr(feed, "site"):
                        peers = s.scalars(
                            select(Source).where(
                                Source.name.startswith(feed.site + ":")
                            )
                        ).all()
                        if any(not peer.enabled for peer in peers):
                            src.enabled = 0
                        src.paused_until = max(
                            (peer.paused_until for peer in peers if peer.paused_until),
                            default=None,
                        )
                    if feed.name in completed:
                        s.add(
                            RunStep(
                                run_id=run_id,
                                step="fetch",
                                idempotency_key=feed.name,
                                status="ok",
                                finished_at=utcnow(),
                            )
                        )
                    if (
                        feed.name in completed
                        or not src.enabled
                        or src.paused_until
                        and src.paused_until > utcnow()
                    ):
                        counts["skipped"] += 1
                        continue
                    sid = src.id
                    step = RunStep(
                        run_id=run_id,
                        step="fetch",
                        idempotency_key=feed.name,
                        status="running",
                        started_at=utcnow(),
                    )
                    detail = SourceRun(
                        run_id=run_id, source_id=sid, started_at=utcnow()
                    )
                    s.add_all([step, detail])
                    s.flush()
                    step_id, detail_id = step.id, detail.id
                error = None
                added = found = 0
                try:
                    jobs = await feed.fetch()
                    found = len(jobs)
                    for job in jobs:
                        added += await save_job(self, job, sid, now)
                except (
                    ValueError,
                    httpx.HTTPError,
                    OSError,
                    KeyError,
                    TypeError,
                ) as exc:
                    error = type(exc).__name__
                    status = getattr(
                        getattr(exc, "response", None), "status_code", None
                    )
                    if status:
                        error += f" HTTP {status}"
                    with Session(self.db) as s, s.begin():
                        src = s.get(Source, sid)
                        if isinstance(exc, SourceBlocked):
                            error = str(exc)
                        if isinstance(exc, SourceBlocked) or status in {401, 403}:
                            src.enabled = 0
                            error += ". Source disabled; use manual text intake."
                        if status == 429:
                            src.paused_until = (
                                datetime.now(UTC) + timedelta(hours=4)
                            ).isoformat()
                        s.execute(
                            insert(Notification)
                            .values(
                                level="low",
                                title=feed.name,
                                body=error,
                                created_at=utcnow(),
                                dedupe_key=f"failure:{sid}:{now.date()}",
                            )
                            .on_conflict_do_nothing()
                        )
                with Session(self.db) as s, s.begin():
                    step = s.get(RunStep, step_id)
                    step.status, step.error, step.finished_at = (
                        "failed" if error else "ok",
                        error,
                        utcnow(),
                    )
                    detail = s.get(SourceRun, detail_id)
                    detail.finished_at, detail.found, detail.new, detail.error = (
                        utcnow(),
                        found,
                        added,
                        error,
                    )
                    if isinstance(feed, Board) and not error:
                        s.get(Source, sid).config_json = json.dumps(feed.cache)
                counts["sources"] += 1
                counts["failed"] += int(bool(error))
                counts["found"] += found
                counts["new"] += added
            with Session(self.db) as s, s.begin():
                pending = s.scalars(
                    select(Opportunity)
                    .where(Opportunity.notified_at.is_(None))
                    .order_by(Opportunity.current_score.desc(), Opportunity.id)
                ).all()
                from jarvis.core.scheduler import cron

                daily = cron(
                    self.cfg.schedule.daily_digest, self.zone
                ).get_next_fire_time(None, now)
                queued = 0
                for opp in pending:
                    if (
                        opp.status == "new"
                        and not opp.duplicate_of
                        and opp.current_score >= self.cfg.scoring.min_score_to_show
                        and opp.current_level != "low"
                        and (not first or queued < self.cfg.first_run.notify_top_n)
                    ):
                        s.execute(
                            insert(Notification)
                            .values(
                                level=opp.current_level,
                                title=opp.title,
                                ref_table="opportunities",
                                ref_id=opp.id,
                                held_until=daily.astimezone(UTC).isoformat()
                                if opp.current_level == "medium"
                                else None,
                                created_at=utcnow(),
                                dedupe_key=f"new:{opp.id}",
                            )
                            .on_conflict_do_nothing()
                        )
                        queued += 1
                    opp.notified_at = utcnow()
                row = s.get(RunLog, run_id)
                row.status = (
                    "failed"
                    if (not counts["sources"] and not completed)
                    or counts["failed"]
                    and counts["failed"] == counts["sources"]
                    else "partial"
                    if counts["failed"]
                    else "ok"
                )
                row.finished_at, row.summary = utcnow(), json.dumps(counts)
            return counts


def fixture_feeds(path):
    data = json.loads(path.read_text())
    return [
        SavedFeed(name, [RawListing.model_validate(j) for j in rows])
        for name, rows in data.items()
    ]
