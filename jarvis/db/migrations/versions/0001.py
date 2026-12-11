"""Initial schema from section 8 of plan.md."""

import sqlite3
from pathlib import Path

from alembic import op

revision = "0001"
down_revision = None


def upgrade():
    statement = ""
    for line in Path(__file__).with_suffix(".sql").read_text().splitlines(True):
        statement += line
        if sqlite3.complete_statement(statement):
            op.get_bind().exec_driver_sql(statement)
            statement = ""


def downgrade():
    for name in [
        "llm_calls",
        "llm_cache",
        "memory_fts",
        "memory_facts",
        "notifications",
        "approvals",
        "email_drafts",
        "contacts",
        "application_events",
        "applications",
        "scores",
        "opportunity_sources",
        "opportunities",
        "companies",
        "profile_snapshots",
        "source_runs",
        "locks",
        "run_steps",
        "run_log",
        "sources",
    ]:
        op.drop_table(name)
