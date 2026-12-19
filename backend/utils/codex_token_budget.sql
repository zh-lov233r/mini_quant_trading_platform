ALTER TABLE codex_configurations ADD COLUMN IF NOT EXISTS max_auto_tokens BIGINT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'codex_configurations'::regclass
          AND conname = 'ck_codex_auto_tokens_positive'
    ) THEN
        ALTER TABLE codex_configurations ADD CONSTRAINT ck_codex_auto_tokens_positive
            CHECK (max_auto_tokens IS NULL OR max_auto_tokens > 0);
    END IF;
END $$;
