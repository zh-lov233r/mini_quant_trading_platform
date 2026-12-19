"""Explicit, backed-up removal of all research records; never resets other platform data."""
import argparse
import hashlib
import json
from pathlib import Path
from uuid import UUID

from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from src.core.db import engine
from src.services.backtest_job_service import delete_terminal_backtest_run
from backend.utils.research_dual_path_schema import ACTIVE, WORKER_LOCKS, backup

# Child-first order; run deletion uses the existing ownership-aware service first.
RESEARCH_TABLES = (
    'research_turn_artifacts', 'research_document_revisions', 'research_documents',
    'research_approved_contexts', 'research_contexts', 'research_context_files',
    'research_task_drafts', 'research_project_summaries', 'codex_events', 'codex_turns', 'codex_configurations',
    'codex_conversations', 'research_outcomes', 'research_artifact_verifications',
    'research_runtime_artifacts', 'research_engineering_runs', 'research_conclusions',
    'ai_tasks', 'research_steps', 'experiment_trials', 'experiment_candidates',
    'experiment_rounds', 'research_experiments', 'research_plans', 'research_topics',
    'research_projects', 'research_operations', 'research_audit',
)
RUN_TABLES = ('transactions', 'signals', 'portfolio_snapshots', 'support_resistance_run_events',
    'support_resistance_run_materializations', 'backtest_jobs', 'strategy_runs')
PRESERVED_TABLES = ('strategies', 'stock_baskets', 'strategy_allocations', 'paper_trading_accounts', 'strategy_portfolios')
CONSTRAINT_SQL = '''ALTER TABLE research_topics ALTER COLUMN project_id SET NOT NULL;
ALTER TABLE research_topics ALTER COLUMN research_kind SET NOT NULL;'''


def fingerprint(connection, table, condition='TRUE', params=None):
    primary = 'plan_id' if table == 'research_approved_contexts' else 'id'
    rows = list(connection.execute(text(f'SELECT {primary}::text, md5(row_to_json(t)::text) FROM {table} t WHERE {condition} ORDER BY {primary}::text'), params or {}))
    return {'count': len(rows), 'ids': [row[0] for row in rows],
        'sha256': hashlib.sha256(json.dumps([list(row) for row in rows]).encode()).hexdigest()}


def preflight(connection):
    if connection.dialect.name != 'postgresql':
        raise RuntimeError('Research cleanup requires PostgreSQL')
    target = dict(connection.execute(text('SELECT current_database() AS database,current_schema() AS schema,inet_server_addr()::text AS address,inet_server_port() AS port')).mappings().one())
    if target['schema'] != 'public':
        raise RuntimeError('Only the explicitly selected public schema is supported')
    inbound = connection.execute(text('''SELECT conrelid::regclass::text, confrelid::regclass::text
        FROM pg_constraint WHERE contype='f' AND confrelid::regclass::text = ANY(:parents)'''),
        {'parents': list((*RESEARCH_TABLES, 'strategy_runs'))})
    if any(child not in (*RESEARCH_TABLES, *RUN_TABLES) for child, _ in inbound):
        raise RuntimeError('An external table references research records; refusing cleanup')
    # These are the platform-owned research and verification jobs, never manual runs.
    run_ids = sorted(str(value) for value in connection.scalars(text('''
        SELECT backtest_run_id FROM experiment_trials WHERE backtest_run_id IS NOT NULL
        UNION SELECT run_id FROM backtest_jobs WHERE source IN ('research','verification')''')))
    run_params = {'ids': run_ids}
    sources = dict(connection.execute(text("SELECT run_id::text, source FROM backtest_jobs WHERE run_id::text = ANY(:ids)"), run_params).all())
    if any(source not in {'research', 'verification'} for source in sources.values()):
        raise RuntimeError('Research references a manual run; refusing cleanup')
    if connection.scalar(text("SELECT count(*) FROM experiment_candidates WHERE promoted_strategy_id IS NOT NULL")) or connection.scalar(text("SELECT count(*) FROM research_outcomes WHERE strategy_id IS NOT NULL")):
        raise RuntimeError('Adopted strategy evidence needs a separate cleanup decision')
    tables = {name: fingerprint(connection, name) for name in RESEARCH_TABLES}
    for name in RUN_TABLES:
        tables[name] = fingerprint(connection, name, ('id' if name == 'strategy_runs' else 'run_id') + '::text = ANY(:ids)', run_params)
    present = set(inspect(connection).get_table_names())
    preserved = {name: fingerprint(connection, name) for name in PRESERVED_TABLES if name in present}
    preserved['other_strategy_runs'] = fingerprint(connection, 'strategy_runs', 'NOT (id::text = ANY(:ids))', run_params)
    active = {name: connection.scalar(text(f'SELECT count(*) FROM {name} WHERE {condition}')) for name, condition in ACTIVE.items()}
    locks = list(connection.scalars(text('''SELECT DISTINCT classid::bigint * 4294967296 + objid::bigint FROM pg_locks
        WHERE locktype='advisory' AND granted AND objsubid=1 AND pid<>pg_backend_pid()
        AND database=(SELECT oid FROM pg_database WHERE datname=current_database())
        AND classid::bigint * 4294967296 + objid::bigint = ANY(:keys)'''), {'keys': list(WORKER_LOCKS)}))
    content = {'target': target, 'tables': tables, 'preserved': preserved, 'run_sources': sources}
    return {**content, 'fingerprint': hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest(),
        'active_work': active, 'worker_locks': locks}


