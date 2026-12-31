from __future__ import annotations

from datetime import date
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from src.services.backtest_engine import run_backtest
from src.services.strategy_registry import build_strategy_catalog


class BacktestRuntimeOverrideTests(unittest.TestCase):
    def test_frozen_support_persistence_uses_consumed_window_and_snapshot_identity(self) -> None:
        db = MagicMock()
        strategy = SimpleNamespace(id='strategy', version=1, strategy_type='support_resistance')
        run = SimpleNamespace(id='run', strategy_version=1)
        db.get.side_effect = [strategy, run, run]
        runtime = {'strategy_type': 'support_resistance', 'params': {
            'universe': {'symbols': ['LIVE']}, 'execution': {}, 'risk': {}}}
        resolved = SimpleNamespace(membership_semantics='current_active_snapshot', manifest=lambda: {'instrument_count': 99})
        manifest = {'date_range': ['2022-11-27', '2025-12-31'], 'instrument_ids': [1],
            'universe': {'instrumentIds': [1]}, 'universe_membership_semantics': 'resolved_instrument_set'}
        supplied = {'artifact_dataset_path': 'frozen', 'manifest': manifest, 'content_sha256': 'snapshot-a'}
        pipeline = MagicMock(start=date(2022, 11, 27), end=date(2024, 12, 31), loaded_symbols={'FROZEN'})
        with patch('src.services.backtest_engine.build_runtime_payload', return_value=runtime), \
                patch('src.services.backtest_engine.resolve_backtest_universe', return_value=resolved), \
                patch('src.services.backtest_engine.build_strategy_catalog', return_value=[{'strategy_type': 'support_resistance', 'algorithm_revision': 1}]), \
                patch('src.services.backtest_engine.acquire_market_data_read_lock'), \
                patch('src.services.backtest_engine._load_prepared_dataset', return_value=(pipeline, manifest, {}, None)), \
                patch('src.services.backtest_engine.quant_kernel.create_backtest_session'), \
                patch('src.services.backtest_engine.persist_native_result'), \
                patch('src.services.backtest_engine._native_support_state'), \
                patch('src.services.backtest_engine.persist_support_resistance_run', side_effect=RuntimeError('captured persistence')) as persist, \
                self.assertRaisesRegex(RuntimeError, 'captured persistence'):
            run_backtest(db, 'strategy', date(2024, 1, 1), date(2024, 12, 31),
                universe_symbols=['LIVE'], existing_run_id='run', prepared_dataset=supplied)
        self.assertEqual(persist.call_args.kwargs['symbols'], ['FROZEN'])
        self.assertEqual(persist.call_args.kwargs['coverage_start'], date(2022, 11, 27))
        self.assertEqual(persist.call_args.kwargs['coverage_end'], date(2024, 12, 31))
        self.assertEqual(persist.call_args.kwargs['research_input_fingerprint'], 'snapshot-a')
        self.assertEqual(run.config_snapshot['universe_resolution']['instrument_count'], 1)

    def test_public_entrypoint_normalizes_runtime_override(self) -> None:
        db = MagicMock()
        revision = next(item["algorithm_revision"] for item in build_strategy_catalog() if item["strategy_type"] == "trend")
        db.get.return_value = SimpleNamespace(id="strategy", strategy_key="trend", name="Trend", version=1, status="draft", strategy_type="trend", algorithm_revision=revision, params={"invalid_later_configuration": True})
        override = {"risk": {"position_size_pct": 0.07}}
        with (
            patch(
                "src.services.strategy_registry.normalize_strategy_params",
                return_value=override,
            ) as normalize,
            patch(
                "src.services.backtest_engine.normalize_point_in_time_policy",
                return_value={"enabled": True},
            ),
            self.assertRaisesRegex(ValueError, "provide universe_symbols or universe_policy"),
        ):
            run_backtest(
                db,
                "strategy",
                date(2026, 1, 5),
                date(2026, 1, 6),
                universe_symbols=["AAPL"],
                universe_policy={"enabled": True},
                runtime_params_override=override,
            )

        normalize.assert_called_once_with("trend", override, None)

    def test_maintenance_lock_is_acquired_before_dataset_read(self) -> None:
        db = MagicMock()
        strategy = SimpleNamespace(id="strategy", version=1, strategy_type="trend")
        run = SimpleNamespace(id="run", strategy_version=1)
        db.get.side_effect = [strategy, run, run]
        runtime = {
            "strategy_type": "trend",
            "params": {"universe": {"symbols": ["AAPL"]}, "execution": {}},
        }
        resolved = SimpleNamespace(
            membership_semantics="current_active_snapshot",
            instrument_ids=[1],
            manifest=lambda: {"instrument_ids": [1]},
        )
        events: list[str] = []

        def acquire_lock(*_args, **_kwargs) -> None:
            events.append("lock")

        def load_dataset(*_args, **_kwargs):
            events.append("dataset")
            raise RuntimeError("stop after ordering check")

        with (
            patch("src.services.backtest_engine.build_runtime_payload", return_value=runtime),
            patch("src.services.backtest_engine.resolve_backtest_universe", return_value=resolved),
            patch(
                "src.services.backtest_engine.build_strategy_catalog",
                return_value=[{"strategy_type": "trend", "algorithm_revision": "test"}],
            ),
            patch(
                "src.services.backtest_engine.acquire_market_data_read_lock",
                side_effect=acquire_lock,
            ) as lock,
            patch(
                "src.services.backtest_engine._load_prepared_dataset",
                side_effect=load_dataset,
            ),
            self.assertRaisesRegex(RuntimeError, "ordering check"),
        ):
            run_backtest(
                db,
                "strategy",
                date(2026, 1, 5),
                date(2026, 1, 6),
                universe_symbols=["AAPL"],
                existing_run_id="run",
            )

        self.assertEqual(events, ["lock", "dataset"])
        lock.assert_called_once_with(db, allow_draining=True, required_scope='full')


if __name__ == "__main__":
    unittest.main()
