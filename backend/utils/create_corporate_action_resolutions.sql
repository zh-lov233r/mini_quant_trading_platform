-- Additive only. Apply explicitly after target/count preflight; no raw observations are changed.
CREATE TABLE IF NOT EXISTS corporate_action_resolutions (
  instrument_id BIGINT NOT NULL REFERENCES instruments(id),
  ex_date DATE NOT NULL,
  action_family VARCHAR(16) NOT NULL,
  source_fingerprint VARCHAR(64) NOT NULL,
  canonical_actions JSONB NOT NULL,
  evidence JSONB NOT NULL,
  reviewed_by VARCHAR(200) NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (instrument_id, ex_date, action_family, source_fingerprint),
  CONSTRAINT ck_ca_resolution_family CHECK (action_family IN ('split', 'cash_dividend')),
  CONSTRAINT ck_ca_resolution_fingerprint CHECK (length(source_fingerprint) = 64),
  CONSTRAINT ck_ca_resolution_reviewer CHECK (length(trim(reviewed_by)) > 0)
);
