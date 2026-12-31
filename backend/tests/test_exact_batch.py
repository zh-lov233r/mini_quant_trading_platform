from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import date, timedelta
import os
from threading import Event
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

import numpy as np
import quant_kernel

from backend.tests import test_native_nine_strategy_golden as golden
from src.research.schemas import ExactSearch
from src.services.exact_batch import (
    CudaOrders, DeviceFailure, VerificationBatch, account_limit, first_difference, replay_batch, route,
    settlement_days,
)
from src.services.prepared_dataset_service import PreparedDataset


class VerificationTests(TestCase):
    def test_cpu_and_device_overlap_and_drain_on_cancellation(self):
        started, cancel, drained = Event(), Event(), Event()
        group = VerificationBatch(1)
        data = SimpleNamespace(writeable=False, sidecar={})

        def verify():
            started.set()
            self.assertTrue(cancel.wait(5))
            drained.set()

        def consume(dataset):
            self.assertTrue(started.wait(5))
            cancel.set()
            raise quant_kernel.BacktestCancelledError("cancelled")

        with patch.object(group, "_verify", verify), self.assertRaises(quant_kernel.BacktestCancelledError):
            group.sync(0, None, "chunk", data, cpu_session=SimpleNamespace(consume=consume))
        self.assertTrue(drained.is_set())
        self.assertEqual(group.items, [None])

    def test_device_failure_still_consumes_each_cpu_chunk_once(self):
        group = VerificationBatch(1)
        chunks = [SimpleNamespace(writeable=False, sidecar={}, day=i) for i in range(2)]
        seen = []
        with patch("src.services.exact_batch.CudaOrders", side_effect=DeviceFailure("offline")):
            for i, chunk in enumerate(chunks):
                group.sync(0, None, i, chunk, cpu_session=SimpleNamespace(consume=seen.append))
        self.assertEqual(seen, chunks)
        self.assertEqual(group.evidence()["reason"], "device_failure:DeviceFailure")

    def test_writable_or_thread_bound_inputs_stay_serial(self):
        for chunk in (SimpleNamespace(writeable=True, sidecar={}),
                      SimpleNamespace(writeable=False, sidecar={"frozen_sr_geometry": object()})):
            group = VerificationBatch(1)
            order = []
            cpu = SimpleNamespace(consume=lambda data: order.append("cpu"))
            with patch("src.services.exact_batch.ThreadPoolExecutor") as pool, \
                    patch.object(group, "_verify", lambda: order.append("verify")):
                group.sync(0, None, "chunk", chunk, cpu_session=cpu)
                pool.assert_not_called()
            self.assertEqual(order, ["verify", "cpu"])

    def test_exact_is_never_a_shortlist_or_an_unverified_device(self):
        self.assertEqual(route(ExactSearch(mode="exact").backend), ("cpu", "not_certified"))
        self.assertEqual(route("cpu"), ("cpu", "cpu_requested"))
        with self.assertRaises(ValueError):
            ExactSearch(mode="exact", backend="verify", top_k=1)

    def test_device_failure_and_peer_abort_release_waiters(self):
        group = VerificationBatch(2)
        with patch("src.services.exact_batch.CudaOrders", side_effect=DeviceFailure("test")):
            with ThreadPoolExecutor(2) as pool:
                list(pool.map(lambda i: group.sync(i, None, {"hash": 1}, None), range(2)))
        self.assertEqual(group.evidence()["reason"], "device_failure:DeviceFailure")
        group = VerificationBatch(2)
        group.abort()
        group.sync(0, None, {}, None)
        self.assertEqual(group.evidence()["reason"], "peer_stopped")

    def test_contaminated_batch_or_trade_difference_falls_back_as_a_unit(self):
        group = VerificationBatch(2)
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda i: group.sync(i, None, {"hash": i}, None), range(2)))
        self.assertEqual(group.reason, "input_mismatch")
        cpu = SimpleNamespace(symbols=["A"], signals={}, trades={"quantity": np.array([1., 2.])})
        bad = deepcopy(cpu)
        bad.trades["quantity"][1] = np.nextafter(2., 3.)
        group = VerificationBatch(1)
        group.sync(0, SimpleNamespace(finish=lambda: bad), None, cpu)
        self.assertEqual(group.evidence()["actual"], "cpu")
        self.assertEqual(group.reason, "ledger_mismatch:trades.quantity[1]")

    def test_concurrent_ledger_checks_report_first_failing_account_to_every_peer(self):
        from threading import Barrier

        group = VerificationBatch(2)
        ready = Barrier(2, timeout=5)

        def one(i):
            def finish():
                ready.wait()
                raise (ValueError if i == 0 else RuntimeError)()

            group.sync(i, SimpleNamespace(finish=finish), None, None)
            return group.evidence()["reason"]

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(list(pool.map(one, range(2))), ["device_failure:ValueError"] * 2)

    def test_missing_device_and_changed_kernel_cannot_be_certified(self):
        with patch("src.services.exact_batch.CudaOrders", side_effect=ImportError("cupy")):
            group = VerificationBatch(1)
            group.sync(0, None, {}, None)
            self.assertEqual(group.evidence()["reason"], "device_failure:ImportError")
        with patch("src.services.exact_batch.CudaOrders") as factory:
            factory.return_value.digest = "different"
            group = VerificationBatch(1)
            group.sync(0, None, {}, None, "approved")
            self.assertEqual(group.reason, "device_failure:kernel_changed")

    def test_batch_cancel_stops_before_next_open(self):
        helper = golden.native_helpers.NativeBacktestKernelTests()
        data = helper._dataset(helper._market_days())
        session = quant_kernel.create_backtest_session(helper._runtime(), {}, lambda i, _: i == 1)

        def settle(accounts, orders, events, reset, days):
            self.assertEqual(len(orders), 0, "settled after cancel")
            return np.array([[100000., 0., 100000., 100000., 0., 0., 0., 0.]])

        with self.assertRaises(quant_kernel.BacktestCancelledError):
            quant_kernel.consume_exact_batch([session], data, settle)

    def test_parallel_cpu_accounts_keep_input_order_and_report_first_difference(self):
        helper = golden.native_helpers.NativeBacktestKernelTests()
        data = helper._dataset(helper._market_days())
        rt = helper._runtime()
        options = [dict(initial_cash=cash, commission_bps=0., commission_min=0., slippage_bps=0.)
                   for cash in (2000., 1000., 3000., 1000.)]
        sessions = [quant_kernel.create_backtest_session(rt, opts) for opts in options]
        quant_kernel.consume_exact_batch(sessions, data, None, 4)
        results = [s.finish() for s in sessions]
        self.assertEqual([r.equity["equity"][-1] for r in results], [1800., 900., 2700., 900.])
        for result, opts in zip(results, options, strict=True):
            self.assertTrue(result.same_ledger(quant_kernel.run_backtest(data, rt, opts)))
        self.assertFalse(results[0].same_ledger(results[1]))
        self.assertEqual(first_difference(results[0], results[1]), "signals.metadata_json[1]")

    def test_windows_reserve_uses_the_lower_of_global_and_cuda_free_memory(self):
        gpu = CudaOrders.__new__(CudaOrders)
        cuda = SimpleNamespace(runtime=SimpleNamespace(memGetInfo=lambda: (15 << 30, 16 << 30)),
                               Device=lambda: SimpleNamespace(pci_bus_id="0000:02:00.0"))
        gpu.cp = SimpleNamespace(cuda=cuda)
        with patch("src.services.exact_batch.sys.platform", "win32"), patch(
            "src.services.exact_batch._windows_free_bytes", return_value=9 << 30
        ) as board:
            gpu._reserve(6 << 30)
            board.assert_called_once_with("0000:02:00.0")
            with self.assertRaisesRegex(MemoryError, "device_reserve"):
                gpu._reserve(7 << 30)

    def test_adaptive_limits_respond_to_window_density_and_memory(self):
        self.assertEqual(account_limit(20, 50, available=16 << 30), 128)
        self.assertEqual(account_limit(252, 500, available=16 << 30), 16)
        self.assertEqual(account_limit(252, 500, observed_text=32 << 20, available=16 << 30), 5)
        self.assertEqual(account_limit(252, 500, available=(8 << 30) + (128 << 20)), 2)
        self.assertEqual(settlement_days(16, 500), 16)
        self.assertEqual(settlement_days(64, 1000), 2)

    def test_arena_keeps_entry_payloads_across_chunk_and_result_lifetimes(self):
        helper = golden.native_helpers.NativeBacktestKernelTests()
        days = helper._market_days()
        data = helper._dataset(days)
        # The first signal is executed after a chunk boundary.
        chunks = []
        for mask in (data.integers[:, 0] < 1, data.integers[:, 0] >= 1):
            cols = np.asfortranarray(data.integers[mask])
            cols[:, 0] -= cols[0, 0]
            chunks.append(PreparedDataset.opened(cols, np.asfortranarray(data.floats[mask]), data.sidecar))
        result, = replay_batch(chunks, [helper._runtime()], {}, None)
        self.assertTrue(result.same_ledger(quant_kernel.run_backtest(data, helper._runtime(), {})))
        entries = result.trades["entry_signal_features_json"]
        positions = result.positions["entry_signal_features_json"]
        del result
        self.assertIn('"entry_history"', entries[0])
        self.assertEqual(positions[0], entries[0])
        self.assertEqual(entries[1], "")

    def test_matching_infinities_are_not_valid_evidence(self):
        bad = SimpleNamespace(symbols=["A"], signals={"score": np.array([np.nan, np.inf])})
        self.assertEqual(first_difference(bad, bad), "signals.score[1]")

    def test_malformed_fills_and_repeated_account_rejected(self):
        fixture = golden.NativeNineStrategyGoldenTests()
        fixture.setUp()
        data = fixture.helper._dataset(fixture.helper._market_days())
        session = quant_kernel.create_backtest_session(fixture.helper._runtime(), {})
        with self.assertRaisesRegex(ValueError, "Invalid batch account"):
            quant_kernel.consume_exact_batch([session, session], data, lambda *_: None)
        with self.assertRaisesRegex(RuntimeError, "Non-finite"):
            quant_kernel.consume_exact_batch([session], data, lambda a, orders, *_: np.full((len(a) + len(orders), 8), np.nan))


