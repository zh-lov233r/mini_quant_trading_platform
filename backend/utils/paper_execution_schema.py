"""Non-destructive Paper schema upgrade; default mode only reports target/counts."""
import argparse
import json
from pathlib import Path

from sqlalchemy import text
from src.core.db import engine
from backend.utils.research_dual_path_schema import backup

TABLES = ('paper_trading_accounts', 'strategy_portfolios', 'strategy_allocations',
          'strategies', 'signals', 'transactions', 'strategy_runs', 'portfolio_snapshots')


def preflight(connection):
    target = dict(connection.execute(text('SELECT current_database() AS database, current_schema() AS schema')).mappings().one())
    return {'target': target, 'counts': {t: connection.scalar(text(f'SELECT count(*) FROM {t}')) for t in TABLES},
            'active_paper_runs': connection.scalar(text("SELECT count(*) FROM strategy_runs WHERE mode='paper' AND status IN ('queued','running')")),
            'deletes': 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--expected-database')
    parser.add_argument('--backup', type=Path)
    args = parser.parse_args()
    with engine.begin() as connection:
        if not args.apply:
            connection.execute(text('SET TRANSACTION READ ONLY'))
            print(json.dumps(preflight(connection))); return
        if not args.backup or not args.expected_database:
            parser.error('--apply requires --expected-database and --backup')
        connection.execute(text("SET LOCAL lock_timeout='5s'"))
        connection.execute(text('LOCK TABLE ' + ','.join(TABLES) + ' IN SHARE ROW EXCLUSIVE MODE'))
        report = preflight(connection)
        if report['target'] != {'database': args.expected_database, 'schema': 'public'} or report['active_paper_runs']:
            raise RuntimeError('Database mismatch or active Paper runs')
        saved = backup(connection, report, args.backup)
        connection.execute(text(Path(__file__).with_name('create_zzzzzzzz_paper_execution.sql').read_text()))
        after = preflight(connection)
        if after['counts'] != report['counts']:
            raise RuntimeError('Unexpected row-count change')
    print(json.dumps({'backup': saved['backup'], 'sha256': saved['sha256'], 'after': after}))


if __name__ == '__main__':
    main()
