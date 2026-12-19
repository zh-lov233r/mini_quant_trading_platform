"""Review exact symbol-history replacements and replay frozen unadjusted quotes."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'backend'))
from backend.utils.backfill_missing_eod_from_massive import (
    COPY_STAGE_SQL, STAGE_TABLE_SQL, GroupedDailyBar, _build_stage_rows,
)
from backend.utils.market_data_maintenance_guard import normalize_dsn, require_market_data_maintenance_owner
from backend.utils.resolve_corporate_actions import target as read_target
from src.services.corporate_action_service import canonical_json

NEW_YORK = ZoneInfo('America/New_York')
INTERVAL_FIELDS = ('exchange', 'mic', 'symbol', 'currency', 'valid_from', 'valid_to',
                   'is_primary', 'valid_from_precision', 'source', 'vendor_payload')
RAW_FIELDS = ('ts_utc', 'open_u', 'high_u', 'low_u', 'close_u', 'volume', 'vwap', 'trades', 'vendor')
ADJUSTED_FIELDS = ('fwd_factor', 'bwd_factor', 'open_fa', 'high_fa', 'low_fa', 'close_fa',
                   'open_ba', 'high_ba', 'low_ba', 'close_ba')
COUNT_FIELDS = ('symbol_updated', 'symbol_inserted', 'symbol_deleted',
                'raw_inserted', 'raw_updated', 'raw_unchanged')


def digest(value):
    return sha256(canonical_json(value).encode()).hexdigest()


def _rows(conn, query, params=()):
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(query, params)
        return cur.fetchall()


def read_intervals(conn, instrument_id, *, lock=False):
    return _rows(conn, 'SELECT * FROM symbol_history WHERE instrument_id=%s ORDER BY id'
                 + (' FOR UPDATE' if lock else ''), (instrument_id,))


def read_raw_bars(conn, instrument_id, start, end, *, lock=False):
    return _rows(conn, 'SELECT * FROM eod_bars WHERE instrument_id=%s AND dt_ny BETWEEN %s AND %s ORDER BY dt_ny'
                 + (' FOR UPDATE' if lock else ''), (instrument_id, start, end))


def _day(value):
    return date.fromisoformat(value) if isinstance(value, str) else value


def _overlap(left, right):
    return (left['valid_to'] is None or right['valid_from'] <= left['valid_to']) and (
        right['valid_to'] is None or left['valid_from'] <= right['valid_to'])


def interval_changes(spec, before):
    """Only explicit replacement rows can change; an omitted row is never deleted."""
    if canonical_json(before) != canonical_json(spec['before_intervals']):
        raise ValueError('Symbol-history before image changed')
    before_by_id = {row['id']: row for row in before}
    after = []
    existing_ids = []
    for item in spec['after_intervals']:
        if set(item) != {'id', *INTERVAL_FIELDS}:
            raise ValueError('After intervals require the exact editable fields and id')
        row = dict(item)
        identity = row['id']
        if identity is not None:
            if type(identity) is not int or identity not in before_by_id or identity in existing_ids:
                raise ValueError('After interval id is missing, foreign, or repeated')
            existing_ids.append(identity)
        for field in ('valid_from', 'valid_to'):
            row[field] = _day(row[field]) if row[field] is not None else None
        if (row['valid_from'] is None or row['valid_to'] is not None and row['valid_to'] < row['valid_from']
                or type(row['is_primary']) is not bool or row['currency'] != 'USD'
                or not isinstance(row['symbol'], str) or not row['symbol'] or row['symbol'] != row['symbol'].upper()
                or not isinstance(row['exchange'], str) or not row['exchange']
                or row['valid_from_precision'] not in {'exact', 'inferred', 'unknown'}
                or not isinstance(row['source'], str) or not row['source']
                or not isinstance(row['vendor_payload'], dict)):
            raise ValueError('Invalid reviewed symbol interval')
        after.append(row)
    deleted = spec['delete_interval_ids']
    if (not isinstance(deleted, list) or any(type(value) is not int for value in deleted)
            or len(set(deleted)) != len(deleted) or set(deleted) & set(existing_ids)
            or set(existing_ids) | set(deleted) != set(before_by_id)):
        raise ValueError('Retained and explicitly deleted ids must partition the complete before image')
    for index, left in enumerate(after):
        for right in after[index + 1:]:
            if _overlap(left, right) and (left['is_primary'] and right['is_primary'] or (
                    left['exchange'], left['symbol']) == (right['exchange'], right['symbol'])):
                raise ValueError('Reviewed symbol intervals overlap')
    changed = [row for row in after if row['id'] is not None and any(
        canonical_json(row[field]) != canonical_json(before_by_id[row['id']][field]) for field in INTERVAL_FIELDS)]
    inserted = [row for row in after if row['id'] is None]
    return dict(after=after, updated=changed, inserted=inserted, deleted=deleted)


def _frozen_file(spec):
    path = Path(spec['path'])
    if not path.is_absolute():
        raise ValueError('Frozen input paths must be absolute')
    content = path.read_bytes()
    if sha256(content).hexdigest() != spec['sha256']:
        raise ValueError('Frozen input file hash changed')
    return content


def quote_rows(raw, instrument_id, intervals):
    _frozen_file(raw['identity_evidence'])
    quotes = json.loads(_frozen_file(raw))
    if not isinstance(quotes, list) or not quotes:
        raise ValueError('Frozen quote file must contain a nonempty array')
    start, end = map(_day, raw['date_range'])
    if start > end:
        raise ValueError('Raw repair date range is reversed')
    staged, seen = [], set()
    for quote in quotes:
        symbol = quote['symbol']
        stamp = datetime.fromisoformat(quote['ts_utc'])
        if stamp.utcoffset() is None:
            raise ValueError('Quote timestamps must include their UTC offset')
        stamp = stamp.astimezone(timezone.utc)
        day = stamp.astimezone(NEW_YORK).date()
        matches = [row for row in intervals if row['is_primary'] and row['valid_from'] <= day
                   and (row['valid_to'] is None or day <= row['valid_to'])]
        if (not start <= day <= end or day in seen or len(matches) != 1 or matches[0]['symbol'] != symbol
                or not isinstance(symbol, str) or symbol != symbol.upper()):
            raise ValueError('Quote date/ticker is duplicated or outside the reviewed primary identity interval')
        seen.add(day)
        for field in ('volume', 'trades'):
            value = quote[field]
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError('Quote volume/trades must be nonnegative integers')
        price_fields = ('open_u', 'high_u', 'low_u', 'close_u')
        if any(type(quote[name]) not in (int, float) for name in price_fields):
            raise ValueError('Quote OHLC must contain numbers')
        prices = {name: float(quote[name]) for name in price_fields}
        vwap = quote['vwap']
        if vwap is not None and (type(vwap) not in (int, float) or not math.isfinite(vwap) or vwap <= 0):
            raise ValueError('Quote VWAP must be finite and positive or null')
        bar = GroupedDailyBar(symbol, stamp, **prices, volume=quote['volume'],
                              vwap=None if vwap is None else float(vwap), trades=quote['trades'])
        rows, _, _ = _build_stage_rows([(symbol, instrument_id)], {symbol: bar})
        staged.extend(rows)
    return sorted(staged, key=lambda row: row[1]), start, end


def prepare_repair(conn, manifest, *, lock=False):
    target = read_target(conn)
    if target != manifest['target'] or target['schema'] != 'public':
        raise ValueError('Manifest target differs from the current database/schema/server')
    evidence = manifest['evidence']
    if (not isinstance(evidence.get('reason'), str) or not evidence['reason'].strip()
            or not isinstance(evidence.get('references'), list) or not evidence['references']
            or any(not isinstance(value, str) or not value.strip() for value in evidence['references'])):
        raise ValueError('Repair evidence requires a reason and retained references')
    specs = manifest['instruments']
    ids = [item['instrument_id'] for item in specs]
    if not ids or any(type(value) is not int or value <= 0 for value in ids) or len(set(ids)) != len(ids):
        raise ValueError('Repair requires distinct positive instrument ids')
    identities = _rows(conn, 'SELECT id, share_class_figi, cik FROM instruments WHERE id=ANY(%s) ORDER BY id'
                       + (' FOR UPDATE' if lock else ''), (sorted(ids),))
    identities = {row['id']: row for row in identities}
    counts = dict.fromkeys(COUNT_FIELDS, 0)
    repairs, blockers = [], []
    for spec in specs:
        identity = spec['instrument_id']
        current = identities.get(identity)
        expected = spec['expected_identity']
        if (set(expected) != {'share_class_figi', 'cik'} or current is None
                or any(current[key] != value for key, value in expected.items())
                or not expected['share_class_figi'] or not expected['cik']):
            raise ValueError('Stable security FIGI/CIK differs from the reviewed identity')
        before = read_intervals(conn, identity, lock=lock)
        changes = interval_changes(spec, before)
        for row in changes['after']:
            conflicts = _rows(conn, "SELECT id FROM symbol_history WHERE instrument_id<>%s AND exchange=%s AND symbol=%s "
                "AND daterange(valid_from,COALESCE(valid_to,'infinity'::date),'[]') "
                "&& daterange(%s,COALESCE(%s::date,'infinity'::date),'[]')",
                (identity, row['exchange'], row['symbol'], row['valid_from'], row['valid_to']))
            if conflicts:
                raise ValueError('Reviewed alias conflicts with another stable instrument')
        for key in ('updated', 'inserted', 'deleted'):
            counts['symbol_' + key] += len(changes[key])
        repair = dict(instrument_id=identity, before_intervals=before, changes=changes,
                      raw_before=[], staged=[], residual_dates=[])
        raw = spec.get('raw_bars')
        if raw is not None:
            staged, start, end = quote_rows(raw, identity, changes['after'])
            before_raw = read_raw_bars(conn, identity, start, end, lock=lock)
            if digest(before_raw) != raw['before_sha256']:
                raise ValueError('Raw-price before image changed')
            by_date = {row['dt_ny']: row for row in before_raw}
            quote_dates = {row[1].astimezone(NEW_YORK).date() for row in staged}
            residual = sorted(set(by_date) - quote_dates)
            if residual != list(map(_day, raw['expected_residual_dates'])):
                raise ValueError('Residual old-price dates differ from the reviewed list; no rows were deleted')
            if residual:
                blockers.append(f'Instrument {identity}: {len(residual)} stored dates have no frozen replacement quotes')
            raw_counts = dict(inserted=0, updated=0, unchanged=0)
            changed_rows = []
            for row in staged:
                old = by_date.get(row[1].astimezone(NEW_YORK).date())
                values = dict(zip(RAW_FIELDS, (*row[1:], 'massive')))
                status = 'inserted' if old is None else ('unchanged' if all(
                    old[key] == value for key, value in values.items()) else 'updated')
                raw_counts[status] += 1
                if status != 'unchanged':
                    changed_rows.append(row)
            if raw_counts != raw['expected_counts']:
                raise ValueError(f'Raw repair counts differ from review: {raw_counts}')
            for key, value in raw_counts.items():
                counts['raw_' + key] += value
            repair.update(raw_before=before_raw, staged=changed_rows, residual_dates=residual)
        repairs.append(repair)
    if counts['symbol_deleted'] > 1:
        raise ValueError('A repair may explicitly remove at most one erroneous symbol-history alias')
    expected_counts = manifest['expected_counts']
    if (set(expected_counts) != set(COUNT_FIELDS)
            or any(type(value) is not int or value < 0 for value in expected_counts.values())
            or counts != expected_counts):
        raise ValueError(f'Repair counts differ from review: {counts}')
    return dict(target=target, counts=counts, repairs=repairs, blockers=blockers)


def apply_repair(conn, manifest, backup, *, expected_database):
    """Apply in the caller's transaction; readiness remains blocked until rebuild/quality checks."""
    require_market_data_maintenance_owner(conn.info.dsn)
    if manifest['target']['database'] != expected_database:
        raise ValueError('Expected database differs from manifest target')
    conn.execute("SET LOCAL lock_timeout='5s'")
    review = prepare_repair(conn, manifest, lock=True)
    if review['blockers']:
        raise ValueError('Repair is blocked by unreplaced stored dates; no backup or mutations were performed')
    descriptor = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'w') as output:
        output.write(canonical_json(dict(manifest=manifest, before=review)) + '\n')
        output.flush()
        os.fsync(output.fileno())
    for repair in review['repairs']:
        changes = repair['changes']
        for identity in changes['deleted']:
            result = conn.execute('DELETE FROM symbol_history WHERE id=%s AND instrument_id=%s',
                                  (identity, repair['instrument_id']))
            if result.rowcount != 1:
                raise ValueError('Reviewed alias deletion count changed')
        # Drop primary flags before replacing their bounds; the final set was checked as a whole.
        for row in changes['updated']:
            conn.execute('UPDATE symbol_history SET is_primary=FALSE WHERE id=%s', (row['id'],))
        for row in changes['updated']:
            assignments = sql.SQL(',').join(sql.SQL('{}=%s').format(sql.Identifier(key)) for key in INTERVAL_FIELDS)
            values = [Jsonb(row[key]) if key == 'vendor_payload' else row[key] for key in INTERVAL_FIELDS]
            result = conn.execute(sql.SQL('UPDATE symbol_history SET {}, asof=now() WHERE id=%s').format(assignments),
                                  (*values, row['id']))
            if result.rowcount != 1:
                raise ValueError('Reviewed interval update count changed')
        for row in changes['inserted']:
            fields = ('instrument_id', *INTERVAL_FIELDS)
            values = [repair['instrument_id'], *[Jsonb(row[key]) if key == 'vendor_payload' else row[key] for key in INTERVAL_FIELDS]]
            result = conn.execute(sql.SQL('INSERT INTO symbol_history ({}) VALUES ({}) RETURNING id').format(
                sql.SQL(',').join(map(sql.Identifier, fields)), sql.SQL(',').join(sql.Placeholder() for _ in fields)), values)
            row['id'] = result.fetchone()[0]
        after = read_intervals(conn, repair['instrument_id'])
        project = lambda rows: sorted([{key: row[key] for key in ('id', *INTERVAL_FIELDS)} for row in rows], key=lambda row: row['id'])
        if canonical_json(project(after)) != canonical_json(project(changes['after'])):
            raise ValueError('Applied symbol intervals differ from the reviewed complete replacement')
    staged = [row for repair in review['repairs'] for row in repair['staged']]
    if staged:
        with conn.cursor() as cur:
            cur.execute(STAGE_TABLE_SQL)
            with cur.copy(COPY_STAGE_SQL) as copy:
                for row in staged:
                    copy.write_row(row)
            columns = ('instrument_id', *RAW_FIELDS)
            updates = sql.SQL(',').join(sql.SQL('{}=EXCLUDED.{}').format(sql.Identifier(key), sql.Identifier(key)) for key in RAW_FIELDS)
            clear = sql.SQL(',').join(sql.SQL('{}=NULL').format(sql.Identifier(key)) for key in ADJUSTED_FIELDS)
            cur.execute(sql.SQL('INSERT INTO eod_bars ({}) SELECT instrument_id,ts_utc,open_u,high_u,low_u,close_u,volume,vwap,trades,\'massive\' '
                'FROM massive_missing_day_stage ON CONFLICT (instrument_id,dt_ny) DO UPDATE SET {},{},asof=now() RETURNING instrument_id').format(
                    sql.SQL(',').join(map(sql.Identifier, columns)), updates, clear))
            if len(cur.fetchall()) != len(staged):
                raise ValueError('Applied raw-price count differs from reviewed staging count')
    return public_report(review)


