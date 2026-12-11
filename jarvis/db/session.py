from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import URL, create_engine, event
from sqlalchemy.engine import Engine


def utcnow() -> str:
    return datetime.now(UTC).isoformat()


def engine_for(path: Path) -> Engine:
    db = create_engine(URL.create("sqlite", database=str(path)))

    @event.listens_for(db, "connect")
    def configure(connection, _):
        # Explicit BEGIN also gives transactional DDL on Python 3.11.
        connection.isolation_level = None
        connection.execute("PRAGMA busy_timeout=10000")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA journal_mode=WAL")

    @event.listens_for(db, "begin")
    def begin(connection):
        connection.exec_driver_sql("BEGIN")

    return db
