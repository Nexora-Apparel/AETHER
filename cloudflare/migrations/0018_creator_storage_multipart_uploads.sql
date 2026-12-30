-- Durable owner-scoped state for resumable R2 multipart uploads.
-- Each upload reserves its full byte size and expected Class A operations at creation.
CREATE TABLE IF NOT EXISTS creator_storage_uploads (
  upload_id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL REFERENCES access_identities(owner_id) ON DELETE CASCADE,
  file_id TEXT NOT NULL UNIQUE,
  object_key TEXT NOT NULL UNIQUE,
  r2_upload_id TEXT NOT NULL,
  file_name TEXT NOT NULL,
  content_type TEXT NOT NULL,
  total_size_bytes INTEGER NOT NULL CHECK (total_size_bytes > 0),
  part_size_bytes INTEGER NOT NULL CHECK (part_size_bytes >= 5242880),
  expected_parts INTEGER NOT NULL CHECK (expected_parts BETWEEN 1 AND 10000),
  reserved_class_a INTEGER NOT NULL CHECK (reserved_class_a >= 2),
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_creator_storage_uploads_owner_created
  ON creator_storage_uploads(owner_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_creator_storage_uploads_expiry
  ON creator_storage_uploads(expires_at);

CREATE TABLE IF NOT EXISTS creator_storage_upload_parts (
  upload_id TEXT NOT NULL REFERENCES creator_storage_uploads(upload_id) ON DELETE CASCADE,
  part_number INTEGER NOT NULL CHECK (part_number BETWEEN 1 AND 10000),
  etag TEXT NOT NULL,
  size_bytes INTEGER NOT NULL CHECK (size_bytes > 0),
  created_at TEXT NOT NULL,
  PRIMARY KEY (upload_id, part_number)
);

INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES ('0018_creator_storage_multipart_uploads', strftime('%Y-%m-%dT%H:%M:%fZ','now'));
