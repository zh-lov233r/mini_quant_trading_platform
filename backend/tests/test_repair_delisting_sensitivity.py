import json
import os
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

import psycopg

from backend.tests.private_file_checks import assert_private_file
from backend.utils.repair_delisting_sensitivity import METRIC, REASON, apply_review, correct_metrics, prepare


class SensitivityCorrectionTests(unittest.TestCase):
    def test_corrects_only_placeholder_and_preserves_other_metrics(self):
        old = {METRIC: 0., "total_return": -.18, "trade_count": 233,
            "metric_unavailable_reasons": {"sharpe": "zero_return_variance"}}
        corrected = correct_metrics(old)
        self.assertEqual(corrected, {**old, METRIC: None,
            "metric_unavailable_reasons": {"sharpe": "zero_return_variance", METRIC: REASON}})
        self.assertEqual(old[METRIC], 0.)
        self.assertEqual(correct_metrics(corrected), corrected)
        self.assertEqual(correct_metrics({"copies": [old]})["copies"][0], corrected)
        for bad in (False, 1., "0", None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                correct_metrics({METRIC: bad})


@unittest.skipUnless(os.getenv("SENSITIVITY_REPAIR_TEST_DSN"), "set isolated sensitivity repair test DSN")
class SensitivityCorrectionPostgresTests(unittest.TestCase):
    def test_scoped_atomic_repair_backup_and_drift_rejection(self):
        from psycopg.conninfo import conninfo_to_dict
        from psycopg.types.json import Jsonb
        dsn = os.environ["SENSITIVITY_REPAIR_TEST_DSN"]
        settings = conninfo_to_dict(dsn)
        if settings.get("host") not in {"localhost", "127.0.0.1"} or settings.get("dbname") != "quant_ai_research_upgrade_sr20261005":
            self.fail("Use only the named isolated database")
        with psycopg.connect(dsn) as conn, tempfile.TemporaryDirectory() as folder:
            # Session-local shadows; no persistent fixture or live table is changed.
            conn.execute("CREATE TEMP TABLE research_topics (id text PRIMARY KEY)")
            conn.execute("CREATE TEMP TABLE research_experiments (id uuid PRIMARY KEY,research_topic_id text,report jsonb)")
            conn.execute("CREATE TEMP TABLE strategy_runs (id uuid PRIMARY KEY,status text,summary_metrics jsonb)")
            conn.execute("CREATE TEMP TABLE experiment_trials (id uuid PRIMARY KEY,experiment_id uuid,backtest_run_id uuid,candidate_id uuid,status text,metrics jsonb)")
            conn.execute("CREATE TEMP TABLE experiment_candidates (id uuid PRIMARY KEY,experiment_id uuid,aggregate_metrics jsonb)")
            conn.execute("CREATE TEMP TABLE experiment_rounds (id uuid PRIMARY KEY,experiment_id uuid,result_summary jsonb)")
            experiment, run, trial, candidate, unrelated = [uuid4() for _ in range(5)]
            old = {METRIC: 0., "total_return": -.18, "trade_count": 233}
            conn.execute("INSERT INTO research_topics VALUES ('test')")
            conn.execute("INSERT INTO research_experiments VALUES (%s,'test','{}')", (experiment,))
            for identity in (run, unrelated):
                conn.execute("INSERT INTO strategy_runs VALUES (%s,'completed',%s)", (identity, Jsonb(old)))
            conn.execute("INSERT INTO experiment_trials VALUES (%s,%s,%s,%s,'completed',%s)",
                (trial, experiment, run, candidate, Jsonb(old)))
            conn.execute("INSERT INTO experiment_candidates VALUES (%s,%s,%s)",
                (candidate, experiment, Jsonb({"copied_metrics": old, "pareto_rank": 1})))
            review = prepare(conn, experiment, [run])
            self.assertEqual(review["changed_rows"], 3)
            with self.assertRaisesRegex(ValueError, "belong"):
                prepare(conn, experiment, [unrelated])
            backup = Path(folder) / "before.json"
            with conn.transaction(force_rollback=True):
                result = apply_review(conn, review, backup)
                self.assertEqual(result["changed_rows"], 3)
                assert_private_file(self, backup)
                self.assertEqual(json.loads(backup.read_text()), review)
                self.assertEqual(prepare(conn, experiment, [run])["changed_rows"], 0)
                self.assertEqual(conn.execute("SELECT summary_metrics FROM strategy_runs WHERE id=%s", (unrelated,)).fetchone()[0], old)
            self.assertEqual(prepare(conn, experiment, [run]), review)
            conn.execute("UPDATE strategy_runs SET summary_metrics=%s WHERE id=%s", (Jsonb({**old, "trade_count": 234}), run))
            with self.assertRaisesRegex(ValueError, "changed"):
                apply_review(conn, review, Path(folder) / "drift.json")
            self.assertFalse((Path(folder) / "drift.json").exists())
            conn.rollback()
