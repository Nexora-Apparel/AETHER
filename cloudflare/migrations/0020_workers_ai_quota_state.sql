-- Persist daily Workers AI exhaustion so subsequent chats skip futile model retries.
CREATE TABLE IF NOT EXISTS workers_ai_quota_state (
  budget_day TEXT PRIMARY KEY,
  exhausted_at TEXT NOT NULL
);
INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES ('0020_workers_ai_quota_state', strftime('%Y-%m-%dT%H:%M:%fZ','now'));
