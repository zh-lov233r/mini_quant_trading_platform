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
CREATE TABLE IF NOT EXISTS knowledge_workspaces (
	id VARCHAR(64) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id)
);
ALTER TABLE research_projects ADD COLUMN IF NOT EXISTS is_independent boolean NOT NULL DEFAULT false;
ALTER TABLE research_topics ADD COLUMN IF NOT EXISTS project_id varchar(64) REFERENCES research_projects(id);
ALTER TABLE research_topics ADD COLUMN IF NOT EXISTS creation_context jsonb NOT NULL DEFAULT '{}';
CREATE INDEX IF NOT EXISTS ix_research_topics_project_id ON research_topics(project_id);
ALTER TABLE codex_conversations ADD COLUMN IF NOT EXISTS topic_id varchar(64) REFERENCES research_topics(id);
ALTER TABLE codex_conversations ADD COLUMN IF NOT EXISTS project_id varchar(64) REFERENCES research_projects(id);
ALTER TABLE codex_conversations ADD COLUMN IF NOT EXISTS knowledge_id varchar(64) REFERENCES knowledge_workspaces(id);
ALTER TABLE codex_conversations ADD COLUMN IF NOT EXISTS context_fingerprint varchar(64);
DO $$ DECLARE item record; BEGIN
    FOR item IN SELECT conname FROM pg_constraint WHERE conrelid='codex_conversations'::regclass AND contype='f' AND confrelid='research_topics'::regclass
        AND conkey=ARRAY[(SELECT attnum FROM pg_attribute WHERE attrelid='codex_conversations'::regclass AND attname='id')]::smallint[] LOOP
        EXECUTE format('ALTER TABLE codex_conversations DROP CONSTRAINT %I',item.conname);
    END LOOP;
END $$;
UPDATE codex_conversations SET topic_id=id WHERE topic_id IS NULL AND project_id IS NULL AND knowledge_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_codex_conversation_topic ON codex_conversations(topic_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_codex_conversation_project ON codex_conversations(project_id);
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='codex_conversations'::regclass AND conname='ck_codex_conversation_owner') THEN
        ALTER TABLE codex_conversations ADD CONSTRAINT ck_codex_conversation_owner CHECK (
            (topic_id IS NOT NULL AND project_id IS NULL AND knowledge_id IS NULL AND id=topic_id) OR
            (project_id IS NOT NULL AND topic_id IS NULL AND knowledge_id IS NULL AND id=project_id) OR
            (knowledge_id IS NOT NULL AND topic_id IS NULL AND project_id IS NULL AND id=knowledge_id));
    END IF;
END $$;
DO $$ DECLARE target_table text; item record; BEGIN
    FOREACH target_table IN ARRAY ARRAY['codex_configurations','codex_turns','codex_events'] LOOP
        IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema=current_schema() AND information_schema.columns.table_name=target_table AND column_name='topic_id') THEN
            EXECUTE format('ALTER TABLE %I RENAME COLUMN topic_id TO conversation_id',target_table);
        END IF;
        FOR item IN SELECT conname FROM pg_constraint WHERE conrelid=target_table::regclass AND contype='f' AND confrelid='research_topics'::regclass LOOP
            EXECUTE format('ALTER TABLE %I DROP CONSTRAINT %I',target_table,item.conname);
        END LOOP;
        IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid=target_table::regclass AND contype='f' AND confrelid='codex_conversations'::regclass) THEN
            EXECUTE format('ALTER TABLE %I ADD CONSTRAINT %I FOREIGN KEY(conversation_id) REFERENCES codex_conversations(id)',target_table,target_table || '_conversation_fkey');
        END IF;
    END LOOP;
END $$;
ALTER TABLE codex_turns ADD COLUMN IF NOT EXISTS context_manifest jsonb NOT NULL DEFAULT '{}';
CREATE TABLE IF NOT EXISTS research_project_summaries (
	id VARCHAR(64) NOT NULL,
	project_id VARCHAR(64) NOT NULL,
	revision INTEGER NOT NULL,
	project_revision INTEGER NOT NULL,
	turn_id VARCHAR(64) NOT NULL,
	content JSONB NOT NULL,
	sources JSONB NOT NULL,
	evidence_fingerprint VARCHAR(64) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_project_summary_revision UNIQUE (project_id, revision),
	CONSTRAINT uq_project_summary_turn UNIQUE (turn_id),
	FOREIGN KEY(project_id) REFERENCES research_projects (id),
	FOREIGN KEY(turn_id) REFERENCES codex_turns (id)
);
CREATE INDEX IF NOT EXISTS ix_research_project_summaries_project_id ON research_project_summaries (project_id);
CREATE OR REPLACE FUNCTION protect_project_summary() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'project summary versions are immutable'; END $$;
DROP TRIGGER IF EXISTS project_summary_immutable ON research_project_summaries;
CREATE TRIGGER project_summary_immutable BEFORE UPDATE ON research_project_summaries FOR EACH ROW EXECUTE FUNCTION protect_project_summary();
