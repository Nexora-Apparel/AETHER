-- Encrypted rolling summaries preserve important context across long conversations.
CREATE TABLE IF NOT EXISTS conversation_memory (
  conversation_id TEXT PRIMARY KEY REFERENCES conversations(conversation_id) ON DELETE CASCADE,
  owner_id TEXT NOT NULL,
  nonce BLOB NOT NULL,
  summary_ciphertext BLOB NOT NULL,
  version INTEGER NOT NULL DEFAULT 1,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_conversation_memory_owner
  ON conversation_memory(owner_id, conversation_id);

INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES ('0006_conversation_memory', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));
