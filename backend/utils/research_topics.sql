CREATE TABLE IF NOT EXISTS research_projects (
	id VARCHAR(64) NOT NULL,
	is_independent BOOLEAN DEFAULT false NOT NULL,
	name VARCHAR(160) NOT NULL,
	goal TEXT NOT NULL,
	background TEXT NOT NULL,
	scope TEXT NOT NULL,
	revision INTEGER NOT NULL,
	current_summary_id VARCHAR(64),
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	archived_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (id)
);

CREATE TABLE IF NOT EXISTS research_topics (
	id VARCHAR(64) NOT NULL,
	title VARCHAR(160) NOT NULL,
	project_id VARCHAR(64) NOT NULL,
	creation_context JSONB NOT NULL,
	research_kind VARCHAR(24) NOT NULL,
	baseline_strategy_id UUID,
	baseline_snapshot JSONB,
	question TEXT NOT NULL,
	hypothesis TEXT,
	status VARCHAR(24) NOT NULL,
	current_plan_id VARCHAR(64),
	source JSONB NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	closed_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (id),
	CONSTRAINT ck_research_topic_status CHECK (status IN ('draft','planning','running','waiting_ai','waiting_user','completed','cancelled')),
	FOREIGN KEY(project_id) REFERENCES research_projects (id),
	FOREIGN KEY(baseline_strategy_id) REFERENCES strategies (id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS ix_research_topics_project_id ON research_topics (project_id);

CREATE INDEX IF NOT EXISTS ix_research_topics_status ON research_topics (status);

CREATE TABLE IF NOT EXISTS research_plans (
	id VARCHAR(64) NOT NULL,
	topic_id VARCHAR(64) NOT NULL,
	revision INTEGER NOT NULL,
	spec JSONB NOT NULL,
	snapshot JSONB NOT NULL,
	approved_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_research_plan_revision UNIQUE (topic_id, revision),
	FOREIGN KEY(topic_id) REFERENCES research_topics (id)
);

CREATE INDEX IF NOT EXISTS ix_research_plans_topic_id ON research_plans (topic_id);

CREATE TABLE IF NOT EXISTS research_steps (
	id VARCHAR(64) NOT NULL,
	topic_id VARCHAR(64) NOT NULL,
	plan_id VARCHAR(64) NOT NULL,
	sequence INTEGER NOT NULL,
	step_type VARCHAR(32) NOT NULL,
	executor_type VARCHAR(32) NOT NULL,
	status VARCHAR(24) NOT NULL,
	experiment_id UUID,
	input_manifest JSONB NOT NULL,
	output_manifest JSONB NOT NULL,
	started_at TIMESTAMP WITH TIME ZONE,
	completed_at TIMESTAMP WITH TIME ZONE,
	error_code VARCHAR(64),
	error_detail TEXT,
	PRIMARY KEY (id),
	CONSTRAINT uq_research_step_sequence UNIQUE (plan_id, sequence),
	CONSTRAINT ck_research_step_status CHECK (status IN ('pending','ready','running','waiting_external','completed','failed','cancelled','blocked')),
	FOREIGN KEY(topic_id) REFERENCES research_topics (id),
	FOREIGN KEY(plan_id) REFERENCES research_plans (id),
	UNIQUE (experiment_id),
	FOREIGN KEY(experiment_id) REFERENCES research_experiments (id)
);

CREATE INDEX IF NOT EXISTS ix_research_steps_topic_id ON research_steps (topic_id);

CREATE TABLE IF NOT EXISTS ai_tasks (
	id VARCHAR(64) NOT NULL,
	topic_id VARCHAR(64) NOT NULL,
	step_id VARCHAR(64),
	task_type VARCHAR(32) NOT NULL,
	executor_type VARCHAR(32) NOT NULL,
	status VARCHAR(24) NOT NULL,
	version INTEGER NOT NULL,
	context_manifest JSONB NOT NULL,
	requested_output_schema JSONB NOT NULL,
	result JSONB,
	error JSONB,
	retry_count INTEGER NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	completed_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (id),
	FOREIGN KEY(topic_id) REFERENCES research_topics (id),
	FOREIGN KEY(step_id) REFERENCES research_steps (id)
);

CREATE INDEX IF NOT EXISTS ix_ai_tasks_topic_id ON ai_tasks (topic_id);

CREATE TABLE IF NOT EXISTS research_conclusions (
	id VARCHAR(64) NOT NULL,
	topic_id VARCHAR(64) NOT NULL,
	task_id VARCHAR(64) NOT NULL,
	text TEXT NOT NULL,
	evidence_refs JSONB NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (topic_id),
	FOREIGN KEY(topic_id) REFERENCES research_topics (id),
	FOREIGN KEY(task_id) REFERENCES ai_tasks (id)
);

CREATE TABLE IF NOT EXISTS research_operations (
	id VARCHAR(64) NOT NULL,
	request_hash VARCHAR(64) NOT NULL,
	result JSONB NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id)
);

CREATE TABLE IF NOT EXISTS research_audit (
	id VARCHAR(64) NOT NULL,
	topic_id VARCHAR(64),
	ai_task_id VARCHAR(64),
	tool VARCHAR(80) NOT NULL,
	arguments_hash VARCHAR(64) NOT NULL,
	result_status VARCHAR(24) NOT NULL,
	duration_ms INTEGER NOT NULL,
	error_code VARCHAR(64),
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS ix_research_audit_topic_id ON research_audit (topic_id);

CREATE TABLE IF NOT EXISTS research_worker_heartbeat (
	id SERIAL NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	snapshot JSONB NOT NULL,
	PRIMARY KEY (id)
);

CREATE OR REPLACE FUNCTION protect_approved_research_plan() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.approved_at IS NOT NULL AND (NEW.spec IS DISTINCT FROM OLD.spec OR NEW.snapshot IS DISTINCT FROM OLD.snapshot OR NEW.approved_at IS DISTINCT FROM OLD.approved_at OR NEW.topic_id IS DISTINCT FROM OLD.topic_id OR NEW.revision IS DISTINCT FROM OLD.revision) THEN
    RAISE EXCEPTION 'approved research plans are immutable';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS research_plan_immutable ON research_plans;
CREATE TRIGGER research_plan_immutable BEFORE UPDATE ON research_plans FOR EACH ROW EXECUTE FUNCTION protect_approved_research_plan();
