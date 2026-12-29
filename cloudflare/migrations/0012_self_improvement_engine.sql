-- AETHER self-improvement durable state, scheduler and audit history.
CREATE TABLE IF NOT EXISTS improvement_runs (
  run_id TEXT PRIMARY KEY,
  status TEXT NOT NULL CHECK (status IN ('queued','running','completed','failed','skipped')),
  trigger TEXT NOT NULL,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  score REAL,
  summary TEXT NOT NULL DEFAULT '',
  branch_name TEXT,
  pr_number INTEGER,
  error_code TEXT
);
CREATE INDEX IF NOT EXISTS idx_improvement_runs_status_started ON improvement_runs(status, started_at);
CREATE TABLE IF NOT EXISTS performance_events (
  event_id TEXT PRIMARY KEY,
  run_id TEXT,
  category TEXT NOT NULL,
  outcome TEXT NOT NULL CHECK (outcome IN ('success','failure','deferred')),
  score REAL,
  detail TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  FOREIGN KEY(run_id) REFERENCES improvement_runs(run_id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_performance_events_category_created ON performance_events(category, created_at);
CREATE TABLE IF NOT EXISTS experience_lessons (
  lesson_id TEXT PRIMARY KEY,
  category TEXT NOT NULL,
  lesson TEXT NOT NULL,
  evidence_count INTEGER NOT NULL DEFAULT 1,
  confidence REAL NOT NULL DEFAULT 0.5,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(category, lesson)
);
CREATE TABLE IF NOT EXISTS improvement_audit_log (
  audit_id TEXT PRIMARY KEY,
  run_id TEXT,
  action TEXT NOT NULL,
  status TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  FOREIGN KEY(run_id) REFERENCES improvement_runs(run_id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_improvement_audit_created ON improvement_audit_log(created_at);
CREATE TABLE IF NOT EXISTS improvement_scheduler (
  scheduler_key TEXT PRIMARY KEY,
  enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0,1)),
  next_run_at TEXT NOT NULL,
  last_run_at TEXT,
  runs_today INTEGER NOT NULL DEFAULT 0,
  budget_day TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
INSERT OR IGNORE INTO improvement_scheduler
  (scheduler_key, enabled, next_run_at, budget_day, updated_at)
VALUES ('self-improvement', 1, strftime('%Y-%m-%dT%H:%M:%fZ','now'),
        strftime('%Y-%m-%d','now'), strftime('%Y-%m-%dT%H:%M:%fZ','now'));
INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES ('0012_self_improvement_engine', strftime('%Y-%m-%dT%H:%M:%fZ','now'));
