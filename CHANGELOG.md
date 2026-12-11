# Changelog

## Phase 2 — 2026-12-11

Added application package preparation (`resume.pdf`, `cover_letter.pdf`, `cover_letter.md`, `answers.md`, `provenance.json` under `data/outputs/<id>/`), bullet-bank validation and one-page PDF rendering, cover-letter fact checking with single regeneration and review flagging, SHA-256 approval queue lifecycle (expiry and post-approval edit invalidation), duplicate/same-company application tracking with follow-up dates, and CLI/Telegram `/prepare`, `/pending`, `/approve`, `/reject`, and `/applied` commands.

## Phase 1 — 2026-12-11

Added public board discovery, guarded aggregator searches, manual intake, explainable scoring, verification, owner-only Telegram commands, durable notification delivery and scheduled catch-up. A live test against three boards stored 893 listings. An immediate repeat added zero listings, scores or alerts. The owner’s seven-day acceptance trial is pending.

## 0.1.0 — 2026-12-11

Phase 0 adds reproducible setup, local configuration validation, profile snapshots, the initial SQLite migration, FTS5 search indexing and online backups. The scaffold includes approval checks, lease ownership, audited state transitions, text normalization, a loopback health endpoint, launchd targets and offline regression tests.
