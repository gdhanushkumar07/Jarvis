import asyncio
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

import typer
from telegram.error import TelegramError

from jarvis.bootstrap import initialize
from jarvis.db.backup import backup as snapshot
from jarvis.db.migrate import migrate as upgrade
from jarvis.settings import ProfileService, settings

app = typer.Typer(no_args_is_help=True, pretty_exceptions_show_locals=False)
profile = typer.Typer()
app.add_typer(profile, name="profile")


@contextmanager
def friendly_errors():
    try:
        yield
    except TelegramError:
        typer.echo(
            "Telegram unavailable. Check local bot settings and the delivery queue.",
            err=True,
        )
        raise typer.Exit(1) from None
    except (ValueError, OSError, sqlite3.Error) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None


@app.command()
def init():
    """Copy missing configuration files and initialize local storage."""
    with friendly_errors():
        typer.echo(f"Initialized {initialize(Path.cwd())}")


@profile.command()
def validate():
    """Report incomplete owner fields and malformed configuration."""
    root = Path.cwd()
    with friendly_errors():
        settings(root)
        ProfileService(root).load(require_complete=True)
        typer.echo("Profile and settings valid")


@app.command()
def doctor():
    """Check installation, permissions, database, PDF and optional providers."""
    from jarvis.doctor import diagnose

    with friendly_errors():
        for message in diagnose(Path.cwd()):
            typer.echo(message)


@app.command()
def backup():
    root = Path.cwd()
    with friendly_errors():
        typer.echo(snapshot(root / settings(root).db_path, root / "data/backups"))


@app.command()
def migrate():
    root = Path.cwd()
    with friendly_errors():
        upgrade(root / settings(root).db_path, root / "data/backups")
        typer.echo("Database at head")


@contextmanager
def runtime():
    from jarvis.core.discovery import Runtime

    with friendly_errors():
        rt = Runtime(Path.cwd())
        try:
            yield rt
        finally:
            rt.close()


@app.command()
def scan(source: str | None = None, fixtures: Path | None = None):
    """Discover postings from configured boards or local fixture feeds."""
    from jarvis.core.discovery import fixture_feeds

    with runtime() as rt:
        counts = asyncio.run(
            rt.scan(fixture_feeds(fixtures) if fixtures else None, source)
        )
        typer.echo(json.dumps(counts))
        if counts["failed"] and counts["failed"] == counts["sources"]:
            raise typer.Exit(1)


@app.command()
def add(url: str | None = typer.Argument(None), text: Path | None = None):
    """Add an owner-supplied URL or local text file."""
    from jarvis.core.discovery import SavedFeed
    from jarvis.sources.manual import extract

    with runtime() as rt:
        if bool(url) == bool(text):
            raise ValueError("Supply one URL or --text FILE")

        async def intake():
            job = await extract(
                rt.http, rt.llm, url=url, text=text.read_text() if text else None
            )
            return await rt.scan([SavedFeed("manual", [job])])

        typer.echo(json.dumps(asyncio.run(intake())))


@app.command("list")
def list_jobs(status: str = "new", min_score: float | None = None):
    from jarvis.core.briefing import listings

    with runtime() as rt:
        typer.echo("\n".join(listings(rt, status, min_score)) or "No matches")


@app.command()
@app.command("why")
def show(id: int):
    from jarvis.core.briefing import details

    with runtime() as rt:
        typer.echo(details(rt, id))


@app.command()
def shortlist(id: int):
    from jarvis.core.briefing import change

    with runtime() as rt:
        typer.echo(change(rt, id, "shortlisted", "Owner shortlist"))


@app.command()
def skip(id: int, reason: str = typer.Argument("Owner skip")):
    from jarvis.core.briefing import change

    with runtime() as rt:
        typer.echo(change(rt, id, "dismissed", reason))


@app.command()
def verify():
    from jarvis.core.briefing import verify_active

    with runtime() as rt:
        typer.echo(f"Checked {asyncio.run(verify_active(rt))} postings")


@app.command()
def digest():
    """Deliver available items to the owner, or preview locally when Telegram is offline."""
    from jarvis.core.briefing import digest as deliver
    from jarvis.integrations.telegram_bot import OwnerBot

    with runtime() as rt:
        bot = OwnerBot(rt)

        async def run_digest():
            if bot.app:
                async with bot.app.bot:
                    return await deliver(rt, bot.send)
            return await deliver(rt)

        typer.echo("\n\n".join(asyncio.run(run_digest())) or "No due items")


@app.command()
def status():
    from jarvis.core.briefing import status as report

    with runtime() as rt:
        typer.echo(report(rt))


@app.command()
def telegram_setup():
    from jarvis.integrations.telegram_bot import setup

    with runtime() as rt:
        typer.echo(asyncio.run(setup(rt)))


@app.command("delivery")
def delivery(id: int, received: bool = typer.Option(..., "--received/--retry")):
    """Resolve an uncertain delivery after checking the owner's Telegram chat."""
    from jarvis.core.briefing import reconcile

    with runtime() as rt:
        reconcile(rt, id, received)
        typer.echo("Marked received" if received else "Returned to digest queue")


@app.command()
def prepare(id: int):
    """Prepare a tailored resume, cover letter, answers, and approval request."""
    from jarvis.prep.package import prepare_application

    with runtime() as rt:
        res = prepare_application(rt.root, rt.db, rt.llm, id)
        lines = [
            f"Prepared #{res.opportunity_id} in {res.package_dir.relative_to(rt.root)}",
            f"Files: {', '.join(res.files)}",
            f"Approval #{res.approval_id} pending (run `jarvis approve {res.approval_id}` after review)",
        ]
        if res.flagged_for_review:
            lines.append("Cover letter flagged for owner review (check cover_letter.md)")
        lines.extend(res.warnings)
        typer.echo("\n".join(lines))


@app.command()
def approvals(status: str = "pending"):
    """List approval queue items."""
    from jarvis.core.approvals import list_approvals

    with runtime() as rt:
        rows = list_approvals(rt.db, status=status or None)
        if not rows:
            typer.echo("No approvals")
            return
        for row in rows:
            typer.echo(
                f"#{row['id']} [{row['status']}] {row['summary'] or row['type']} (expires {row['expires_at']})"
            )


@app.command()
def approve(id: int):
    """Approve a pending package or action."""
    from jarvis.core.approvals import approve_item

    with runtime() as rt:
        typer.echo(approve_item(rt.db, id, via="cli", root=rt.root))


@app.command()
def reject(id: int, reason: str = typer.Argument("Owner rejected")):
    """Reject a pending approval."""
    from jarvis.core.approvals import reject_item

    with runtime() as rt:
        typer.echo(reject_item(rt.db, id, via="cli", reason=reason))


@app.command()
def applied(id: int, follow_up_days: int = 7):
    """Mark an opportunity as manually applied by the owner."""
    from jarvis.core.approvals import mark_applied

    with runtime() as rt:
        message, warnings = mark_applied(
            rt.db, id, follow_up_days=follow_up_days, root=rt.root
        )
        typer.echo("\n".join([message, *warnings]))


@app.command()
def applications(stage: str | None = None):
    """List tracked applications and suggested follow-up dates."""
    from jarvis.core.approvals import list_applications

    with runtime() as rt:
        rows = list_applications(rt.db, stage=stage)
        if not rows:
            typer.echo("No applications")
            return
        for row in rows:
            follow = f" | follow-up {row['follow_up_at'][:10]}" if row["follow_up_at"] else ""
            typer.echo(
                f"#{row['id']} opp #{row['opportunity_id']} [{row['stage']}] {row['title']} — {row['company']}{follow}"
            )
