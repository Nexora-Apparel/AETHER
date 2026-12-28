-- Conservative global daily reservation ledger for OpenRouter :free generation calls.
-- Each upstream model attempt reserves one slot before network I/O. Failed attempts
-- remain counted because OpenRouter may count failed attempts toward its daily cap.
CREATE TABLE IF NOT EXISTS openrouter_daily_budget (
  budget_day TEXT PRIMARY KEY,
  requests_reserved INTEGER NOT NULL CHECK (requests_reserved >= 0 AND requests_reserved <= 48),
  updated_at TEXT NOT NULL
);

INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES ('0011_openrouter_live_quota', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));
