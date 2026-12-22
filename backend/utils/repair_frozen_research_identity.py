"""Review and correct frozen-run audit identity only; default is read-only dry-run."""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import date, timedelta
import hashlib
import json
import os
from pathlib import Path
import sys
from uuid import UUID

import numpy as np
import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'backend'))
from src.core.private_file import private_file
from backend.utils.market_data_maintenance_guard import normalize_dsn
from backend.utils.repair_delisting_sensitivity import canonical, digest
from src.research.artifact_dataset import frozen_universe_resolution
from src.research.artifact_runtime import digest as file_digest, storage_root
from src.services.prepared_dataset_service import PREPARED_INTEGER_INDEX
from src.services.support_resistance_persistence_service import materialization_cache_key, universe_hash

AUDIT_TABLES = ('support_resistance_zone_versions', 'support_resistance_regime_versions',
    'support_resistance_materialization_events', 'support_resistance_run_events')
LOCK_TABLES = tuple(sorted((*AUDIT_TABLES, 'support_resistance_materializations',
    'support_resistance_run_materializations', 'strategy_runs', 'experiment_trials')))


def snapshot_metadata(prepared, start, end):
    """Read only the frozen integer/date/symbol columns needed to describe consumed rows."""
    root = Path(prepared['artifact_dataset_path'])
    if root.is_symlink() or not root.resolve().is_relative_to(storage_root() / 'datasets'):
        raise ValueError('Snapshot is outside managed storage')
    metadata = json.loads((root / 'metadata.json').read_text())
    if (metadata['manifest'] != prepared['manifest'] or metadata['key'] != prepared['key']
            or metadata['content_sha256'] != prepared['content_sha256']
            or digest(metadata['hashes']) != prepared['content_sha256']):
        raise ValueError('Frozen metadata identity changed')
    manifest = metadata['manifest']
    first, last = map(date.fromisoformat, manifest['requested_date_range'])
    if not first <= start <= end <= last:
        raise ValueError('Run is outside its frozen requested window')
    coverage_start = start - timedelta(days=manifest['research_warmup_days'])
    approved_ids = set(manifest['instrument_ids'])
    symbols = set()
    for chunk in metadata['chunks']:
        for filename in ('integers.npy', 'sidecar.json'):
            path = root / chunk / filename
            if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()) or file_digest(path) != metadata['hashes'][chunk + '/' + filename]:
                raise ValueError('Frozen identity columns changed')
        sidecar = json.loads((root / chunk / 'sidecar.json').read_text())
        rows = np.load(root / chunk / 'integers.npy', mmap_mode='r', allow_pickle=False)
        days = rows[:, PREPARED_INTEGER_INDEX['dt_ordinal']]
        selected = (days >= coverage_start.toordinal()) & (days <= end.toordinal())
        ids = set(map(int, np.unique(rows[selected, PREPARED_INTEGER_INDEX['instrument_id']])))
        if not ids <= approved_ids:
            raise ValueError('Frozen rows contain an unapproved instrument')
        symbols.update(sidecar['symbols'][int(value)] for value in
            np.unique(rows[selected, PREPARED_INTEGER_INDEX['symbol_id']]))
    if not symbols:
        raise ValueError('No frozen rows were consumed in this run window')
    return {'universe_resolution': frozen_universe_resolution(manifest, prepared['content_sha256']),
        'universe_size': len(approved_ids), 'symbols_loaded': sorted(symbols),
        'coverage_start': coverage_start, 'coverage_end': end,
        'research_input_fingerprint': prepared['content_sha256']}


def audit_signature(cur, materialization_ids):
    values = {}
    for table in AUDIT_TABLES:
        cur.execute(sql.SQL("SELECT count(*) AS rows,md5(coalesce(string_agg(md5(to_jsonb(t)::text),'' ORDER BY id),'')) AS rowset_md5 FROM {} t WHERE materialization_id=ANY(%s)")
            .format(sql.Identifier(table)), (materialization_ids,))
        values[table] = dict(cur.fetchone())
    return values


