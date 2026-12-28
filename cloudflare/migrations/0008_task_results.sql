-- Encrypted output artifacts produced by the bounded scheduled task runner.
CREATE TABLE IF NOT EXISTS task_results (
  task_id TEXT PRIMARY KEY REFERENCES tasks(task_id) ON DELETE CASCADE,
  owner_id TEXT NOT NULL,
  nonce BLOB NOT NULL,
  result_ciphertext BLOB NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_task_results_owner_created
  ON task_results(owner_id, created_at DESC);

INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES ('0008_task_results', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));
