"""Explicit additive intake schema upgrade; defaults to read-only target/count preflight."""
import argparse
import json
from pathlib import Path
from sqlalchemy import inspect, text
from src.core.db import engine
from src.models.tables import ResearchTaskDraft
from backend.utils.project_schema import new_table
from backend.utils.research_dual_path_schema import backup

PARENTS = ('research_projects', 'research_topics', 'codex_conversations', 'codex_configurations', 'codex_turns')
TABLE = ResearchTaskDraft.__tablename__


def ddl():
    return new_table(ResearchTaskDraft) + '''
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
'''


def preflight(connection):
    if connection.dialect.name != 'postgresql':
        raise RuntimeError('Task draft upgrade requires PostgreSQL')
    present = set(inspect(connection).get_table_names())
    if set(PARENTS) - present:
        raise RuntimeError('Install the research and project chat schemas first')
    target = dict(connection.execute(text('SELECT current_database() AS database,current_schema() AS schema,inet_server_addr()::text AS address,inet_server_port() AS port')).mappings().one())
    counts = {name: connection.scalar(text(f'SELECT count(*) FROM {name}')) for name in (*PARENTS, TABLE) if name in present}
    columns = {item['name'] for item in inspect(connection).get_columns(TABLE)} if TABLE in present else set()
    return {'target': target, 'counts': counts, 'new_tables': [] if TABLE in present else [TABLE],
        'add_columns': sorted({'assigned_project_id', 'subjects', 'promoted_by_turn_id', 'source_topic_id', 'config_id'} - columns) if columns else [],
        'rename_columns': {'confirmed_topic_id': 'topic_id', 'confirmed_turn_id': 'initial_turn_id'} if 'confirmed_topic_id' in columns else {},
        'remove_columns': sorted(columns & {'source', 'baseline_strategy_id'}),
        'active_calls': connection.scalar(text("SELECT count(*) FROM codex_turns WHERE status IN ('queued','dispatching','running','uncertain')")), 'deletes': 0}


def lock(connection):
    if not connection.scalar(text('SELECT pg_try_advisory_xact_lock(761840393)')):
        raise RuntimeError('Stop the Codex worker before upgrading its schema')
    connection.execute(text('SELECT pg_advisory_xact_lock(761840394)'))
    connection.execute(text("SET LOCAL lock_timeout = '5s'"))
    tables = [*PARENTS, *([TABLE] if inspect(connection).has_table(TABLE) else [])]
    connection.execute(text('LOCK TABLE ' + ','.join(tables) + ' IN SHARE ROW EXCLUSIVE MODE'))


def apply(connection):
    lock(connection)
    before = preflight(connection)
    if before['active_calls']: raise RuntimeError('Resolve queued, active or uncertain calls before upgrade')
    connection.execute(text(ddl()))
    after = preflight(connection)
    if any(after['counts'][name] != count for name, count in before['counts'].items()):
        raise RuntimeError('Upgrade changed existing record counts')
    return after


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sql', action='store_true')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--expected-database')
    parser.add_argument('--backup', type=Path)
    args = parser.parse_args()
    if args.sql:
        print(ddl(), end=''); return
    with engine.connect() as connection:
        if not args.apply:
            connection.execute(text('SET TRANSACTION READ ONLY'))
            print(json.dumps(preflight(connection), indent=2)); return
        if not args.expected_database or not args.backup:
            parser.error('--apply requires --expected-database and --backup')
        with connection.begin():
            lock(connection)
            report = preflight(connection)
            if report['target']['database'] != args.expected_database or report['target']['schema'] != 'public':
                raise RuntimeError('The requested database or schema differs from the reviewed target')
            if report['active_calls']: raise RuntimeError('Resolve queued, active or uncertain calls before upgrade')
            saved = backup(connection, report, args.backup)
            result = apply(connection)
        print(json.dumps({'status': 'completed', 'backup': saved['backup'], 'sha256': saved['sha256'], 'after': result}, indent=2))


if __name__ == '__main__': main()
