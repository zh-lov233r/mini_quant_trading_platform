from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
import unittest
from uuid import uuid4

from sqlalchemy import create_engine, func, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from src.models.tables import (
    Base,
    Instrument,
    PortfolioSnapshot,
    Signal,
    Strategy,
    StrategyRun,
    Transaction,
)
from src.services.native_result_repository import (
    NativeResultValidationError,
    _prepared_rows,
    persist_native_result,
)
from src.services.backtest_engine import (
    _closed_batch_metrics,
    _native_research_metrics,
    _native_universe_membership,
)
from src.services.backtest_benchmark_service import benchmark_metrics


def _timestamp_us() -> int:
    return int(datetime(2025, 1, 2, 21, tzinfo=UTC).timestamp() * 1_000_000)


def _result(*, signal_reason: str = "native buy") -> SimpleNamespace:
    timestamp_us = _timestamp_us()
    return SimpleNamespace(
        symbols=["AAA"],
        signals={
            "timestamp_us": [timestamp_us],
            "instrument_id": [101],
            "symbol_id": [0],
            "action": [1],
            "score": [75.5],
            "reason": [signal_reason],
            "metadata_json": ['{"strength":75.5}'],
        },
        trades={
            "signal_timestamp_us": [timestamp_us],
            "execution_timestamp_us": [timestamp_us + 1_000_000],
            "execution_date_ordinal": [date(2025, 1, 3).toordinal()],
            "instrument_id": [101],
            "symbol_id": [0],
            "side": [1],
            "quantity": [10.0],
            "price": [25.0],
            "fee": [1.0],
            "reference_price": [24.95],
            "slippage_bps": [20.0],
            "slippage_cost": [0.5],
            "gross_notional": [250.0],
            "net_cash_flow": [-251.0],
            "reason": [signal_reason],
            "setup_id": ["setup-1"],
            "stage_index": [1],
            "stage_key": ["candidate"],
            "stage_target_pct": [0.25],
            "position_quantity_before": [0.0],
            "position_quantity_after": [10.0],
            "position_average_entry_price_after": [25.0],
            "entry_signal_features_json": ['{"entry_history":[{"stage_index":1}]}'],
        },
        equity={
            "timestamp_us": [timestamp_us, timestamp_us + 86_400_000_000],
            "cash": [1_000.0, 749.0],
            "equity": [1_000.0, 1_010.0],
            "gross_exposure": [0.0, 261.0],
            "drawdown": [0.0, 0.0],
            "positions_json": ["{}", '{"AAA":{"instrument_id":101,"quantity":10.0,"market_value":261.0}}'],
            "metrics_json": ['{"session":1}', '{"session":2}'],
        },
        universe_membership={
            "date_ordinal": [date(2025, 1, 2).toordinal(), date(2025, 1, 3).toordinal()],
            "eligible_count": [1, 0],
            "excluded_asset_type": [0, 0],
            "excluded_exchange": [0, 0],
            "excluded_before_listing": [0, 0],
            "excluded_after_delisting": [0, 1],
            "excluded_price": [0, 0],
            "excluded_liquidity": [0, 0],
            "excluded_history": [0, 0],
        },
    )


class NativeResultRepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.instrument = Instrument(
            id=101,
            share_class_figi="BBG000NATIVE",
            ticker_canonical="AAA",
            exchange="XNYS",
            asset_type="CS",
            currency="USD",
            market="stocks",
        )
        self.strategy = Strategy(
            strategy_key="native-persist",
            name="native-persist",
            strategy_type="trend",
            params={},
            status="active",
        )
        self.db.add_all([self.instrument, self.strategy])
        self.db.flush()
        self.run = StrategyRun(
            strategy_id=self.strategy.id,
            strategy_version=1,
            mode="backtest",
            status="running",
            window_start=date(2025, 1, 1),
            window_end=date(2025, 1, 3),
            initial_cash=1_000,
        )
        self.db.add(self.run)
        self.db.commit()

    def tearDown(self) -> None:
        self.db.close()
        self.engine.dispose()

    def _counts(self) -> tuple[int, int, int]:
        return (
            self.db.scalar(select(func.count()).select_from(Signal)),
            self.db.scalar(select(func.count()).select_from(Transaction)),
            self.db.scalar(select(func.count()).select_from(PortfolioSnapshot)),
        )

    def test_full_persistence_is_idempotent_and_preserves_typed_audit(self) -> None:
        performance = {}
        stats = persist_native_result(
            self.db,
            run_id=self.run.id,
            strategy_id=self.strategy.id,
            result=_result(),
            persist_level="full",
            performance=performance,
        )
        self.db.commit()
        self.assertEqual((stats.signals, stats.transactions, stats.snapshots), (1, 1, 2))
        self.assertEqual(self._counts(), (1, 1, 2))
        self.assertEqual(
            set(performance),
            {
                "native_detail_validation_ms",
                "native_detail_delete_ms",
                "signal_persist_ms",
                "transaction_persist_ms",
                "snapshot_persist_ms",
            },
        )
        transaction = self.db.scalars(select(Transaction)).one()
        self.assertEqual(transaction.meta["setup_id"], "setup-1")
        self.assertEqual(transaction.meta["entry_signal_features"]["entry_history"][0]["stage_index"], 1)

        persist_native_result(
            self.db,
            run_id=self.run.id,
            strategy_id=self.strategy.id,
            result=_result(signal_reason="retry"),
            persist_level="full",
        )
        self.db.commit()
        self.assertEqual(self._counts(), (1, 1, 2))
        self.assertEqual(self.db.scalars(select(Signal)).one().reason, "retry")

    def test_continuous_fractional_quantity_is_not_quantized_or_dropped(self) -> None:
        quantity = 2.835704595607984e-15
        result = _result()
        result.trades["quantity"] = [quantity]
        _, rows, _ = _prepared_rows(self.db, run_id=self.run.id,
            strategy_id=self.strategy.id, result=result, persist_level="full")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][7], quantity)
        self.assertEqual(str(Transaction.qty.type.compile(dialect=postgresql.dialect())), "NUMERIC")
        for invalid in (0., -quantity, float("nan"), float("inf"), 1e12):
            with self.subTest(quantity=invalid):
                result.trades["quantity"] = [invalid]
                with self.assertRaises(NativeResultValidationError):
                    _prepared_rows(self.db, run_id=self.run.id,
                        strategy_id=self.strategy.id, result=result, persist_level="full")

    def test_persist_levels_keep_only_requested_details(self) -> None:
        stats = persist_native_result(
            self.db,
            run_id=self.run.id,
            strategy_id=self.strategy.id,
            result=_result(),
            persist_level="trades",
        )
        self.db.commit()
        self.assertEqual((stats.signals, stats.transactions, stats.snapshots), (0, 1, 2))
        snapshot = self.db.scalars(select(PortfolioSnapshot).order_by(PortfolioSnapshot.ts)).first()
        assert snapshot is not None
        self.assertEqual(snapshot.positions, {})
        self.assertTrue(snapshot.metrics["downsampled"])

        stats = persist_native_result(
            self.db,
            run_id=self.run.id,
            strategy_id=self.strategy.id,
            result=_result(),
            persist_level="summary",
        )
        self.db.commit()
        self.assertEqual((stats.signals, stats.transactions, stats.snapshots), (0, 0, 2))
        self.assertEqual(self._counts(), (0, 0, 2))

    def test_validation_and_cancellation_happen_before_existing_rows_are_deleted(self) -> None:
        persist_native_result(
            self.db,
            run_id=self.run.id,
            strategy_id=self.strategy.id,
            result=_result(signal_reason="existing"),
            persist_level="full",
        )
        self.db.commit()

        invalid = _result()
        invalid.signals["score"] = [float("inf")]
        with self.assertRaises(NativeResultValidationError):
            persist_native_result(
                self.db,
                run_id=self.run.id,
                strategy_id=self.strategy.id,
                result=invalid,
                persist_level="full",
            )
        self.assertEqual(self.db.scalars(select(Signal)).one().reason, "existing")

        with self.assertRaisesRegex(RuntimeError, "cancellation"):
            persist_native_result(
                self.db,
                run_id=self.run.id,
                strategy_id=self.strategy.id,
                result=_result(signal_reason="cancelled replacement"),
                persist_level="full",
                cancel_check=lambda: True,
            )
        self.assertEqual(self.db.scalars(select(Signal)).one().reason, "existing")

    def test_caller_rollback_restores_replaced_details(self) -> None:
        persist_native_result(
            self.db,
            run_id=self.run.id,
            strategy_id=self.strategy.id,
            result=_result(signal_reason="existing"),
            persist_level="full",
        )
        self.db.commit()

        persist_native_result(
            self.db,
            run_id=self.run.id,
            strategy_id=self.strategy.id,
            result=_result(signal_reason="uncommitted replacement"),
            persist_level="full",
        )
        self.db.rollback()
        self.assertEqual(self.db.scalars(select(Signal)).one().reason, "existing")

    def test_rejects_unknown_instrument_and_mismatched_columns(self) -> None:
        unknown = _result()
        unknown.trades["instrument_id"] = [999]
        with self.assertRaisesRegex(NativeResultValidationError, "unknown instruments"):
            persist_native_result(
                self.db,
                run_id=self.run.id,
                strategy_id=self.strategy.id,
                result=unknown,
                persist_level="full",
            )

        mismatched = _result()
        mismatched.equity["cash"] = []
        with self.assertRaisesRegex(NativeResultValidationError, "column lengths differ"):
            persist_native_result(
                self.db,
                run_id=self.run.id,
                strategy_id=self.strategy.id,
                result=mismatched,
                persist_level="summary",
            )

    def test_cash_merger_closes_position_without_strategy_signal_or_traded_turnover(self) -> None:
        result = _result()
        for values in result.trades.values():
            values.append(values[0])
        result.trades.update(reason=["buy", "merger_cash_settlement"], side=[1, -1], net_cash_flow=[-251.0, 250.0],
                             position_quantity_before=[0.0, 10.0], position_quantity_after=[10.0, 0.0],
                             fee=[1.0, 0.0], slippage_cost=[0.5, 0.0], slippage_bps=[20.0, 0.0])
        result.equity["positions_json"][-1] = "{}"
        persist_native_result(self.db, run_id=self.run.id, strategy_id=self.strategy.id,
                              result=result, persist_level="trades")
        txn = self.db.scalars(select(Transaction).where(Transaction.side == "SELL")).one()
        self.assertEqual(txn.meta["source"], "corporate_action")
        self.assertIsNone(txn.meta["signal_ts"])
        metrics = _native_research_metrics(result, 1_000.0)
        self.assertAlmostEqual(metrics["turnover"], 250 / 1005)
        self.assertEqual(metrics["symbol_return_contribution"], {"AAA": -0.001})
        self.assertEqual(metrics["closed_batch_count"], 1)
        self.assertEqual(metrics["profit_factor"], 0.0)

    def test_lifecycle_metrics_include_adds_and_ignore_unrealized_pnl(self):
        from src.services.backtest_engine import lifecycle_metrics
        fills = [(1, -100, 10), (1, -30, 25), (2, -80, 2), (1, 170, 0),
                 (2, 60, 0), (1, -50, 1), (1, 60, 0), (3, -100, 10)]
        values = lifecycle_metrics(fills, [(100, 10), (200, 100)])
        self.assertEqual(values, dict(closed_lifecycle_count=3, lifecycle_win_rate=2/3,
                                     payoff_ratio=1.25, capital_utilization=.3))
        self.assertIsNone(lifecycle_metrics([], [(0, 1)])["capital_utilization"])
        self.assertIsNone(lifecycle_metrics(fills[:4], [])["payoff_ratio"])

    def test_closed_batches_use_net_cash_and_entry_fractions_across_splits(self) -> None:
        # Split 2:1 before adding 5 shares, then reverse split 1:5. The
        # unrelated holding remains open and contributes no realized P&L.
        trades = dict(instrument_id=[101, 202, 101, 101], side=[1, 1, 1, -1],
                      quantity=[10, 8, 5, 5], position_quantity_before=[0, 0, 20, 5],
                      position_quantity_after=[10, 8, 25, 0], net_cash_flow=[-101, -500, -45, 158])
        reasons = {}
        metrics = _closed_batch_metrics(trades, reasons)
        self.assertEqual(metrics["closed_batch_count"], 2)
        self.assertEqual(metrics["win_rate"], .5)
        self.assertAlmostEqual(metrics["profit_factor"], 25.4 / 13.4)
        self.assertEqual(reasons, {})
        trades["position_quantity_after"][-1] = 1
        with self.assertRaisesRegex(ValueError, "full exit"):
            _closed_batch_metrics(trades, {})

    def test_flat_closed_batch_is_not_a_win_or_an_infinite_profit_factor(self) -> None:
        trades = dict(instrument_id=[101, 101, 101], side=[1, 1, -1], quantity=[3, 7, 10],
                      position_quantity_before=[0, 3, 10], position_quantity_after=[3, 10, 0],
                      net_cash_flow=[-27, -63, 90])
        reasons = {}
        metrics = _closed_batch_metrics(trades, reasons)
        self.assertEqual(metrics["win_rate"], 0.0)
        self.assertIsNone(metrics["profit_factor"])
        self.assertEqual(reasons, {"profit_factor": "all_closed_trades_flat"})
        trades.update(quantity=[.001, 1, 1.001], position_quantity_before=[0, .001, 1.001],
                      position_quantity_after=[.001, 1.001, 0], net_cash_flow=[-.009, -9, 9.009])
        self.assertIsNone(_closed_batch_metrics(trades, {})["profit_factor"])
        self.assertEqual(reasons, {"profit_factor": "all_closed_trades_flat"})
        trades["net_cash_flow"] = [-0.000000003, -0.000000007, 0]
        self.assertEqual(_closed_batch_metrics(trades, {})["profit_factor"], 0.0)

    def test_contributions_follow_renames_and_distinguish_reused_tickers(self) -> None:
        result = _result()
        result.symbols = ["OLD", "NEW", "OTHER"]
        result.trades = dict(instrument_id=[101, 101, 202], symbol_id=[0, 1, 2],
                             side=[1, -1, 1], quantity=[10, 10, 5],
                             position_quantity_before=[0, 10, 0], position_quantity_after=[10, 0, 5],
                             gross_notional=[250, 270, 50], net_cash_flow=[-250, 270, -50],
                             reason=["buy", "sell", "buy"])
        result.equity["positions_json"][-1] = '{"NEW":{"instrument_id":202,"market_value":40}}'
        metrics = _native_research_metrics(result, 1_000.0)
        self.assertEqual(metrics["symbol_return_contribution"], {"NEW#101": .02, "NEW#202": -.01})
        self.assertEqual(metrics["symbol_activity_share"], {"NEW#101": 520 / 570, "NEW#202": 50 / 570})
        self.assertAlmostEqual(metrics["pnl_concentration"], 2 / 3)
        self.assertEqual(metrics["win_rate"], 1.0)
        self.assertIsNone(metrics["profit_factor"])
        self.assertEqual(metrics["metric_unavailable_reasons"]["profit_factor"], "no_losing_trades")

    def test_typed_result_produces_research_and_universe_summary_metrics(self) -> None:
        result = _result()
        research = _native_research_metrics(result, 1_000.0)
        self.assertAlmostEqual(research["turnover"], 250.0 / 1_005.0)
        self.assertEqual(research["max_drawdown_duration_sessions"], 0)
        self.assertEqual(research["symbol_activity_share"], {"AAA": 1.0})

        membership = _native_universe_membership(result, {"minimumHistorySessions": 20})
        assert membership is not None
        annual = membership["annual"]["2025"]
        self.assertEqual(annual["sessions"], 2)
        self.assertEqual(annual["eligible_average"], 0.5)
        self.assertEqual(annual["exclusions"], {"after_delisting": 1})

    def test_benchmark_values_are_persisted_identically_at_summary_and_full_levels(self):
        result = _result()
        dates = [datetime.fromtimestamp(value / 1_000_000, UTC).date().isoformat()
            for value in result.equity["timestamp_us"]]
        benchmark = {"symbol": "SPY", "instrument_id": 29899, "price_basis": "forward_adjusted_close",
            "closes": [[day, 100. + index * 10.] for index, day in enumerate(dates)]}
        result.summary = {"total_return": .01}
        metrics, snapshots = benchmark_metrics(benchmark, result, 1000.)
        saved = []
        for level in ("summary", "full"):
            persist_native_result(self.db, run_id=self.run.id, strategy_id=self.strategy.id,
                result=result, persist_level=level, snapshot_metrics=snapshots)
            self.db.flush()
            self.db.expire_all()
            saved.append([row.metrics for row in self.db.scalars(select(PortfolioSnapshot)
                .where(PortfolioSnapshot.run_id == self.run.id).order_by(PortfolioSnapshot.ts))])
        for left, right in zip(*saved, strict=True):
            self.assertEqual({key: value for key, value in left.items() if key.startswith("benchmark_")},
                {key: value for key, value in right.items() if key.startswith("benchmark_")})
        self.assertAlmostEqual(saved[-1][-1]["benchmark_return"], metrics["benchmark_total_return"])


if __name__ == "__main__":
    unittest.main()
