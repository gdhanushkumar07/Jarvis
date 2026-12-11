CREATE TABLE sources (
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, kind TEXT NOT NULL,        -- ats|aggregator|manual|feed
  enabled INTEGER NOT NULL DEFAULT 1, paused_until TEXT, config_json TEXT
);
CREATE TABLE run_log (
  id INTEGER PRIMARY KEY, workflow TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT,
  status TEXT NOT NULL DEFAULT 'running',     -- running|ok|partial|failed|interrupted
  summary TEXT
);
CREATE TABLE run_steps (
  id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES run_log(id), step TEXT NOT NULL,
  idempotency_key TEXT, status TEXT NOT NULL DEFAULT 'pending',  -- pending|running|ok|failed|skipped
  error TEXT, attempt INTEGER NOT NULL DEFAULT 1, started_at TEXT, finished_at TEXT,
  UNIQUE(run_id, step, idempotency_key)
);
CREATE TABLE locks (
  name TEXT PRIMARY KEY, owner_pid INTEGER NOT NULL, acquired_at TEXT NOT NULL, expires_at TEXT NOT NULL
);
CREATE TABLE source_runs (
  id INTEGER PRIMARY KEY, run_id INTEGER REFERENCES run_log(id), source_id INTEGER NOT NULL REFERENCES sources(id),
  started_at TEXT, finished_at TEXT, found INTEGER DEFAULT 0, new INTEGER DEFAULT 0, error TEXT
);
CREATE TABLE profile_snapshots (
  version TEXT PRIMARY KEY,                    -- sha256 of normalized profile.yaml
  created_at TEXT NOT NULL, yaml TEXT NOT NULL
);
CREATE TABLE companies (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, norm_name TEXT UNIQUE NOT NULL, website TEXT, careers_url TEXT,
  ats TEXT, ats_board TEXT, watchlist INTEGER NOT NULL DEFAULT 0, notes TEXT
);
CREATE TABLE opportunities (
  id INTEGER PRIMARY KEY,
  canonical_url TEXT NOT NULL UNIQUE,
  fingerprint TEXT NOT NULL,                   -- group key, NOT unique (same title can be posted twice)
  duplicate_of INTEGER REFERENCES opportunities(id),
  company_id INTEGER REFERENCES companies(id),
  title TEXT NOT NULL, company TEXT NOT NULL, location TEXT, is_remote INTEGER NOT NULL DEFAULT 0,
  employment_type TEXT, stipend_text TEXT, stipend_inr_month INTEGER,
  deadline_at TEXT, deadline_text TEXT, posted_at TEXT,
  description TEXT, description_hash TEXT, skills_json TEXT,
  status TEXT NOT NULL DEFAULT 'new',          -- new|shortlisted|prepared|applied|dismissed|expired|archived
  dismiss_reason TEXT,                         -- reason code + text
  injection_suspected INTEGER NOT NULL DEFAULT 0,
  verify_state TEXT NOT NULL DEFAULT 'unchecked',  -- unchecked|active|expired|unknown
  verify_evidence TEXT, last_verified_at TEXT,
  current_score_id INTEGER, current_score REAL, current_level TEXT,
  notified_at TEXT,
  first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL
);
CREATE INDEX idx_opp_status ON opportunities(status, current_score DESC);
CREATE INDEX idx_opp_deadline ON opportunities(deadline_at);
CREATE INDEX idx_opp_fp ON opportunities(fingerprint);
CREATE TABLE opportunity_sources (             -- every place a listing was seen
  id INTEGER PRIMARY KEY, opportunity_id INTEGER NOT NULL REFERENCES opportunities(id),
  source_id INTEGER NOT NULL REFERENCES sources(id), url TEXT NOT NULL, source_ref TEXT, seen_at TEXT NOT NULL,
  UNIQUE(source_id, url)
);
CREATE TABLE scores (
  id INTEGER PRIMARY KEY, opportunity_id INTEGER NOT NULL REFERENCES opportunities(id),
  profile_version TEXT REFERENCES profile_snapshots(version), prompt_version TEXT, text_hash TEXT,
  rule_score REAL NOT NULL, rule_breakdown_json TEXT, llm_score REAL, deadline_boost REAL NOT NULL DEFAULT 0,
  final_score REAL NOT NULL, level TEXT NOT NULL,            -- critical|high|medium|low
  assessment_json TEXT, filter_reasons_json TEXT, llm_failed INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
);
CREATE INDEX idx_scores_opp ON scores(opportunity_id, created_at DESC);
CREATE TABLE applications (
  id INTEGER PRIMARY KEY, opportunity_id INTEGER NOT NULL UNIQUE REFERENCES opportunities(id),
  stage TEXT NOT NULL DEFAULT 'shortlisted',   -- see state machine in Section 7.9
  package_dir TEXT, applied_at TEXT, follow_up_at TEXT, last_event_at TEXT, notes TEXT
);
CREATE TABLE application_events (
  id INTEGER PRIMARY KEY, application_id INTEGER REFERENCES applications(id),
  opportunity_id INTEGER REFERENCES opportunities(id),
  type TEXT NOT NULL, actor TEXT NOT NULL, detail TEXT, created_at TEXT NOT NULL
);
CREATE TABLE contacts (
  id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id),
  name TEXT, role TEXT, email TEXT,
  source_url TEXT NOT NULL,                    -- must be a public/official page where this contact is listed
  contacted_at TEXT, notes TEXT
);
CREATE TABLE email_drafts (
  id INTEGER PRIMARY KEY, application_id INTEGER REFERENCES applications(id),
  contact_id INTEGER REFERENCES contacts(id), subject TEXT, body TEXT,
  gmail_draft_id TEXT UNIQUE, thread_id TEXT,
  status TEXT NOT NULL DEFAULT 'drafted',      -- drafted|approved|sent_by_owner|discarded
  created_at TEXT NOT NULL
);
CREATE TABLE approvals (
  id INTEGER PRIMARY KEY, type TEXT NOT NULL,  -- application_package|email_draft|other
  ref_table TEXT, ref_id INTEGER, summary TEXT, payload_json TEXT,
  payload_hash TEXT NOT NULL,                  -- sha256 of the exact artifacts (files + text) being approved
  status TEXT NOT NULL DEFAULT 'pending',      -- pending|approved|rejected|expired|invalidated
  created_at TEXT NOT NULL, expires_at TEXT NOT NULL, decided_at TEXT, decided_via TEXT   -- telegram|cli|dashboard
);
CREATE INDEX idx_appr_status ON approvals(status, expires_at);
CREATE TABLE notifications (
  id INTEGER PRIMARY KEY, level TEXT NOT NULL, title TEXT NOT NULL, body TEXT, ref_table TEXT, ref_id INTEGER,
  created_at TEXT NOT NULL, held_until TEXT, sent_at TEXT, telegram_message_id INTEGER,
  dedupe_key TEXT NOT NULL UNIQUE
);
CREATE TABLE memory_facts (
  id INTEGER PRIMARY KEY, category TEXT, text TEXT NOT NULL, source TEXT, created_at TEXT NOT NULL, updated_at TEXT
);
CREATE VIRTUAL TABLE memory_fts USING fts5(text, content='memory_facts', content_rowid='id');
CREATE TRIGGER memory_ai AFTER INSERT ON memory_facts BEGIN
  INSERT INTO memory_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER memory_ad AFTER DELETE ON memory_facts BEGIN
  INSERT INTO memory_fts(memory_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;
CREATE TRIGGER memory_au AFTER UPDATE ON memory_facts BEGIN
  INSERT INTO memory_fts(memory_fts, rowid, text) VALUES ('delete', old.id, old.text);
  INSERT INTO memory_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TABLE llm_cache (key TEXT PRIMARY KEY, response_json TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE llm_calls (
  id INTEGER PRIMARY KEY, task TEXT, provider TEXT, model TEXT, tokens_in INTEGER, tokens_out INTEGER,
  latency_ms INTEGER, cache_hit INTEGER NOT NULL DEFAULT 0, error TEXT, created_at TEXT NOT NULL
);
CREATE INDEX idx_llm_calls_day ON llm_calls(created_at);
-- Later phases add: events (hackathons), courses, news_items, study_tasks, dsa_log.
