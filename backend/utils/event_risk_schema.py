"""Read-only event-registry schema preflight, or explicit additive --apply."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import sys
from sqlalchemy import inspect, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
from src.event_risk.models import EventRiskCoverage, EventRiskEvent, EventRiskOperation, EventRiskRevision  # noqa: E402

MODELS = (EventRiskEvent, EventRiskRevision, EventRiskCoverage, EventRiskOperation)


def ddl():
    parts = ['SET LOCAL search_path = public;']
    for model in MODELS:
        table = model.__table__
        parts.append(str(CreateTable(table, if_not_exists=True).compile(dialect=postgresql.dialect())).strip() + ';')
        parts.extend(str(CreateIndex(index, if_not_exists=True).compile(dialect=postgresql.dialect())).strip() + ';' for index in sorted(table.indexes, key=lambda item: item.name))
    parts.append("""
CREATE OR REPLACE FUNCTION public.protect_event_risk_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'event risk evidence cannot be deleted';
    END IF;
    IF (to_jsonb(NEW) - ARRAY['status','review_reason','reviewed_at','withdrawn_at','withdrawal_reason'])
       IS DISTINCT FROM
       (to_jsonb(OLD) - ARRAY['status','review_reason','reviewed_at','withdrawn_at','withdrawal_reason']) THEN
        RAISE EXCEPTION 'event risk evidence content is immutable';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS event_risk_revision_immutable ON public.event_risk_revisions;
CREATE TRIGGER event_risk_revision_immutable BEFORE UPDATE OR DELETE ON public.event_risk_revisions
    FOR EACH ROW EXECUTE FUNCTION public.protect_event_risk_evidence();
DROP TRIGGER IF EXISTS event_risk_coverage_immutable ON public.event_risk_coverage;
CREATE TRIGGER event_risk_coverage_immutable BEFORE UPDATE OR DELETE ON public.event_risk_coverage
    FOR EACH ROW EXECUTE FUNCTION public.protect_event_risk_evidence();
""")
    return '\n\n'.join(part.strip() for part in parts) + '\n'


def preflight(connection, expected_database):
    target = dict(connection.execute(text('SELECT current_database() AS database,current_schema() AS schema,inet_server_addr()::text AS address,inet_server_port() AS port')).mappings().one())
    if target['database'] != expected_database or target['schema'] != 'public':
        raise ValueError('Connected database/schema differs from the reviewed --expected-database/public target')
    inspector = inspect(connection)
    installed = set(inspector.get_table_names(schema='public'))
    if 'instruments' not in installed:
        raise ValueError('Install the instruments base table first')
    tables = [model.__tablename__ for model in MODELS]
    counts = {name: connection.scalar(text(f'SELECT count(*) FROM public.{name}')) for name in ['instruments', *tables] if name in installed}
    for model in MODELS:
        if model.__tablename__ in installed:
            actual = {column['name'] for column in inspector.get_columns(model.__tablename__, schema='public')}
            if actual != set(model.__table__.columns.keys()):
                raise ValueError(f'Unexpected existing shape: {model.__tablename__}')
    return {'target': target, 'existing_counts': counts, 'new_tables': [name for name in tables if name not in installed], 'existing_rows_changed': 0, 'market_data_rows_changed': 0, 'paper_rows_changed': 0}


def apply_upgrade(connection, expected_database):
    before = preflight(connection, expected_database)
    connection.execute(text("SET LOCAL lock_timeout = '5s'"))
    connection.execute(text('SELECT pg_advisory_xact_lock(918736420)'))
    connection.execute(text(ddl()))
    after = preflight(connection, expected_database)
    if any(after['existing_counts'][name] != count for name, count in before['existing_counts'].items()):
        raise RuntimeError('Existing row counts changed; roll back schema application')
    return {'before': before, 'after': after}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--expected-database', required=True)
    parser.add_argument('--apply', action='store_true', help='Apply reviewed additive schema; default is read-only')
    parser.add_argument('--write-sql', type=Path, help='Write reproducible SQL without connecting to a database')
    args = parser.parse_args()
    if args.write_sql:
        args.write_sql.write_text(ddl(), encoding='utf-8')
        return
    from dotenv import load_dotenv
    load_dotenv(ROOT / '.env', override=False)
    from src.core.db import engine
    with engine.begin() as connection:
        if args.apply:
            result = apply_upgrade(connection, args.expected_database)
        else:
            connection.execute(text('SET TRANSACTION READ ONLY'))
            result = preflight(connection, args.expected_database)
    print(json.dumps({'mode': 'apply' if args.apply else 'read_only_preflight', **result}, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
