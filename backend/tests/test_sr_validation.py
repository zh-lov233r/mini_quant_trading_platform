from datetime import date
from pathlib import Path
import gzip
import tempfile
import unittest

from backend.utils.sr_validation import check_prefix, check_universe, select_window


class SRValidationTests(unittest.TestCase):
    def test_universe_rejects_missing_or_duplicate_members(self):
        for invalid in [[1], [1, 2, 1], [1, 3]]:
            with self.assertRaises(ValueError):
                check_universe([1, 2], invalid)

    def test_only_prior_years_can_affect_selection(self):
        dates = [date(y, 1, 3) for y in range(2017, 2023)]
        curves = {"A": dict(zip(dates, [100, 120, 130, 150, 1, 2])),
                  "B": dict(zip(dates, [100, 140, 110, 180, 500, 600]))}
        fold = select_window(curves, dates, 2021)
        self.assertEqual(fold["model"], "A")
        self.assertEqual(fold["scores"]["A"]["total"], .5)
        curves["A"][dates[-2]] = 900
        self.assertEqual(select_window(curves, dates, 2021), fold)
        del curves["A"][dates[1]]
        with self.assertRaises(ValueError):
            select_window(curves, dates, 2021)

    def test_changed_signal_is_detected_even_with_unchanged_ledger(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            for name, action in [("full", 1), ("cut", -1)]:
                (path / f"{name}.csv").write_text("date,equity\n2024-01-02,100\n")
                (path / f"{name}_fills.csv").write_text("execution_date_ordinal\n")
                with gzip.open(path / f"{name}_signals.csv.gz", "wt") as f:
                    f.write(f"timestamp_us,action\n1704229200000000,{action}\n")
            with self.assertRaisesRegex(ValueError, "signals"):
                check_prefix(path, "full", "cut", date(2024, 1, 2))
