CREATE TABLE IF NOT EXISTS knowledge_assets (
	id VARCHAR(64) NOT NULL,
	idempotency_key VARCHAR(128) NOT NULL,
	filename VARCHAR(255) NOT NULL,
	kind VARCHAR(24) NOT NULL,
	media_type VARCHAR(128) NOT NULL,
	size_bytes BIGINT NOT NULL,
	sha256 VARCHAR(64) NOT NULL,
	status VARCHAR(24) NOT NULL,
	file_metadata JSONB NOT NULL,
	error_code VARCHAR(80),
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (idempotency_key)
)

;

CREATE TABLE IF NOT EXISTS knowledge_workspaces (
	id VARCHAR(64) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id)
)

;

CREATE TABLE IF NOT EXISTS project_strategy_links (
	project_id VARCHAR(64) NOT NULL,
	strategy_id UUID NOT NULL,
	purpose VARCHAR(16) NOT NULL,
	note TEXT NOT NULL,
	revision INTEGER NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (project_id, strategy_id),
	CONSTRAINT ck_project_strategy_purpose CHECK (purpose IN ('baseline','optimize','compare','outcome')),
	CONSTRAINT ck_project_strategy_revision CHECK (revision > 0),
	FOREIGN KEY(project_id) REFERENCES research_projects (id) ON DELETE RESTRICT,
	FOREIGN KEY(strategy_id) REFERENCES strategies (id) ON DELETE RESTRICT
)

;

CREATE TABLE IF NOT EXISTS knowledge_items (
	id VARCHAR(64) NOT NULL,
	kind VARCHAR(24) NOT NULL,
	current_revision INTEGER NOT NULL,
	published_revision INTEGER,
	source_project_id VARCHAR(64),
	source_topic_id VARCHAR(64),
	asset_id VARCHAR(64),
	withdrawn_at TIMESTAMP WITH TIME ZONE,
	withdrawal_reason TEXT,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT ck_knowledge_kind CHECK (kind IN ('lesson','document')),
	FOREIGN KEY(source_project_id) REFERENCES research_projects (id),
	FOREIGN KEY(source_topic_id) REFERENCES research_topics (id),
	FOREIGN KEY(asset_id) REFERENCES knowledge_assets (id)
)

;

CREATE INDEX IF NOT EXISTS ix_knowledge_items_source_project_id ON knowledge_items (source_project_id);

CREATE INDEX IF NOT EXISTS ix_knowledge_items_source_topic_id ON knowledge_items (source_topic_id);

CREATE TABLE IF NOT EXISTS knowledge_jobs (
	id VARCHAR(64) NOT NULL,
	idempotency_key VARCHAR(128) NOT NULL,
	request_hash VARCHAR(64) NOT NULL,
	kind VARCHAR(24) NOT NULL,
	title VARCHAR(160) NOT NULL,
	status VARCHAR(24) NOT NULL,
	block_reason VARCHAR(80),
	source_project_id VARCHAR(64),
	source_topic_id VARCHAR(64),
	asset_id VARCHAR(64),
	conversation_id VARCHAR(64),
	config_id VARCHAR(64),
	ai_task_id VARCHAR(64),
	manifest JSONB NOT NULL,
	total_steps INTEGER NOT NULL,
	completed_steps INTEGER NOT NULL,
	current_step INTEGER NOT NULL,
	coverage_note TEXT NOT NULL,
	item_ids JSONB NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT ck_knowledge_job_status CHECK (status IN ('queued','running','paused','completed','failed')),
	UNIQUE (idempotency_key),
	FOREIGN KEY(source_project_id) REFERENCES research_projects (id),
	FOREIGN KEY(source_topic_id) REFERENCES research_topics (id),
	FOREIGN KEY(asset_id) REFERENCES knowledge_assets (id),
	FOREIGN KEY(conversation_id) REFERENCES codex_conversations (id),
	FOREIGN KEY(config_id) REFERENCES codex_configurations (id),
	UNIQUE (ai_task_id),
	FOREIGN KEY(ai_task_id) REFERENCES ai_tasks (id)
)

;

CREATE INDEX IF NOT EXISTS ix_knowledge_jobs_source_project_id ON knowledge_jobs (source_project_id);

CREATE INDEX IF NOT EXISTS ix_knowledge_jobs_source_topic_id ON knowledge_jobs (source_topic_id);

