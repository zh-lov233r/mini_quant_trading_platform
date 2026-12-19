from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal
from unittest import TestCase
from unittest.mock import MagicMock

from src.services.strategy_engine import load_feature_market_data


class FeatureMarketSnapshotTests(TestCase):
    def test_loaded_current_and_historical_prices_preserve_missing_values(self):
        day = date(2025, 1, 2)
        row = defaultdict(lambda: None, symbol="ABC", instrument_id=1, asset_type="CS",
                          dt_ny=day, ts=datetime(2025, 1, 2, 21, tzinfo=timezone.utc),
                          close=Decimal("12.25"))
        db = MagicMock()
        db.execute.return_value.mappings.return_value.all.return_value = [row]
        snapshot = load_feature_market_data(db, day, ["ABC"])["ABC"]
        for observation in (snapshot, *snapshot["recent_bars"]):
            self.assertIsInstance(observation["close"], float)
            self.assertEqual(observation["close"], 12.25)
            self.assertIsNone(observation["atr_14"])
        self.assertEqual(len(snapshot["recent_bars"]), 1)
