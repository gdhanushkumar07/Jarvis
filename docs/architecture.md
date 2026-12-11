# Phase 0 architecture

The Typer CLI initializes the checkout. Pydantic validates the YAML templates. ProfileService reads the local owner profile and stores each distinct normalized version in SQLite. Setup writes a timestamped initialization event to the JSON log.

Alembic owns schema changes. Revision 0001 includes the audited SQL, indexes and FTS5 synchronization triggers. SQLAlchemy models represent the 19 application tables. Each application connection enables foreign keys, WAL and a ten-second busy timeout. SQLite's online backup API captures committed data during active reads.

The registry binds approval to a tool and the names and contents of its input artifacts. Execution uses the same immutable byte snapshot that passed verification. A lease identifies its holder by workflow, PID and acquisition time. State changes and their audit events share the caller's transaction.

Uvicorn serves FastAPI on loopback. The phase boundary leaves discovery, scheduler jobs, model calls and Telegram polling for Phase 1.
