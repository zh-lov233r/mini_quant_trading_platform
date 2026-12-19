CREATE TABLE IF NOT EXISTS research_context_files (
	id VARCHAR(64) NOT NULL,
	owner_hash VARCHAR(64) NOT NULL,
	research_id VARCHAR(80),
	idempotency_key VARCHAR(128) NOT NULL,
	filename VARCHAR(255) NOT NULL,
	kind VARCHAR(16) NOT NULL,
	media_type VARCHAR(100) NOT NULL,
	size_bytes INTEGER NOT NULL,
	sha256 VARCHAR(64) NOT NULL,
	status VARCHAR(16) NOT NULL,
	metadata JSONB NOT NULL,
	error_code VARCHAR(80),
	error_message TEXT,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (id),
	CONSTRAINT uq_context_file_upload UNIQUE (owner_hash, idempotency_key),
	CONSTRAINT ck_context_file_status CHECK (status IN ('ready','failed')),
	CONSTRAINT ck_context_file_size CHECK (size_bytes > 0 AND size_bytes <= 26214400)
);
CREATE INDEX IF NOT EXISTS ix_research_context_files_research_id ON research_context_files (research_id);
CREATE TABLE IF NOT EXISTS research_contexts (
	id VARCHAR(80) NOT NULL,
	draft_id VARCHAR(64),
	topic_id VARCHAR(64),
	revision INTEGER NOT NULL,
	"references" JSONB NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT ck_research_context_owner CHECK ((draft_id IS NOT NULL AND topic_id IS NULL) OR (draft_id IS NULL AND topic_id IS NOT NULL)),
	UNIQUE (draft_id),
	FOREIGN KEY(draft_id) REFERENCES research_task_drafts (id),
	UNIQUE (topic_id),
	FOREIGN KEY(topic_id) REFERENCES research_topics (id)
);
CREATE TABLE IF NOT EXISTS research_documents (
	id VARCHAR(64) NOT NULL,
	context_id VARCHAR(80) NOT NULL,
	kind VARCHAR(16) NOT NULL,
	revision INTEGER NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT ck_research_document_kind CHECK (kind IN ('markdown','table','code')),
	FOREIGN KEY(context_id) REFERENCES research_contexts (id)
);
CREATE INDEX IF NOT EXISTS ix_research_documents_context_id ON research_documents (context_id);
CREATE TABLE IF NOT EXISTS research_document_revisions (
	id VARCHAR(64) NOT NULL,
	document_id VARCHAR(64) NOT NULL,
	revision INTEGER NOT NULL,
	title VARCHAR(160) NOT NULL,
	content JSONB NOT NULL,
	language VARCHAR(40),
	sources JSONB NOT NULL,
	turn_id VARCHAR(64),
	created_by VARCHAR(16) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_research_document_revision UNIQUE (document_id, revision),
	FOREIGN KEY(document_id) REFERENCES research_documents (id),
	FOREIGN KEY(turn_id) REFERENCES codex_turns (id)
);
CREATE INDEX IF NOT EXISTS ix_research_document_revisions_document_id ON research_document_revisions (document_id);
CREATE TABLE IF NOT EXISTS research_turn_artifacts (
	id VARCHAR(64) NOT NULL,
	turn_id VARCHAR(64) NOT NULL,
	reference_key VARCHAR(64) NOT NULL,
	reference JSONB NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_research_turn_artifact UNIQUE (turn_id, reference_key),
	FOREIGN KEY(turn_id) REFERENCES codex_turns (id)
);
CREATE INDEX IF NOT EXISTS ix_research_turn_artifacts_turn_id ON research_turn_artifacts (turn_id);
CREATE TABLE IF NOT EXISTS research_approved_contexts (
	plan_id VARCHAR(64) NOT NULL,
	snapshot JSONB NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (plan_id),
	FOREIGN KEY(plan_id) REFERENCES research_plans (id)
);
CREATE OR REPLACE FUNCTION protect_research_document_revision() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'research document revisions are immutable'; END $$;
DROP TRIGGER IF EXISTS research_document_revision_immutable ON research_document_revisions;
CREATE TRIGGER research_document_revision_immutable BEFORE UPDATE ON research_document_revisions
FOR EACH ROW EXECUTE FUNCTION protect_research_document_revision();
DROP TRIGGER IF EXISTS research_approved_context_immutable ON research_approved_contexts;
CREATE TRIGGER research_approved_context_immutable BEFORE UPDATE ON research_approved_contexts
FOR EACH ROW EXECUTE FUNCTION protect_research_document_revision();
