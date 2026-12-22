from copy import deepcopy
from datetime import date, datetime, timezone, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import MagicMock, patch

import psycopg

from backend.utils import repair_market_identity as repair


def interval(identity, symbol, *, primary=True):
    return dict(id=identity, exchange='XNAS', mic=None, symbol=symbol, currency='USD',
        valid_from=date(2024, 1, 1), valid_to=None, is_primary=primary,
        valid_from_precision='exact', source='test', vendor_payload={})


class MarketIdentityRepairFixture:
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.target = dict(database='test', schema='public', address='127.0.0.1', port=5432)
        self.before = [dict(interval(2342, 'WRONG'), instrument_id=1),
                       dict(interval(5611, 'RIGHT', primary=False), instrument_id=1)]
        self.after = [interval(5611, 'RIGHT')]
        self.stamp = datetime(2024, 1, 2, 5, tzinfo=timezone.utc)
        self.quote = dict(symbol='RIGHT', ts_utc=self.stamp.isoformat(),
            open_u=10., high_u=12., low_u=9., close_u=11., volume=100, vwap=10.5, trades=3)
        self.raw_before = [dict(instrument_id=1, dt_ny=date(2024, 1, 2), ts_utc=self.stamp,
            open_u=1., high_u=2., low_u=.5, close_u=1.5, volume=100, vwap=1., trades=3, vendor='massive')]
        self.spec = dict(instrument_id=1, expected_identity=dict(share_class_figi='BBG000000001', cik='0000000001'),
            before_intervals=self.before, after_intervals=self.after, delete_interval_ids=[2342], raw_bars=None)

    def frozen(self, name, value):
        path = self.root / name
        content = json.dumps(value).encode()
        path.write_bytes(content)
        return dict(path=str(path), sha256=sha256(content).hexdigest())

    def raw_spec(self, quotes=None, before=None, counts=None, residual=None):
        return dict(self.frozen('quotes.json', quotes or [self.quote]),
            identity_evidence=self.frozen('identity.json', dict(unadjusted=True, share_class_figi='BBG000000001')),
            date_range=['2024-01-01', '2024-01-05'], before_sha256=repair.digest(before or self.raw_before),
            expected_counts=counts or dict(inserted=0, updated=1, unchanged=0), expected_residual_dates=residual or [])

    def manifest(self, spec=None, **counts):
        return dict(target=self.target, instruments=[spec or self.spec],
            expected_counts=dict(symbol_updated=1, symbol_inserted=0, symbol_deleted=1,
                                 raw_inserted=0, raw_updated=counts.get('updated', 0), raw_unchanged=counts.get('unchanged', 0)),
            evidence=dict(reason='Reviewed ticker reuse', references=['retained-exchange-notice.json']))

    def prepare(self, manifest, before_raw=None):
        with patch.object(repair, 'read_target', return_value=self.target), \
                patch.object(repair, '_rows', side_effect=lambda conn, query, params: [
                    dict(id=1, share_class_figi='BBG000000001', cik='0000000001')] if 'FROM instruments' in query else []), \
                patch.object(repair, 'read_intervals', return_value=self.before), \
                patch.object(repair, 'read_raw_bars', return_value=before_raw or self.raw_before):
            return repair.prepare_repair(MagicMock(), manifest)


