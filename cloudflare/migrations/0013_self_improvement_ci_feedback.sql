-- Idempotent CI evidence for self-improvement proposals.
CREATE TABLE IF NOT EXISTS ci_observations (
  run_id TEXT PRIMARY KEY,
  pr_number INTEGER NOT NULL,
  head_sha TEXT NOT NULL,
  baseline_run_id TEXT,
  outcome TEXT NOT NULL CHECK (outcome IN ('success','failure','deferred')),
  conclusion TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ci_observations_pr_created
  ON ci_observations(pr_number, created_at);
INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES ('0013_self_improvement_ci_feedback', strftime('%Y-%m-%dT%H:%M:%fZ','now'));
