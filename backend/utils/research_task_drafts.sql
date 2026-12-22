CREATE TABLE IF NOT EXISTS research_task_drafts (
	id VARCHAR(64) NOT NULL, 
	project_id VARCHAR(64) NOT NULL, 
	assigned_project_id VARCHAR(64),
	source_topic_id VARCHAR(64), 
	config_id VARCHAR(64), 
	revision INTEGER NOT NULL, 
	research_kind VARCHAR(24), 
	subjects JSONB NOT NULL, 
	initial_text TEXT NOT NULL, 
	proposal JSONB, 
	generated_by_turn_id VARCHAR(64), 
	promoted_by_turn_id VARCHAR(64), 
	topic_id VARCHAR(64), 
	initial_turn_id VARCHAR(64), 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_task_draft_kind CHECK (research_kind IN ('new_strategy','improve_strategy','diagnosis','signal_effectiveness','strategy_comparison')), 
	FOREIGN KEY(project_id) REFERENCES research_projects (id), 
	FOREIGN KEY(assigned_project_id) REFERENCES research_projects (id),
	FOREIGN KEY(source_topic_id) REFERENCES research_topics (id), 
	FOREIGN KEY(config_id) REFERENCES codex_configurations (id), 
	FOREIGN KEY(generated_by_turn_id) REFERENCES codex_turns (id), 
	FOREIGN KEY(promoted_by_turn_id) REFERENCES codex_turns (id), 
	UNIQUE (topic_id), 
	FOREIGN KEY(topic_id) REFERENCES research_topics (id), 
	UNIQUE (initial_turn_id), 
	FOREIGN KEY(initial_turn_id) REFERENCES codex_turns (id)
);
CREATE INDEX IF NOT EXISTS ix_research_task_drafts_project_id ON research_task_drafts (project_id);
ALTER TABLE research_task_drafts ADD COLUMN IF NOT EXISTS assigned_project_id varchar(64) REFERENCES research_projects(id);
ALTER TABLE research_task_drafts ADD COLUMN IF NOT EXISTS subjects jsonb NOT NULL DEFAULT '[]';
ALTER TABLE research_task_drafts ADD COLUMN IF NOT EXISTS promoted_by_turn_id varchar(64) REFERENCES codex_turns(id);
ALTER TABLE research_task_drafts ADD COLUMN IF NOT EXISTS source_topic_id varchar(64) REFERENCES research_topics(id);
ALTER TABLE research_task_drafts ADD COLUMN IF NOT EXISTS config_id varchar(64) REFERENCES codex_configurations(id);
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema=current_schema() AND table_name='research_task_drafts' AND column_name='confirmed_topic_id') THEN
        ALTER TABLE research_task_drafts RENAME COLUMN confirmed_topic_id TO topic_id;
        ALTER TABLE research_task_drafts RENAME COLUMN confirmed_turn_id TO initial_turn_id;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema=current_schema() AND table_name='research_task_drafts' AND column_name='source') THEN
        UPDATE research_task_drafts SET subjects = CASE WHEN source->>'type' IN ('strategy','backtest') THEN
            jsonb_build_array((source - 'type' - 'baseline') || jsonb_build_object('kind',source->>'type',
                'strategy_snapshot',COALESCE(source->'baseline',source->'strategy_snapshot'))) ELSE '[]'::jsonb END;
        ALTER TABLE research_task_drafts DROP COLUMN source;
        ALTER TABLE research_task_drafts DROP COLUMN baseline_strategy_id;
    END IF;
END $$;
UPDATE research_task_drafts d SET config_id = (SELECT t.config_id FROM codex_turns t
    WHERE t.conversation_id=d.project_id AND t.context_manifest->>'task_draft_id'=d.id
    ORDER BY t.created_at DESC,t.id LIMIT 1) WHERE config_id IS NULL;
UPDATE research_task_drafts SET proposal = proposal || jsonb_build_object('research_kind',research_kind,
    'subjects', (SELECT COALESCE(jsonb_agg(jsonb_build_object('kind',s->>'kind','id',s->>'id')), '[]'::jsonb)
        FROM jsonb_array_elements(subjects) s))
    WHERE proposal IS NOT NULL AND NOT proposal ? 'research_kind';
ALTER TABLE research_task_drafts ALTER COLUMN research_kind DROP NOT NULL;
ALTER TABLE research_task_drafts DROP CONSTRAINT IF EXISTS ck_task_draft_kind;
ALTER TABLE research_task_drafts ADD CONSTRAINT ck_task_draft_kind CHECK
    (research_kind IN ('new_strategy','improve_strategy','diagnosis','signal_effectiveness','strategy_comparison'));
