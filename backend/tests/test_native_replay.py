from datetime import date
import io
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import numpy as np
import quant_kernel
from backend.tests import test_native_nine_strategy_golden as golden
from src.services import native_replay as replay


class NativeReplayTests(unittest.TestCase):
    def setUp(self):
        self.fixtures = golden.NativeNineStrategyGoldenTests()
        self.fixtures.setUp()
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"BACKTEST_PREPARED_DATASET_DIR": folder}))
        os.environ.pop("QUANT_REPLAY_IMAGE", None)
        self.root = replay.archive_root()
        self.revisions = {row["strategy_type"]: row["algorithm_revision"] for row in quant_kernel.catalog()}

    def capture(self, name, dataset, runtime):
        first = date.fromordinal(int(dataset.integers[0, 3]))
        last = date.fromordinal(int(dataset.integers[-1, 3]))
        runtime.update(version=1)
        options = dict(initial_cash=100_000.0, commission_bps=0.0, commission_min=0.0, slippage_bps=0.0,
                       start_date=first, end_date=last)
        result = quant_kernel.run_backtest(dataset, runtime, options)
        archive = replay.NativeArchive()
        archive.consume(dataset)
        run_id = uuid4()
        digest = archive.finish(run_id, runtime, options, self.revisions[name], {}, None, result)
        return SimpleNamespace(id=run_id, mode="backtest", status="completed", window_start=first, window_end=last,
                               config_snapshot=runtime["params"], benchmark_symbol=None, initial_cash=100_000,
                               strategy_id=runtime["strategy_id"], strategy_version=1, summary_metrics={
                                   "cost_model": options, "replay_input_sha256": archive.input_digest,
                                   "replay_manifest": digest, "kernel": {"strategy_revision": self.revisions[name],
                                                                        "binary_sha256": quant_kernel.BINARY_SHA256}})

    def test_each_registered_algorithm_recomputes_its_ledger_in_isolation(self):
        checked = set()
        for name, dataset, runtime in self.fixtures._cases():
            with self.subTest(algorithm=name):
                run = self.capture(name, dataset, runtime)
                report = replay.replay_run(run)
                self.assertTrue(report["matched"], report)
                self.assertEqual(str(run.id), report["source_run_id"])
                self.assertNotEqual(str(run.id), report["replay_id"])
                checked.add(name)
        self.assertEqual(checked, set(self.revisions))

    def test_rejects_replaced_or_missing_inputs_and_reports_real_difference(self):
        run = self.capture(*next(self.fixtures._cases()))
        digest = run.summary_metrics["replay_manifest"]
        data = json.loads((self.root / digest).read_bytes())
        wrong = replay._put(self.root, replay._json({**data, "run_id": str(uuid4())}))
        run.summary_metrics["replay_manifest"] = wrong
        with self.assertRaisesRegex(ValueError, "replay_run_mismatch"):
            replay.replay_run(run)
        # Replace the expected ledger to ensure the worker did not copy it.
        with np.load(self.root / data["expected"], allow_pickle=False) as ledger:
            columns = dict(ledger)
        columns["trades.fee"][0] += 10
        out = io.BytesIO()
        np.savez_compressed(out, **columns)
        data["expected"] = replay._put(self.root, out.getvalue())
        run.summary_metrics["replay_manifest"] = replay._put(self.root, replay._json(data))
        report = replay.replay_run(run)
        self.assertFalse(report["matched"])
        self.assertEqual("trades.fee[0]", report["first_difference"])
        run.summary_metrics["replay_manifest"] = digest
        market = self.root / data["market"]
        self.assertIn(market, replay.archive_files(digest))
        replay.verify_archive(digest)
        market.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "corrupt"):
            replay.verify_archive(digest)
        with self.assertRaisesRegex(ValueError, "corrupt"):
            replay.replay_run(run)
        market.unlink()
        with self.assertRaisesRegex(ValueError, "missing"):
            replay.replay_run(run)

    def test_changed_host_needs_a_matching_trusted_runtime(self):
        run = self.capture(*next(self.fixtures._cases()))
        # Model a rebuilt host while preserving the original interpreter for replay.
        with patch.object(quant_kernel, "BINARY_SHA256", "0" * 64):
            os.environ.pop("QUANT_REPLAY_PYTHON", None)
            with self.assertRaisesRegex(ValueError, "original_environment_required"):
                replay.replay_run(run)
            os.environ["QUANT_REPLAY_PYTHON"] = sys.executable
            result = replay.replay_run(run)
            self.assertTrue(result["matched"])
            self.assertEqual(result["binary_sha256"], run.summary_metrics["kernel"]["binary_sha256"])
            specific = "QUANT_REPLAY_PYTHON_" + result["binary_sha256"].upper()
            with patch.dict(os.environ, {specific: sys.executable, "QUANT_REPLAY_PYTHON": "wrong"}):
                self.assertTrue(replay.replay_run(run)["matched"])

    def test_worker_input_set_excludes_expected_results_and_parent_environment(self):
        run = self.capture(*next(self.fixtures._cases()))
        start = replay.subprocess.run

        def check(command, **kwargs):
            inputs, digest = Path(command[-3]), command[-2]
            manifest = json.loads((inputs / digest).read_bytes())
            self.assertFalse((inputs / manifest["expected"]).exists())
            self.assertFalse((inputs / manifest["environment"]["binary"]).exists())
            self.assertLessEqual(set(kwargs["env"]), {
                "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR",
                "PROCESSOR_ARCHITECTURE", "PROCESSOR_ARCHITEW6432",
            })
            for key in ("PROCESSOR_ARCHITECTURE", "PROCESSOR_ARCHITEW6432"):
                self.assertEqual(kwargs["env"].get(key), os.environ.get(key))
            return start(command, **kwargs)

        with patch.object(replay.subprocess, "run", side_effect=check) as worker:
            self.assertTrue(replay.replay_run(run)["matched"])
            worker.assert_called_once()
