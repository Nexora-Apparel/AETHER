-- Durable AETHER conversations. Message bodies are AES-256-GCM ciphertext.
CREATE TABLE IF NOT EXISTS conversations (
  conversation_id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL,
  title TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_conversations_owner_updated
  ON conversations(owner_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS conversation_messages (
  message_id TEXT PRIMARY KEY,
  conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
  owner_id TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
  nonce BLOB NOT NULL,
  content_ciphertext BLOB NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_conversation_messages_owner_time
  ON conversation_messages(owner_id, conversation_id, created_at);

INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES ('0004_conversations', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));
