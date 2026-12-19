ALTER TABLE strategies ADD COLUMN IF NOT EXISTS parent_strategy_id UUID REFERENCES strategies(id) ON DELETE RESTRICT;
ALTER TABLE strategies ADD COLUMN IF NOT EXISTS algorithm_revision INTEGER;
ALTER TABLE strategies ADD COLUMN IF NOT EXISTS is_current BOOLEAN;
WITH ranked AS (
    SELECT id, row_number() OVER (PARTITION BY strategy_key ORDER BY version DESC, id) AS position FROM strategies
)
UPDATE strategies SET is_current=(ranked.position=1) FROM ranked WHERE strategies.id=ranked.id AND strategies.is_current IS NULL;
ALTER TABLE strategies ALTER COLUMN is_current SET DEFAULT TRUE;
ALTER TABLE strategies ALTER COLUMN is_current SET NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_strategy_current ON strategies(strategy_key) WHERE is_current;
ALTER TABLE research_topics ADD COLUMN IF NOT EXISTS research_kind VARCHAR(24);
ALTER TABLE research_topics ADD COLUMN IF NOT EXISTS baseline_strategy_id UUID REFERENCES strategies(id) ON DELETE RESTRICT;
ALTER TABLE research_topics ADD COLUMN IF NOT EXISTS baseline_snapshot JSONB;
ALTER TABLE experiment_candidates ADD COLUMN IF NOT EXISTS is_baseline BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE codex_configurations ALTER COLUMN timeout_seconds DROP NOT NULL;

CREATE TABLE IF NOT EXISTS research_engineering_runs (
	id VARCHAR(64) NOT NULL,
	topic_id VARCHAR(64) NOT NULL,
	revision INTEGER NOT NULL,
	spec JSONB NOT NULL,
	status VARCHAR(32) NOT NULL,
	approved_at TIMESTAMP WITH TIME ZONE,
	approval_snapshot JSONB NOT NULL,
	base_commit VARCHAR(64),
	source_commit VARCHAR(64),
	worktree_path TEXT,
	thread_id VARCHAR(128),
	remote_turn_id VARCHAR(128),
	dispatch_id VARCHAR(64),
	generation INTEGER NOT NULL,
	turn_count INTEGER NOT NULL,
	build_count INTEGER NOT NULL,
	lease_until TIMESTAMP WITH TIME ZONE,
	cancel_requested BOOLEAN NOT NULL,
	result JSONB NOT NULL,
	error_code VARCHAR(80),
	error_message TEXT,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_engineering_revision UNIQUE (topic_id, revision),
	CONSTRAINT ck_engineering_status CHECK (status IN ('draft','queued','developing','validating','ready','researching','awaiting_adoption','completed','failed','cancelled','uncertain')),
	FOREIGN KEY(topic_id) REFERENCES research_topics (id)
);

CREATE INDEX IF NOT EXISTS ix_research_engineering_runs_status ON research_engineering_runs (status);

CREATE INDEX IF NOT EXISTS ix_research_engineering_runs_topic_id ON research_engineering_runs (topic_id);

CREATE TABLE IF NOT EXISTS research_runtime_artifacts (
	id VARCHAR(64) NOT NULL,
	engineering_run_id VARCHAR(64) NOT NULL,
	topic_id VARCHAR(64) NOT NULL,
	status VARCHAR(16) NOT NULL,
	strategy_type VARCHAR(64) NOT NULL,
	algorithm_revision INTEGER NOT NULL,
	source_commit VARCHAR(64) NOT NULL,
	artifact_sha256 VARCHAR(64) NOT NULL,
	storage_path TEXT NOT NULL,
	manifest JSONB NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (id),
	CONSTRAINT uq_engineering_artifact UNIQUE (engineering_run_id),
	CONSTRAINT ck_runtime_artifact_status CHECK (status IN ('ready','expired','revoked')),
	FOREIGN KEY(engineering_run_id) REFERENCES research_engineering_runs (id),
	FOREIGN KEY(topic_id) REFERENCES research_topics (id)
);

CREATE INDEX IF NOT EXISTS ix_research_runtime_artifacts_topic_id ON research_runtime_artifacts (topic_id);

