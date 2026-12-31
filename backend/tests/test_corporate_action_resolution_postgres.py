"""Resolution CLI transactions against connection-local PostgreSQL tables only."""
import copy
from datetime import date
import os
from backend.tests.private_file_checks import assert_private_file
from pathlib import Path
import tempfile
import unittest

import psycopg
from psycopg.types.json import Jsonb

from backend.tests.test_corporate_action_resolution import source, review, prelisting_case, ticker_reuse_case
from backend.utils.resolve_corporate_actions import apply_manifest, prepare_manifest, target
from backend.utils.market_data_maintenance_guard import normalize_dsn
from src.services.corporate_action_service import (SOURCE_FIELDS, CorporateActionResolutionError,
    inspect_corporate_actions, inspect_forward_adjusted_actions, load_effective_actions, load_applicability_context)


@unittest.skipUnless(os.getenv("CORPORATE_ACTION_TEST_DATABASE_URL"),
                     "requires CORPORATE_ACTION_TEST_DATABASE_URL; uses temporary tables only")
class CorporateActionResolutionPostgresTests(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(normalize_dsn(os.environ["CORPORATE_ACTION_TEST_DATABASE_URL"]))
        self.addCleanup(self.conn.close)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for table in ("corporate_actions", "corporate_action_resolutions"):
            self.conn.execute(f"CREATE TEMP TABLE {table} (LIKE public.{table} INCLUDING ALL)")
        self.sources = [source(1), source(2)]
        for item in self.sources:
            values = [Jsonb(item.get(name)) if name == "vendor_payload" else item.get(name)
                      for name in SOURCE_FIELDS]
            self.conn.execute("INSERT INTO corporate_actions (" + ",".join(SOURCE_FIELDS) + ") OVERRIDING SYSTEM VALUE VALUES ("
                              + ",".join(["%s"] * len(values)) + ")", values)
        self.manifest = dict(target=target(self.conn), resolutions=[review(self.sources)])

    def test_prelisting_manifest_and_all_loaders_revalidate_connection_local_security_domain(self):
        # These temporary identities and prices shadow public tables on this connection.
        self.conn.execute('CREATE TEMP TABLE instruments (id bigint PRIMARY KEY, share_class_figi text, '
                          'cik text, share_class text, listed_at date, exchange text, ticker_canonical text)')
        self.conn.execute('CREATE TEMP TABLE eod_bars (instrument_id bigint, dt_ny date)')
        self.conn.execute("INSERT INTO instruments VALUES (2725,'BBG00V4VSCS1','0001595527',NULL,'2020-05-28','XNYS','NYC')")
        self.conn.execute("INSERT INTO eod_bars VALUES (2725,'2020-08-18')")
        sources, approved, _ = prelisting_case()
        self.conn.execute('DELETE FROM corporate_actions')
        for item in sources:
            values = [Jsonb(item.get(name)) if name == 'vendor_payload' else item.get(name) for name in SOURCE_FIELDS]
            self.conn.execute('INSERT INTO corporate_actions (' + ','.join(SOURCE_FIELDS)
                + ') OVERRIDING SYSTEM VALUE VALUES (' + ','.join(['%s'] * len(values)) + ')', values)
        manifest = dict(target=target(self.conn), resolutions=[approved])
        self.assertEqual(len(prepare_manifest(self.conn, manifest)), 1)
        result = apply_manifest(self.conn, manifest, Path(self.temp.name) / 'prelisting.json')
        self.assertEqual((result['inserted'], result['raw_rows_changed']), (1, 0))
        report = inspect_corporate_actions(self.conn, instrument_ids=[2725])
        self.assertEqual(report['issues'], [])
        self.assertEqual(len(report['unsupported_legacy']), 1)
        self.assertEqual(load_effective_actions(self.conn, [2725], date(2020, 8, 18), date(2020, 8, 19)), [])
        self.assertEqual(load_effective_actions(
            self.conn, [2725], date(2018, 1, 1), date(2020, 8, 19), flat_start=True), [])
        self.assertEqual(inspect_forward_adjusted_actions(self.conn, [2725], position_instrument_ids=[2725],
            position_start=date(2018, 1, 1), position_end=date(2020, 8, 19), flat_start=True)['issues'], [])
        with self.assertRaises(CorporateActionResolutionError):
            load_effective_actions(self.conn, [2725], date(2018, 1, 1), date(2020, 8, 19))
        for start, end in ((None, None), (date(2020, 8, 1), date(2020, 8, 10))):
            with self.assertRaises(CorporateActionResolutionError):
                load_effective_actions(self.conn, [2725], start, end)
        missing_scope = inspect_forward_adjusted_actions(self.conn, [2725], position_instrument_ids=[2725],
            position_start=None, position_end=None)
        self.assertEqual(missing_scope['issues'][0]['error_code'], 'corporate_action_invalid_resolution')
        self.conn.execute("UPDATE instruments SET share_class_figi='BBG000000001' WHERE id=2725")
        with self.assertRaisesRegex(ValueError, 'security identity'):
            prepare_manifest(self.conn, manifest)
        self.conn.execute("UPDATE instruments SET share_class_figi='BBG00V4VSCS1' WHERE id=2725")
        self.conn.execute("INSERT INTO eod_bars VALUES (2725,'2020-08-04')")
        for loader in (lambda: inspect_corporate_actions(self.conn, instrument_ids=[2725]),
                       lambda: inspect_forward_adjusted_actions(self.conn, [2725], position_instrument_ids=(),
                           position_start=None, position_end=None)):
            self.assertEqual(loader()['issues'][0]['error_code'], 'corporate_action_invalid_resolution')
        rejected_backup = Path(self.temp.name) / 'invalidated.json'
        with self.assertRaisesRegex(ValueError, 'prelisting prices'):
            apply_manifest(self.conn, manifest, rejected_backup)
        self.assertFalse(rejected_backup.exists())
        self.assertEqual(self.conn.execute('SELECT count(*) FROM corporate_action_resolutions').fetchone()[0], 1)

    def test_ticker_reuse_manifest_blocks_wrong_primary_and_revalidates_all_shared_loaders(self):
        self.conn.execute('CREATE TEMP TABLE instruments (id bigint PRIMARY KEY, share_class_figi text, '
                          'cik text, share_class text, listed_at date, exchange text, ticker_canonical text)')
        self.conn.execute('CREATE TEMP TABLE eod_bars (instrument_id bigint, dt_ny date)')
        self.conn.execute('CREATE TEMP TABLE symbol_history (instrument_id bigint,exchange text,symbol text,'
                          'currency text,valid_from date,valid_to date,is_primary boolean)')
        self.conn.execute("INSERT INTO instruments VALUES (2342,'BBG001V190V6','0001518715',NULL,'2025-09-02','XNAS','MCHB')")
        self.conn.execute("INSERT INTO eod_bars VALUES (2342,'2016-03-18')")
        sources, approved, _ = ticker_reuse_case()
        self.conn.execute('DELETE FROM corporate_actions')
        item = sources[0]
        values = [Jsonb(item.get(name)) if name == 'vendor_payload' else item.get(name) for name in SOURCE_FIELDS]
        self.conn.execute('INSERT INTO corporate_actions (' + ','.join(SOURCE_FIELDS)
            + ') OVERRIDING SYSTEM VALUE VALUES (' + ','.join(['%s'] * len(values)) + ')', values)
        self.conn.execute("INSERT INTO symbol_history VALUES (2342,'XNAS','MCHB','USD','1900-01-01','2025-09-01',TRUE),"
                          "(2342,'XNAS','MCHB','USD','2025-09-02',NULL,TRUE)")
        manifest = dict(target=target(self.conn), resolutions=[approved])
        with self.assertRaisesRegex(ValueError, 'primary predecessor/successor'):
            prepare_manifest(self.conn, manifest)
        self.conn.execute("UPDATE symbol_history SET symbol='HMST' WHERE valid_to='2025-09-01'")
        self.assertEqual(load_applicability_context(self.conn, [approved])[2342]['symbol_history_fingerprint'],
                         approved['evidence']['applicability']['symbol_history_fingerprint'])
        self.assertEqual(len(prepare_manifest(self.conn, manifest)), 1)
        before = self.conn.execute('SELECT id,cash_amount,vendor_payload FROM corporate_actions').fetchall()
        apply_manifest(self.conn, manifest, Path(self.temp.name) / 'reuse.json')
        for loader in (lambda: inspect_corporate_actions(self.conn, instrument_ids=[2342]),
                       lambda: inspect_forward_adjusted_actions(self.conn, [2342], position_instrument_ids=[2342],
                           position_start=date(2020, 1, 1), position_end=date(2025, 10, 1))):
            result = loader()
            self.assertEqual(result['issues'], [])
            self.assertEqual(result['actions'], [])
            self.assertEqual(result['reviewed_out_of_scope'][0]['reason'], 'ticker_reuse_wrong_security')
        self.assertEqual(load_effective_actions(self.conn, [2342], date(2020, 1, 1), date(2022, 1, 1)), [])
        with self.assertRaises(CorporateActionResolutionError):
            load_effective_actions(self.conn, [2342])
        self.conn.execute("UPDATE symbol_history SET valid_from='2010-01-01' WHERE symbol='HMST'")
        with self.assertRaisesRegex(ValueError, 'symbol-history scope changed'):
            prepare_manifest(self.conn, manifest)
        self.assertEqual(inspect_corporate_actions(self.conn, instrument_ids=[2342])['issues'][0]['error_code'],
                         'corporate_action_invalid_resolution')
        self.assertEqual(self.conn.execute('SELECT id,cash_amount,vendor_payload FROM corporate_actions').fetchall(), before)

    def test_apply_is_idempotent_immutable_and_rechecks_sources_before_writes(self):
        before = self.conn.execute("SELECT id, vendor_payload FROM corporate_actions ORDER BY id").fetchall()
        backup = Path(self.temp.name) / "before.json"
        result = apply_manifest(self.conn, self.manifest, backup)
        self.assertEqual((result["inserted"], result["raw_rows_changed"]), (1, 0))
        assert_private_file(self, backup)
        result = apply_manifest(self.conn, self.manifest, Path(self.temp.name) / "retry.json")
        self.assertEqual((result["inserted"], result["already_applied"]), (0, 1))
        self.assertEqual(self.conn.execute("SELECT id, vendor_payload FROM corporate_actions ORDER BY id").fetchall(), before)
        altered = copy.deepcopy(self.manifest)
        altered["resolutions"][0]["evidence"]["reason"] = "different review"
        with self.assertRaisesRegex(ValueError, "immutable"):
            apply_manifest(self.conn, altered, Path(self.temp.name) / "immutable.json")
        self.conn.execute("UPDATE corporate_actions SET vendor_payload = vendor_payload || '{\"revised\":true}'::jsonb WHERE id=1")
        with self.assertRaisesRegex(ValueError, "fingerprint changed"):
            prepare_manifest(self.conn, self.manifest)
        report = inspect_corporate_actions(self.conn)
        self.assertEqual(report["issues"][0]["error_code"], "corporate_action_resolution_stale")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM corporate_action_resolutions").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
