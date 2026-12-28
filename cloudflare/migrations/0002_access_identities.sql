-- Cloudflare Access identity registry. Access owns authentication; AETHER stores only the verified owner identity.
CREATE TABLE IF NOT EXISTS access_identities (
  owner_id TEXT PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL
);
