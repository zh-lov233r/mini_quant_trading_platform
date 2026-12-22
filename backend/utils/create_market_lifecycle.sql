CREATE TABLE IF NOT EXISTS market_lifecycle_reviews (
    instrument_id BIGINT NOT NULL REFERENCES instruments(id),
    kind TEXT NOT NULL CHECK (kind IN ('rename','halt','sparse','merger_pending')),
    starts_on DATE NOT NULL,
    ends_on DATE,
    symbol TEXT NOT NULL,
    successor TEXT,
    share_class_figi TEXT NOT NULL,
    evidence TEXT NOT NULL CHECK (length(trim(evidence)) > 0),
    PRIMARY KEY (instrument_id,kind,starts_on),
    CHECK (ends_on IS NULL OR ends_on >= starts_on),
    CHECK ((kind = 'rename') = (successor IS NOT NULL)),
    CHECK (successor IS NULL OR successor <> symbol)
);
CREATE TABLE IF NOT EXISTS stock_basket_changes (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    basket_id UUID NOT NULL REFERENCES stock_baskets(id),
    changed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    market TEXT NOT NULL CHECK (market IN ('US','CN')),
    through_date DATE NOT NULL,
    trigger_source TEXT NOT NULL,
    previous_symbols JSONB NOT NULL,
    next_symbols JSONB NOT NULL,
    renames JSONB NOT NULL,
    CHECK (previous_symbols <> next_symbols)
);
CREATE INDEX IF NOT EXISTS idx_basket_changes_history ON stock_basket_changes (basket_id,id DESC);
CREATE OR REPLACE FUNCTION reject_basket_history_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Basket change history is append-only';
END $$;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid='stock_basket_changes'::regclass
                   AND tgname='immutable_basket_history') THEN
        CREATE TRIGGER immutable_basket_history BEFORE UPDATE OR DELETE OR TRUNCATE
        ON stock_basket_changes FOR EACH STATEMENT EXECUTE FUNCTION reject_basket_history_change();
    END IF;
END $$;
