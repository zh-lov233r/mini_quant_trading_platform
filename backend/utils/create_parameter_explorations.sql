CREATE TABLE IF NOT EXISTS parameter_explorations (
    key varchar(64) PRIMARY KEY,
    trial_id uuid,
    lab jsonb,
    screening jsonb,
    decision varchar(12) NOT NULL,
    reason text,
    force_reason text,
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_exploration_decision CHECK (decision IN ('pending','keep','reject','review')),
    CONSTRAINT ck_exploration_source CHECK ((lab IS NULL) <> (trial_id IS NULL))
);
ALTER TABLE parameter_explorations ADD COLUMN IF NOT EXISTS screening jsonb;
