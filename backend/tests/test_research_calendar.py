"""Historical calendar preserves official closures and early-close timing."""
from datetime import date
from unittest import TestCase
from unittest.mock import Mock
from backend.utils.signal_market_state import historical_us_calendar


class ResearchCalendarTests(TestCase):
    def test_calendar_uses_official_sessions_including_extraordinary_closure(self):
        client = Mock()
        client.get_calendar.return_value = [
            {'date':'2025-01-08', 'open':'09:30', 'close':'16:00'},
            {'date':'2025-01-10', 'open':'09:30', 'close':'13:00'}]
        rows = historical_us_calendar(date(2025,1,8), date(2025,1,12), client)
        self.assertEqual([row[1] for row in rows], [True, False, True, False, False])
        self.assertEqual(rows[2][3].hour, 13)
        self.assertEqual(rows[2][3].utcoffset().total_seconds(), -18000)

    def test_duplicate_and_out_of_range_provider_rows_fail_before_write(self):
        row = {'date':'2025-01-08', 'open':'09:30', 'close':'16:00'}
        for values in ([row,row], [{**row,'date':'2025-01-06'}]):
            client = Mock(); client.get_calendar.return_value = values
            with self.subTest(values=values), self.assertRaises(ValueError):
                historical_us_calendar(date(2025,1,8), date(2025,1,12), client)
