# Phase 0 architecture

The Typer CLI initializes the checkout. Pydantic validates the YAML templates. ProfileService reads the local owner profile and stores each distinct normalized version in SQLite. Setup writes a timestamped initialization event to the JSON log.

Alembic owns schema changes. Revision 0001 includes the audited SQL, indexes and FTS5 synchronization triggers. SQLAlchemy models represent the 19 application tables. Each application connection enables foreign keys, WAL and a ten-second busy timeout. SQLite's online backup API captures committed data during active reads.

The registry binds approval to a tool and the names and contents of its input artifacts. Execution uses the same immutable byte snapshot that passed verification. A lease identifies its holder by workflow, PID and acquisition time. State changes and their audit events share the caller's transaction.

Uvicorn serves FastAPI on loopback. The phase boundary leaves discovery, scheduler jobs, model calls and Telegram polling for Phase 1.

## Phase 1 runtime

The CLI and scheduled jobs call the same discovery workflow. A workflow lease protects writes across the service and CLI. Source-level transactions track fetch attempts, and each listing and score commit together. Successful fetches record conditional HTTP validators. Canonical URLs identify postings and fuzzy description comparisons group duplicates.

Public site requests run asynchronously. JobSpy and model calls run on worker threads. The model receives a compact profile and delimited posting text. Validated responses enter SQLite's model cache. Each assessment stores the rule contributions, model result, filter reasons and source linkage.

FastAPI's lifespan owns APScheduler and Telegram polling. Missed schedules are checked on startup and every 30 minutes. Digest records survive restarts. Quiet hours, focus windows and daily limits are checked again at delivery. Owner actions use the state machine and write audit events.

## Phase 2 preparation and approvals

Application preparation requires a validated complete owner profile (`TODO`-free). Resume selection only references profile bullet and project IDs and renders a single-page PDF with WeasyPrint. Cover letters pass deterministic and model fact checking before rendering, and application answers reuse verified profile facts. All artifacts and file hashes are recorded in `data/outputs/<id>/provenance.json`.

Preparation transitions both the opportunity and application to `prepared` inside one transaction and creates a hashed `application_package` approval row. Approval via CLI or Telegram verifies expiry and file hashes and advances the application to `approved`. Recording manual submission (`/applied` or `jarvis applied`) re-verifies the approval and schedules a follow-up date.