def public_report(review):
    return dict(target=review['target'], counts=review['counts'],
        status='BLOCKED' if review['blockers'] else 'READY_FOR_REVIEW', blockers=review['blockers'],
        residual_old_dates=[dict(instrument_id=item['instrument_id'], dates=item['residual_dates']) for item in review['repairs']],
        requires_adjustment_and_feature_rebuild=True, readiness_changed=False,
        corporate_action_rows_changed=0, eod_rows_deleted=0)


def main():
    load_dotenv(ROOT / '.env')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database-url', default=os.getenv('DATABASE_URL') or os.getenv('SQLALCHEMY_DATABASE_URL'))
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--expected-database')
    parser.add_argument('--backup', type=Path)
    args = parser.parse_args()
    if not args.database_url or args.apply and (not args.expected_database or not args.backup):
        parser.error('Database URL is required; apply also requires --expected-database and a new --backup')
    manifest = json.loads(args.manifest.read_text())
    with psycopg.connect(normalize_dsn(args.database_url)) as conn:
        if args.apply:
            result = apply_repair(conn, manifest, args.backup, expected_database=args.expected_database)
        else:
            conn.execute('SET TRANSACTION READ ONLY')
            result = public_report(prepare_repair(conn, manifest))
    print(canonical_json(dict(result, applied=args.apply)))


if __name__ == '__main__':
    main()