def metadata_changes(run, trial, materialization, identity):
    """Allowlisted metadata edits; quantitative results and all rule parameters stay intact."""
    config = {**run['config_snapshot'], 'universe_resolution': identity['universe_resolution']}
    detector = {**materialization['detector_params'],
        'research_input_fingerprint': identity['research_input_fingerprint']}
    symbols_hash = universe_hash(identity['symbols_loaded'])
    key = materialization_cache_key(algorithm_version=materialization['algorithm_version'],
        detector_params=detector, price_semantics=materialization['price_semantics'],
        symbols_hash=symbols_hash, coverage_start=identity['coverage_start'], coverage_end=identity['coverage_end'])
    def metrics(value):
        result = deepcopy(value)
        result.update(universe_size=identity['universe_size'], symbols_loaded=identity['symbols_loaded'],
            support_resistance_cache_key=key)
        return result
    return {'strategy_runs': {'config_snapshot': config, 'summary_metrics': metrics(run['summary_metrics'])},
        'experiment_trials': {'metrics': metrics(trial['metrics'])},
        'support_resistance_materializations': {'detector_params': detector, 'universe_hash': symbols_hash,
            'symbols': identity['symbols_loaded'], 'coverage_start': identity['coverage_start'],
            'coverage_end': identity['coverage_end'], 'cache_key': key,
            'statistics': {**materialization['statistics'], 'symbol_count': len(identity['symbols_loaded'])}}}