CREATE TABLE IF NOT EXISTS research_artifact_verifications (
	id VARCHAR(64) NOT NULL,
	candidate_id VARCHAR(64) NOT NULL,
	plan_id VARCHAR(64) NOT NULL,
	experiment_id VARCHAR(64) NOT NULL,
	source_trial_id VARCHAR(64) NOT NULL,
	status VARCHAR(24) NOT NULL,
	attempt_count INTEGER NOT NULL,
	metrics JSONB NOT NULL,
	evidence JSONB NOT NULL,
	error_code VARCHAR(80),
	error_message TEXT,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	completed_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (id),
	UNIQUE (candidate_id),
	FOREIGN KEY(plan_id) REFERENCES research_plans (id)
);

CREATE INDEX IF NOT EXISTS ix_research_artifact_verifications_status ON research_artifact_verifications (status);

CREATE TABLE IF NOT EXISTS research_outcomes (
	id VARCHAR(64) NOT NULL,
	topic_id VARCHAR(64) NOT NULL,
	candidate_id VARCHAR(64) NOT NULL,
	runtime_artifact_id VARCHAR(64),
	strategy_id VARCHAR(64),
	status VARCHAR(24) NOT NULL,
	rules JSONB NOT NULL,
	review JSONB NOT NULL,
	evidence_refs JSONB NOT NULL,
	decision TEXT,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	decided_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (id),
	CONSTRAINT uq_research_outcome_candidate UNIQUE (topic_id, candidate_id),
	FOREIGN KEY(topic_id) REFERENCES research_topics (id),
	FOREIGN KEY(runtime_artifact_id) REFERENCES research_runtime_artifacts (id)
);

CREATE INDEX IF NOT EXISTS ix_research_outcomes_topic_id ON research_outcomes (topic_id);

ALTER TABLE research_runtime_artifacts ALTER COLUMN expires_at DROP NOT NULL;
ALTER TABLE research_artifact_verifications ADD COLUMN IF NOT EXISTS attempt_count INTEGER NOT NULL DEFAULT 1;
ALTER TABLE research_outcomes ADD COLUMN IF NOT EXISTS review JSONB NOT NULL DEFAULT '{}';
CREATE OR REPLACE FUNCTION protect_strategy_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF ROW(NEW.id,NEW.strategy_key,NEW.strategy_type,NEW.params,NEW.version,NEW.parent_strategy_id,NEW.algorithm_revision,NEW.idempotency_key,NEW.created_at)
       IS DISTINCT FROM ROW(OLD.id,OLD.strategy_key,OLD.strategy_type,OLD.params,OLD.version,OLD.parent_strategy_id,OLD.algorithm_revision,OLD.idempotency_key,OLD.created_at) THEN
        RAISE EXCEPTION 'strategy version rules and identity are immutable';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS strategy_version_immutable ON strategies;
CREATE TRIGGER strategy_version_immutable BEFORE UPDATE ON strategies FOR EACH ROW EXECUTE FUNCTION protect_strategy_version();
CREATE OR REPLACE FUNCTION protect_runtime_artifact() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (to_jsonb(NEW) - 'status') IS DISTINCT FROM (to_jsonb(OLD) - 'status') THEN
        RAISE EXCEPTION 'runtime artifact identity and manifest are immutable';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS runtime_artifact_immutable ON research_runtime_artifacts;
CREATE TRIGGER runtime_artifact_immutable BEFORE UPDATE ON research_runtime_artifacts FOR EACH ROW EXECUTE FUNCTION protect_runtime_artifact();
CREATE OR REPLACE FUNCTION protect_approved_engineering_spec() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.approved_at IS NOT NULL AND ROW(NEW.id,NEW.topic_id,NEW.revision,NEW.spec,NEW.approval_snapshot,NEW.approved_at,NEW.base_commit)
       IS DISTINCT FROM ROW(OLD.id,OLD.topic_id,OLD.revision,OLD.spec,OLD.approval_snapshot,OLD.approved_at,OLD.base_commit) THEN
        RAISE EXCEPTION 'approved engineering specification is immutable';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS engineering_spec_immutable ON research_engineering_runs;
CREATE TRIGGER engineering_spec_immutable BEFORE UPDATE ON research_engineering_runs FOR EACH ROW EXECUTE FUNCTION protect_approved_engineering_spec();
