-- Evidence-backed, deduplicated findings produced by the self-diagnostic evaluator.
CREATE TABLE IF NOT EXISTS diagnostic_findings (
  finding_id TEXT PRIMARY KEY,
  fingerprint TEXT NOT NULL UNIQUE,
  source_commit TEXT NOT NULL,
  file_path TEXT NOT NULL,
  line_start INTEGER NOT NULL CHECK (line_start > 0),
  line_end INTEGER NOT NULL CHECK (line_end >= line_start),
  finding_type TEXT NOT NULL CHECK (finding_type IN ('suspected_defect','reliability_risk','test_gap')),
  observed_behavior TEXT NOT NULL,
  expected_behavior TEXT NOT NULL,
  evidence_json TEXT NOT NULL,
  confidence REAL NOT NULL CHECK (confidence >= 0 AND confidence <= 0.99),
  status TEXT NOT NULL CHECK (status IN ('unverified','verified','rejected','resolved')),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_diagnostic_findings_status_created
  ON diagnostic_findings(status, created_at);
CREATE INDEX IF NOT EXISTS idx_diagnostic_findings_source
  ON diagnostic_findings(source_commit, file_path);
INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES ('0014_diagnostic_evidence', strftime('%Y-%m-%dT%H:%M:%fZ','now'));
