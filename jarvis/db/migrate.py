from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory

from jarvis.db.backup import backup
from jarvis.db.session import engine_for


def migrate(path: Path, backups: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.is_file() and path.stat().st_size > 0
    config = Config()
    config.set_main_option(
        "script_location", str(Path(__file__).with_name("migrations"))
    )
    engine = engine_for(path)
    try:
        with engine.begin() as conn:
            current = MigrationContext.configure(conn).get_current_revision()
            if current == ScriptDirectory.from_config(config).get_current_head():
                return
            if existing:
                backup(path, backups)
            config.attributes["connection"] = conn
            command.upgrade(config, "head")
    finally:
        engine.dispose()
