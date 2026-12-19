"""Explicit additive project/Paper/knowledge deployment; read-only unless --apply."""
import argparse
import json
from pathlib import Path
from dotenv import load_dotenv

from sqlalchemy import inspect, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable
load_dotenv(Path(__file__).resolve().parents[2] / '.env', override=False)
from src.core.db import engine
from src.models.tables import Base
from src.knowledge import models as _knowledge_models  # noqa: F401


BASE_TABLES = ('research_projects', 'research_topics', 'strategies', 'strategy_portfolios',
    'strategy_allocations', 'codex_conversations', 'codex_configurations', 'codex_turns')


def new_tables():
    return [table for table in Base.metadata.sorted_tables
        if table.name == 'project_strategy_links' or table.name.startswith('knowledge_')]


def ddl():
    parts = []
    for table in new_tables():
        parts.append(str(CreateTable(table, if_not_exists=True).compile(dialect=postgresql.dialect())) + ';')
        parts.extend(str(CreateIndex(index, if_not_exists=True).compile(dialect=postgresql.dialect())) + ';'
            for index in sorted(table.indexes, key=lambda index: index.name))
    parts.append("""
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
""")
    return '\n'.join(line.rstrip() for line in '\n\n'.join(part.strip() for part in parts).splitlines()) + '\n'


def preflight(connection):
    inspector = inspect(connection)
    tables = set(inspector.get_table_names())
    missing = set(BASE_TABLES) - tables
    if missing: raise RuntimeError('Install the base schemas first: ' + ', '.join(sorted(missing)))
    target = dict(connection.execute(text('SELECT current_database() AS database,current_schema() AS schema,inet_server_port() AS port')).mappings().one())
    target['host'] = engine.url.host
    counts = {name: connection.scalar(text(f'SELECT count(*) FROM {name}')) for name in BASE_TABLES}
    return {'target': target, 'existing_counts': counts,
        'new_tables': [table.name for table in new_tables() if table.name not in tables],
        'paper_project_column_present': 'project_id' in {column['name'] for column in inspector.get_columns('strategy_portfolios')},
        'knowledge_owner_column_present': 'knowledge_id' in {column['name'] for column in inspector.get_columns('codex_conversations')},
        'active_codex_turns': connection.scalar(text("SELECT count(*) FROM codex_turns WHERE status IN ('queued','dispatching','running','uncertain')")),
        'existing_rows_deleted': 0, 'existing_portfolios_assigned': 0, 'historical_returns_backfilled': 0}


def apply(connection):
    if not connection.scalar(text('SELECT pg_try_advisory_xact_lock(761840393)')):
        raise RuntimeError('Stop the Codex worker before the reviewed upgrade')
    connection.execute(text('SELECT pg_advisory_xact_lock(761840394)'))
    connection.execute(text("SET LOCAL lock_timeout = '5s'"))
    connection.execute(text('LOCK TABLE codex_conversations,codex_configurations,codex_turns,strategy_portfolios IN ACCESS EXCLUSIVE MODE'))
    before = preflight(connection)
    if before['active_codex_turns']: raise RuntimeError('Resolve pending Codex calls before upgrading')
    connection.execute(text(ddl()))
    after = preflight(connection)
    if before['existing_counts'] != after['existing_counts']:
        raise RuntimeError('Upgrade changed existing row counts')
    return after


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sql', action='store_true')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if args.sql:
        print(ddl(), end=''); return
    with engine.connect() as connection:
        if args.apply:
            with connection.begin(): result = apply(connection)
        else:
            connection.execute(text('SET TRANSACTION READ ONLY'))
            result = preflight(connection)
        print(json.dumps(result, ensure_ascii=False, default=str, indent=2))


if __name__ == '__main__': main()
