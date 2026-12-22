from datetime import date
import json
import os
from backend.tests.private_file_checks import assert_private_file
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import numpy as np
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from backend.utils import repair_frozen_research_identity as repair
from backend.tests import test_native_backtest_kernel as native_helpers


class FrozenIdentityRepairTests(unittest.TestCase):
    def test_snapshot_labels_come_only_from_consumed_frozen_rows(self):
        helper = native_helpers.NativeBacktestKernelTests()
        dataset = helper._dataset(helper._market_days())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve(); folder = root / 'datasets' / 'fixture'; (folder / '0').mkdir(parents=True)
            np.save(folder / '0/integers.npy', dataset.integers)
            (folder / '0/sidecar.json').write_text(json.dumps(dataset.sidecar))
            hashes = {name: repair.file_digest(folder / name) for name in ('0/integers.npy', '0/sidecar.json')}
            manifest = {'requested_date_range': ['2025-01-01', '2025-01-03'], 'research_warmup_days': 0,
                'instrument_ids': [1, 2], 'universe': {'instrumentIds': [1, 2]},
                'universe_membership_semantics': 'resolved_instrument_set'}
            prepared = {'artifact_dataset_path': str(folder), 'manifest': manifest, 'key': 'fixture',
                'content_sha256': repair.digest(hashes)}
            (folder / 'metadata.json').write_text(json.dumps({**prepared, 'hashes': hashes, 'chunks': ['0']}))
            with patch.object(repair, 'storage_root', return_value=root):
                identity = repair.snapshot_metadata(prepared, date(2025, 1, 1), date(2025, 1, 2))
                self.assertEqual(identity['symbols_loaded'], ['AAA', 'BBB'])
                self.assertEqual(identity['coverage_end'], date(2025, 1, 2))
                (folder / '0/sidecar.json').write_text('{}')
                with self.assertRaisesRegex(ValueError, 'identity columns changed'):
                    repair.snapshot_metadata(prepared, date(2025, 1, 1), date(2025, 1, 2))


