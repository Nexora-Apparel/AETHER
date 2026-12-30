-- Bound R2 reads/writes below the monthly Standard free-operation allowance.
ALTER TABLE creator_storage_usage ADD COLUMN budget_month TEXT;
ALTER TABLE creator_storage_usage ADD COLUMN class_a_operations INTEGER NOT NULL DEFAULT 0
  CHECK (class_a_operations >= 0);
ALTER TABLE creator_storage_usage ADD COLUMN class_b_operations INTEGER NOT NULL DEFAULT 0
  CHECK (class_b_operations >= 0);

UPDATE creator_storage_usage
SET budget_month = strftime('%Y-%m','now')
WHERE budget_month IS NULL;

INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES ('0017_creator_storage_operation_budgets', strftime('%Y-%m-%dT%H:%M:%fZ','now'));
