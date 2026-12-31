from datetime import date, timedelta
import json
import unittest

import quant_kernel

from src.services.prepared_dataset_service import build_in_memory_prepared_dataset
from src.services.strategy_registry import normalize_strategy_params


class SupportReplayAuditTests(unittest.TestCase):
    def test_channel_end_uses_last_projection_and_candidate_retains_interval_evidence(self):
        start = date(2024, 2, 27)
        bars = [
            dict(instrument_id=1, symbol="SR", asset_type="CS", exchange="XNAS",
                 dt_ny=start + timedelta(days=i), open=close, high=close + 1, low=low,
                 close=close, atr_14=1, volume=100, volume_sma_20=100)
            for i, (close, low) in enumerate([(106, 104), (106, 104), (106, 101), (95, 94)])
        ]
        zones = [
            dict(zone_key=role, role=role, source_kind=kind, center=center,
                 lower=center - 1, upper=center + 1, atr=2, pivot_keys=["a", "b"], pivot_count=2,
                 first_pivot_date=date(2024, 2, 12), last_pivot_date=date(2024, 2, 20),
                 valid_from=start, effective_from=start, slope_per_session=slope)
            for role, kind, center, slope in (("support", "low", 100, .25), ("resistance", "high", 120, -0.0))
        ]
        geometry = {
            "frozen_zone_births": zones,
            "regime_timeline": [dict(version=1, regime="range", effective_from=start,
                                     reason_code="flat_range", evidence={"close": 106.1})],
        }
        dataset = build_in_memory_prepared_dataset(bars, sidecar={"frozen_sr_geometry": lambda _: geometry})
        runtime = dict(strategy_type="support_resistance", params=normalize_strategy_params("support_resistance", {}))
        result = quant_kernel.run_backtest(dataset, runtime, {})
        raw = result.support_resistance["events"]["payload_json"]
        events = [json.loads(row) for row in raw]
        started, ended = [v for v in events if v["event_type"] in ("entry_channel_started", "entry_channel_ended")]
        self.assertEqual((started["event_date"], started["lower"]), ("2024-02-28", 101.25))
        self.assertEqual((ended["event_date"], ended["lower"]), ("2024-03-01", 101.5))
        self.assertEqual(ended["entry_channel"]["signal_trade_date"], "2024-02-29")
        candidate, = [row for row in raw if json.loads(row)["event_type"] == "candidate"]
        self.assertEqual(json.loads(candidate)["regime_evidence"]["close"], 106.1)
        self.assertIn('"close":106.09999999999999', candidate)
        self.assertIn('"slope_per_session":-0,', candidate)
