import ast
import re
import socket
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
import yaml
from pytest_socket import SocketBlockedError
from sqlalchemy import inspect, select, update
from sqlalchemy.orm import Session
from typer.testing import CliRunner

from jarvis.bootstrap import initialize
from jarvis.cli import app
from jarvis.core import locks
from jarvis.core.registry import ApprovalRequired, Registry, Tool
from jarvis.core.states import InvalidTransition, transition
from jarvis.db.backup import backup
from jarvis.db.models import (
    Application,
    ApplicationEvent,
    Approval,
    Base,
    Lock,
    Opportunity,
)
from jarvis.pipeline.normalize import canonical_url, clean_text, normalize_company
from jarvis.settings import ProfileService, settings


def test_profile_cli(root, monkeypatch):
    monkeypatch.chdir(root)
    service = ProfileService(root)
    assert service.load().projects
    runner = CliRunner()
    result = runner.invoke(app, ["profile", "validate"])
    assert result.exit_code == 1
    assert (
        "identity.name" in result.output
        and "projects[3].bullets[0].text" in result.output
    )
    content = service.path.read_text().replace("TODO", "fixture")
    service.path.write_text(content)
    assert runner.invoke(app, ["init"]).exit_code == 0
    assert service.path.read_text() == content
    assert runner.invoke(app, ["profile", "validate"]).exit_code == 0


@pytest.mark.parametrize("invalid", ["{", "timezone: []", "[]"])
def test_invalid_config(root, invalid):
    (root / "config/settings.yaml").write_text(invalid)
    with pytest.raises(ValueError, match="settings.yaml"):
        settings(root)


def test_invalid_nested_config(root):
    file = root / "config/settings.yaml"
    data = yaml.safe_load(file.read_text())
    data["llm"]["routing"]["fast"][0]["provider"] = "missing"
    file.write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError, match="Unknown provider"):
        settings(root)


def test_storage(root, engine):
    initialize(root)
    assert set(Base.metadata.tables) <= set(inspect(engine).get_table_names())
    assert len(Base.metadata.tables) == 19
    with engine.begin() as conn:
        sql = conn.exec_driver_sql
        assert sql("pragma foreign_keys").scalar() == 1
        assert sql("pragma busy_timeout").scalar() == 10000
        assert sql("pragma journal_mode").scalar() == "wal"
        assert sql("select count(*) from profile_snapshots").scalar() == 1
        assert sql("select version_num from alembic_version").scalar() == "0001"

        def hits(term):
            return sql(
                "select rowid from memory_fts where memory_fts match ?", (term,)
            ).all()

        sql("insert into memory_facts(text, created_at) values ('first', 'now')")
        assert hits("first") == [(1,)]
        sql("update memory_facts set text='second'")
        assert not hits("first") and hits("second") == [(1,)]
        sql("delete from memory_facts")
        assert not hits("second")


def test_online_backup_with_retention(root):
    for _ in range(15):
        file = backup(root / "data/jarvis.db", root / "data/backups")
    assert len(list(file.parent.glob("*.db"))) == 14
    with closing(sqlite3.connect(file)) as db:
        assert db.execute("select count(*) from profile_snapshots").fetchone() == (1,)


def test_lock_lifecycle(engine, monkeypatch):
    lease = locks.acquire(engine, "scan")
    assert lease and locks.renew(engine, lease)
    assert locks.acquire(engine, "scan") is None
    with engine.begin() as conn:
        conn.execute(update(Lock).values(expires_at="2000-01-01T00:00:00+00:00"))
    assert locks.acquire(engine, "scan") is None
    monkeypatch.setattr(locks, "alive", lambda pid: False)
    successor = locks.acquire(engine, "scan")
    assert successor
    assert not locks.release(engine, lease)
    assert locks.release(engine, successor)


@pytest.mark.parametrize(
    ("mutation", "status"),
    [
        ("edit", "invalidated"),
        ("rename", "invalidated"),
        ("expire", "expired"),
        ("reject", "rejected"),
        ("none", "approved"),
    ],
)
def test_registry(engine, mutation, status):
    reg = Registry(engine)
    calls = []
    reg.register(
        Tool(
            "package",
            "Review package",
            "approval_required",
            "local_write",
            calls.append,
        )
    )
    contents = {"resume.pdf": b"original"}
    with pytest.raises(ApprovalRequired):
        reg.invoke("package", contents)
    with pytest.raises(ApprovalRequired):
        reg.invoke("package", contents, 1)
    assert not calls
    with engine.begin() as conn:
        changes = {"status": "rejected" if mutation == "reject" else "approved"}
        if mutation == "expire":
            changes["expires_at"] = "2000-01-01T00:00:00+00:00"
        conn.execute(update(Approval).values(**changes))
    if mutation == "edit":
        contents["resume.pdf"] = b"changed"
    if mutation == "rename":
        contents["letter.pdf"] = contents.pop("resume.pdf")
    if mutation == "none":
        reg.invoke("package", contents, 1)
        assert calls == [contents]
    else:
        with pytest.raises(ApprovalRequired):
            reg.invoke("package", contents, 1)
        assert not calls
    with engine.connect() as conn:
        assert conn.scalar(select(Approval.status)) == status