def lock_idle(connection):
    connection.execute(text("SET LOCAL lock_timeout = '5s'"))
    for key in (*WORKER_LOCKS, 761840394):
        if not connection.scalar(text('SELECT pg_try_advisory_xact_lock(:key)'), {'key': key}):
            raise RuntimeError('Stop the research/Codex/engineering/backtest worker supervisors first')
    # SHARE ROW EXCLUSIVE blocks concurrent mutations but permits the backup reader.
    connection.execute(text('LOCK TABLE ' + ','.join((*RESEARCH_TABLES, *RUN_TABLES, *PRESERVED_TABLES)) + ' IN SHARE ROW EXCLUSIVE MODE'))


def require_manifest(current, expected):
    if current['fingerprint'] != expected['fingerprint'] or current['target'] != expected['target']:
        raise RuntimeError('Target or cleanup records changed; regenerate and review the preflight')
    if current['worker_locks'] or any(current['active_work'].values()):
        raise RuntimeError('Active or uncertain work prevents cleanup')


def apply(connection, expected):
    """Caller owns the transaction and creates the backup while these locks are held."""
    lock_idle(connection)
    before = preflight(connection)
    require_manifest(before, expected)
    with Session(bind=connection, join_transaction_mode='rollback_only') as db:
        for identity in before['tables']['strategy_runs']['ids']:
            delete_terminal_backtest_run(db, UUID(identity), expected_source=before['run_sources'].get(identity, 'research'))
        for name in RESEARCH_TABLES:
            ids = before['tables'][name]['ids']
            if ids:
                primary = 'plan_id' if name == 'research_approved_contexts' else 'id'
                db.execute(text(f'DELETE FROM {name} WHERE {primary}::text = ANY(:ids)'), {'ids': ids})
        db.flush()
    connection.execute(text(CONSTRAINT_SQL))
    after = preflight(connection)
    if any(item['count'] for item in after['tables'].values()):
        raise RuntimeError('Research cleanup left records behind')
    # The remaining run set now includes exactly the previously preserved runs.
    if after['preserved'] != before['preserved']:
        raise RuntimeError('Cleanup changed protected records')
    return after


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--manifest', type=Path, help='Required reviewed preflight JSON for --apply')
    parser.add_argument('--backup', type=Path, help='New private pg_dump archive for --apply')
    args = parser.parse_args()
    with engine.connect() as connection:
        if not args.apply:
            connection.execute(text('SET TRANSACTION READ ONLY'))
            print(json.dumps(preflight(connection), indent=2))
            return
        if not args.manifest or not args.backup:
            parser.error('--apply requires --manifest and --backup')
        expected = json.loads(args.manifest.read_text())
        with connection.begin():
            lock_idle(connection)
            current = preflight(connection)
            require_manifest(current, expected)
            # Include complete affected tables so the archive also preserves schema,
            # indexes and the unaffected rows needed for isolated restore rehearsal.
            saved = backup(connection, {'target': current['target'],
                'counts': {name: item['count'] for name, item in current['tables'].items()},
                'cleanup_manifest': current}, args.backup)
            from src.research.context_files import backup_research_files
            file_backup = backup_research_files(connection, args.backup.with_suffix(args.backup.suffix + '.files.tar.gz'))
            result = apply(connection, expected)
        print(json.dumps({'status': 'completed', 'backup': saved['backup'], 'sha256': saved['sha256'], 'file_backup':file_backup, 'after': result}, indent=2))


if __name__ == '__main__':
    main()
