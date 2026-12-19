-- Additive Paper execution schema. Apply only after target/count preflight and backup.
ALTER TABLE paper_trading_accounts ADD COLUMN IF NOT EXISTS broker_account_id TEXT;
ALTER TABLE paper_trading_accounts ADD COLUMN IF NOT EXISTS reconciliation JSONB NOT NULL DEFAULT '{}';
CREATE UNIQUE INDEX IF NOT EXISTS uq_paper_broker_identity ON paper_trading_accounts(broker_account_id);
ALTER TABLE signals ADD COLUMN IF NOT EXISTS paper_account_id UUID REFERENCES paper_trading_accounts(id) ON DELETE RESTRICT;
ALTER TABLE signals ADD COLUMN IF NOT EXISTS paper_client_order_id VARCHAR(48);
CREATE UNIQUE INDEX IF NOT EXISTS uq_signal_paper_order ON signals(paper_account_id, paper_client_order_id);
CREATE INDEX IF NOT EXISTS idx_signal_paper_account ON signals(paper_account_id) WHERE paper_account_id IS NOT NULL;
ALTER TABLE transactions ADD COLUMN IF NOT EXISTS paper_account_id UUID REFERENCES paper_trading_accounts(id) ON DELETE RESTRICT;
CREATE UNIQUE INDEX IF NOT EXISTS uq_transaction_paper_order ON transactions(paper_account_id, order_id);

-- Protect durable intent recovery even when a parent is deleted via a cascade.
CREATE OR REPLACE FUNCTION protect_paper_intent_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.paper_account_id IS NOT NULL AND COALESCE(OLD.features->'paper_execution'->>'status','')
      NOT IN ('filled','canceled','cancelled','expired','rejected','failed','skipped') THEN
    RAISE EXCEPTION 'paper_execution_protected: unresolved intent cannot be deleted';
  END IF;
  RETURN OLD;
END $$;
DROP TRIGGER IF EXISTS protect_paper_intent_delete ON signals;
CREATE TRIGGER protect_paper_intent_delete BEFORE DELETE ON signals
FOR EACH ROW EXECUTE FUNCTION protect_paper_intent_delete();
