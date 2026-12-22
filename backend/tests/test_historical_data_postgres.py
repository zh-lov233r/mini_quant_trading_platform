"""Historical reader equivalence using connection-local PostgreSQL fixtures only."""
import os
import unittest
from datetime import date, datetime, timezone

from sqlalchemy import create_engine, text

from src.services.data_service import get_historical_data


class LegacyReader:
    """Run the pre-optimization SQL through the same result conversion."""

    def __init__(self, connection):
        self.connection = connection

    def execute(self, statement, params):
        sql = statement.text
        sql = sql[sql.index('        SELECT\n            COALESCE'):]
        sql = sql.replace(
            'FROM candidate_instruments ci\n        JOIN eod_bars e ON e.instrument_id = ci.instrument_id',
            'FROM eod_bars e',
        )
        return self.connection.execute(text(sql).bindparams(*statement._bindparams.values()), params)


@unittest.skipUnless(os.getenv('MARKET_DATA_TEST_DATABASE_URL'), 'requires MARKET_DATA_TEST_DATABASE_URL; uses only temporary tables')
class HistoricalDataPostgresTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(os.environ['MARKET_DATA_TEST_DATABASE_URL'])
        self.addCleanup(self.engine.dispose)
        self.db = self.engine.connect()
        self.addCleanup(self.db.close)
        for sql in [
            'CREATE TEMP TABLE instruments (id bigint PRIMARY KEY, ticker_canonical text)',
            'CREATE TEMP TABLE symbol_history (instrument_id bigint, symbol text, valid_from date, valid_to date, source text DEFAULT \'massive\', is_primary boolean DEFAULT true)',
            '''CREATE TEMP TABLE eod_bars (
                instrument_id bigint, dt_ny date, ts_utc timestamptz,
                open_u numeric, high_u numeric, low_u numeric, close_u numeric,
                open_fa numeric, high_fa numeric, low_fa numeric, close_fa numeric,
                volume bigint, trades bigint, PRIMARY KEY (instrument_id, dt_ny))''',
            "INSERT INTO instruments VALUES (1, 'NEW'), (2, 'REUSED'), (3, 'BARE'), (4, 'FUTURE'), (5, 'UNRELATED')",
            """INSERT INTO symbol_history (instrument_id,symbol,valid_from,valid_to) VALUES
                (1, 'OLD', '2020-01-01', '2024-01-02'),
                (1, 'NEW', '2024-01-03', NULL),
                (1, 'NEW', '2024-01-04', '2024-01-04'),
                (1, 'REUSED', '2019-01-01', '2019-12-31'),
                (2, 'REUSED', '2024-01-01', NULL),
                (4, 'OLD', '2025-01-01', NULL)""",
        ]:
            self.db.execute(text(sql))
        rows = [
            {'instrument': instrument, 'day': date(2024, 1, day),
             'ts': datetime(2024, 1, day, 21, tzinfo=timezone.utc),
             'raw': instrument * 10 + day, 'adjusted': None if day == 3 else instrument * 100 + day}
            for instrument in range(1, 6) for day in range(1, 6)
        ]
        self.db.execute(text('''INSERT INTO eod_bars VALUES
            (:instrument, :day, :ts, :raw, :raw, :raw, :raw,
             :adjusted, :adjusted, :adjusted, :adjusted, 100, 2)'''), rows)

    def test_full_results_match_legacy_for_identity_dates_and_price_modes(self):
        for symbols in [[' new ', 'OLD', 'NEW', ''], ['OLD'], ['REUSED'], ['BARE'], ['MISSING'], [], ['NEW', 'REUSED', 'BARE']]:
            for adjusted in [False, True]:
                for start, end in [(date(2024, 1, 1), date(2024, 1, 5)), (date(2024, 1, 2), date(2024, 1, 4)), (date(2024, 1, 4), date(2024, 1, 4))]:
                    with self.subTest(symbols=symbols, adjusted=adjusted, start=start, end=end):
                        actual = get_historical_data(self.db, symbols, start, end, adjusted=adjusted)
                        expected = get_historical_data(LegacyReader(self.db), symbols, start, end, adjusted=adjusted)
                        self.assertEqual(actual, expected)

    def test_history_is_point_in_time_and_canonical_fallback_is_preserved(self):
        result = get_historical_data(self.db, ['OLD', 'NEW', 'REUSED', 'BARE'], date(2024, 1, 1), date(2024, 1, 5), adjusted=True)
        self.assertEqual([bar.trade_date.day for bar in result['OLD']], [1, 2])
        self.assertEqual([bar.trade_date.day for bar in result['NEW']], [3, 4, 5])
        self.assertEqual({bar.instrument_id for bar in result['OLD']}, {1})
        self.assertEqual({bar.instrument_id for bar in result['REUSED']}, {2})
        self.assertEqual(len(result['BARE']), 5)
        self.assertEqual([bar.close_px for bar in result['NEW']], [13.0, 104.0, 105.0])
        # A canonical request alone historically includes days before its rename.
        canonical = get_historical_data(self.db, ['NEW'], date(2024, 1, 1), date(2024, 1, 5))
        self.assertEqual([bar.close_px for bar in canonical['NEW']], [11, 12, 13, 14, 15])
