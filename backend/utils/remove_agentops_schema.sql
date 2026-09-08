-- Apply only after the scoped retirement manifest has removed old experiment rows.
-- No startup migration, cascading table reset or market-data changes.
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema=current_schema() AND table_name='research_experiments' AND column_name='workflow_run_id') THEN
    IF EXISTS (SELECT 1 FROM research_experiments) THEN
      RAISE EXCEPTION 'retire old experiments before removing workflow identity';
    END IF;
    ALTER TABLE research_experiments DROP COLUMN workflow_run_id;
  END IF;
END $$;
ALTER TABLE research_experiments ADD COLUMN IF NOT EXISTS research_topic_id VARCHAR(64) NOT NULL REFERENCES research_topics(id);
ALTER TABLE research_experiments DROP CONSTRAINT IF EXISTS ck_research_experiments_status;
ALTER TABLE research_experiments ADD CONSTRAINT ck_research_experiments_status CHECK (status IN ('queued','running','waiting_ai','completed','partially_failed','failed','cancel_requested','cancelled'));
CREATE INDEX IF NOT EXISTS ix_research_experiments_research_topic_id ON research_experiments(research_topic_id);
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='research_experiments'::regclass AND contype='f' AND confrelid='research_topics'::regclass) THEN
    ALTER TABLE research_experiments ADD CONSTRAINT fk_research_experiment_topic FOREIGN KEY(research_topic_id) REFERENCES research_topics(id);
  END IF;
END $$;
