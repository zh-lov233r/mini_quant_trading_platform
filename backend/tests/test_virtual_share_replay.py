from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime, timezone
import unittest
from unittest.mock import Mock
from uuid import UUID

from backend.tests import test_native_backtest_kernel as helpers
from src.models.tables import Transaction
from src.services.paper_trading_service import (
    VirtualShareReplay,
    VirtualSubportfolioConfig,
    _inject_virtual_positions,
    _rebuild_virtual_subportfolio_state,
)
from src.services.strategy_engine import evaluate_native_day


class VirtualShareReplayTests(unittest.TestCase):
    def replay(self, rows, replay, prices):
        db = Mock()
        db.execute.return_value.scalars.return_value.all.return_value = rows
        cfg = VirtualSubportfolioConfig("default", 1.0, 10000.0, True, "test")
        return _rebuild_virtual_subportfolio_state(db, UUID(int=1), cfg, prices, replay=replay)

    def fill(self, day, side, qty, price, **metadata):
        return Transaction(
            ts=datetime(day.year, day.month, day.day, 15, tzinfo=timezone.utc),
            instrument_id=1, symbol="TEST", side=side, qty=qty, price=price, fee=1,
            meta={"source": "manual_virtual", "paper_fill_applied": True, **metadata},
        )

    def test_setup_uses_signal_date_and_fill_uses_execution_date(self):
        helper = helpers.NativeBacktestKernelTests()
        kind, bars, params = next(case for case in helper._staged_pattern_cases() if case[0] == "v_reversal")
        runtime = helper._pattern_runtime(kind, params)
        days = helper._pattern_days(bars)
        signal, = evaluate_native_day(runtime, days[60][1])[0]
        audit = deepcopy(signal.metadata)
        self.assertEqual(audit["setup"]["invalidation_price"], 90)
        for ex in (61, 62):
            for adjusted in (False, True):
                with self.subTest(ex=ex, adjusted=adjusted):
                    factor = 2 if ex == 61 else 1
                    fill = self.fill(days[61][0], "BUY", 10 * factor, 95 / factor,
                                     entry_signal_features=signal.metadata, signal_ts=signal.ts.isoformat())
                    actions = {days[ex][0]: {1: 2.0}}
                    replay = VirtualShareReplay(days[62][0], {1: "TEST"}, actions, {} if adjusted else actions)
                    scaled = deepcopy(bars)
                    for bar in scaled[0 if adjusted else ex:]:
                        for key in ("open", "high", "low", "close", "atr_14"):
                            bar[key] /= 2
                        for key in ("volume", "volume_sma_20"):
                            bar[key] *= 2
                    market = helper._pattern_days(scaled)[62][1]
                    state = self.replay([fill], replay, {"TEST": 48.5})
                    held = state.positions_by_symbol["TEST"]
                    self.assertEqual((held.qty, held.avg_entry_price, state.cash, state.equity),
                                     (20, 47.5, 9049, 10019))
                    _inject_virtual_positions(market, state.positions_by_symbol, days[62][0], replay=replay)
                    event, = evaluate_native_day(runtime, market)[0]
                    self.assertEqual((event.action, event.metadata["setup"]["stage_index"]), ("BUY", 2))
                    self.assertEqual(event.metadata["setup"]["invalidation_price"], 45)
                    self.assertEqual(fill.meta["entry_signal_features"], audit)

    def test_prior_mark_and_partial_sale_follow_identity_and_new_york_time(self):
        a, b, c = (date(2025, 3, d) for d in (3, 4, 5))
        actions = {b: {1: 0.5}, c: {1: 2.0}}
        replay = VirtualShareReplay(c, {1: "NEW"}, actions, actions, {1: (b, 210)})
        sale = self.fill(b, "SELL", 2, 210)
        sale.ts = datetime(2025, 3, 5, 0, 30, tzinfo=timezone.utc)
        rows = [self.fill(a, "BUY", 10, 100), self.fill(a, "BUY", 4, 101), sale,
                self.fill(c, "BUY", 20, 105, paper_fill_applied=False),
                self.fill(date(2025, 3, 6), "BUY", 20, 105)]
        for prices, expected_price in (({}, 105), ({"NEW": 110}, 110)):
            state = self.replay(rows, replay, prices)
            position = state.positions_by_symbol["NEW"]
            self.assertEqual((position.qty, position.current_price, state.cash), (10, expected_price, 9013))
            self.assertAlmostEqual(position.avg_entry_price, 1404 / 14)
            self.assertEqual(state.equity, 9013 + 10 * expected_price)

    def test_offline_replay_blocks_ambiguous_units_and_identity(self):
        a, b = date(2025, 3, 3), date(2025, 3, 4)
        actions = {b: {1: 2.0}}
        replay = VirtualShareReplay(b, {1: "TEST"}, actions, actions)
        fill = self.fill(a, "BUY", 10, 95)
        with self.assertRaisesRegex(ValueError, "carried mark"):
            self.replay([fill], replay, {})
        with self.assertRaisesRegex(ValueError, "conflicts"):
            VirtualShareReplay(b, {1: "TEST"}, actions, {b: {1: 0.5}})
        with self.assertRaisesRegex(ValueError, "signal timestamp"):
            self.replay([self.fill(a, "BUY", 10, 95, entry_signal_features={"setup": {"stage_index": 1}})],
                        replay, {"TEST": 48.5})
        with self.assertRaisesRegex(ValueError, "sale exceeds"):
            self.replay([fill, self.fill(b, "SELL", 21, 48.5)], replay, {})
        with self.assertRaisesRegex(ValueError, "positive fills"):
            self.replay([self.fill(a, "BUY", 10, 0)], replay, {"TEST": 48.5})
        fill.instrument_id = None
        with self.assertRaisesRegex(ValueError, "identity"):
            self.replay([fill], replay, {"TEST": 48.5})
