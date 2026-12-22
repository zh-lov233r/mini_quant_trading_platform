"""Explicit transactional project/chat schema upgrade. Default is a read-only preflight."""
import argparse
from sqlalchemy import inspect, text
from sqlalchemy.schema import CreateTable, CreateIndex
from sqlalchemy.dialects import postgresql
from src.core.db import engine
from src.models.tables import ResearchProject, ResearchProjectSummary
from src.knowledge.models import KnowledgeWorkspace

TABLES = ('research_topics', 'codex_conversations', 'codex_configurations', 'codex_turns', 'codex_events')


def new_table(model):
    statements = [str(CreateTable(model.__table__, if_not_exists=True).compile(dialect=postgresql.dialect())).strip() + ';']
    statements += [str(CreateIndex(i, if_not_exists=True).compile(dialect=postgresql.dialect())) + ';' for i in sorted(model.__table__.indexes, key=lambda i: i.name)]
    return '\n'.join(statements)


def ddl():
    return new_table(ResearchProject) + '\n' + new_table(KnowledgeWorkspace) + '''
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
''' + new_table(ResearchProjectSummary) + '''
CREATE OR REPLACE FUNCTION protect_project_summary() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'project summary versions are immutable'; END $$;
DROP TRIGGER IF EXISTS project_summary_immutable ON research_project_summaries;
CREATE TRIGGER project_summary_immutable BEFORE UPDATE ON research_project_summaries FOR EACH ROW EXECUTE FUNCTION protect_project_summary();
'''


def preflight(connection):
    inspector = inspect(connection)
    present = set(inspector.get_table_names())
    missing = set(TABLES) - present
    if missing: raise RuntimeError('Deploy the base research and chat schemas first: ' + ', '.join(sorted(missing)))
    target = dict(connection.execute(text('SELECT current_database() AS database,current_schema() AS schema,inet_server_port() AS port')).mappings().one())
    counts = {name: connection.scalar(text(f'SELECT count(*) FROM {name}')) for name in TABLES}
    active = connection.scalar(text("SELECT count(*) FROM codex_turns WHERE status IN ('queued','dispatching','running','uncertain')"))
    columns = {c['name'] for c in inspector.get_columns('codex_conversations')}
    project_columns = {c['name'] for c in inspector.get_columns('research_projects')} if 'research_projects' in present else set()
    owner_query = 'SELECT count(*) FROM codex_conversations WHERE topic_id IS NULL AND project_id IS NULL'
    if 'knowledge_id' in columns: owner_query += ' AND knowledge_id IS NULL'
    return {'target': target, 'counts': counts, 'active_codex_calls': active,
        'conversation_owner_rows_to_fill': connection.scalar(text(owner_query)) if 'project_id' in columns else counts['codex_conversations'],
        'new_tables': sorted({'research_projects', 'research_project_summaries', 'knowledge_workspaces'} - present),
        'project_rows': connection.scalar(text('SELECT count(*) FROM research_projects')) if project_columns else 0,
        'add_columns': ['is_independent'] if project_columns and 'is_independent' not in project_columns else [], 'deletes': 0}


def apply(connection):
    if not connection.scalar(text('SELECT pg_try_advisory_xact_lock(761840393)')):
        raise RuntimeError('Stop the Codex worker before upgrading its schema')
    connection.execute(text('SELECT pg_advisory_xact_lock(761840394)'))
    connection.execute(text('SET LOCAL lock_timeout = \'5s\''))
    connection.execute(text('LOCK TABLE codex_conversations,codex_configurations,codex_turns,codex_events,research_topics IN ACCESS EXCLUSIVE MODE'))
    before = preflight(connection)
    if before['active_codex_calls']: raise RuntimeError('Resolve pending Codex calls before schema upgrade')
    connection.execute(text(ddl()))
    after = preflight(connection)
    if before['counts'] != after['counts'] or before['project_rows'] != after['project_rows']:
        raise RuntimeError('Upgrade changed existing record counts')
    return after


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--sql',action='store_true');parser.add_argument('--apply',action='store_true');args=parser.parse_args()
    if args.sql: print(ddl());return
    with engine.connect() as connection:
        if args.apply:
            with connection.begin(): print(apply(connection))
        else:
            connection.execute(text('SET TRANSACTION READ ONLY'))
            print(preflight(connection))


if __name__ == '__main__': main()