def prepare(conn, plan_id, experiment_id, run_ids):
    experiment_id = UUID(str(experiment_id))
    run_ids = sorted({UUID(str(value)) for value in run_ids}, key=str)
    if not run_ids:
        raise ValueError('Explicit run IDs are required')
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute('SELECT current_database() AS database,current_schema() AS schema,inet_server_addr()::text AS address,inet_server_port() AS port')
        target = dict(cur.fetchone())
        cur.execute('SELECT e.*,s.plan_id,s.step_type,s.output_manifest,p.approved_at FROM research_experiments e JOIN research_steps s ON s.experiment_id=e.id JOIN research_plans p ON p.id=s.plan_id WHERE e.id=%s AND p.id=%s', (experiment_id, plan_id))
        experiment = cur.fetchone()
        if not experiment or not experiment['approved_at']:
            raise ValueError('Experiment does not belong to the exact approved plan')
        if experiment['step_type'] == 'holdout' and not experiment['output_manifest'].get('opened_at'):
            raise ValueError('Holdout is still sealed')
        prepared = experiment['run_manifest']['preparedDataset']
        if prepared['manifest'].get('research_scope_fingerprint') != experiment['run_manifest'].get('approved_input_fingerprint'):
            raise ValueError('Frozen scope differs from approved experiment inputs')
        blockers = []
        cur.execute("SELECT count(*) AS count FROM experiment_trials WHERE experiment_id=%s AND status='running'", (experiment_id,))
        if cur.fetchone()['count']:
            blockers.append('Experiment still has active computation; drain workers before applying')
        cur.execute('SELECT * FROM experiment_trials WHERE experiment_id=%s AND backtest_run_id=ANY(%s) ORDER BY id', (experiment_id, run_ids))
        trials = list(cur.fetchall())
        if {r['backtest_run_id'] for r in trials} != set(run_ids) or len(trials) != len(run_ids):
            raise ValueError('Every run must belong to exactly one reviewed experiment trial')
        cur.execute('SELECT * FROM strategy_runs WHERE id=ANY(%s) ORDER BY id', (run_ids,))
        runs = {r['id']: dict(r) for r in cur.fetchall()}
        if len(runs) != len(run_ids) or any(r['status'] != 'completed' for r in [*runs.values(), *trials]):
            raise ValueError('All explicitly reviewed runs and trials must be completed')
        cur.execute('SELECT * FROM support_resistance_run_materializations WHERE run_id=ANY(%s)', (run_ids,))
        links = {r['run_id']: r['materialization_id'] for r in cur.fetchall()}
        if set(links) != set(run_ids):
            raise ValueError('Every reviewed run requires one SR materialization')
        materialization_ids = sorted(set(links.values()), key=str)
        cur.execute('SELECT l.run_id,t.experiment_id,r.status FROM support_resistance_run_materializations l JOIN strategy_runs r ON r.id=l.run_id LEFT JOIN experiment_trials t ON t.backtest_run_id=r.id WHERE l.materialization_id=ANY(%s)', (materialization_ids,))
        if any(r['run_id'] not in runs or r['experiment_id'] != experiment_id or r['status'] != 'completed' for r in cur.fetchall()):
            raise ValueError('Materialization has active, foreign, or unreviewed run references')
        cur.execute("SELECT count(*) AS count FROM backtest_jobs WHERE run_id=ANY(%s) AND status IN ('queued','running')", (run_ids,))
        if cur.fetchone()['count']:
            raise ValueError('Reviewed runs still have active jobs')
        cur.execute('SELECT * FROM support_resistance_materializations WHERE id=ANY(%s) ORDER BY id', (materialization_ids,))
        materials = {r['id']: dict(r) for r in cur.fetchall()}
        if any(m['status'] != 'completed' or m['invalidated_at'] is not None for m in materials.values()):
            raise ValueError('Only completed non-invalidated materializations can be corrected')
        identities, materialization_identities, updates = {}, {}, {}
        for trial in trials:
            run = runs[trial['backtest_run_id']]
            if run['summary_metrics'].get('research_data_fingerprint') != prepared['content_sha256']:
                raise ValueError('Run did not consume the expected frozen content')
            window = (run['window_start'], run['window_end'])
            if window != (trial['window_start'], trial['window_end']):
                raise ValueError('Run and trial windows disagree')
            if window not in identities:
                identities[window] = snapshot_metadata(prepared, *window)
            identity = identities[window]
            materialization = materials[links[run['id']]]
            previous = materialization_identities.setdefault(materialization['id'], identity)
            if previous != identity:
                raise ValueError('Shared materialization refers to different input hashes or consumed windows')
            for table, fields in metadata_changes(run, trial, materialization, identity).items():
                source = {'strategy_runs': run, 'experiment_trials': trial,
                    'support_resistance_materializations': materialization}[table]
                if any(canonical(source[k]) != canonical(v) for k, v in fields.items()):
                    updates[(table, str(source['id']))] = {'table': table, 'id': str(source['id']),
                        'before': dict(source), 'fields': fields}
        for identity_id, identity in materialization_identities.items():
            start, end = identity['coverage_start'], identity['coverage_end']
            checks = {'support_resistance_zone_versions': 'effective_from < %s OR projection_end > %s OR effective_to > %s',
                'support_resistance_regime_versions': 'effective_from < %s OR effective_from > %s',
                'support_resistance_materialization_events': 'event_date < %s OR event_date > %s',
                'support_resistance_run_events': 'event_date < %s OR event_date > %s'}
            for table, condition in checks.items():
                bounds = (start, end, end) if table.endswith('zone_versions') else (start, end)
                cur.execute(sql.SQL('SELECT count(*) AS count FROM {} WHERE materialization_id=%s AND ({})')
                    .format(sql.Identifier(table), sql.SQL(condition)), (identity_id, *bounds))
                if cur.fetchone()['count']:
                    raise ValueError('Audit rows extend outside corrected coverage; metadata-only repair is unsafe')
        proposed_keys = {row['id']: row['fields']['cache_key'] for row in updates.values() if row['table'] == 'support_resistance_materializations'}
        if len(set(proposed_keys.values())) != len(proposed_keys):
            raise ValueError('Corrected materialization keys collide; merging requires separate review')
        for identity_id, key in proposed_keys.items():
            cur.execute('SELECT id FROM support_resistance_materializations WHERE cache_key=%s AND id<>%s AND invalidated_at IS NULL', (key, UUID(identity_id)))
            if cur.fetchone():
                raise ValueError('Corrected key belongs to another materialization')
        audit = audit_signature(cur, materialization_ids)
    return {'target': target, 'plan_id': plan_id, 'experiment_id': str(experiment_id),
        'run_ids': list(map(str, run_ids)), 'materialization_ids': list(map(str, materialization_ids)),
        'blockers': blockers, 'updates': sorted(updates.values(), key=lambda r: (r['table'], r['id'])),
        'audit_rows_unchanged': audit, 'identity_windows': list(identities.values()),
        'recomputations': 0, 'market_rows_changed': 0}


