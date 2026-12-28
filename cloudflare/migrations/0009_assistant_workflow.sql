-- Owner-scoped progress for the strategic goals mirrored from GOALS.md.
CREATE TABLE IF NOT EXISTS project_goals (
  owner_id TEXT NOT NULL,
  goal_id TEXT NOT NULL,
  title TEXT NOT NULL,
  description TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'completed')),
  version INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (owner_id, goal_id)
);
CREATE INDEX IF NOT EXISTS idx_project_goals_owner_status
  ON project_goals(owner_id, status, updated_at DESC);
INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES ('0009_assistant_workflow', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));
