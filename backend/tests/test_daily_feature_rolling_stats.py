from __future__ import annotations

import importlib.util
import math
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path


MODULE_PATH = Path(__file__).resolve().parents[1] / "utils" / "backfill_daily_features.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("backfill_daily_features", MODULE_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load module from {MODULE_PATH}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class RollingStatsTests(unittest.TestCase):
    def test_resume_serialized_state_all_fields(self):
        module = _load_module()
        day = date(2010, 1, 1)
        bars = [module.Bar(1, day + timedelta(days=i), p, p, p, p, i, i < 7)
                for i in range(1300)
                for p in [None if i % 31 == 0 else 1e22 if i == 22 else 10.0 + i % 37]]
        calculate = module._compute_features_for_instrument
        full = calculate(bars, None, None)
        for split in (1, 7, 10, 32, 259, 1050, 1250):
            state = {}
            calculate(bars[:split], bars[split].dt_ny, None, state)
            cutoff = bars[split-1].dt_ny
            encoded = module.encode_state(1, cutoff, state)
            restored = module.decode_state(1, cutoff, encoded)
            self.assertEqual(calculate(bars[split:], None, None, restored), full[split:])
            self.assertIsNone(module.decode_state(1, cutoff, encoded[:-1]))

    def test_flat_price_windows_have_no_z_score(self) -> None:
        module = _load_module()
        day = date(2026, 4, 1)
        bars = [module.Bar(1, day + timedelta(days=i), price, price, price, price, 100)
                for i, price in enumerate([14.46] * 20 + [15.0])]
        rows = module._compute_features_for_instrument(bars, None, None)
        self.assertEqual(rows[-2][23:26], (None, None, None))
        for actual, window in zip(rows[-1][23:26], (5, 10, 20)):
            self.assertAlmostEqual(actual, math.sqrt(window - 1))

    def test_listing_restarts_all_features_and_preserves_incremental_windows(self) -> None:
        module = _load_module()
        first = date(2025, 1, 1)
        prices = [1000.0] * 200 + list(range(10, 211))
        bars = [module.Bar(1, first + timedelta(days=i), p, p + 1, p - 1, p, 100,
                           before_listing=i < 0)
                for i, p in enumerate(prices, start=-200)]
        calculate = module._compute_features_for_instrument
        full = calculate(bars, None, None)
        self.assertEqual(full[:200], calculate(bars[:200], None, None))
        self.assertEqual(full[200:], calculate(bars[200:], None, None))
        self.assertEqual(calculate(bars, first, bars[-2].dt_ny), full[200:-1])
        self.assertIsNone(full[398][12])  # 199 listed closes
        self.assertEqual(full[399][12], 109.5)
        self.assertEqual(full[200][13], 10.0)  # EMA12 seed

    def test_mean_rebases_after_large_values_leave_window(self) -> None:
        module = _load_module()
        stats = module.RollingStats(window=2)

        stats.push(1e20)
        stats.push(1e20)
        stats.push(1.0)
        stats.push(1.0)

        self.assertEqual(list(stats.values), [1.0, 1.0])
        self.assertEqual(stats.mean(), 1.0)
        self.assertTrue(math.isclose(stats.sum, math.fsum(stats.values)))

    def test_mean_keeps_normal_sliding_window_behavior(self) -> None:
        module = _load_module()
        stats = module.RollingStats(window=3)

        for value in (1.0, 2.0, 3.0, 4.0):
            stats.push(value)

        self.assertEqual(list(stats.values), [2.0, 3.0, 4.0])
        self.assertEqual(stats.mean(), 3.0)

    def test_mean_repairs_accumulated_residual_outside_window_bounds(self) -> None:
        module = _load_module()
        stats = module.RollingStats(window=3)
        for value in (2.0, 3.0, 4.0):
            stats.push(value)
        # Model a residual left by a much older extreme observation. The
        # active window remains authoritative and must produce a valid mean.
        stats.sum = -12_000.0

        self.assertEqual(stats.mean(), 3.0)
        self.assertEqual(stats.sum, math.fsum(stats.values))


if __name__ == "__main__":
    unittest.main()
