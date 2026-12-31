from datetime import UTC, date, datetime
import math
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from src.services.backtest_benchmark_service import (
    BenchmarkDataError, benchmark_metrics, equity_statistics, load_benchmark_input,
)


def benchmark_input():
    return {"symbol": "SPY", "instrument_id": 29899, "source": "eod_bars.close_fa",
        "price_basis": "forward_adjusted_close", "date_range": ["2025-01-02", "2025-01-06"],
        "windows": [["2025-01-02", "2025-01-06"]], "data_sha256": "frozen",
        "closes": [["2025-01-02", 100.0], ["2025-01-03", 110.0], ["2025-01-06", 90.0]]}


def result():
    timestamps = [int(datetime(2025, 1, day, 21, tzinfo=UTC).timestamp() * 1_000_000) for day in (2, 3, 6)]
    return SimpleNamespace(summary={"total_return": .2},
        equity={"timestamp_us": timestamps, "equity": [1000., 1100., 1200.]})


class BacktestBenchmarkTests(unittest.TestCase):
    def test_delisting_write_off_is_not_added_back_as_a_counterfactual(self):
        from src.services.backtest_engine import _native_research_metrics
        native = SimpleNamespace(symbols=[], summary={"delisting_zero_write_off": 450.},
            trades={key: [] for key in ("instrument_id", "symbol_id", "gross_notional", "net_cash_flow",
                "reason", "side", "quantity", "position_quantity_before", "position_quantity_after")},
            equity={"positions_json": ["{}", "{}"], "equity": [1000., 550.], "gross_exposure": [450., 0.], "drawdown": [0., .45]})
        metrics = _native_research_metrics(native, 1000.)
        self.assertEqual(metrics["closed_batch_count"], 0)
        for key in ("win_rate", "profit_factor"):
            self.assertIsNone(metrics[key])
            self.assertEqual(metrics["metric_unavailable_reasons"][key], "no_closed_trades")
        self.assertIsNone(metrics["delisting_last_close_sensitivity"])
        self.assertEqual(metrics["metric_unavailable_reasons"]["delisting_last_close_sensitivity"],
            "counterfactual_not_simulated")
        self.assertEqual(metrics["annualized_return"], .55 ** 252 - 1)

    def test_native_artifact_and_persistence_levels_finish_with_same_formal_metrics(self):
        import quant_kernel
        from uuid import UUID, uuid4
        from sqlalchemy import create_engine
        from sqlalchemy.orm import Session
        from backend.tests.test_native_backtest_kernel import NativeBacktestKernelTests
        from src.models.tables import Base, Instrument, Strategy, StrategyRun
        from src.services.backtest_engine import run_backtest
        from src.services.native_replay import NativeArchive, guard_replay_windows, replay_run
        from src.services.strategy_registry import build_strategy_catalog
        from src.research import artifact_trial

        helper = NativeBacktestKernelTests()
        runtime = helper._runtime()
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        with Session(engine) as db, tempfile.TemporaryDirectory() as directory:
            db.add_all([Instrument(id=identity, share_class_figi=f"TEST-{identity}", ticker_canonical=symbol,
                exchange="XNAS", asset_type="CS") for identity, symbol in ((1, "AAA"), (2, "BBB"))])
            strategy = Strategy(strategy_key="benchmark-test", name="Benchmark test", strategy_type=runtime["strategy_type"],
                params=runtime["params"], version=1, status="draft",
                algorithm_revision=next(item["algorithm_revision"] for item in build_strategy_catalog()
                    if item["strategy_type"] == runtime["strategy_type"]))
            db.add(strategy); db.commit()
            manifest = {"date_range": ["2025-01-01", "2025-12-31"], 'instrument_ids': [1, 2],
                'universe': {'instrumentIds': [1, 2]}, 'universe_membership_semantics': 'resolved_instrument_set'}
            supplied = {"manifest": manifest, "artifact_dataset_path": "frozen", "content_sha256": "frozen"}
            benchmark = {**benchmark_input(), "closes": [[f"2025-01-0{day}", 100. + day] for day in (1, 2, 3)]}
            resolved = SimpleNamespace(membership_semantics="current_active_snapshot", manifest=lambda: {"instrument_count": 900})

            def pipeline(*_args, **_kwargs):
                value = MagicMock()
                value.start, value.end = date(2025, 1, 1), date(2025, 1, 3)
                value.loaded_symbols = {'AAA', 'BBB'}
                value.__iter__.side_effect = lambda: iter([SimpleNamespace(dataset=helper._dataset(helper._market_days()), manifest=manifest)])
                value.benchmark_input.return_value = benchmark
                return value, manifest, None, None

            # Advance only inside the two archive calls and native daily callbacks.
            clock = 0.0

            class TimedArchive(NativeArchive):
                def consume(self, dataset):
                    nonlocal clock
                    clock += .025
                    super().consume(dataset)

                def finish(self, *args):
                    nonlocal clock
                    clock += .035
                    return super().finish(*args)

            def progress(event):
                nonlocal clock
                if event["phase"] == "running":
                    clock += .002

            saved = []
            with patch("src.services.native_replay.archive_root", return_value=Path(directory) / "archive"), \
                    patch("src.services.backtest_engine.resolve_effective_backtest_intra_run_threads", return_value=4), \
                    patch("src.services.backtest_engine.NativeArchive", TimedArchive), \
                    patch("src.services.backtest_engine.perf_counter", lambda: clock), \
                    patch("src.services.backtest_engine.resolve_backtest_universe", return_value=resolved), \
                    patch("src.services.backtest_engine.acquire_market_data_read_lock"), \
                    patch("src.services.backtest_engine._load_prepared_dataset", side_effect=pipeline), \
                    patch("src.services.backtest_engine.load_benchmark_input", side_effect=AssertionError("live benchmark read")):
                for level in ("summary", "full"):
                    completed = run_backtest(db, strategy.id, date(2025, 1, 1), date(2025, 1, 3),
                        initial_cash=1000., benchmark_symbol="SPY", universe_symbols=["AAA", "BBB"],
                        persist_level=level, prepared_dataset=supplied, progress_callback=progress)
                    run = db.get(StrategyRun, UUID(completed.run_id))
                    self.assertEqual(run.status, "completed")
                    perf = run.summary_metrics["performance"]
                    self.assertEqual(perf["native_kernel_ms"], 6.0)
                    self.assertEqual(perf["chunk_compute_ms"][0]["compute_ms"], 6.0)
                    self.assertEqual(perf["replay_archive_consume_ms"], 25.0)
                    self.assertEqual(perf["replay_archive_finish_ms"], 35.0)
                    self.assertEqual(perf["engine_total_ms"], 66.0)
                    self.assertEqual(run.config_snapshot['universe_resolution']['instrument_ids'], [1, 2])
                    self.assertEqual(run.config_snapshot['run_options']['intra_run_threads'], 1)
                    self.assertEqual(run.summary_metrics['performance']['effective_intra_run_threads'], 1)
                    self.assertEqual(run.config_snapshot['universe_resolution']['research_input_fingerprint'], 'frozen')
                    self.assertEqual(run.summary_metrics['universe_size'], 2)
                    self.assertEqual(run.summary_metrics['symbols_loaded'], ['AAA', 'BBB'])
                    saved.append(run.summary_metrics)
                self.assertNotEqual(saved[0]['replay_manifest'], saved[1]['replay_manifest'])
                self.assertEqual(saved[0]['replay_input_sha256'], saved[1]['replay_input_sha256'])
                self.assertTrue(replay_run(run)["matched"])
                from src.research.service import ResearchError
                with patch("src.services.research_read_service.sealed_windows",
                           return_value=[(date(2025, 12, 1), date(2025, 12, 1))]):
                    with self.assertRaises(ResearchError) as blocked:
                        guard_replay_windows(db, run)
                    self.assertEqual(blocked.exception.code, "sealed_holdout")
                with patch.dict(run.summary_metrics, {"benchmark_points": -1}):
                    self.assertEqual("benchmark.benchmark_points", replay_run(run)["first_difference"])
                artifact = SimpleNamespace(strategy_type=runtime["strategy_type"], id="artifact", algorithm_revision=1,
                    manifest={"kernel_version": quant_kernel.KERNEL_VERSION, "abi_version": quant_kernel.ABI_VERSION,
                        "build_id": quant_kernel.BUILD_ID})
                experiment = SimpleNamespace(id=uuid4(), research_topic_id="topic", spec={"initialCash": 1000.,
                    "name": "Benchmark test", "benchmarkSymbol": "SPY"},
                    run_manifest={"runtimeArtifactId": "artifact", "universe": {"instrumentIds": [1, 2], "symbols": ["AAA", "BBB"]}})
                trial = SimpleNamespace(id=uuid4(), params=runtime["params"], cost_config={},
                    window_start=date(2025, 1, 1), window_end=date(2025, 1, 3))
                native = quant_kernel.run_backtest(helper._dataset(helper._market_days()), runtime, {"initial_cash": 1000.})
                with patch.object(artifact_trial, "require_artifact", return_value=artifact), \
                        patch.object(artifact_trial, "prepared_for_experiment", return_value=supplied), \
                        patch.object(artifact_trial, "storage_root", return_value=Path(directory)), \
                        patch.object(artifact_trial, "cancelled", return_value=False), \
                        patch.object(artifact_trial, "run_backtest", return_value=native), \
                        patch.object(artifact_trial, "digest", return_value="evidence"):
                    metrics, _ = artifact_trial.execute_trial(db, trial, experiment)
                    saved.append(metrics)
            for metrics in saved:
                self.assertIsNone(metrics["delisting_last_close_sensitivity"])
                self.assertEqual(metrics["metric_unavailable_reasons"]["delisting_last_close_sensitivity"],
                    "counterfactual_not_simulated")
            for key in ("benchmark_total_return", "benchmark_sharpe", "benchmark_max_drawdown", "excess_return", "sharpe",
                    "benchmark_source", "comparison_curves", "metric_unavailable_reasons",
                    "closed_batch_count", "win_rate", "profit_factor"):
                self.assertEqual(saved[0][key], saved[1][key], key)
                self.assertEqual(saved[0][key], saved[2][key], key)
        engine.dispose()

    def test_benchmark_uses_exact_equity_dates_and_existing_daily_statistic_definitions(self):
        metrics, snapshots = benchmark_metrics(benchmark_input(), result(), 1000.)
        self.assertAlmostEqual(metrics["benchmark_total_return"], -.1)
        self.assertAlmostEqual(metrics["excess_return"], .3)
        self.assertAlmostEqual(metrics["benchmark_max_drawdown"], 2 / 11)
        self.assertAlmostEqual(metrics["benchmark_sharpe"], -9 / 31 * math.sqrt(252))
        self.assertAlmostEqual(metrics["benchmark_annualized_return"], .9 ** 126 - 1)
        self.assertEqual(metrics["benchmark_source"]["price_basis"], "forward_adjusted_close")
        self.assertNotIn("closes", metrics["benchmark_source"])
        self.assertEqual(snapshots[result().equity["timestamp_us"][0]]["benchmark_return"], 0.)
        self.assertAlmostEqual(snapshots[result().equity["timestamp_us"][-1]]["benchmark_excess_return"], .3)

    def test_missing_session_or_invalid_benchmark_is_a_technical_error(self):
        benchmark = benchmark_input()
        benchmark["closes"].pop(1)
        with self.assertRaises(BenchmarkDataError) as missing:
            benchmark_metrics(benchmark, result(), 1000.)
        self.assertEqual(missing.exception.code, "benchmark_data_incomplete")
        for invalid in (0., -1., float("inf"), float("nan")):
            benchmark = benchmark_input()
            benchmark["closes"][0][1] = invalid
            with self.subTest(invalid=invalid), self.assertRaises(BenchmarkDataError) as failure:
                benchmark_metrics(benchmark, result(), 1000.)
            self.assertEqual(failure.exception.code, "benchmark_data_invalid")

    def test_depleted_equity_does_not_generate_a_complex_annual_return(self):
        for final in (-0.75, 0.):
            stats = equity_statistics([100.] * 5 + [final], 100.)
            self.assertIsNone(stats["annualized_return"])
            self.assertEqual(stats["metric_unavailable_reasons"]["annualized_return"], "nonpositive_terminal_equity")

    def test_zero_variance_is_unavailable_not_execution_failure(self):
        stats = equity_statistics([1000., 1000., 1000.], 1000.)
        self.assertIsNone(stats["sharpe"])
        self.assertEqual(stats["metric_unavailable_reasons"]["sharpe"], "zero_return_variance")
        self.assertEqual(stats["annualized_return"], 0.)
        benchmark = benchmark_input()
        benchmark["closes"] = [[day, 100.] for day, _ in benchmark["closes"]]
        metrics, _ = benchmark_metrics(benchmark, result(), 1000.)
        self.assertIsNone(metrics["benchmark_sharpe"])
        self.assertEqual(metrics["metric_unavailable_reasons"]["benchmark_sharpe"], "zero_return_variance")
        self.assertEqual(metrics["excess_return"], .2)

    def test_loader_resolves_one_identity_and_reads_only_approved_windows(self):
        db = MagicMock()
        first, last = date(2024, 1, 2), date(2025, 1, 2)
        query_one, query_two = MagicMock(), MagicMock()
        query_one.mappings.return_value = [{"dt_ny": first, "close_fa": 100.}]
        query_two.mappings.return_value = [{"dt_ny": last, "close_fa": 110.}]
        db.execute.side_effect = [query_one, query_two]
        with patch("src.services.backtest_benchmark_service.resolve_backtest_universe",
                return_value=SimpleNamespace(instrument_ids=[29899])):
            data = load_benchmark_input(db, " spy ", first, last,
                windows=[(first, first), (last, last)], expected_dates=[first, last])
        self.assertEqual(data["closes"], [["2024-01-02", 100.], ["2025-01-02", 110.]])
        self.assertEqual(data["instrument_id"], 29899)
        self.assertEqual(len(data["data_sha256"]), 64)
        self.assertEqual([call.args[1] for call in db.execute.call_args_list], [
            {"instrument_id": 29899, "start_date": first, "end_date": first},
            {"instrument_id": 29899, "start_date": last, "end_date": last}])
        db.commit.assert_not_called()

    def test_loader_rejects_ambiguous_identity_and_missing_adjustment(self):
        db = MagicMock()
        day = date(2025, 1, 2)
        with patch("src.services.backtest_benchmark_service.resolve_backtest_universe",
                return_value=SimpleNamespace(instrument_ids=[1, 2])):
            with self.assertRaises(BenchmarkDataError) as ambiguous:
                load_benchmark_input(db, "SPY", day, day)
        self.assertEqual(ambiguous.exception.code, "benchmark_identity_ambiguous")
        db.execute.assert_not_called()
        db.execute.return_value.mappings.return_value = [{"dt_ny": day, "close_fa": None}]
        with self.assertRaises(BenchmarkDataError) as adjustment:
            load_benchmark_input(db, "SPY", day, day, instrument_id=1)
        self.assertEqual(adjustment.exception.code, "benchmark_data_invalid")


if __name__ == "__main__":
    unittest.main()
