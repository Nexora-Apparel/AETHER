-- Owner-scoped encrypted memory carries useful context between separate chats.
CREATE TABLE IF NOT EXISTS personal_memory (
  owner_id TEXT PRIMARY KEY,
  nonce BLOB NOT NULL,
  memory_ciphertext BLOB NOT NULL,
  version INTEGER NOT NULL DEFAULT 1,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_personal_memory_updated
  ON personal_memory(updated_at);
INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES ('0007_personal_memory', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));