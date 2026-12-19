import unittest
from datetime import date
from unittest.mock import MagicMock, patch
from backend.utils import check_market_data_quality as quality

from backend.utils.check_market_data_quality import (
    DailyCount,
    choose_latest_complete_day,
    find_daily_count_shocks,
    should_fail,
)


class MarketDataQualityHelpersTest(unittest.TestCase):
    def test_forward_scope_keeps_global_full_failure_visible(self):
        conn = MagicMock()
        conn.execute.return_value.fetchone.return_value = (None,)
        conn.execute.return_value.fetchall.return_value = []
        conn.execute.return_value.__iter__.return_value = [(1,)]
        legacy = [{'instrument_id': 1, 'supported_domain': 'stored_listed_class_a_fa_ba'}]
        full_actions = {'issues': [{'error_code': 'unresolved_first_day_event'}], 'unsupported_legacy': legacy}
        forward_actions = {'issues': [], 'excluded_non_dependency': [{'source_id': 7}], 'source_fingerprint': 'source-hash', 'unsupported_legacy': legacy}
        def count(_conn, query, params=None):
            return int(query == quality.CRITICAL_COUNT_QUERIES['missing_adjusted_prices'])
        with patch.object(quality, 'scalar', side_effect=count), \
                patch.object(quality, 'load_market_counts', return_value=[DailyCount(date(2024, 1, 2), 100)]), \
                patch.object(quality, 'inspect_corporate_actions', return_value=full_actions), \
                patch.object(quality, 'inspect_forward_adjusted_actions', return_value=forward_actions):
            result = quality.run_checks(conn, as_of_date=date(2024, 1, 2), market='CN', validation_scope='forward_only')
        self.assertEqual(result['status'], 'WARN')  # Missing calendar remains visible.
        self.assertEqual(result['failures'], [])
        self.assertEqual(result['global_full']['status'], 'FAIL')
        self.assertEqual(set(result['global_full']['failures']), {'missing_adjusted_prices', 'corporate_action_resolution_issues'})
        self.assertEqual(result['excluded_non_dependency']['count'], 1)
        self.assertEqual(result['unsupported_legacy'], legacy)
        self.assertEqual(result['global_full']['unsupported_legacy'], legacy)
        self.assertFalse(quality.should_fail(result, strict=False))
        self.assertTrue(quality.should_fail(result['global_full'], strict=False))

    def test_partial_latest_day_is_not_treated_as_complete(self):
        counts = [
            DailyCount(date(2026, 8, 14), 4200),
            DailyCount(date(2026, 8, 17), 4210),
            DailyCount(date(2026, 8, 18), 3500),
        ]

        latest, baseline = choose_latest_complete_day(counts)

        self.assertEqual(latest.trade_date, date(2026, 8, 17))
        self.assertEqual(baseline, 4205.0)

    def test_daily_count_shock_excludes_partial_day_after_cutoff(self):
        counts = [
            DailyCount(date(2026, 8, 13), 4200),
            DailyCount(date(2026, 8, 14), 3900),
            DailyCount(date(2026, 8, 17), 4200),
            DailyCount(date(2026, 8, 18), 3500),
        ]

        shocks = find_daily_count_shocks(counts, through=date(2026, 8, 17))

        self.assertEqual(len(shocks), 2)
        self.assertEqual(shocks[0]["current_date"], date(2026, 8, 14))
        self.assertTrue(all(item["current_date"] != date(2026, 8, 18) for item in shocks))

    def test_exit_policy_blocks_failures_but_not_default_warnings(self):
        self.assertFalse(should_fail({"status": "PASS"}, strict=False))
        self.assertFalse(should_fail({"status": "WARN"}, strict=False))
        self.assertTrue(should_fail({"status": "WARN"}, strict=True))
        self.assertTrue(should_fail({"status": "FAIL"}, strict=False))


if __name__ == "__main__":
    unittest.main()
