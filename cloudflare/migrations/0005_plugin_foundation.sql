-- Plugin installation, permissions and approval audit foundation.
-- Plugin configuration is ciphertext; secrets must never be stored in plaintext.
CREATE TABLE IF NOT EXISTS plugin_installations (
  owner_id TEXT NOT NULL,
  plugin_id TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
  granted_permissions TEXT NOT NULL DEFAULT '[]',
  config_nonce BLOB,
  config_ciphertext BLOB,
  installed_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (owner_id, plugin_id)
);
CREATE INDEX IF NOT EXISTS idx_plugin_installations_owner
  ON plugin_installations(owner_id, enabled);

CREATE TABLE IF NOT EXISTS plugin_action_approvals (
  approval_id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL,
  plugin_id TEXT NOT NULL,
  action_name TEXT NOT NULL,
  arguments_hash TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'denied', 'consumed', 'expired')),
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  decided_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_plugin_approvals_owner_status
  ON plugin_action_approvals(owner_id, status, expires_at);

CREATE TABLE IF NOT EXISTS plugin_execution_events (
  event_id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL,
  plugin_id TEXT NOT NULL,
  action_name TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'denied')),
  summary TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_plugin_events_owner_time
  ON plugin_execution_events(owner_id, created_at DESC);

INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES ('0005_plugin_foundation', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));
