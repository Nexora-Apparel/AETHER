-- Private owner-scoped file metadata and conservative R2 storage accounting.
CREATE TABLE IF NOT EXISTS creator_storage_usage (
  owner_id TEXT PRIMARY KEY REFERENCES access_identities(owner_id) ON DELETE CASCADE,
  used_bytes INTEGER NOT NULL DEFAULT 0 CHECK (used_bytes >= 0),
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS creator_storage_files (
  file_id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL REFERENCES access_identities(owner_id) ON DELETE CASCADE,
  object_key TEXT NOT NULL UNIQUE,
  file_name TEXT NOT NULL,
  content_type TEXT NOT NULL,
  size_bytes INTEGER NOT NULL CHECK (size_bytes > 0),
  etag TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_creator_storage_files_owner_created
  ON creator_storage_files(owner_id, created_at DESC);

INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES ('0016_private_creator_storage', strftime('%Y-%m-%dT%H:%M:%fZ','now'));