class MarketIdentityRepairTests(MarketIdentityRepairFixture, TestCase):
    def test_exact_interval_partition_and_before_image_are_required(self):
        changes = repair.interval_changes(self.spec, self.before)
        self.assertEqual((len(changes['updated']), changes['deleted']), (1, [2342]))
        invalid = deepcopy(self.spec)
        invalid['delete_interval_ids'] = []
        with self.assertRaisesRegex(ValueError, 'partition'):
            repair.interval_changes(invalid, self.before)
        drifted = deepcopy(self.before)
        drifted[0]['vendor_payload']['changed'] = True
        with self.assertRaisesRegex(ValueError, 'before image'):
            repair.interval_changes(self.spec, drifted)

    def test_frozen_quotes_validate_hash_ohlcv_and_primary_date_identity(self):
        intervals = repair.interval_changes(self.spec, self.before)['after']
        for change in (dict(symbol='WRONG'), dict(high_u=5), dict(volume=-1),
                       dict(ts_utc='2024-01-02T05:00:00'), dict(open_u=True)):
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    repair.quote_rows(self.raw_spec([dict(self.quote, **change)]), 1, intervals)
        raw = self.raw_spec()
        Path(raw['path']).write_text('[]')
        with self.assertRaisesRegex(ValueError, 'hash changed'):
            repair.quote_rows(raw, 1, intervals)

    def test_same_timestamp_in_different_offsets_is_unchanged(self):
        before = [dict(self.raw_before[0], **{key: value for key, value in self.quote.items()
                                           if key not in {'symbol', 'ts_utc'}})]
        before[0]['ts_utc'] = self.stamp.astimezone(timezone(timedelta(hours=-8)))
        spec = dict(self.spec, raw_bars=self.raw_spec(before=before, counts=dict(inserted=0, updated=0, unchanged=1)))
        result = self.prepare(self.manifest(spec, unchanged=1), before)
        self.assertEqual(result['counts']['raw_updated'], 0)
        self.assertEqual(result['repairs'][0]['staged'], [])

    def test_partial_replacement_reports_blocked_and_cannot_apply(self):
        before = [*self.raw_before, dict(self.raw_before[0], dt_ny=date(2024, 1, 3),
                                        ts_utc=datetime(2024, 1, 3, 5, tzinfo=timezone.utc))]
        spec = dict(self.spec, raw_bars=self.raw_spec(before=before, residual=['2024-01-03']))
        manifest = self.manifest(spec, updated=1)
        result = self.prepare(manifest, before)
        self.assertEqual(repair.public_report(result)['status'], 'BLOCKED')
        self.assertEqual(result['repairs'][0]['residual_dates'], [date(2024, 1, 3)])
        connection = MagicMock()
        backup = self.root / 'must-not-exist.json'
        with patch.object(repair, 'require_market_data_maintenance_owner'), \
                patch.object(repair, 'prepare_repair', return_value=result):
            with self.assertRaisesRegex(ValueError, 'unreplaced stored dates'):
                repair.apply_repair(connection, manifest, backup, expected_database='test')
        self.assertFalse(backup.exists())
        self.assertEqual(connection.execute.call_args_list[0].args, ("SET LOCAL lock_timeout='5s'",))
        self.assertEqual(connection.execute.call_count, 1)

    def test_apply_requires_maintenance_owner_before_any_sql(self):
        conn = MagicMock()
        with patch.object(repair, 'require_market_data_maintenance_owner', side_effect=SystemExit('owner required')):
            with self.assertRaises(SystemExit):
                repair.apply_repair(conn, self.manifest(), self.root / 'before.json', expected_database='test')
        conn.execute.assert_not_called()

    def test_target_raw_before_image_and_expected_counts_fail_closed(self):
        manifest = self.manifest()
        manifest['target'] = dict(self.target, database='wrong')
        with self.assertRaisesRegex(ValueError, 'target differs'):
            self.prepare(manifest)
        spec = dict(self.spec, raw_bars=self.raw_spec())
        spec['raw_bars']['before_sha256'] = 'wrong'
        with self.assertRaisesRegex(ValueError, 'before image'):
            self.prepare(self.manifest(spec, updated=1))
        manifest = self.manifest()
        manifest['expected_counts']['symbol_deleted'] = 0
        with self.assertRaisesRegex(ValueError, 'counts differ'):
            self.prepare(manifest)


