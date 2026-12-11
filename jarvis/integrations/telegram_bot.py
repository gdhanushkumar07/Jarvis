import asyncio
import time

import httpx
from dotenv import dotenv_values
from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, NetworkError, RetryAfter, TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    filters,
)

from jarvis.core.approvals import (
    approve_item,
    list_approvals,
    mark_applied,
    reject_item,
)
from jarvis.core.briefing import (
    DeliveryUncertain,
    change,
    details,
    digest,
    listings,
    status,
)
from jarvis.core.discovery import SavedFeed
from jarvis.prep.package import prepare_application
from jarvis.sources.manual import extract


def credentials(rt):
    env = dotenv_values(rt.root / ".env", interpolate=False)
    return env.get("TELEGRAM_BOT_TOKEN"), env.get("TELEGRAM_OWNER_CHAT_ID")


class OwnerBot:
    def __init__(self, rt):
        self.rt = rt
        token, self.owner = credentials(rt)
        self.app = (
            Application.builder().token(token).build()
            if rt.cfg.notifications.telegram.enabled and token and self.owner
            else None
        )
        self.last = 0.0
        if self.app:
            self.app.add_handler(
                CommandHandler(
                    [
                        "today",
                        "top",
                        "show",
                        "shortlist",
                        "skip",
                        "prepare",
                        "pending",
                        "approve",
                        "reject",
                        "applied",
                        "add",
                        "status",
                    ],
                    self.command,
                )
            )
            self.app.add_handler(
                CallbackQueryHandler(self.callback, pattern=r"^(sl|sk|pr|ap|rj):\d+$")
            )
            self.app.add_handler(
                MessageHandler(filters.TEXT & ~filters.COMMAND, self.paste)
            )

    def allowed(self, update):
        return (
            update.effective_chat
            and update.effective_chat.type == "private"
            and str(update.effective_chat.id) == self.owner
        )

    async def send(self, items):
        body = "\n\n".join(text for _, text in items)
        keyboard = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        f"Shortlist #{oid}", callback_data=f"sl:{oid}"
                    ),
                    InlineKeyboardButton(f"Skip #{oid}", callback_data=f"sk:{oid}"),
                    InlineKeyboardButton(f"Prepare #{oid}", callback_data=f"pr:{oid}"),
                ]
                for oid, _ in items
            ]
        )
        for attempt in range(2):
            await asyncio.sleep(max(0, 1 + self.last - time.monotonic()))
            self.last = time.monotonic()
            try:
                msg = await self.app.bot.send_message(
                    self.owner,
                    body[:4000],
                    reply_markup=keyboard,
                    disable_web_page_preview=True,
                )
                return msg.message_id
            except RetryAfter as exc:
                if attempt:
                    raise
                delay = exc.retry_after
                await asyncio.sleep(
                    delay.total_seconds() if hasattr(delay, "total_seconds") else delay
                )

            except BadRequest:
                raise
            except NetworkError as exc:
                cause = exc.__cause__
                if isinstance(
                    cause, (httpx.ConnectError, httpx.ConnectTimeout)
                ) or type(cause).__name__ in {
                    "ConnectError",
                    "ConnectTimeout",
                    "PoolTimeout",
                }:
                    raise
                raise DeliveryUncertain(
                    "Check Telegram and reconcile this delivery"
                ) from None

    def _approval_markup(self, *approval_ids: int) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        f"Approve #{aid}", callback_data=f"ap:{aid}"
                    ),
                    InlineKeyboardButton(
                        f"Reject #{aid}", callback_data=f"rj:{aid}"
                    ),
                ]
                for aid in approval_ids
            ]
        )

    async def _prepare(self, oid: int) -> tuple[str, InlineKeyboardMarkup]:
        res = await asyncio.to_thread(
            prepare_application, self.rt.root, self.rt.db, self.rt.llm, oid
        )
        lines = [
            f"Prepared #{res.opportunity_id} in {res.package_dir.relative_to(self.rt.root)}",
            f"Files: {', '.join(res.files)}",
            f"Approval #{res.approval_id} pending review.",
        ]
        if res.flagged_for_review:
            lines.append("Cover letter flagged for owner review.")
        lines.extend(res.warnings)
        return "\n".join(lines), self._approval_markup(res.approval_id)

    async def callback(self, update, context):
        if not self.allowed(update):
            return
        action, raw_id = update.callback_query.data.split(":")
        target_id = int(raw_id)
        markup = None
        detail_msg = None
        try:
            if action in {"sl", "sk"}:
                reply = change(
                    self.rt,
                    target_id,
                    "shortlisted" if action == "sl" else "dismissed",
                    "Owner Telegram decision",
                    expected="new",
                )
            elif action == "pr":
                detail_msg, markup = await self._prepare(target_id)
                reply = f"Prepared #{target_id}"
            elif action == "ap":
                reply = approve_item(
                    self.rt.db, target_id, via="telegram", root=self.rt.root
                )
            else:
                reply = reject_item(self.rt.db, target_id, via="telegram")
        except (ValueError, OSError) as exc:
            reply = str(exc)
        await update.callback_query.answer(reply[:180])
        if detail_msg and update.callback_query.message:
            await update.callback_query.message.reply_text(
                detail_msg[:4000], reply_markup=markup, disable_web_page_preview=True
            )

    async def paste(self, update, context):
        if self.allowed(update):
            await self.add(update, update.message.text.strip())

    async def add(self, update, value):
        try:
            job = await extract(
                self.rt.http,
                self.rt.llm,
                **(
                    {"url": value}
                    if value.startswith(("https://", "http://"))
                    else {"text": value}
                ),
            )
            result = await self.rt.scan([SavedFeed("manual", [job])])
            reply = (
                "Could not save this listing" if result["failed"] else "Saved listing"
            )
        except (ValueError, OSError):
            reply = "Cannot read this listing. Paste its text instead."
        await update.message.reply_text(reply)

    async def command(self, update, context):
        if not self.allowed(update):
            return
        cmd = update.message.text.split()[0].split("@")[0]
        args = context.args or []
        markup = None
        try:
            if cmd == "/add":
                if not args:
                    raise ValueError("Use /add URL or paste listing text")
                return await self.add(update, " ".join(args))
            if cmd == "/today":
                sent = await digest(self.rt, self.send)
                reply = f"{len(sent)} digest items"
            elif cmd == "/top":
                reply = "\n".join(listings(self.rt)[:10]) or "No matches"
            elif cmd == "/show":
                reply = details(self.rt, int(args[0]))
            elif cmd in {"/skip", "/shortlist"}:
                reply = change(
                    self.rt,
                    int(args[0]),
                    "dismissed" if cmd == "/skip" else "shortlisted",
                    " ".join(args[1:]) or "Owner Telegram decision",
                )
            elif cmd == "/prepare":
                reply, markup = await self._prepare(int(args[0]))
            elif cmd == "/pending":
                rows = list_approvals(self.rt.db, status="pending")
                if not rows:
                    reply = "No pending approvals"
                else:
                    reply = "\n".join(
                        f"#{r['id']} {r['summary'] or r['type']} (expires {r['expires_at'][:10]})"
                        for r in rows
                    )
                    markup = self._approval_markup(*(r["id"] for r in rows[:5]))
            elif cmd == "/approve":
                reply = approve_item(
                    self.rt.db, int(args[0]), via="telegram", root=self.rt.root
                )
            elif cmd == "/reject":
                reply = reject_item(
                    self.rt.db,
                    int(args[0]),
                    via="telegram",
                    reason=" ".join(args[1:]) or "Owner rejected",
                )
            elif cmd == "/applied":
                message, warnings = mark_applied(
                    self.rt.db, int(args[0]), root=self.rt.root
                )
                reply = "\n".join([message, *warnings])
            else:
                reply = status(self.rt)
        except (ValueError, IndexError, OSError) as exc:
            reply = str(exc) if isinstance(exc, (ValueError, OSError)) else "Check the opportunity ID or command arguments"
        for i in range(0, len(reply), 4000):
            await update.message.reply_text(
                reply[i : i + 4000],
                reply_markup=markup if i == 0 else None,
                disable_web_page_preview=True,
            )

    async def start(self):
        if self.app:
            await self.app.initialize()
            await self.app.start()
            await self.app.updater.start_polling(bootstrap_retries=0)

    async def stop(self):
        if self.app:
            if self.app.updater.running:
                await self.app.updater.stop()
            if self.app.running:
                await self.app.stop()
            await self.app.shutdown()


async def setup(rt):
    token, _ = credentials(rt)
    if not token:
        raise ValueError("Set TELEGRAM_BOT_TOKEN in the local .env first")
    try:
        async with Bot(token) as bot:
            while True:
                for update in await bot.get_updates(timeout=25):
                    if (
                        update.effective_chat
                        and update.effective_chat.type == "private"
                    ):
                        return update.effective_chat.id
    except TelegramError:
        raise ValueError("Telegram setup could not connect") from None