def test_state_machine(engine):
    with Session(engine) as session, session.begin():
        opp = Opportunity(
            canonical_url="https://example.org/1",
            fingerprint="abc",
            title="Test",
            company="Fixture",
            first_seen_at="now",
            last_seen_at="now",
        )
        session.add(opp)
        session.flush()
        with pytest.raises(InvalidTransition):
            transition(opp, "applied", "early", "owner")
        transition(opp, "dismissed", "Ineligible", "system")
        with pytest.raises(InvalidTransition):
            transition(opp, "shortlisted", "undo", "system")
        transition(opp, "shortlisted", "undo", "owner")
        application = Application(opportunity_id=opp.id)
        session.add(application)
        session.flush()
        for stage in ["prepared", "approved", "applied", "interview", "offer"]:
            transition(application, stage, "fixture", "owner")
        with pytest.raises(InvalidTransition):
            transition(application, "withdrawn", "late", "owner")
        events = session.scalars(select(ApplicationEvent)).all()
        assert len(events) == 7 and events[0].detail == "Ineligible"


def test_network_block():
    with pytest.raises(SocketBlockedError):
        socket.socket()


def test_normalize():
    assert clean_text("&lt;b&gt;job&lt;/b&gt;<script>bad()</script>") == "job"
    assert clean_text("x" * 1000, 10) == "x" * 10
    assert normalize_company(" Fixture Pvt Ltd ") == "fixture"
    assert (
        canonical_url("https://EXAMPLE.COM/id/?ref=x&job=2#top")
        == "https://example.com/id?job=2"
    )


def test_no_send_or_submit():
    for file in Path("jarvis").rglob("*.py"):
        source = file.read_text()
        assert not re.search(
            r"(messages|drafts)\s*\(\s*\)\s*\.\s*send\b|\bsmtplib\b|\bSMTP_SSL\b",
            source,
        )
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                assert node.func.attr not in {
                    "submit",
                    "requestSubmit",
                    "set_input_files",
                    "sendmail",
                }
                assert not any(arg.arg == "files" for arg in node.keywords)


def test_migration_takes_readable_preupgrade_backup(tmp_path):
    from jarvis.db.migrate import migrate

    path = tmp_path / "previous.db"
    with closing(sqlite3.connect(path)) as old:
        old.execute("create table historical (id integer)")
        old.execute("insert into historical values (42)")
        old.commit()
    migrate(path, tmp_path / "backups")
    snapshots = list((tmp_path / "backups").glob("*.db"))
    assert len(snapshots) == 1
    with closing(sqlite3.connect(snapshots[0])) as saved:
        assert saved.execute("select id from historical").fetchone() == (42,)
        assert not saved.execute(
            "select 1 from sqlite_master where name='opportunities'"
        ).fetchall()


def test_local_api():
    from jarvis.main import health

    assert health() == {"status": "ok", "phase": 2}


def test_init_logs_only_operational_event(root):
    import json

    file = ProfileService(root).path
    file.write_text(
        file.read_text().replace('name: "TODO"', 'name: "private-test-value"')
    )
    initialize(root)
    for line in (root / "data/logs/jarvis.jsonl").read_text().splitlines():
        record = json.loads(line)
        assert (
            set(record) == {"event", "timestamp"} and record["event"] == "initialized"
        )


def test_backup_while_reader_open(root, engine):
    with engine.begin() as reader:
        assert reader.exec_driver_sql("select count(*) from memory_facts").scalar() == 0
        with engine.begin() as writer:
            writer.exec_driver_sql(
                "insert into memory_facts(text,created_at) values ('test','now')"
            )
        file = backup(root / "data/jarvis.db", root / "data/backups")
        with closing(sqlite3.connect(file)) as db:
            assert db.execute("select text from memory_facts").fetchone() == ("test",)
        assert reader.exec_driver_sql("select count(*) from memory_facts").scalar() == 0
