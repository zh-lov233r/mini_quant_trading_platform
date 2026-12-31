from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from src.services import support_resistance_validation_report_service as report


class SupportResistanceReportDateTests(unittest.TestCase):
    def test_friday_signal_uses_monday_open_and_ny_event_date(self):
        db = MagicMock()
        signal = SimpleNamespace(
            instrument_id=1, symbol="TEST", features={}, ts=datetime(2026, 12, 12, 1, tzinfo=UTC)
        )
        db.execute.return_value.scalars.return_value = [signal]
        bars = [
            {"dt_ny": date(2026, 12, day), "open": 100.0, "close": close}
            for day, close in ((11, 100.0), (14, 102.0), (15, 98.0))
        ]
        with (
            patch.object(report, "_benchmark_instrument_id", return_value=None),
            patch.object(report, "_load_bars", return_value={1: bars}) as load,
        ):
            observation, = report._event_observations(db, ["run"])
        self.assertAlmostEqual(observation["horizons"]["1"]["return"], 0.0194)
        self.assertEqual(observation["originDate"], "2026-12-11")
        friday = date(2026, 12, 11)
        load.assert_called_once_with(db, {1}, friday - timedelta(days=500), friday + timedelta(days=90))

    def test_downtrend_exit_uses_same_ny_day_for_label_and_forward_scan(self):
        db = MagicMock()
        db.bind.dialect.name = "postgresql"
        sell = SimpleNamespace(
            instrument_id=1, symbol="TEST", qty=1, price=100, fee=0, side="SELL",
            ts=datetime(2026, 12, 8, 1, tzinfo=UTC), meta={"reason": "confirmed downtrend regime"},
        )
        db.execute.return_value.scalars.return_value = [sell]
        db.execute.return_value.mappings.return_value.all.return_value = [{"close": 103.0, "low": 99.0}]
        summary = report._trade_results_by_regime(db, "run")
        exit_row, = summary["downtrendExitPerformance"]["exits"]
        self.assertEqual(db.execute.call_args.args[1]["exit_date"], date(2026, 12, 7))
        self.assertEqual(exit_row["tradeDate"], "2026-12-07")
        self.assertAlmostEqual(exit_row["postExitReturn20"], 0.03)

    def test_snapshot_labels_follow_ny_summer_and_winter_offsets(self):
        db = MagicMock()
        stamps = [
            datetime(2026, 7, 2, 4, tzinfo=UTC),
            datetime(2026, 12, 8, 1, tzinfo=UTC),
            datetime(2026, 12, 9, 1),  # SQLite fixture representing a stored UTC instant.
        ]
        db.execute.return_value.scalars.return_value = [
            SimpleNamespace(id=i, ts=ts, equity=100, drawdown=0, metrics=None)
            for i, ts in enumerate(stamps)
        ]
        points = report._equity_drawdown_series(db, "run")
        self.assertEqual([p["date"] for p in points], ["2026-07-02", "2026-12-07", "2026-12-08"])
