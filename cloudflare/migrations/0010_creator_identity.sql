-- Canonical AETHER identity and verified creator profile.
CREATE TABLE IF NOT EXISTS assistant_creator_profiles (
  owner_id TEXT PRIMARY KEY,
  assistant_name TEXT NOT NULL DEFAULT 'AETHER',
  creator_name TEXT NOT NULL DEFAULT 'Yusuf Humphrey',
  creator_email TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assistant_creator_profiles_email
  ON assistant_creator_profiles(creator_email);
INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES ('0010_creator_identity', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));