def apply_review(conn, review, backup):
    conn.execute("SET LOCAL lock_timeout='5s'")
    # These short locks exclude child-row writes and new links while verifying unchanged audit rows.
    conn.execute(sql.SQL('LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE').format(
        sql.SQL(',').join(map(sql.Identifier, LOCK_TABLES))))
    current = prepare(conn, review['plan_id'], review['experiment_id'], review['run_ids'])
    if current['blockers'] or canonical(current) != canonical(review):
        raise ValueError('Reviewed target changed or remains active; repeat dry-run after completion')
    descriptor = private_file(backup)
    with os.fdopen(descriptor, 'w') as output:
        output.write(canonical(current) + '\n'); output.flush(); os.fsync(output.fileno())
    for row in current['updates']:
        fields = row['fields']
        assignments = sql.SQL(',').join(sql.SQL('{}=%s').format(sql.Identifier(k)) for k in fields)
        values = [Jsonb(v) if isinstance(v, (dict, list)) else v for v in fields.values()]
        conn.execute(sql.SQL('UPDATE {} SET {} WHERE id=%s').format(sql.Identifier(row['table']), assignments),
            (*values, UUID(row['id'])))
    with conn.cursor(row_factory=dict_row) as cur:
        after = audit_signature(cur, list(map(UUID, current['materialization_ids'])))
    if after != current['audit_rows_unchanged']:
        raise ValueError('Audit rows changed; transaction will roll back')
    return {'target': current['target'], 'changed_rows': len(current['updates']),
        'backup': str(backup.resolve()), 'backup_sha256': hashlib.sha256(backup.read_bytes()).hexdigest(),
        'audit_rows_unchanged': after, 'recomputations': 0, 'market_rows_changed': 0}


def main():
    load_dotenv(ROOT / '.env')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan-id')
    parser.add_argument('--experiment-id', type=UUID)
    parser.add_argument('--run-id', type=UUID, action='append')
    parser.add_argument('--manifest', type=Path)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--expected-database', required=True)
    parser.add_argument('--backup', type=Path)
    args = parser.parse_args()
    if args.manifest:
        if args.plan_id or args.experiment_id or args.run_id:
            parser.error('Use reviewed --manifest or explicit plan/experiment/run IDs')
        review = json.loads(args.manifest.read_text())
    else:
        if not args.plan_id or not args.experiment_id or not args.run_id:
            parser.error('Exact --plan-id, --experiment-id and --run-id values are required')
        review = None
    if args.apply and (review is None or args.backup is None):
        parser.error('Apply requires a reviewed --manifest and a new private --backup path')
    database_url = os.getenv('DATABASE_URL')
    if not database_url:
        parser.error('DATABASE_URL must be configured')
    with psycopg.connect(normalize_dsn(database_url)) as conn:
        if not args.apply:
            conn.execute('SET TRANSACTION READ ONLY')
        with conn.cursor() as cur:
            cur.execute('SELECT current_database(),current_schema()')
            if cur.fetchone() != (args.expected_database, 'public'):
                raise ValueError('Database/schema differs from the exact expected target')
        if args.apply:
            result = apply_review(conn, review, args.backup)
        else:
            result = prepare(conn, review['plan_id'] if review else args.plan_id,
                review['experiment_id'] if review else args.experiment_id,
                review['run_ids'] if review else args.run_id)
        print(canonical(result))


if __name__ == '__main__':
    main()