@unittest.skipUnless(os.getenv('FROZEN_IDENTITY_TEST_DATABASE_URL'), 'isolated PostgreSQL URL required')
class FrozenIdentityRepairPostgresTests(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(repair.normalize_dsn(os.environ['FROZEN_IDENTITY_TEST_DATABASE_URL']))
        self.addCleanup(self.conn.close)
        definitions = {
            'research_plans': 'id text,approved_at timestamptz',
            'research_steps': 'experiment_id uuid,plan_id text,step_type text,output_manifest jsonb',
            'research_experiments': 'id uuid,run_manifest jsonb',
            'experiment_trials': 'id uuid,experiment_id uuid,backtest_run_id uuid,status text,window_start date,window_end date,metrics jsonb',
            'strategy_runs': 'id uuid,status text,window_start date,window_end date,config_snapshot jsonb,summary_metrics jsonb',
            'backtest_jobs': 'run_id uuid,status text',
            'support_resistance_run_materializations': 'run_id uuid,materialization_id uuid',
            'support_resistance_materializations': 'id uuid,status text,invalidated_at timestamptz,detector_params jsonb,algorithm_version text,price_semantics text,statistics jsonb,universe_hash text,symbols jsonb,coverage_start date,coverage_end date,cache_key text',
            'support_resistance_zone_versions': 'id uuid,materialization_id uuid,effective_from date,projection_end date,effective_to date',
            'support_resistance_regime_versions': 'id uuid,materialization_id uuid,effective_from date',
            'support_resistance_materialization_events': 'id uuid,materialization_id uuid,event_date date',
            'support_resistance_run_events': 'id uuid,materialization_id uuid,event_date date',
        }
        for table, columns in definitions.items():
            self.conn.execute(f'CREATE TEMP TABLE {table} ({columns})')
        self.experiment, self.run, self.trial, self.materialization = (uuid4() for _ in range(4))
        prepared = {'content_sha256': 'frozen', 'manifest': {'research_scope_fingerprint': 'approved'}}
        self.identity = {'universe_resolution': {'instrument_ids': [1], 'instrument_count': 1},
            'universe_size': 1, 'symbols_loaded': ['FROZEN'], 'research_input_fingerprint': 'frozen',
            'coverage_start': date(2024, 1, 1), 'coverage_end': date(2024, 12, 31)}
        snapshot = patch.object(repair, 'snapshot_metadata', return_value=self.identity)
        snapshot.start(); self.addCleanup(snapshot.stop)
        self.conn.execute("INSERT INTO research_plans VALUES ('plan',now())")
        self.conn.execute("INSERT INTO research_steps VALUES (%s,'plan','experiment','{}')", (self.experiment,))
        self.conn.execute('INSERT INTO research_experiments VALUES (%s,%s)', (self.experiment,
            Jsonb({'preparedDataset': prepared, 'approved_input_fingerprint': 'approved'})))
        self.original_metrics = {'research_data_fingerprint': 'frozen', 'total_return': .1, 'trade_count': 3,
            'universe_size': 99, 'symbols_loaded': ['LIVE'], 'support_resistance_cache_key': 'old'}
        self.conn.execute("INSERT INTO strategy_runs VALUES (%s,'completed','2024-01-01','2024-12-31',%s,%s)",
            (self.run, Jsonb({'signal': {'pivot_left_bars': 3}, 'universe_resolution': {'instrument_count': 99}}), Jsonb(self.original_metrics)))
        self.conn.execute("INSERT INTO experiment_trials VALUES (%s,%s,%s,'completed','2024-01-01','2024-12-31',%s)",
            (self.trial, self.experiment, self.run, Jsonb(self.original_metrics)))
        self.conn.execute('INSERT INTO support_resistance_run_materializations VALUES (%s,%s)', (self.run, self.materialization))
        self.conn.execute("INSERT INTO support_resistance_materializations VALUES (%s,'completed',NULL,'{}','v3','fa','{}','old','[\"LIVE\"]','2024-01-01','2025-12-31','old')", (self.materialization,))
        self.conn.execute("INSERT INTO support_resistance_zone_versions VALUES (%s,%s,'2024-01-02','2024-12-31',NULL)", (uuid4(), self.materialization))
        self.conn.commit()

    def review(self):
        return repair.prepare(self.conn, 'plan', self.experiment, [self.run])

    def test_private_backup_exact_allowlist_audit_invariance_and_idempotency(self):
        review = self.review()
        self.assertEqual(len(review['updates']), 3)
        with tempfile.TemporaryDirectory() as directory:
            backup = Path(directory) / 'before.json'
            applied = repair.apply_review(self.conn, json.loads(repair.canonical(review)), backup)
            self.conn.commit()
            assert_private_file(self, backup)
            self.assertEqual(applied['audit_rows_unchanged'], review['audit_rows_unchanged'])
            before = json.loads(backup.read_text())
            self.assertTrue(all('before' in row for row in before['updates']))
        with self.conn.cursor(row_factory=dict_row) as cur:
            cur.execute('SELECT * FROM strategy_runs WHERE id=%s', (self.run,)); run = cur.fetchone()
        self.assertEqual(run['config_snapshot']['signal'], {'pivot_left_bars': 3})
        self.assertEqual(run['summary_metrics']['total_return'], .1)
        self.assertEqual(run['summary_metrics']['trade_count'], 3)
        self.assertEqual(self.review()['updates'], [])

    def test_active_foreign_references_and_changed_review_cannot_apply(self):
        review = self.review()
        with tempfile.TemporaryDirectory() as directory:
            self.conn.execute("UPDATE experiment_trials SET status='running'")
            with self.assertRaisesRegex(ValueError, 'completed'):
                repair.apply_review(self.conn, review, Path(directory) / 'blocked.json')
            self.conn.rollback()
            self.conn.execute("UPDATE strategy_runs SET summary_metrics=jsonb_set(summary_metrics,'{total_return}','0.2')")
            with self.assertRaisesRegex(ValueError, 'changed'):
                repair.apply_review(self.conn, review, Path(directory) / 'changed.json')
            self.conn.rollback()
            foreign = uuid4()
            self.conn.execute("INSERT INTO strategy_runs VALUES (%s,'completed','2024-01-01','2024-12-31','{}','{}')", (foreign,))
            self.conn.execute('INSERT INTO support_resistance_run_materializations VALUES (%s,%s)', (foreign, self.materialization))
            with self.assertRaisesRegex(ValueError, 'foreign'):
                self.review()
            self.conn.rollback()
            self.conn.execute("UPDATE support_resistance_zone_versions SET projection_end='2025-01-01'")
            with self.assertRaisesRegex(ValueError, 'outside corrected coverage'):
                self.review()
            self.conn.rollback()


if __name__ == '__main__':
    unittest.main()
