from contextlib import closing, ExitStack
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
import json
import os
import tempfile
import multiprocessing
import unittest
from unittest.mock import Mock, patch

import numpy as np
import quant_kernel

from src.services.frozen_sr_geometry import FrozenGeometry, cache_metrics, cleanup_frozen_geometry, geometry_key
from src.services.native_support_state import NativeSupportState
from src.services.prepared_dataset_service import (PREPARED_FLOAT_FIELDS, PREPARED_INTEGER_FIELDS,
    PreparedDataset, build_in_memory_prepared_dataset)
from src.services.strategy_registry import normalize_strategy_params


def hold_unpublished_geometry(root, signal):
    geometry = FrozenGeometry(root, "0" * 64, cache_metrics())
    geometry.acquire(lambda: None)
    geometry.staged.write_text("incomplete")
    signal.send("building")
    signal.recv()


def hold_published_geometry(root, signal):
    geometry = FrozenGeometry(root, "a" * 64, cache_metrics())
    geometry.acquire(lambda: None)
    signal.send(geometry.metrics["status"])
    signal.recv()


def compete_for_geometry(root, gate, results):
    gate.wait()
    geometry = FrozenGeometry(root, "b" * 64, cache_metrics())
    try:
        geometry.acquire(lambda: None)
        if geometry.writer:
            symbol = SimpleNamespace(instrument_id=1, zone_versions=(), regime_versions=())
            geometry.stage(SimpleNamespace(symbols={"1":symbol}), lambda: None)
            geometry.publish()
        else:
            assert geometry.read(1) == {"frozen_zone_births": [], "regime_timeline": []}
        results.put(geometry.metrics["status"])
    finally:
        geometry.close()


