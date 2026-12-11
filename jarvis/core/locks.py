import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.sqlite import insert

from jarvis.db.models import Lock


@dataclass(frozen=True)
class Lease:
    name: str
    pid: int
    acquired_at: str

    def matches(self):
        return (
            Lock.name == self.name,
            Lock.owner_pid == self.pid,
            Lock.acquired_at == self.acquired_at,
        )


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def acquire(engine, name: str) -> Lease | None:
    now = datetime.now(UTC)
    lease = Lease(name, os.getpid(), now.isoformat())
    values = {
        "name": name,
        "owner_pid": lease.pid,
        "acquired_at": lease.acquired_at,
        "expires_at": (now + timedelta(minutes=30)).isoformat(),
    }
    with engine.begin() as conn:
        result = conn.execute(insert(Lock).values(**values).on_conflict_do_nothing())
        if result.rowcount:
            return lease
        row = conn.execute(select(Lock.__table__).where(Lock.name == name)).one()
        # This SQLite database is local. A dead PID cannot renew or act on its lease.
        if not alive(row.owner_pid):
            conn.execute(update(Lock).where(Lock.name == name).values(**values))
            return lease
    return None


def renew(engine, lease):
    until = datetime.now(UTC) + timedelta(minutes=30)
    with engine.begin() as conn:
        return bool(
            conn.execute(
                update(Lock)
                .where(*lease.matches())
                .values(expires_at=until.isoformat())
            ).rowcount
        )


def release(engine, lease):
    with engine.begin() as conn:
        return bool(conn.execute(delete(Lock).where(*lease.matches())).rowcount)
