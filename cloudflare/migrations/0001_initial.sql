-- AETHER D1 initial schema
-- Mirrors the current SQLite repositories. All timestamps are UTC ISO-8601 text.
-- Binary nonce/ciphertext columns remain BLOBs.

CREATE TABLE IF NOT EXISTS users (
  user_id TEXT PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,
  password_digest TEXT NOT NULL,
  created_at TEXT NOT NULL,
  disabled_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);

CREATE TABLE IF NOT EXISTS login_attempts (
  identity_hash TEXT PRIMARY KEY,
  failed_attempts INTEGER NOT NULL,
  locked_until TEXT
);

CREATE TABLE IF NOT EXISTS recovery_codes (
  code_id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  code_digest TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL,
  used_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_recovery_codes_user ON recovery_codes(user_id, used_at);

CREATE TABLE IF NOT EXISTS recovery_attempts (
  ip_hash TEXT PRIMARY KEY,
  failed_attempts INTEGER NOT NULL,
  locked_until TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
  session_id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL,
  token_digest TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  revoked_at TEXT,
  replaced_by_session_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_sessions_owner ON sessions(owner_id, created_at DESC);

CREATE TABLE IF NOT EXISTS tasks (
  task_id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL,
  title TEXT NOT NULL,
  data_class TEXT NOT NULL DEFAULT 'confidential',
  status TEXT NOT NULL,
  version INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_owner_updated ON tasks(owner_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS task_events (
  event_id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL REFERENCES tasks(task_id) ON DELETE CASCADE,
  from_status TEXT,
  to_status TEXT NOT NULL,
  occurred_at TEXT NOT NULL,
  reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_task_events_task_time ON task_events(task_id, occurred_at);

CREATE TABLE IF NOT EXISTS task_leases (
  task_id TEXT PRIMARY KEY REFERENCES tasks(task_id) ON DELETE CASCADE,
  worker_id TEXT NOT NULL,
  token_digest TEXT NOT NULL,
  expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_task_leases_expiry ON task_leases(expires_at);

CREATE TABLE IF NOT EXISTS tool_approvals (
  approval_id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL REFERENCES tasks(task_id) ON DELETE CASCADE,
  owner_id TEXT NOT NULL,
  tool_name TEXT NOT NULL,
  call_id TEXT NOT NULL,
  arguments_digest TEXT NOT NULL,
  status TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  approved_at TEXT,
  consumed_at TEXT,
  UNIQUE(task_id, tool_name, call_id)
);
CREATE INDEX IF NOT EXISTS idx_tool_approvals_owner_status ON tool_approvals(owner_id, status, created_at);

CREATE TABLE IF NOT EXISTS memory_records (
  memory_id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  sensitivity TEXT NOT NULL,
  share_with_model INTEGER NOT NULL,
  retention_until TEXT,
  version INTEGER NOT NULL,
  nonce BLOB NOT NULL,
  payload_ciphertext BLOB NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memory_owner_updated ON memory_records(owner_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_memory_retention ON memory_records(retention_until);

CREATE TABLE IF NOT EXISTS task_inputs (
  task_id TEXT PRIMARY KEY REFERENCES tasks(task_id) ON DELETE CASCADE,
  owner_id TEXT NOT NULL,
  nonce BLOB NOT NULL,
  instruction_ciphertext BLOB NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_task_inputs_owner ON task_inputs(owner_id, task_id);

CREATE TABLE IF NOT EXISTS agent_checkpoints (
  task_id TEXT PRIMARY KEY REFERENCES tasks(task_id) ON DELETE CASCADE,
  version INTEGER NOT NULL,
  nonce BLOB NOT NULL,
  ciphertext BLOB NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_checkpoints_updated ON agent_checkpoints(updated_at);

CREATE TABLE IF NOT EXISTS tool_operations (
  idempotency_key TEXT PRIMARY KEY,
  task_id TEXT NOT NULL REFERENCES tasks(task_id) ON DELETE CASCADE,
  owner_id TEXT NOT NULL,
  tool_name TEXT NOT NULL,
  call_id TEXT NOT NULL,
  arguments_digest TEXT NOT NULL,
  status TEXT NOT NULL,
  nonce BLOB,
  result_ciphertext BLOB,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tool_operations_task ON tool_operations(owner_id, task_id, created_at);

CREATE TABLE IF NOT EXISTS schema_migrations (
  version TEXT PRIMARY KEY,
  applied_at TEXT NOT NULL
);
