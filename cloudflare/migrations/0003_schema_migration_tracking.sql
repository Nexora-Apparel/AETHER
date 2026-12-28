-- Record the schema migrations already applied to the existing D1 database.
-- D1's own d1_migrations ledger tracks Wrangler execution; this table is AETHER's
-- application-level readiness ledger used by /healthz.
INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES
  ('0001_initial', strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  ('0002_access_identities', strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  ('0003_schema_migration_tracking', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));
