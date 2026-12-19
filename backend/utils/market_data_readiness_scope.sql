-- Explicit, additive rollout after target/backup preflight. No raw market observations change.
ALTER TABLE market_data_maintenance_state
  ADD COLUMN IF NOT EXISTS validation_scope VARCHAR(16) NOT NULL DEFAULT 'full'
    CONSTRAINT ck_market_data_validation_scope CHECK (validation_scope IN ('full', 'forward_only')),
  ADD COLUMN IF NOT EXISTS quality_report JSONB NOT NULL DEFAULT '{}'::jsonb;
