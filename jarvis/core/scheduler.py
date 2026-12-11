import asyncio
import logging
from datetime import UTC, datetime, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select
from sqlalchemy.orm import Session
from telegram.error import TelegramError

from jarvis.core.briefing import DeliveryUncertain, digest, held, verify_active
from jarvis.core.discovery import lease
from jarvis.db.models import Notification, RunLog
from jarvis.db.session import utcnow

log = logging.getLogger(__name__)


def cron(expression, zone):
    minute, hour, day, month, weekday = expression.split()
    names = ["sun", "mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    import re

    weekday = re.sub(r"(?<![/\d])\b[0-7]\b", lambda m: names[int(m[0])], weekday)
    return CronTrigger(
        minute=minute,
        hour=hour,
        day=day,
        month=month,
        day_of_week=weekday,
        timezone=zone,
    )


class Background:
    def __init__(self, rt, bot):
        self.rt, self.bot = rt, bot
        self.scheduler = AsyncIOScheduler(
            timezone=rt.zone,
            job_defaults={
                "max_instances": 1,
                "coalesce": True,
                "misfire_grace_time": rt.cfg.schedule.misfire_grace_hours * 3600,
            },
        )
        self.polling = False
        self.start_lock = asyncio.Lock()

    async def polling_start(self):
        async with self.start_lock:
            if not self.polling and self.bot.app:
                try:
                    await self.bot.start()
                    self.polling = True
                except (TelegramError, OSError):
                    log.warning("Telegram unavailable")
                    await self.bot.stop()

    async def run(self, name):
        rt = self.rt
        try:
            if name == "discovery":
                await rt.scan()
                return
            if name == "verify_active":
                await verify_active(rt)
            elif name in {"daily_digest", "urgent"}:
                if not self.bot.app:
                    return
                await digest(rt, self.bot.send, urgent=name == "urgent")
            elif name == "weekly_summary":
                if not self.bot.app or held(
                    datetime.now(rt.zone), "low", rt.cfg.notifications
                ):
                    return
                async with lease(rt.db, name):
                    with Session(rt.db) as s:
                        lows = [
                            (n.id, n.title, n.body)
                            for n in s.scalars(
                                select(Notification)
                                .where(
                                    Notification.level == "low",
                                    Notification.sent_at.is_(None),
                                )
                                .limit(10)
                            )
                        ]
                    if lows:
                        message = await self.bot.app.bot.send_message(
                            self.bot.owner,
                            "Weekly source report\n"
                            + "\n".join(f"{title}: {body}" for _, title, body in lows)[
                                :3900
                            ],
                        )
                        with Session(rt.db) as s, s.begin():
                            for nid, _, _ in lows:
                                n = s.get(Notification, nid)
                                n.sent_at, n.telegram_message_id = (
                                    utcnow(),
                                    message.message_id,
                                )
            if name != "urgent":
                with Session(rt.db) as s, s.begin():
                    s.add(
                        RunLog(
                            workflow=name,
                            status="ok",
                            started_at=utcnow(),
                            finished_at=utcnow(),
                        )
                    )
        except (ValueError, TelegramError, DeliveryUncertain, OSError) as exc:
            log.warning("Scheduled %s unavailable (%s)", name, type(exc).__name__)

    def last(self, name):
        with Session(self.rt.db) as s:
            stamp = s.scalar(
                select(RunLog.finished_at)
                .where(RunLog.workflow == name, RunLog.status.in_(["ok", "partial"]))
                .order_by(RunLog.id.desc())
                .limit(1)
            )
        return datetime.fromisoformat(stamp) if stamp else None

    async def catchup(self):
        await self.polling_start()
        now = datetime.now(UTC)
        last = self.last("discovery")
        if not last or now - last > timedelta(
            hours=self.rt.cfg.schedule.catchup_if_older_than_hours
        ):
            await self.run("discovery")
        for name in ["verify_active", "daily_digest", "weekly_summary"]:
            if name != "verify_active" and not self.bot.app:
                continue
            trigger = cron(getattr(self.rt.cfg.schedule, name), self.rt.zone)
            start = self.last(name) or now.astimezone(self.rt.zone).replace(
                hour=0, minute=0, second=0, microsecond=0
            ) - timedelta(seconds=1)
            due = trigger.get_next_fire_time(None, start + timedelta(microseconds=1))
            if due and due <= now:
                await self.run(name)

    async def tick(self):
        now = datetime.now(self.rt.zone)
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        due = cron(self.rt.cfg.schedule.daily_digest, self.rt.zone).get_next_fire_time(
            None, midnight
        )
        await self.run("daily_digest" if due and due <= now else "urgent")

    def start(self):
        for name in ["discovery", "verify_active", "daily_digest", "weekly_summary"]:
            self.scheduler.add_job(
                self.run,
                cron(getattr(self.rt.cfg.schedule, name), self.rt.zone),
                id=name,
                args=[name],
            )
        self.scheduler.add_job(
            self.catchup, "interval", minutes=30, next_run_time=datetime.now(UTC)
        )
        self.scheduler.add_job(self.tick, "interval", minutes=1)
        self.scheduler.start()

    async def stop(self):
        self.scheduler.shutdown(wait=False)
        await asyncio.sleep(0)
        await self.bot.stop()
