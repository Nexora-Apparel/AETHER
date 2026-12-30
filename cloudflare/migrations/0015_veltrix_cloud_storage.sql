-- Owner-scoped Veltrix Cloud file metadata and resumable multipart upload state.
CREATE TABLE IF NOT EXISTS cloud_storage_uploads (
  upload_id TEXT PRIMARY KEY,
  file_id TEXT NOT NULL UNIQUE,
  owner_id TEXT NOT NULL,
  object_key TEXT NOT NULL UNIQUE,
  r2_upload_id TEXT,
  file_name TEXT NOT NULL,
  content_type TEXT NOT NULL,
  expected_size INTEGER NOT NULL CHECK (expected_size > 0 AND expected_size <= 8000000000),
  status TEXT NOT NULL CHECK (status IN ('creating','uploading','completing','completed','aborted','failed')),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cloud_storage_uploads_owner_status
  ON cloud_storage_uploads(owner_id, status, created_at);
CREATE INDEX IF NOT EXISTS idx_cloud_storage_uploads_expiry
  ON cloud_storage_uploads(status, expires_at);

CREATE TABLE IF NOT EXISTS cloud_storage_upload_parts (
  upload_id TEXT NOT NULL,
  part_number INTEGER NOT NULL CHECK (part_number BETWEEN 1 AND 10000),
  etag TEXT NOT NULL,
  size_bytes INTEGER NOT NULL CHECK (size_bytes > 0),
  updated_at TEXT NOT NULL,
  PRIMARY KEY (upload_id, part_number),
  FOREIGN KEY (upload_id) REFERENCES cloud_storage_uploads(upload_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS cloud_files (
  file_id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL,
  object_key TEXT NOT NULL UNIQUE,
  file_name TEXT NOT NULL,
  content_type TEXT NOT NULL,
  size_bytes INTEGER NOT NULL CHECK (size_bytes > 0),
  etag TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cloud_files_owner_created
  ON cloud_files(owner_id, created_at DESC);
INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES ('0015_veltrix_cloud_storage', strftime('%Y-%m-%dT%H:%M:%fZ','now'));