@skipUnless(os.getenv('MARKET_IDENTITY_TEST_DATABASE_URL'), 'requires temporary-table PostgreSQL test URL')
class MarketIdentityRepairPostgresTests(MarketIdentityRepairFixture, TestCase):
    def test_transactional_apply_preserves_raw_sources_and_invalidates_adjustments(self):
        conn = psycopg.connect(repair.normalize_dsn(os.environ['MARKET_IDENTITY_TEST_DATABASE_URL']))
        self.addCleanup(conn.close)
        conn.execute('CREATE TEMP TABLE instruments (id bigint PRIMARY KEY, share_class_figi text, cik text)')
        conn.execute("INSERT INTO instruments VALUES (1,'BBG000000001','0000000001')")
        for table in ('symbol_history', 'eod_bars', 'corporate_actions', 'daily_features'):
            conn.execute(f'CREATE TEMP TABLE {table} (LIKE public.{table} INCLUDING ALL)')
        for row in self.before:
            conn.execute('INSERT INTO symbol_history(id,instrument_id,exchange,symbol,valid_from,is_primary,source) '
                         'OVERRIDING SYSTEM VALUE VALUES (%s,1,%s,%s,%s,%s,%s)',
                         (row['id'], row['exchange'], row['symbol'], row['valid_from'], row['is_primary'], row['source']))
        conn.execute('INSERT INTO eod_bars(instrument_id,ts_utc,open_u,high_u,low_u,close_u,volume,vwap,trades,vendor,fwd_factor,close_fa) '
                     'VALUES (1,%s,1,2,.5,1.5,100,1,3,\'massive\',2,3)', (self.stamp,))
        self.target = repair.read_target(conn)
        self.before = repair.read_intervals(conn, 1)
        self.raw_before = repair.read_raw_bars(conn, 1, date(2024, 1, 1), date(2024, 1, 5))
        self.spec['before_intervals'] = self.before
        spec = dict(self.spec, raw_bars=self.raw_spec())
        manifest = self.manifest(spec, updated=1)
        before_sources = {table: conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
                          for table in ('corporate_actions', 'daily_features')}
        backup = self.root / 'before.json'
        with patch.object(repair, 'require_market_data_maintenance_owner'):
            result = repair.apply_repair(conn, manifest, backup, expected_database=self.target['database'])
        self.assertEqual((result['counts']['symbol_deleted'], result['counts']['raw_updated']), (1, 1))
        if os.name == "nt":
            # Windows reports synthetic POSIX modes. Check actual allowed principals.
            import win32api
            import win32security as security
            token = security.OpenProcessToken(win32api.GetCurrentProcess(), security.TOKEN_QUERY)
            owner = security.GetTokenInformation(token, security.TokenUser)[0]
            descriptor = security.GetFileSecurity(
                str(backup), security.DACL_SECURITY_INFORMATION | security.OWNER_SECURITY_INFORMATION)
            self.assertEqual(descriptor.GetSecurityDescriptorOwner(), owner)
            acl = descriptor.GetSecurityDescriptorDacl()
            readers = {security.ConvertSidToStringSid(sid) for (kind, flags), access, sid in
                       (acl.GetAce(i) for i in range(acl.GetAceCount()))
                       if kind == security.ACCESS_ALLOWED_ACE_TYPE and access & 1}
            user = security.ConvertSidToStringSid(owner)
            # OWNER RIGHTS refers to the verified file owner.
            self.assertTrue(readers & {user, "S-1-3-4"})
            self.assertLessEqual(readers, {user, "S-1-3-4", "S-1-5-18", "S-1-5-32-544"})
        else:
            self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        self.assertEqual(conn.execute('SELECT id,symbol,is_primary FROM symbol_history').fetchall(), [(5611, 'RIGHT', True)])
        self.assertEqual(conn.execute('SELECT close_u,close_fa,fwd_factor FROM eod_bars').fetchone(), (11, None, None))
        self.assertEqual({table: conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
                          for table in before_sources}, before_sources)
        # The helper must not commit the caller's transaction.
        conn.rollback()
        self.assertIsNone(conn.execute("SELECT to_regclass('pg_temp.symbol_history')").fetchone()[0])