class FrozenSRGeometryTests(unittest.TestCase):
    def market(self):
        count = 135
        integers = np.full((count, len(PREPARED_INTEGER_FIELDS)), np.iinfo(np.int64).min, dtype="<i8", order="F")
        floats = np.full((count, len(PREPARED_FLOAT_FIELDS)), np.nan, dtype="<f8", order="F")
        dataset = PreparedDataset(integers, floats, {})
        for idx in range(count):
            close = 101 + (0, 1, 2, 4, 5, 4, 2, 1)[idx % 8] + (8 if idx >= 91 else 0)
            dataset.encode(idx, dict(dt_ny=date(2024, 1, 1) + timedelta(days=idx),
                instrument_id=1, symbol="SR", exchange="XNAS", asset_type="CS",
                open=close, close=close, high=close + .5, low=close - (1.3 if idx % 8 == 7 else .5),
                atr_14=1, volume=100_000, volume_sma_20=80_000, close_unadjusted=close,
                dollar_volume_20=100_000_000))
        dataset.sidecar = {**dataset.mapping_sidecar(), "corporate_actions": []}
        return dataset

    def test_negative_zero_slope_survives_native_audit_replay(self):
        # FSCO's confirmed 2024-03-19 and 03-28 highs differ by one ULP. Their
        # negative fitted slope rounds to -0, which the native JSON serializes literally.
        sessions = [date(2024, 3, day) for day in (14, 15, 18, 19, 20, 21, 22, 25, 26, 27, 28)]
        sessions.extend(date(2024, 4, day) for day in (1, 2, 3, 4, 5))
        bars = []
        for index, session in enumerate(sessions):
            high = {3: 4.27741262716893, 10: 4.277412627168929}.get(index, 4.2)
            close = 4.35 if index == 15 else 4.1
            bars.append(dict(instrument_id=1523, symbol="FSCO", asset_type="CS", exchange="XNAS",
                dt_ny=session, open=close, high=max(high, close),
                low=4., close=close, volume=100, volume_sma_20=100, atr_14=.055))
        data = build_in_memory_prepared_dataset(bars)
        runtime = {"strategy_type":"support_resistance", "params":normalize_strategy_params(
            "support_resistance", {"signal":{"pivot_left_bars":3, "pivot_right_bars":4}})}
        cold = quant_kernel.run_backtest(data, runtime, {})
        expected = list(cold.support_resistance["zone_versions"]["payload_json"])
        self.assertEqual(sum('"slope_per_session":-0,' in row for row in expected), 2)
        with tempfile.TemporaryDirectory() as tmp:
            key = "5" * 64
            with closing(FrozenGeometry(Path(tmp), key, cache_metrics())) as writer:
                writer.acquire(lambda: None)
                writer.stage(NativeSupportState(cold, data), lambda: None)
                writer.publish()
            with closing(FrozenGeometry(Path(tmp), key, cache_metrics())) as reader:
                reader.acquire(lambda: None)
                data.sidecar["frozen_sr_geometry"] = reader.read
                warm = quant_kernel.run_backtest(data, runtime, {})
                self.assertEqual(list(warm.support_resistance["zone_versions"]["payload_json"]), expected)

    def test_replay_break_even_uses_only_valid_prior_closes_across_missing_sessions(self):
        runtime = {"strategy_type": "support_resistance", "params": normalize_strategy_params(
            "support_resistance", {"signal": {"min_strength_score": 0},
                                   "risk": {"market_filter_enabled": False, "break_even_at_r": 1}})}
        options = {"start_date": date(2024, 1, 23), "slippage_bps": 5}
        for prior_peak in (True, False):
            with self.subTest(prior_peak=prior_peak), tempfile.TemporaryDirectory() as tmp:
                market = self.market()
                market.integers[26:, PREPARED_INTEGER_FIELDS.index("dt_ordinal")] += 7
                for i, close in ((25, 103 if prior_peak else 101.3), (26, 101.3), (27, 105), (28, 100.95)):
                    for field, value in (("open", close), ("high", close + .5), ("low", close - .5),
                                         ("close", close)):
                        market.floats[i, PREPARED_FLOAT_FIELDS.index(field)] = value
                # Day 27's high close cannot arm a stop because the SR bar is invalid.
                market.floats[27, PREPARED_FLOAT_FIELDS.index("high")] = np.nan
                cold = quant_kernel.run_backtest(market, runtime, options)
                with closing(FrozenGeometry(Path(tmp), "c" * 64, cache_metrics())) as writer:
                    writer.acquire(lambda: None)
                    writer.stage(NativeSupportState(cold, market), lambda: None)
                    writer.publish()
                with closing(FrozenGeometry(Path(tmp), "c" * 64, cache_metrics())) as reader:
                    reader.acquire(lambda: None)
                    market.sidecar["frozen_sr_geometry"] = reader.read
                    warm = quant_kernel.run_backtest(market, runtime, options)
                for result in (cold, warm):
                    self.assertEqual(result.trades["session_index"][0], 24)
                    sell = [json.loads(row)["support_resistance"] for i, row in
                            zip(result.signals["session_index"], result.signals["metadata_json"]) if i == 28]
                    self.assertEqual(len(sell), int(prior_peak))
                    if prior_peak:
                        self.assertEqual(sell[0]["exit_reason_code"], "stop")
                        self.assertAlmostEqual(sell[0]["exit_stop_price"], 101.0505)
                        self.assertEqual(result.trades["session_index"][1], 29)
                for name in ("events", "zone_versions", "regime_versions"):
                    self.assertEqual(list(cold.support_resistance[name]["payload_json"]),
                                     list(warm.support_resistance[name]["payload_json"]))

    def test_share_units_match_during_warmup_pending_entry_and_open_position(self):
        from src.services.portfolio_engine import Costs, Policy, Replay
        from src.services.portfolio_market import Market

        runtime = {"strategy_type": "support_resistance", "params": normalize_strategy_params(
            "support_resistance", {"signal": {"min_strength_score": 0}, "risk": {"market_filter_enabled": False}})}
        options = {"start_date": date(2024, 1, 23), "initial_cash": 100000, "slippage_bps": 5}
        baseline = quant_kernel.run_backtest(self.market(), runtime, options)
        self.assertEqual(list(baseline.trades["session_index"][:2]), [24, 29])
        for i, ratio in ((18, 2), (24, 2), (25, .5)):
            with self.subTest(session=i), tempfile.TemporaryDirectory() as tmp:
                data = self.market()
                dt = data.integers[:, PREPARED_INTEGER_FIELDS.index("dt_ordinal")]
                data.sidecar["corporate_actions"] = [[int(dt[i]), 1, ratio]]
                for name in ("open", "high", "low", "close", "close_unadjusted", "atr_14"):
                    data.floats[i:, PREPARED_FLOAT_FIELDS.index(name)] /= ratio
                for name in ("volume", "volume_sma_20"):
                    data.floats[i:, PREPARED_FLOAT_FIELDS.index(name)] *= ratio
                cold = quant_kernel.run_backtest(data, runtime, options)
                np.testing.assert_equal(cold.equity["equity"], baseline.equity["equity"])
                self.assertAlmostEqual(cold.trades["price"][0], 101.0505 / (ratio if i <= 24 else 1))
                market = Market()
                market.add_period([data], [(date.fromordinal(int(d)), 100.) for d in dt[22:]], [1])
                market.add_member("support", [runtime], [[data]])
                replay = Replay(market, Policy(weights=(1.,), costs=Costs(slippage=5))).run()
                np.testing.assert_allclose([row["equity"] for row in replay.daily], cold.equity["equity"],
                                           rtol=0, atol=1e-7)
                with closing(FrozenGeometry(Path(tmp), "3" * 64, cache_metrics())) as writer:
                    writer.acquire(lambda: None)
                    writer.stage(NativeSupportState(cold, data), lambda: None)
                    writer.publish()
                with closing(FrozenGeometry(Path(tmp), "3" * 64, cache_metrics())) as reader:
                    reader.acquire(lambda: None)
                    data.sidecar["frozen_sr_geometry"] = reader.read
                    warm = quant_kernel.run_backtest(data, runtime, options)
                np.testing.assert_equal(cold.equity["equity"], warm.equity["equity"])
                for table in ("zone_versions", "regime_versions", "events"):
                    self.assertEqual(list(cold.support_resistance[table]["payload_json"]),
                                     list(warm.support_resistance[table]["payload_json"]))

    def test_frozen_cold_warm_full_audits_and_trading_results(self):
        dataset = self.market()
        runtime = {"strategy_type": "support_resistance", "params": normalize_strategy_params(
            "support_resistance", {"signal": {"min_strength_score": 0}, "risk": {"market_filter_enabled": False}})}
        options = {"start_date": date(2024, 1, 23), "initial_cash": 100000}
        cold = quant_kernel.run_backtest(dataset, runtime, options)
        self.assertGreater(cold.summary["trade_count"], 4)
        np.testing.assert_equal(cold.trades["signal_session_index"] + 1, cold.trades["session_index"])
        state = NativeSupportState(cold, dataset)
        self.assertGreater(len(state.symbols["1"].zone_versions), 2)
        self.assertGreater(len(state.symbols["1"].regime_versions), 2)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            key = "a" * 64
            writer = FrozenGeometry(root, key, cache_metrics())
            writer.acquire(lambda: None)
            writer.stage(state, lambda: None)
            writer.publish()
            writer.close()
            with self.subTest("read pin"):
                reader = FrozenGeometry(root, key, cache_metrics())
                reader.acquire(lambda: None)
                self.addCleanup(reader.close)
                self.assertEqual(reader.metrics["status"], "hit")
                self.assertEqual(cleanup_frozen_geometry(root, max_bytes=0, apply=True)["pinned_bytes"], reader.metrics["bytes"])
            pipeline = SimpleNamespace(metadata={"key":"manifest", "content_sha256":"data"},
                start=date(2023, 1, 1), trial_start=options["start_date"], end=date(2024, 5, 1))
            key = geometry_key(pipeline, runtime, 12)
            for overrides in ({}, {"signal":{"bounce_confirmation_atr":.5}}, {"signal":{"min_strength_score":65}},
                              {"risk":{"min_reward_risk":2}}, {"risk":{"max_positions":1}}):
                variant = deepcopy(runtime)
                for scope, fields in overrides.items():
                    variant["params"][scope].update(fields)
                self.assertEqual(key, geometry_key(pipeline, variant, 12))
                for slippage in (0, 15):
                    opts = {**options, "slippage_bps":slippage}
                    with self.subTest(overrides=overrides, slippage=slippage):
                        dataset.sidecar.pop("frozen_sr_geometry", None)
                        expected = quant_kernel.run_backtest(dataset, variant, opts)
                        dataset.sidecar["frozen_sr_geometry"] = reader.read
                        warm = quant_kernel.run_backtest(dataset, variant, opts)
                        self.assertEqual(expected.summary, warm.summary)
                        for name in ("signals", "trades", "equity", "positions"):
                            for column, values in getattr(expected, name).items():
                                np.testing.assert_equal(list(values), list(getattr(warm, name)[column]))
                        for name in ("events", "zone_versions", "regime_versions"):
                            self.assertEqual(list(expected.support_resistance[name]["payload_json"]),
                                list(warm.support_resistance[name]["payload_json"]), name)
            different = deepcopy(runtime)
            different["params"]["signal"]["pivot_right_bars"] = 5
            self.assertNotEqual(key, geometry_key(pipeline, different, 12))
            self.assertNotEqual(key, geometry_key(pipeline, runtime, 13))
            for field in ("content_sha256", "key"):
                with self.subTest(changed=field), patch.dict(pipeline.metadata, {field: "revised"}):
                    self.assertNotEqual(key, geometry_key(pipeline, runtime, 12))
            with patch.object(quant_kernel, "BINARY_SHA256", "different-kernel"):
                self.assertNotEqual(key, geometry_key(pipeline, runtime, 12))
            pipeline.start -= timedelta(days=1)
            self.assertNotEqual(key, geometry_key(pipeline, runtime, 12))
            # Readers in different processes can share a pin. An interrupted reader releases it.
            ctx = multiprocessing.get_context("spawn")
            signal, child = ctx.Pipe()
            process = ctx.Process(target=hold_published_geometry, args=(root, child))
            process.start()
            try:
                self.assertTrue(signal.poll(20))
                self.assertEqual(signal.recv(), "hit")
                reader.close()
                self.assertEqual(cleanup_frozen_geometry(root, max_bytes=0, apply=True)["pinned_bytes"], reader.metrics["bytes"])
            finally:
                process.terminate()
                process.join(5)
                signal.close()
                child.close()
            self.assertEqual(cleanup_frozen_geometry(root, max_bytes=0)["candidate_bytes"], reader.metrics["bytes"])
            self.assertEqual(cleanup_frozen_geometry(root, max_bytes=0, apply=True)["removed_bytes"], reader.metrics["bytes"])

    def test_publication_failure_preserves_committed_run_and_allows_rebuild(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            key = "1" * 64
            geometry = FrozenGeometry(root, key, cache_metrics())
            geometry.acquire(lambda: None)
            geometry.stage(SimpleNamespace(symbols={}), lambda: None)
            db = Mock()
            run = SimpleNamespace(id="committed", status="completed", summary_metrics={"trades":24,
                "performance":{"sr_geometry_cache":dict(geometry.metrics)}})
            with patch("os.replace", side_effect=OSError("disk unavailable")), self.assertLogs(level="ERROR"):
                geometry.publish_after_commit(db, run)
            self.assertEqual((run.status, run.summary_metrics["trades"]), ("completed", 24))
            self.assertEqual(run.summary_metrics["performance"]["sr_geometry_cache"]["status"], "bypassed")
            db.commit.assert_called_once()
            geometry.close()
            rebuilt = FrozenGeometry(root, key, cache_metrics())
            rebuilt.acquire(lambda: None)
            self.assertTrue(rebuilt.writer)
            self.assertFalse(rebuilt.staged.exists())
            rebuilt.close()

    def test_future_zone_and_regime_transitions_are_invisible_before_their_close(self):
        market = self.market()
        runtime = {"strategy_type": "support_resistance", "params": normalize_strategy_params(
            "support_resistance", {"signal": {"min_strength_score": 0}, "risk": {"market_filter_enabled": False}})}
        options = {"start_date": date(2024, 1, 23), "initial_cash": 100000}
        full = quant_kernel.run_backtest(market, runtime, options)
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
            key = "a" * 64
            with closing(FrozenGeometry(Path(tmp), key, cache_metrics())) as writer:
                writer.acquire(lambda: None)
                writer.stage(NativeSupportState(full, market), lambda: None)
                writer.publish()
            reader = resources.enter_context(closing(FrozenGeometry(Path(tmp), key, cache_metrics())))
            reader.acquire(lambda: None)
            # Exercise every cutoff spanning the price gap, zone retirement, and new confirmations.
            for last in range(85, 111):
                with self.subTest(session=last):
                    cutoff = date.fromordinal(int(market.integers[last, PREPARED_INTEGER_FIELDS.index("dt_ordinal")]))
                    # Hand the native replay the *full* timeline, including dates beyond the prefix.
                    partial = PreparedDataset(np.asfortranarray(market.integers[:last + 1]),
                                              np.asfortranarray(market.floats[:last + 1]),
                                              {**market.sidecar, "frozen_sr_geometry": reader.read})
                    replay = quant_kernel.run_backtest(partial, runtime, options)
                    for table in ("signals", "trades", "positions", "equity"):
                        expected = getattr(full, table)
                        mask = expected["session_index"] <= last
                        for col, values in expected.items():
                            np.testing.assert_equal(np.asarray(getattr(replay, table)[col]),
                                                    np.asarray(values)[mask], err_msg=f"{table}.{col}")
                    for table, field in (("zone_versions", "effective_from"), ("regime_versions", "effective_from"),
                                         ("events", "event_date")):
                        through_cutoff = [row for row in full.support_resistance[table]["payload_json"]
                                          if json.loads(row)[field] <= cutoff.isoformat()]
                        self.assertEqual(list(replay.support_resistance[table]["payload_json"]), through_cutoff)

    def test_single_publication_and_corrupt_entry_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = multiprocessing.get_context("spawn")
            gate, results = ctx.Event(), ctx.Queue()
            workers = [ctx.Process(target=compete_for_geometry, args=(root, gate, results)) for _ in range(3)]
            for worker in workers:
                worker.start()
            gate.set()
            try:
                self.assertEqual(sorted(results.get(timeout=20) for _ in workers), ["built", "hit", "hit"])
            finally:
                for worker in workers:
                    worker.join(3)
                    if worker.is_alive():
                        worker.terminate()
                        worker.join(3)
                results.close()
            published, = root.glob("*.sqlite")
            published.write_bytes(b"bad checksum")
            geometry = FrozenGeometry(root, "b" * 64, cache_metrics())
            def denied():
                raise PermissionError
            with self.assertRaises(PermissionError):
                geometry.acquire(lambda: None, denied)
            self.assertTrue(published.exists())
            geometry.acquire(lambda: None)
            self.assertTrue(geometry.writer)
            self.assertFalse(published.exists())
            geometry.close()

    def test_linked_lock_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            key = "0" * 64
            other = root / "other"
            other.write_bytes(b"untouched")
            lock = root / (key + ".lock")
            if os.name == "nt":
                # Creating a hard link needs no developer-mode symlink privilege.
                lock.hardlink_to(other)
            else:
                lock.symlink_to(other)
            with closing(FrozenGeometry(root, key, cache_metrics())) as geometry:
                with self.assertRaises(OSError):
                    geometry.acquire(lambda: None)
            self.assertEqual(other.read_bytes(), b"untouched")

    def test_single_builder_wait_cancel_and_failed_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = multiprocessing.get_context("spawn")
            signal, child = ctx.Pipe()
            process = ctx.Process(target=hold_unpublished_geometry, args=(root, child))
            process.start()
            try:
                self.assertTrue(signal.poll(20))
                self.assertEqual(signal.recv(), "building")
                cleanup = cleanup_frozen_geometry(root, max_bytes=0, apply=True)
                self.assertEqual(cleanup["pinned_bytes"], len(b"incomplete"))
                self.assertEqual(cleanup["removed_bytes"], 0)
                waiter = FrozenGeometry(root, "0" * 64, cache_metrics())
                checks = 0
                def cancel():
                    nonlocal checks
                    checks += 1
                    if checks == 2:
                        raise InterruptedError
                with self.assertRaises(InterruptedError):
                    waiter.acquire(cancel)
            finally:
                process.terminate()
                process.join(5)
                signal.close()
                child.close()
            waiter.acquire(lambda: None)
            self.assertTrue(waiter.writer)
            self.assertFalse(waiter.staged.exists())
            waiter.close()
