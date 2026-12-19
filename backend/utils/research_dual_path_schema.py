"""Explicit, backed-up upgrade for immutable strategy versions and dual-path research."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

from sqlalchemy import inspect, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

from src.core.db import engine
from src.research.engineering_models import ArtifactVerification, EngineeringRun, ResearchOutcome, RuntimeArtifact

MODELS = (EngineeringRun, RuntimeArtifact, ArtifactVerification, ResearchOutcome)
BASE_TABLES = ('strategies', 'research_topics', 'research_plans', 'experiment_candidates')
TABLES = (*BASE_TABLES, 'codex_configurations', *(model.__tablename__ for model in MODELS))
WORKER_LOCKS = (761840392, 761840393, 761840395, 7_213_761_984_021_163)
ACTIVE = {
    'research_experiments': "status IN ('queued','running','waiting_ai','cancel_requested')",
    'experiment_trials': "status IN ('queued','running')",
    'backtest_jobs': "status IN ('queued','running')",
    'strategy_runs': "status IN ('queued','running')",
    'codex_turns': "status IN ('queued','dispatching','running','uncertain')",
    'research_engineering_runs': "status IN ('queued','developing','validating','researching','uncertain')",
    'research_artifact_verifications': "status IN ('queued','running')",
}


def ddl():
    statements = ['''ALTER TABLE strategies ADD COLUMN IF NOT EXISTS parent_strategy_id UUID REFERENCES strategies(id) ON DELETE RESTRICT;
ALTER TABLE strategies ADD COLUMN IF NOT EXISTS algorithm_revision INTEGER;
ALTER TABLE strategies ADD COLUMN IF NOT EXISTS is_current BOOLEAN;
WITH ranked AS (
    SELECT id, row_number() OVER (PARTITION BY strategy_key ORDER BY version DESC, id) AS position FROM strategies
)
UPDATE strategies SET is_current=(ranked.position=1) FROM ranked WHERE strategies.id=ranked.id AND strategies.is_current IS NULL;
ALTER TABLE strategies ALTER COLUMN is_current SET DEFAULT TRUE;
ALTER TABLE strategies ALTER COLUMN is_current SET NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_strategy_current ON strategies(strategy_key) WHERE is_current;
ALTER TABLE research_topics ADD COLUMN IF NOT EXISTS research_kind VARCHAR(24);
ALTER TABLE research_topics ADD COLUMN IF NOT EXISTS baseline_strategy_id UUID REFERENCES strategies(id) ON DELETE RESTRICT;
ALTER TABLE research_topics ADD COLUMN IF NOT EXISTS baseline_snapshot JSONB;
ALTER TABLE experiment_candidates ADD COLUMN IF NOT EXISTS is_baseline BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE codex_configurations ALTER COLUMN timeout_seconds DROP NOT NULL;''']
    for model in MODELS:
        statements.append(str(CreateTable(model.__table__, if_not_exists=True).compile(dialect=postgresql.dialect())).strip() + ';')
        statements.extend(str(CreateIndex(index, if_not_exists=True).compile(dialect=postgresql.dialect())) + ';'
                          for index in sorted(model.__table__.indexes, key=lambda item: item.name))
    statements.append('''ALTER TABLE research_runtime_artifacts ALTER COLUMN expires_at DROP NOT NULL;
ALTER TABLE research_artifact_verifications ADD COLUMN IF NOT EXISTS attempt_count INTEGER NOT NULL DEFAULT 1;
ALTER TABLE research_outcomes ADD COLUMN IF NOT EXISTS review JSONB NOT NULL DEFAULT '{}';
CREATE OR REPLACE FUNCTION protect_strategy_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF ROW(NEW.id,NEW.strategy_key,NEW.strategy_type,NEW.params,NEW.version,NEW.parent_strategy_id,NEW.algorithm_revision,NEW.idempotency_key,NEW.created_at)
       IS DISTINCT FROM ROW(OLD.id,OLD.strategy_key,OLD.strategy_type,OLD.params,OLD.version,OLD.parent_strategy_id,OLD.algorithm_revision,OLD.idempotency_key,OLD.created_at) THEN
        RAISE EXCEPTION 'strategy version rules and identity are immutable';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS strategy_version_immutable ON strategies;
CREATE TRIGGER strategy_version_immutable BEFORE UPDATE ON strategies FOR EACH ROW EXECUTE FUNCTION protect_strategy_version();
CREATE OR REPLACE FUNCTION protect_runtime_artifact() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (to_jsonb(NEW) - 'status') IS DISTINCT FROM (to_jsonb(OLD) - 'status') THEN
        RAISE EXCEPTION 'runtime artifact identity and manifest are immutable';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS runtime_artifact_immutable ON research_runtime_artifacts;
CREATE TRIGGER runtime_artifact_immutable BEFORE UPDATE ON research_runtime_artifacts FOR EACH ROW EXECUTE FUNCTION protect_runtime_artifact();
CREATE OR REPLACE FUNCTION protect_approved_engineering_spec() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.approved_at IS NOT NULL AND ROW(NEW.id,NEW.topic_id,NEW.revision,NEW.spec,NEW.approval_snapshot,NEW.approved_at,NEW.base_commit)
       IS DISTINCT FROM ROW(OLD.id,OLD.topic_id,OLD.revision,OLD.spec,OLD.approval_snapshot,OLD.approved_at,OLD.base_commit) THEN
        RAISE EXCEPTION 'approved engineering specification is immutable';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS engineering_spec_immutable ON research_engineering_runs;
CREATE TRIGGER engineering_spec_immutable BEFORE UPDATE ON research_engineering_runs FOR EACH ROW EXECUTE FUNCTION protect_approved_engineering_spec();''')
    return '\n'.join(line.rstrip() for line in '\n\n'.join(statements).splitlines()) + '\n'


def preflight(connection):
    if connection.dialect.name != 'postgresql':
        raise RuntimeError('This schema upgrade requires PostgreSQL')
    inspector = inspect(connection)
    existing = set(inspector.get_table_names())
    missing = {*BASE_TABLES, 'codex_configurations'} - existing
    if missing:
        raise RuntimeError('Install the base research schema first: ' + ', '.join(sorted(missing)))
    target = dict(connection.execute(text('''SELECT current_database() AS database, current_schema() AS schema,
        inet_server_addr()::text AS address, inet_server_port() AS port''')).mappings().one())
    counts = {name: connection.scalar(text(f'SELECT count(*) FROM {name}')) for name in TABLES if name in existing}
    active = {name: connection.scalar(text(f'SELECT count(*) FROM {name} WHERE {condition}'))
              for name, condition in ACTIVE.items() if name in existing}
    workers = list(connection.scalars(text('''SELECT DISTINCT classid::bigint * 4294967296 + objid::bigint
        FROM pg_locks WHERE locktype='advisory' AND granted AND objsubid=1 AND pid<>pg_backend_pid()
        AND database=(SELECT oid FROM pg_database WHERE datname=current_database())
        AND classid::bigint * 4294967296 + objid::bigint = ANY(:keys)'''), {'keys': list(WORKER_LOCKS)}))
    current_column = any(column['name'] == 'is_current' for column in inspector.get_columns('strategies'))
    backfill = counts['strategies'] if not current_column else connection.scalar(text('SELECT count(*) FROM strategies WHERE is_current IS NULL'))
    return {'target': target, 'counts': counts, 'active_work': active, 'active_worker_locks': workers,
            'new_tables': sorted(set(TABLES) - existing), 'current_markers_to_fill': backfill,
            'algorithm_revision_backfill': 'none; unknown historical identity remains NULL', 'deletes': 0}


def require_idle(report):
    if report['active_worker_locks'] or any(report['active_work'].values()):
        raise RuntimeError('Stop worker supervisors and resolve active or uncertain work before applying the upgrade')


def backup(connection, report, destination):
    """Create a restricted custom-format dump without putting credentials in command arguments."""
    dump = shutil.which('pg_dump')
    restore = shutil.which('pg_restore')
    if not dump or not restore:
        raise RuntimeError('pg_dump and pg_restore must be installed before applying the upgrade')
    destination = Path(destination).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    url = connection.engine.url
    for field, variable in (('database', 'PGDATABASE'), ('host', 'PGHOST'), ('port', 'PGPORT'),
                            ('username', 'PGUSER'), ('password', 'PGPASSWORD')):
        value = getattr(url, field)
        if value is not None:
            env[variable] = str(value)
    command = [dump, '--format=custom', '--no-owner', '--no-acl']
    # libpq only expands connection strings supplied explicitly, not PGDATABASE.
    if url.query:
        from psycopg.conninfo import make_conninfo
        query = dict(url.query)
        if 'password' in query:
            env['PGPASSWORD'] = query.pop('password')
        command.extend(['--dbname', make_conninfo(dbname=report['target']['database'], **query)])
    quote = connection.dialect.identifier_preparer.quote_identifier
    for name in report['counts']:
        command.extend(['--table', quote(report['target']['schema']) + '.' + quote(name)])
    with os.fdopen(os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as stream:
        result = subprocess.run(command, env=env, stdout=stream, stderr=subprocess.PIPE, check=False)
    if result.returncode:
        destination.unlink()
        raise RuntimeError('pg_dump failed; schema was not changed')
    result = subprocess.run([restore, '--list', str(destination)], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=False)
    if result.returncode:
        raise RuntimeError('Backup archive validation failed; schema was not changed')
    with destination.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    manifest = {'backup': str(destination), 'sha256': digest, 'preflight': report}
    manifest_path = destination.with_suffix(destination.suffix + '.json')
    with os.fdopen(os.open(manifest_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as stream:
        json.dump(manifest, stream, indent=2)
    return manifest


def apply(connection, *, expected_database, expected_schema, backup_path):
    before = preflight(connection)
    if (before['target']['database'], before['target']['schema']) != (expected_database, expected_schema):
        raise RuntimeError('Actual database/schema does not match the explicit expected target')
    require_idle(before)
    for key in WORKER_LOCKS:
        if not connection.scalar(text('SELECT pg_try_advisory_xact_lock(:key)'), {'key': key}):
            raise RuntimeError('A worker started during preflight; stop it and retry')
    connection.execute(text("SET LOCAL lock_timeout='5s'"))
    existing = set(inspect(connection).get_table_names())
    locked = sorted((set(TABLES) | set(ACTIVE)) & existing)
    connection.execute(text('LOCK TABLE ' + ','.join(locked) + ' IN SHARE ROW EXCLUSIVE MODE'))
    before = preflight(connection)
    require_idle(before)
    saved = backup(connection, before, backup_path)
    connection.execute(text(ddl()))
    after = preflight(connection)
    if any(after['counts'][name] != count for name, count in before['counts'].items()):
        raise RuntimeError('Upgrade changed existing row counts; transaction will roll back')
    return {'backup': saved['backup'], 'sha256': saved['sha256'], 'after': after}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true')
    mode.add_argument('--sql', action='store_true')
    mode.add_argument('--apply', action='store_true')
    parser.add_argument('--expected-database')
    parser.add_argument('--expected-schema')
    parser.add_argument('--backup')
    args = parser.parse_args()
    if args.sql:
        print(ddl(), end='')
        return
    if args.apply and not all((args.expected_database, args.expected_schema, args.backup)):
        parser.error('--apply requires --expected-database, --expected-schema and a new --backup path')
    with engine.begin() as connection:
        if args.apply:
            report = apply(connection, expected_database=args.expected_database,
                           expected_schema=args.expected_schema, backup_path=args.backup)
        else:
            connection.execute(text('SET TRANSACTION READ ONLY'))
            report = preflight(connection)
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