CREATE TABLE IF NOT EXISTS knowledge_job_steps (
	id VARCHAR(64) NOT NULL,
	job_id VARCHAR(64) NOT NULL,
	sequence INTEGER NOT NULL,
	stage VARCHAR(24) NOT NULL,
	status VARCHAR(24) NOT NULL,
	input_content TEXT NOT NULL,
	input_fingerprint VARCHAR(64) NOT NULL,
	sources JSONB NOT NULL,
	result JSONB,
	turn_id VARCHAR(64),
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_knowledge_job_step UNIQUE (job_id, sequence),
	FOREIGN KEY(job_id) REFERENCES knowledge_jobs (id),
	FOREIGN KEY(turn_id) REFERENCES codex_turns (id)
)

;

CREATE INDEX IF NOT EXISTS ix_knowledge_job_steps_job_id ON knowledge_job_steps (job_id);

CREATE TABLE IF NOT EXISTS knowledge_revisions (
	id VARCHAR(64) NOT NULL,
	item_id VARCHAR(64) NOT NULL,
	revision INTEGER NOT NULL,
	status VARCHAR(24) NOT NULL,
	title VARCHAR(160) NOT NULL,
	summary TEXT NOT NULL,
	content TEXT NOT NULL,
	strategy_types JSONB NOT NULL,
	tags JSONB NOT NULL,
	applicability TEXT NOT NULL,
	limitations TEXT NOT NULL,
	coverage_note TEXT NOT NULL,
	conflicts_with JSONB NOT NULL,
	sources JSONB NOT NULL,
	source_fingerprint VARCHAR(64) NOT NULL,
	job_id VARCHAR(64),
	turn_id VARCHAR(64),
	review_reason TEXT,
	reviewed_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_knowledge_revision UNIQUE (item_id, revision),
	CONSTRAINT ck_knowledge_revision_status CHECK (status IN ('pending_review','published','rejected','superseded')),
	FOREIGN KEY(item_id) REFERENCES knowledge_items (id),
	FOREIGN KEY(job_id) REFERENCES knowledge_jobs (id),
	FOREIGN KEY(turn_id) REFERENCES codex_turns (id)
)

;

CREATE INDEX IF NOT EXISTS ix_knowledge_revisions_item_id ON knowledge_revisions (item_id);

ALTER TABLE strategy_portfolios ADD COLUMN IF NOT EXISTS project_id varchar(64)
    REFERENCES research_projects(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS ix_strategy_portfolios_project_id ON strategy_portfolios(project_id);
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='strategy_portfolios'::regclass
        AND contype='f' AND confrelid='research_projects'::regclass) THEN
        ALTER TABLE strategy_portfolios ADD CONSTRAINT fk_portfolio_project
            FOREIGN KEY(project_id) REFERENCES research_projects(id) ON DELETE RESTRICT;
    END IF;
END $$;
ALTER TABLE strategy_portfolios DROP CONSTRAINT IF EXISTS ck_strategy_portfolios_status;
ALTER TABLE strategy_portfolios ADD CONSTRAINT ck_strategy_portfolios_status CHECK (status IN ('draft','active','archived'));
ALTER TABLE strategy_portfolios ALTER COLUMN status SET DEFAULT 'draft';
ALTER TABLE strategy_allocations ALTER COLUMN status SET DEFAULT 'draft';
ALTER TABLE strategy_allocations ALTER COLUMN auto_run_enabled SET DEFAULT false;
ALTER TABLE codex_conversations ADD COLUMN IF NOT EXISTS knowledge_id varchar(64) REFERENCES knowledge_workspaces(id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_codex_knowledge_owner ON codex_conversations(knowledge_id);
ALTER TABLE codex_conversations DROP CONSTRAINT IF EXISTS ck_codex_conversation_owner;
ALTER TABLE codex_conversations ADD CONSTRAINT ck_codex_conversation_owner CHECK (
    (topic_id IS NOT NULL AND project_id IS NULL AND knowledge_id IS NULL AND id=topic_id) OR
    (project_id IS NOT NULL AND topic_id IS NULL AND knowledge_id IS NULL AND id=project_id) OR
    (knowledge_id IS NOT NULL AND topic_id IS NULL AND project_id IS NULL AND id=knowledge_id));
CREATE OR REPLACE FUNCTION protect_knowledge_revision() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (to_jsonb(NEW) - ARRAY['status','review_reason','reviewed_at']) IS DISTINCT FROM
       (to_jsonb(OLD) - ARRAY['status','review_reason','reviewed_at']) THEN
        RAISE EXCEPTION 'knowledge revision content is immutable';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS knowledge_revision_immutable ON knowledge_revisions;
CREATE TRIGGER knowledge_revision_immutable BEFORE UPDATE ON knowledge_revisions
    FOR EACH ROW EXECUTE FUNCTION protect_knowledge_revision();
