CREATE TABLE IF NOT EXISTS daily_features (
  instrument_id BIGINT NOT NULL REFERENCES instruments(id) ON DELETE CASCADE,
  dt_ny DATE NOT NULL,

  -- Returns computed on adjusted close (close_fa when available, else close_u)
  ret_1d DOUBLE PRECISION,
  ret_5d DOUBLE PRECISION,
  ret_20d DOUBLE PRECISION,
  ret_60d DOUBLE PRECISION,
  ret_120d DOUBLE PRECISION,
  ret_252d DOUBLE PRECISION,

  -- Trend-following moving averages / exponential averages
  sma_10 DOUBLE PRECISION,
  sma_20 DOUBLE PRECISION,
  sma_50 DOUBLE PRECISION,
  sma_100 DOUBLE PRECISION,
  sma_200 DOUBLE PRECISION,
  ema_12 DOUBLE PRECISION,
  ema_15 DOUBLE PRECISION,
  ema_20 DOUBLE PRECISION,
  ema_50 DOUBLE PRECISION,

  -- Volatility / risk
  atr_14 DOUBLE PRECISION,
  volatility_20d DOUBLE PRECISION,
  volatility_60d DOUBLE PRECISION,

  -- Mean-reversion indicators
  rsi_2 DOUBLE PRECISION,
  rsi_5 DOUBLE PRECISION,
  rsi_14 DOUBLE PRECISION,
  zscore_5 DOUBLE PRECISION,
  zscore_10 DOUBLE PRECISION,
  zscore_20 DOUBLE PRECISION,
  bb_mid_20 DOUBLE PRECISION,
  bb_upper_20 DOUBLE PRECISION,
  bb_lower_20 DOUBLE PRECISION,
  bb_width_20 DOUBLE PRECISION,

  -- Liquidity / participation
  adv_20 DOUBLE PRECISION,
  adv_60 DOUBLE PRECISION,
  dollar_volume_20 DOUBLE PRECISION,

  -- Breakout / range context
  rolling_high_20 DOUBLE PRECISION,
  rolling_high_55 DOUBLE PRECISION,
  rolling_low_20 DOUBLE PRECISION,

  asof TIMESTAMPTZ NOT NULL DEFAULT now(),

  PRIMARY KEY (instrument_id, dt_ny)
);

ALTER TABLE daily_features
  ADD COLUMN IF NOT EXISTS ema_15 DOUBLE PRECISION;

CREATE INDEX IF NOT EXISTS idx_daily_features_dt
  ON daily_features (dt_ny);

CREATE TABLE IF NOT EXISTS daily_feature_states (
  instrument_id bigint PRIMARY KEY REFERENCES instruments(id) ON DELETE CASCADE,
  through_date date NOT NULL,
  version integer NOT NULL,
  payload text NOT NULL,
  dirty boolean NOT NULL DEFAULT false
);

-- Invalidate inside the mutating transaction, including rekeys and late inserts.
CREATE OR REPLACE FUNCTION invalidate_feature_history() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_TABLE_NAME = 'instruments' THEN
    UPDATE daily_feature_states SET dirty=true WHERE instrument_id=NEW.id AND NOT dirty;
  ELSE
    IF TG_OP <> 'INSERT' THEN
      UPDATE daily_feature_states SET dirty=true
      WHERE instrument_id=OLD.instrument_id AND OLD.dt_ny<=through_date AND NOT dirty;
    END IF;
    IF TG_OP <> 'DELETE' THEN
      UPDATE daily_feature_states SET dirty=true
      WHERE instrument_id=NEW.instrument_id AND NEW.dt_ny<=through_date AND NOT dirty;
    END IF;
  END IF;
  RETURN NULL;
END $$;

CREATE OR REPLACE TRIGGER features_bar_revision AFTER INSERT OR UPDATE OR DELETE ON eod_bars
  FOR EACH ROW EXECUTE FUNCTION invalidate_feature_history();
CREATE OR REPLACE TRIGGER features_listing_revision AFTER UPDATE OF listed_at ON instruments
  FOR EACH ROW WHEN (OLD.listed_at IS DISTINCT FROM NEW.listed_at)
  EXECUTE FUNCTION invalidate_feature_history();
