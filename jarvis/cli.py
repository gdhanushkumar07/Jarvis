import sqlite3
from contextlib import contextmanager
from pathlib import Path

import typer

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
