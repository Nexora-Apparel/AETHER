-- Persistent creator-device sessions, owner wishlist and zero-cost media budgets.
CREATE TABLE IF NOT EXISTS creator_device_tokens (
  token_id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL REFERENCES access_identities(owner_id) ON DELETE CASCADE,
  token_digest TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  last_used_at TEXT,
  revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_creator_device_tokens_owner
  ON creator_device_tokens(owner_id, revoked_at, expires_at);

CREATE TABLE IF NOT EXISTS creator_wishlist (
  wishlist_id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL REFERENCES access_identities(owner_id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  priority TEXT NOT NULL DEFAULT 'normal'
    CHECK (priority IN ('low','normal','high')),
  status TEXT NOT NULL DEFAULT 'proposed'
    CHECK (status IN ('proposed','planned','building','completed','declined')),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_creator_wishlist_owner
  ON creator_wishlist(owner_id, status, updated_at DESC);

CREATE TABLE IF NOT EXISTS media_generation_daily_budget (
  budget_day TEXT PRIMARY KEY,
  image_requests INTEGER NOT NULL DEFAULT 0,
  video_requests INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL
);