@skipUnless(os.environ.get("QUANT_GPU_TEST") == "1", "requires CUDA and QUANT_GPU_TEST=1")
class ExactCudaTests(TestCase):
    def setUp(self):
        self.fixture = golden.NativeNineStrategyGoldenTests()
        self.fixture.setUp()
        self.fixture.SYMBOL_COUNT = 3
        self.device = CudaOrders(streams=2)

    def test_nine_strategies_both_markets_and_chunked_orders(self):
        for kind, dataset, runtime in self.fixture._cases():
            if kind == "support_resistance":
                # Third open inside the channel, later opens also exercise rejections.
                dataset.floats[6:9, 0] = 102.
            for market in ("US", "CN"):
                with self.subTest(kind=kind, market=market):
                    if market == "CN":
                        symbols = [f"{i+1:06d}.SZ" for i in range(len(dataset.sidecar["symbols"]))]
                        dataset.sidecar.update(symbols=symbols, exchanges=["XSHE"])
                        runtime["params"]["universe"] = dict(selection_mode="manual", symbols=symbols)
                    other = deepcopy(runtime)
                    other["params"]["signal"]["min_strength_score"] = 65.
                    chunks = []
                    for mask in (dataset.integers[:, 0] < 2, dataset.integers[:, 0] >= 2):
                        cols = np.asfortranarray(dataset.integers[mask])
                        cols[:, 0] -= cols[0, 0]
                        chunks.append(PreparedDataset.opened(cols, np.asfortranarray(dataset.floats[mask]),
                                                              dataset.sidecar))
                    runs = [runtime, other] if market == "US" else [other, runtime]
                    outputs = replay_batch(chunks, runs, {}, self.device)
                    self.assertGreater(sum(r.summary["trade_count"] for r in outputs), 0)
                    for result, rt in zip(outputs, runs, strict=True):
                        cpu = quant_kernel.run_backtest(dataset, rt, {})
                        self.assertIsNone(first_difference(cpu, result))

    def test_momentum_half_cent_and_ties_on_device(self):
        kind = "momentum_breakout"
        data = self.fixture.helper._dataset(self.fixture._stateless_days(kind)[:1])
        runtime = self.fixture._runtime(kind)
        runtime["params"]["signal"]["min_strength_score"] = 73.37
        # Component scores 100, 23.90, 100 straddle a cent boundary if
        # the middle multiply-add is rounded twice.
        data.floats[:, 3] = 10.2478
        data.floats[:, 5] = 300.
        data.floats[:, 9] = .2
        result, = replay_batch([data], [runtime], {}, self.device)
        np.testing.assert_equal(result.signals["strength_score"], [73.37] * 3)
        np.testing.assert_equal(result.signals["passes_threshold"], [True] * 3)
        np.testing.assert_equal(result.signals["strength_rank"], [1, 2, 3])
        self.assertEqual(self.device.signal_rows, 3)

    def test_wide_universe_rank_ties_and_padding(self):
        # More buyers than the shared workspace, with a non-power-of-two count.
        self.fixture.SYMBOL_COUNT = 1031
        kind = "mean_reversion"
        data = self.fixture.helper._dataset(self.fixture._stateless_days(kind)[:1])
        data.floats[:, 25] = -4.
        result, = replay_batch([data], [self.fixture._runtime(kind)], {}, self.device)
        np.testing.assert_equal(result.signals["strength_rank"], result.signals["instrument_id"])
        self.assertEqual(len(result.signals["strength_rank"]), 1031)

    def test_only_immutable_market_is_reused_across_account_batches(self):
        helper = self.fixture.helper
        data = helper._dataset(helper._market_days())
        runtime = helper._runtime()
        data.integers.flags.writeable = data.floats.flags.writeable = False
        for _ in range(2):
            replay_batch([data], [runtime] * 2, {}, self.device, block_sessions=1)
        stats = self.device.metrics()
        self.assertEqual((stats["market_uploads"], stats["market_hits"], stats["signal_blocks"]), (1, 1, 6))
        self.assertEqual(stats["market_bytes"], data.integers.nbytes + data.floats.nbytes)
        data.floats.flags.writeable = True
        data.floats[:, 5] = 0.
        result, = replay_batch([data], [runtime], {}, self.device)
        self.assertTrue(quant_kernel.run_backtest(data, runtime, {}).same_ledger(result))
        self.assertEqual(self.device.market_uploads, 2)

    def test_device_disagreement_rejects_entire_verification_group(self):
        helper = self.fixture.helper
        data = helper._dataset(helper._market_days())
        generate = self.device.generate_signals

        def corrupt(*args):
            values = generate(*args)
            values[-1, 1] = np.nextafter(values[-1, 1], np.inf)
            return values

        group = VerificationBatch(2)
        group.device = self.device
        with patch.object(self.device, "generate_signals", side_effect=corrupt), ThreadPoolExecutor(2) as pool:
            sessions = [quant_kernel.create_backtest_session(helper._runtime(), {}) for _ in range(2)]
            list(pool.map(lambda i: group.sync(i, sessions[i], {"hash": 1}, data), range(2)))
        self.assertEqual(group.evidence()["actual"], "cpu")
        self.assertIn("ledger_mismatch:Device signal mismatch at account 1", group.reason)
        self.assertIn("field strength", group.reason)
        self.assertEqual(self.device.blocks, 0)

    def test_market_reserve_failure_precedes_dispatch(self):
        helper = self.fixture.helper
        with patch.object(self.device, "_memory_info", return_value=(2 << 30, 16 << 30)):
            with self.assertRaises(DeviceFailure):
                replay_batch([helper._dataset(helper._market_days())], [helper._runtime()], {}, self.device)
        self.assertEqual(self.device.signal_blocks, 0)
        self.assertEqual(self.device.market_bytes, 0)


    def test_future_price_changes_cannot_change_earlier_decisions(self):
        for kind, dataset, runtime in self.fixture._cases():
            with self.subTest(strategy=kind):
                past = dataset.integers[:, 0] < 60
                prefix = PreparedDataset.opened(np.asfortranarray(dataset.integers[past]),
                    np.asfortranarray(dataset.floats[past]), dataset.sidecar)
                expected = quant_kernel.run_backtest(prefix, runtime, {})
                dataset.floats[~past, :5] *= 1.25
                observed, = replay_batch([dataset], [runtime], {}, self.device)
                for name in ("signals", "trades", "equity", "positions"):
                    actual = getattr(observed, name)
                    count = np.count_nonzero(actual["session_index"] < 60)
                    for column, values in getattr(expected, name).items():
                        part = actual[column]
                        if isinstance(values, np.ndarray):
                            np.testing.assert_equal(values, part[:count])
                        else:
                            self.assertEqual(list(values), list(part)[:count])

    def test_dynamic_universe_exits_and_event_block(self):
        from backend.tests.test_event_risk_execution import calendar, context, revision
        helper = self.fixture.helper
        runtime = helper._runtime()
        runtime["params"]["universe"]["policy"] = helper._universe_policy()
        days = []
        for i in range(22):
            day = date(2025, 4, 1) + timedelta(days=i)
            quote = helper._momentum_snapshot(day, 1, signal=i == 19)
            if i >= 20:
                quote.update(open=8. if i == 21 else 10., close=8., close_unadjusted=4., ret_20d=-.1, volume=100.)
            days.append((day, {"S01": quote}))
        data = helper._dataset(days)
        a, b = replay_batch([data], [runtime, runtime], {}, self.device)
        self.assertEqual(a.trades["session_index"].tolist(), [20, 21])
        self.assertEqual(a.universe_membership["eligible_count"][-3:].tolist(), [1, 0, 0])
        self.assertIsNone(first_difference(a, b))
        self.assertIsNone(first_difference(quant_kernel.run_backtest(data, runtime, {}), b))

        dates = [date.fromisoformat(r["date"]) for r in calendar() if "2025-11-20" <= r["date"] <= "2025-12-31"]
        data = helper._dataset([(d, {"S01": helper._momentum_snapshot(d, 1, signal=True)}) for d in dates])
        options = dict(initial_cash=1000., commission_bps=100., commission_min=1., slippage_bps=100.,
                       event_risk=context([revision()]))
        runtime = helper._runtime()
        guarded, = replay_batch([data], [runtime], options, self.device)
        self.assertEqual(guarded.trades["reason"][1], "event_risk_exit")
        self.assertGreater(guarded.summary["event_risk_blocked_entries"], 0)
        self.assertIsNone(first_difference(quant_kernel.run_backtest(data, runtime, options), guarded))

    def test_support_risk_sizing_matches_native_fused_denominator(self):
        account = np.array([[0., 0., 1., 99315.92405411048, 0., 0., 6., .15, 5., 2., 10., .007]])
        order = np.array([[16.6649172451733, 0., 0., 1., 1., 1., 16.4976236825, 17.4654797875,
                           15.9003237039, 17.3907801138, 1., .8]])
        _, fill = self.device(account, order, np.empty((0, 5)), True)
        self.assertEqual(fill[0], 854.6542373455471)
        self.assertEqual(fill[6], 85051.81068093127)

    def test_multi_day_blocks_check_intermediate_marks_and_fills(self):
        helper = self.fixture.helper
        data = helper._dataset(helper._market_days())
        runtime = helper._runtime()
        reference = quant_kernel.run_backtest(data, runtime, {})
        results = replay_batch([data], [runtime] * 3, {}, self.device, block_sessions=2)
        self.assertEqual((self.device.sessions, self.device.blocks), (3, 2))
        self.assertTrue(all(reference.same_ledger(r) for r in results))

        for row, column, label in ((1, 2, "daily"), (3, 0, "fill")):
            def corrupt(accounts, orders, events, reset, days):
                values = self.device(accounts, orders, events, reset, days)
                values[row, column] = np.nextafter(values[row, column], np.inf)
                return values

            with self.assertRaisesRegex(RuntimeError, f"Device {label} mismatch at account 0, session 1"):
                replay_batch([data], [runtime], {}, corrupt)

    def test_device_marks_held_positions_without_orders_and_resets_for_new_batch(self):
        accounts = np.tile([0., 0., 1., 1000., 0., 0., 1., .5, 0., 0., 0., .01], (4, 1))
        accounts[:, :3] += np.arange(4)[:, None]
        orders = np.tile([10., 1., 10., 1., 1., 1., 0., 0., 0., 0., 0., 0.], (4, 1))
        self.device(accounts, orders, np.empty((0, 5)), True)
        accounts[:, :3] = 0.
        accounts[:, 3] = 2000.  # Only meaningful at reset.
        accounts[:, 4:6] = np.arange(4)[:, None] + [0., 1.]
        events = np.tile([1., 0., 10., 8., 0.], (4, 1))
        events[:, 3] += np.arange(4)
        daily = self.device(accounts, orders[:0], events, False)
        np.testing.assert_equal(daily[:, 2], [900., 950., 1000., 1050.])
        np.testing.assert_equal(daily[:, 6], [.1, .05, 0., 0.])
        accounts[:, 4:6] = 0.
        fresh = self.device(accounts, orders[:0], events[:0], True)
        np.testing.assert_equal(fresh, np.tile([2000., 0., 2000., 2000., 0., 0., 0., 0.], (4, 1)))
        self.assertEqual(self.device.sessions, 3)
        self.assertEqual(self.device.resident_bytes, 4 * 10 * 8)

    def test_memory_failure_after_dispatch_never_replays_a_partial_day(self):
        def fail(*args):
            self.device.dispatched = True
            raise MemoryError()

        with patch.object(self.device, "_run", side_effect=fail) as run:
            with self.assertRaises(DeviceFailure):
                self.device(np.ones((2, 12)), np.empty((0, 12)), np.empty((0, 5)), True)
        run.assert_called_once()
        self.assertEqual(self.device.retries, 0)

    def test_device_memory_pressure_splits_once(self):
        helper = self.fixture.helper
        data = helper._dataset(helper._market_days())
        runtime = helper._runtime()
        run = self.device._run

        def constrained(accounts, orders, events, reset, offset, days):
            if len(accounts) > days:
                raise MemoryError()
            return run(accounts, orders, events, reset, offset, days)

        with patch.object(self.device, "_run", side_effect=constrained):
            outputs = replay_batch([data], [runtime, runtime], {}, self.device)
        self.assertGreater(self.device.retries, 0)
        for output in outputs:
            self.assertIsNone(first_difference(quant_kernel.run_backtest(data, runtime, {}), output))

    def test_actions_missing_bar_and_deferred_receivable(self):
        helper = self.fixture.helper
        days, terms, options = helper._merger_market()
        dataset = helper._dataset(days)
        dataset.sidecar["merger_settlements"] = [terms]
        runtime = helper._runtime()
        result, = replay_batch([dataset], [runtime], options, self.device)
        self.assertEqual(result.equity["cash"][-1], 600.)
        self.assertIsNone(first_difference(quant_kernel.run_backtest(dataset, runtime, options), result))
        days = helper._market_days()
        del days[2][1]["AAA"]
        dataset = helper._dataset(days, split_adjustments=[["2025-01-03", 1, 2.]])
        opts = dict(initial_cash=1000., commission_bps=0., commission_min=0., slippage_bps=0.)
        result, = replay_batch([dataset], [runtime], opts, self.device)
        np.testing.assert_equal(result.equity["equity"], [1000., 950., 950.])

    def test_shared_batch_only_publishes_after_all_accounts_match(self):
        helper = self.fixture.helper
        days = helper._market_days()
        chunks = [helper._dataset(days[:1]), helper._dataset(days[1:])]
        for data in chunks:
            data.integers.flags.writeable = data.floats.flags.writeable = False
        runtime = helper._runtime()
        group = VerificationBatch(2)

        def one(i):
            options = dict(start_date=date(2025, 1, 1), slippage_bps=float(i))
            cpu = quant_kernel.create_backtest_session(runtime, options)
            candidate = quant_kernel.create_backtest_session(runtime, options)
            for index, data in enumerate(chunks):
                group.sync(i, candidate, {"hash": index}, data, cpu_session=cpu)
            group.sync(i, candidate, None, cpu.finish())
            return group.evidence()

        with ThreadPoolExecutor(2) as pool:
            a, b = pool.map(one, range(2))
        self.assertEqual(a, b)
        self.assertEqual(a["actual"], "hybrid_verified", a)
        self.assertEqual(a["checked_chunks"], 2)
        self.assertEqual(a["accounts"], 2)
        self.assertGreater(a["orders"], 0)
