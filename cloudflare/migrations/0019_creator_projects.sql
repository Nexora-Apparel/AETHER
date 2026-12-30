-- Owner-scoped project workspace records for the AETHER Projects / Goals page.
CREATE TABLE IF NOT EXISTS creator_projects (
  project_id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL REFERENCES access_identities(owner_id) ON DELETE CASCADE,
  title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 120),
  description TEXT NOT NULL DEFAULT '' CHECK (length(description) <= 3000),
  status TEXT NOT NULL DEFAULT 'planning'
    CHECK (status IN ('planning','building','paused','launched','archived')),
  version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_creator_projects_owner_updated
  ON creator_projects(owner_id, updated_at DESC);
INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES ('0019_creator_projects', strftime('%Y-%m-%dT%H:%M:%fZ','now'));
