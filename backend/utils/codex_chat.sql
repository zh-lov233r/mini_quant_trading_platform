CREATE TABLE IF NOT EXISTS knowledge_workspaces (
	id VARCHAR(64) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id)
);

CREATE TABLE IF NOT EXISTS codex_conversations (
	id VARCHAR(64) NOT NULL,
	topic_id VARCHAR(64),
	project_id VARCHAR(64),
	knowledge_id VARCHAR(64),
	context_fingerprint VARCHAR(64),
	thread_id VARCHAR(128),
	driver VARCHAR(24) NOT NULL,
	generation INTEGER NOT NULL,
	config_id VARCHAR(64),
	approved_config_id VARCHAR(64),
	approved_plan_id VARCHAR(64),
	paused BOOLEAN NOT NULL,
	block_reason VARCHAR(80),
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT ck_codex_conversation_owner CHECK ((topic_id IS NOT NULL AND project_id IS NULL AND knowledge_id IS NULL AND id = topic_id) OR (project_id IS NOT NULL AND topic_id IS NULL AND knowledge_id IS NULL AND id = project_id) OR (knowledge_id IS NOT NULL AND topic_id IS NULL AND project_id IS NULL AND id = knowledge_id)),
	UNIQUE (topic_id),
	FOREIGN KEY(topic_id) REFERENCES research_topics (id),
	UNIQUE (project_id),
	FOREIGN KEY(project_id) REFERENCES research_projects (id),
	UNIQUE (knowledge_id),
	FOREIGN KEY(knowledge_id) REFERENCES knowledge_workspaces (id),
	UNIQUE (thread_id),
	FOREIGN KEY(approved_plan_id) REFERENCES research_plans (id)
);

CREATE TABLE IF NOT EXISTS codex_configurations (
	id VARCHAR(64) NOT NULL,
	conversation_id VARCHAR(64) NOT NULL,
	revision INTEGER NOT NULL,
	model VARCHAR(128) NOT NULL,
	effort VARCHAR(24) NOT NULL,
	max_auto_turns INTEGER NOT NULL,
	max_auto_tokens BIGINT,
	timeout_seconds INTEGER,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_codex_config_revision UNIQUE (conversation_id, revision),
	CONSTRAINT ck_codex_auto_tokens_positive CHECK (max_auto_tokens IS NULL OR max_auto_tokens > 0),
	FOREIGN KEY(conversation_id) REFERENCES codex_conversations (id)
);

CREATE INDEX IF NOT EXISTS ix_codex_configurations_conversation_id ON codex_configurations (conversation_id);

CREATE TABLE IF NOT EXISTS codex_turns (
	id VARCHAR(64) NOT NULL,
	conversation_id VARCHAR(64) NOT NULL,
	config_id VARCHAR(64) NOT NULL,
	plan_id VARCHAR(64),
	ai_task_id VARCHAR(64),
	task_version INTEGER,
	generation INTEGER NOT NULL,
	kind VARCHAR(16) NOT NULL,
	status VARCHAR(24) NOT NULL,
	context_manifest JSONB NOT NULL,
	user_text TEXT NOT NULL,
	assistant_text TEXT NOT NULL,
	remote_turn_id VARCHAR(128),
	effective_model VARCHAR(128),
	effective_effort VARCHAR(24),
	usage JSONB,
	error_code VARCHAR(80),
	interrupt_requested BOOLEAN NOT NULL,
	lease_until TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	started_at TIMESTAMP WITH TIME ZONE,
	completed_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (id),
	CONSTRAINT uq_codex_task_attempt UNIQUE (ai_task_id, task_version),
	CONSTRAINT ck_codex_turn_status CHECK (status IN ('queued','dispatching','running','completed','failed','interrupted','uncertain','cancelled')),
	FOREIGN KEY(conversation_id) REFERENCES codex_conversations (id),
	FOREIGN KEY(config_id) REFERENCES codex_configurations (id),
	FOREIGN KEY(plan_id) REFERENCES research_plans (id),
	FOREIGN KEY(ai_task_id) REFERENCES ai_tasks (id)
);

CREATE INDEX IF NOT EXISTS ix_codex_turns_conversation_id ON codex_turns (conversation_id);

CREATE INDEX IF NOT EXISTS ix_codex_turns_status ON codex_turns (status);

CREATE TABLE IF NOT EXISTS codex_events (
	id SERIAL NOT NULL,
	conversation_id VARCHAR(64) NOT NULL,
	turn_id VARCHAR(64),
	kind VARCHAR(48) NOT NULL,
	payload JSONB NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(conversation_id) REFERENCES codex_conversations (id),
	FOREIGN KEY(turn_id) REFERENCES codex_turns (id)
);

CREATE INDEX IF NOT EXISTS ix_codex_events_conversation_id ON codex_events (conversation_id);

CREATE TABLE IF NOT EXISTS codex_runtime (
	id SERIAL NOT NULL,
	snapshot JSONB NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id)
);

CREATE TABLE IF NOT EXISTS codex_commands (
	id VARCHAR(64) NOT NULL,
	method VARCHAR(32) NOT NULL,
	status VARCHAR(24) NOT NULL,
	result JSONB,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id)
);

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
