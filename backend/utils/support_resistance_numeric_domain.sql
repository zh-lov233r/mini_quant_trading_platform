-- Explicit, non-destructive audit schema v3 rollout. Back up and stop writers first.
-- Native ten-decimal quantization and finite/ordered geometry remain authoritative.
BEGIN;
ALTER TABLE support_resistance_zone_versions
  ALTER COLUMN center_price TYPE NUMERIC,
  ALTER COLUMN lower_price TYPE NUMERIC,
  ALTER COLUMN upper_price TYPE NUMERIC,
  ALTER COLUMN atr_width TYPE NUMERIC,
  ALTER COLUMN slope_per_session TYPE NUMERIC,
  ALTER COLUMN end_center_price TYPE NUMERIC,
  ALTER COLUMN end_lower_price TYPE NUMERIC,
  ALTER COLUMN end_upper_price TYPE NUMERIC;
ALTER TABLE support_resistance_run_events
  ALTER COLUMN lower_price TYPE NUMERIC,
  ALTER COLUMN upper_price TYPE NUMERIC;
ALTER TABLE support_resistance_materialization_events
  ALTER COLUMN lower_price TYPE NUMERIC,
  ALTER COLUMN upper_price TYPE NUMERIC;
COMMIT;
