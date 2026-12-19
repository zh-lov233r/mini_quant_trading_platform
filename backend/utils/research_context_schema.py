"""Explicit additive context/artifact upgrade; default is read-only target and row preflight."""
import argparse
import json
from pathlib import Path
from sqlalchemy import inspect, text
from src.core.db import engine
from src.research.context_models import ResearchContext, ResearchDocument, ResearchDocumentRevision, ResearchTurnArtifact, ResearchApprovedContext
from src.research.context_file_models import ResearchContextFile
from backend.utils.project_schema import new_table
from backend.utils.research_dual_path_schema import backup

MODELS = (ResearchContextFile, ResearchContext, ResearchDocument, ResearchDocumentRevision, ResearchTurnArtifact, ResearchApprovedContext)
PARENTS = ('research_projects', 'research_topics', 'research_task_drafts', 'research_plans', 'codex_turns')


def ddl():
    sql = '\n'.join(new_table(model) for model in MODELS) + '''
CREATE OR REPLACE FUNCTION protect_research_document_revision() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'research document revisions are immutable'; END $$;
DROP TRIGGER IF EXISTS research_document_revision_immutable ON research_document_revisions;
CREATE TRIGGER research_document_revision_immutable BEFORE UPDATE ON research_document_revisions
FOR EACH ROW EXECUTE FUNCTION protect_research_document_revision();
DROP TRIGGER IF EXISTS research_approved_context_immutable ON research_approved_contexts;
CREATE TRIGGER research_approved_context_immutable BEFORE UPDATE ON research_approved_contexts
FOR EACH ROW EXECUTE FUNCTION protect_research_document_revision();
'''
    return '\n'.join(line.rstrip() for line in sql.splitlines()) + '\n'


def preflight(connection):
    if connection.dialect.name != 'postgresql': raise RuntimeError('Context schema upgrade requires PostgreSQL')
    existing = set(inspect(connection).get_table_names())
    if set(PARENTS) - existing: raise RuntimeError('Install the research/project/chat schema before context upgrade')
    target = dict(connection.execute(text('SELECT current_database() AS database,current_schema() AS schema,inet_server_addr()::text AS address,inet_server_port() AS port')).mappings().one())
    tables = (*PARENTS, *(model.__tablename__ for model in MODELS))
    return {'target': target, 'counts': {name: connection.scalar(text(f'SELECT count(*) FROM {name}')) for name in tables if name in existing},
        'new_tables': [model.__tablename__ for model in MODELS if model.__tablename__ not in existing],
        'active_calls': connection.scalar(text("SELECT count(*) FROM codex_turns WHERE status IN ('queued','dispatching','running','uncertain')")),
        'deletes': 0, 'rewritten_messages': 0}


def lock(connection):
    if not connection.scalar(text('SELECT pg_try_advisory_xact_lock(761840393)')):
        raise RuntimeError('Stop the Codex worker before applying the upgrade')
    connection.execute(text('SELECT pg_advisory_xact_lock(761840394)'))
    connection.execute(text("SET LOCAL lock_timeout = '5s'"))
    tables = [*PARENTS, *(model.__tablename__ for model in MODELS if inspect(connection).has_table(model.__tablename__))]
    connection.execute(text('LOCK TABLE ' + ','.join(tables) + ' IN SHARE ROW EXCLUSIVE MODE'))


def apply(connection):
    lock(connection)
    before = preflight(connection)
    if before['active_calls']: raise RuntimeError('Resolve active or uncertain model calls before upgrade')
    connection.execute(text(ddl()))
    after = preflight(connection)
    if any(after['counts'][table] != count for table, count in before['counts'].items()):
        raise RuntimeError('Additive upgrade unexpectedly changed existing rows')
    return after


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sql', action='store_true')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--expected-database')
    parser.add_argument('--backup', type=Path)
    args = parser.parse_args()
    if args.sql: print(ddl(), end=''); return
    with engine.connect() as connection:
        if not args.apply:
            connection.execute(text('SET TRANSACTION READ ONLY'))
            print(json.dumps(preflight(connection), indent=2)); return
        if not args.expected_database or not args.backup: parser.error('--apply requires --expected-database and --backup')
        with connection.begin():
            lock(connection); report = preflight(connection)
            if report['target']['database'] != args.expected_database or report['target']['schema'] != 'public':
                raise RuntimeError('Database/schema does not match the reviewed upgrade target')
            if report['active_calls']: raise RuntimeError('Resolve active or uncertain model calls before upgrade')
            saved = backup(connection, report, args.backup)
            from src.research.context_files import backup_research_files
            files = backup_research_files(connection, args.backup.with_suffix(args.backup.suffix + '.files.tar.gz'))
            after = apply(connection)
        print(json.dumps({'status': 'completed', 'backup': saved['backup'], 'sha256': saved['sha256'], 'files_backup': files, 'after': after}, indent=2))


if __name__ == '__main__': main()
