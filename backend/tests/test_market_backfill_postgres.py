"""Database-backed checks write only connection-local temporary tables."""
from contextlib import nullcontext
from datetime import date, datetime, timezone
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch
import psycopg
from backend.utils import backfill_adjusted_prices as adjusted
from backend.utils import signal_market_state as ready
from backend.utils.check_market_data_quality import load_market_counts, choose_latest_complete_day
from backend.utils.backfill_missing_eod_from_massive import _load_missing_symbols, _stage_and_upsert_rows


@skipUnless(os.getenv('MARKET_DATA_TEST_DATABASE_URL'), 'requires MARKET_DATA_TEST_DATABASE_URL; writes only temporary tables')
class MarketBackfillPostgresTests(TestCase):
    def setUp(self):
        self.conn=psycopg.connect(os.environ['MARKET_DATA_TEST_DATABASE_URL'].replace('postgresql+psycopg://','postgresql://'))
        self.conn.execute('CREATE TEMP TABLE instruments (id bigint PRIMARY KEY,currency text,asset_type text,ticker_canonical text,listed_at date,delisted_at date,is_active boolean,share_class_figi text)')
        self.conn.execute('CREATE TEMP TABLE symbol_history (instrument_id bigint,symbol text,valid_from date,valid_to date,is_primary boolean)')
        for name in ('eod_bars','daily_features','signal_data_ready','signal_market_sessions',
                     'corporate_actions','corporate_action_resolutions'):
            self.conn.execute(f'CREATE TEMP TABLE {name} (LIKE public.{name} INCLUDING ALL)')
        self.conn.execute("INSERT INTO instruments SELECT n,'USD','CS','TEST'||n,'2020-01-01',NULL,true FROM generate_series(1,100) n")
        self.conn.execute("INSERT INTO instruments VALUES (101,'CNY','CS','CNTEST','2020-01-01',NULL,true)")
        self.conn.execute("INSERT INTO symbol_history SELECT id,ticker_canonical,'2020-01-01',NULL,true FROM instruments")

    def tearDown(self):
        self.conn.close()

    def bars(self,day,count):
        self.conn.execute("""INSERT INTO eod_bars(instrument_id,ts_utc,open_u,high_u,low_u,close_u,open_fa,high_fa,low_fa,close_fa,volume)
          SELECT n,%s,10,10,10,10,10,10,10,10,100 FROM generate_series(1,%s) n""",(datetime.combine(day,datetime.min.time().replace(hour=21),timezone.utc),count))
        self.conn.execute("INSERT INTO daily_features(instrument_id,dt_ny,asof) SELECT instrument_id,dt_ny,asof FROM eod_bars ON CONFLICT DO NOTHING")

    def test_atomic_state_rollback_and_late_history(self):
        from backend.utils import backfill_daily_features as features
        self.conn.execute("CREATE TEMP TABLE daily_feature_states (LIKE public.daily_feature_states INCLUDING ALL)")
        self.conn.execute("""CREATE TRIGGER features_bar_revision AFTER INSERT OR UPDATE OR DELETE ON eod_bars
            FOR EACH ROW EXECUTE FUNCTION invalidate_feature_history()""")
        self.conn.execute(features.CREATE_STAGE_SQL)
        self.conn.execute("INSERT INTO eod_bars(instrument_id,ts_utc,close_u) VALUES(1,'2024-02-02 21:00Z',10)")
        self.conn.commit()
        day = date(2024,2,2)
        state = {}
        rows = features._compute_features_for_instrument(
            list(features._iter_bars(self.conn,None,None,[1])),None,None,state)
        with self.assertRaises(psycopg.errors.NotNullViolation):
            features._flush_stage(self.conn,rows,[(1,day,features.STATE_VERSION,None)])
        self.conn.rollback()
        self.assertEqual(self.conn.execute("SELECT count(*) FROM daily_features").fetchone(),(0,))
        features._flush_stage(self.conn,rows,[])
        self.assertEqual(features.stale_starts(self.conn,'USD',[1]),{1:day})
        features._flush_stage(self.conn,rows,[(1,day,features.STATE_VERSION,features.encode_state(1,day,state))])
        self.assertEqual(features.stale_starts(self.conn,'USD',[1]),{})
        self.conn.execute("INSERT INTO eod_bars(instrument_id,ts_utc,close_u) VALUES(1,'2024-02-03 21:00Z',12)")
        self.assertEqual(features.stale_starts(self.conn,'USD',[1]),{1:date(2024,2,3)})
        self.assertEqual(len(list(features._iter_bars(self.conn,None,None,[1],{1:day}))),1)
        self.conn.execute("UPDATE eod_bars SET close_u=11 WHERE dt_ny=%s",(day,))
        self.assertEqual(features.stale_starts(self.conn,'USD',[1]),{1:day})
        self.conn.execute("DELETE FROM eod_bars WHERE dt_ny=%s",(day,))
        with self.assertRaisesRegex(RuntimeError, 'without source bar'):
            features.stale_starts(self.conn,'USD',[1])

    def test_market_counts_never_combine_currencies(self):
        self.bars(date(2026,9,3),100)
        self.bars(date(2026,9,4),100)
        self.conn.execute("INSERT INTO eod_bars(instrument_id,ts_utc) VALUES(101,'2026-09-03 21:00Z')")
        counts=load_market_counts(self.conn,'USD',date(2026,9,4))
        latest,baseline=choose_latest_complete_day(counts)
        self.assertEqual(latest.trade_date,date(2026,9,4))
        self.assertEqual(baseline,100)
        self.assertEqual(load_market_counts(self.conn,'CNY',date(2026,9,4))[0].rows,1)

    def test_forward_repair_uses_first_bar_dependency_rule_and_preserves_ba(self):
        from src.services.corporate_action_service import CorporateActionResolutionError
        self.conn.execute("""INSERT INTO eod_bars(instrument_id,ts_utc,open_u,high_u,low_u,close_u,
            open_ba,high_ba,low_ba,close_ba,bwd_factor)
            VALUES (1,'2024-01-02 21:00Z',100,100,100,100,200,200,200,200,2),
                   (1,'2024-01-03 21:00Z',50,50,50,50,200,200,200,200,4)""")
        self.conn.execute("""INSERT INTO corporate_actions(instrument_id,action_type,ex_date,split_from,split_to)
            VALUES (1,'split','2024-01-02',1,4),(1,'reverse_split','2024-01-02',9.72,1),
                   (1,'split','2024-01-03',1,2)""")
        with self.assertRaises(CorporateActionResolutionError):
            adjusted._fetch_actions(self.conn, 1)
        events = adjusted._fetch_actions(self.conn, 1, validation_scope='forward_only')
        self.assertEqual([event.ex_date for event in events], [date(2024, 1, 3)])
        before = self.conn.execute('SELECT dt_ny,bwd_factor,open_ba,high_ba,low_ba,close_ba FROM eod_bars ORDER BY dt_ny').fetchall()
        rows = adjusted._compute_adjusted_rows(1, adjusted._fetch_bars(self.conn, 1), events, validation_scope='forward_only')
        self.conn.execute(adjusted.CREATE_FORWARD_STAGE_SQL)
        adjusted._flush_stage(self.conn, rows, validation_scope='forward_only')
        self.assertEqual(self.conn.execute('SELECT close_fa FROM eod_bars ORDER BY dt_ny').fetchall(), [(50.0,), (50.0,)])
        self.assertEqual(before, self.conn.execute('SELECT dt_ny,bwd_factor,open_ba,high_ba,low_ba,close_ba FROM eod_bars ORDER BY dt_ny').fetchall())
        stored = {row[0]: row[1:] for row in self.conn.execute(adjusted.STORED_FORWARD_SQL, {'instrument_id': 1})}
        self.assertEqual(adjusted.changed_adjustment_rows(rows, stored), [])
        self.conn.execute("INSERT INTO eod_bars(instrument_id,ts_utc,close_u) VALUES (1,'2024-01-01 21:00Z',100)")
        with self.assertRaises(CorporateActionResolutionError):
            adjusted._fetch_actions(self.conn, 1, validation_scope='forward_only')

    def test_price_review_matches_figi_date_and_each_source_even_on_shared_dividend_dates(self):
        self.conn.execute("UPDATE instruments SET share_class_figi='BBG001S5R6Q4' WHERE id=1")
        self.conn.execute("UPDATE instruments SET share_class_figi='BBG005ZVDK57' WHERE id=2")
        self.conn.execute("""INSERT INTO corporate_actions
            (instrument_id,ex_date,action_type,split_from,split_to,cash_amount,vendor_payload) VALUES
            (1,'2021-10-04','reverse_split',6,1,NULL,'{"ticker":"FI"}'),
            (3,'2021-10-04','reverse_split',6,1,NULL,'{"ticker":"FI"}'),
            (2,'2022-06-07','stock_dividend',1,2,NULL,'{"ticker":"AMRK"}'),
            (2,'2024-01-03','cash_dividend',NULL,NULL,0.20,'{"ticker":"AMRK"}'),
            (2,'2024-01-03','cash_dividend',NULL,NULL,0.10,'{"ticker":"GOLD"}'),
            (2,'2025-05-09','cash_dividend',NULL,NULL,0.25,'{"ticker":"AMRK"}')""")
        self.assertEqual(adjusted._fetch_actions(self.conn, 1), [])
        self.assertEqual(adjusted._fetch_actions(self.conn, 3),
                         [adjusted.ActionRow(date(2021, 10, 4), 'reverse_split', 6, 1, None)])
        self.assertEqual(adjusted._fetch_actions(self.conn, 2), [
            adjusted.ActionRow(date(2024, 1, 3), 'cash_dividend', None, None, .10),
            adjusted.ActionRow(date(2025, 5, 9), 'cash_dividend', None, None, .25)])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM corporate_actions").fetchone()[0], 6)

    def test_spin_off_uses_ex_day_raw_open_per_old_share_and_requires_reviewed_inputs(self):
        self.conn.execute("""UPDATE instruments SET share_class_figi=
            (ARRAY['BBG001S5X1N1','BBG020QYV2Q7','BBG00BN969D0','BBG024W5VJF0'])[id] WHERE id<=4""")
        self.conn.execute("""UPDATE symbol_history SET symbol=
            (ARRAY['HON','HONA','CTVA','VYLR'])[instrument_id] WHERE instrument_id<=4""")
        self.conn.execute("""INSERT INTO eod_bars(instrument_id,ts_utc,open_u,close_u,open_fa) VALUES
            (1,'2026-06-26 21:00Z',232,232.21,232),(1,'2026-06-29 21:00Z',235,235,235),
            (2,'2026-06-29 21:00Z',230,228,220),
            (3,'2026-09-30 21:00Z',77,77.65,77),(3,'2026-10-01 21:00Z',12,12,12),
            (4,'2026-10-01 21:00Z',66,65,61)""")
        self.conn.execute("""INSERT INTO corporate_actions(instrument_id,action_type,ex_date,split_from,split_to)
            VALUES (1,'reverse_split','2026-06-29',2,1)""")
        for instrument, expected in ((1, 234.42), (3, 11.65)):
            bars = adjusted._fetch_bars(self.conn, instrument)
            actions = adjusted._fetch_actions(self.conn, instrument)
            self.assertEqual(actions, adjusted._fetch_actions(self.conn, instrument, validation_scope='forward_only'))
            before, after = adjusted._compute_adjusted_rows(instrument, bars, actions)
            self.assertAlmostEqual(before[7], expected)
            self.assertAlmostEqual(after[3], bars[0].close_u / expected)
            self.assertEqual(after[7], bars[1].close_u)
        self.conn.execute("UPDATE symbol_history SET valid_from='2026-10-02' WHERE instrument_id=4")
        with self.assertRaisesRegex(ValueError, "CTVA/VYLR"):
            adjusted._fetch_actions(self.conn, 3)
        self.conn.execute("UPDATE instruments SET share_class_figi='OTHER' WHERE id=2")
        with self.assertRaisesRegex(ValueError, "HON/HONA"):
            adjusted._fetch_actions(self.conn, 1)
        self.conn.execute("""INSERT INTO corporate_actions(instrument_id,action_type,ex_date,cash_amount)
            VALUES (1,'cash_dividend','2026-06-29',115)""")
        with self.assertRaisesRegex(ValueError, "changed HON actions"):
            adjusted._fetch_actions(self.conn, 1)

    def test_partial_session_blocked_then_weekend_revalidates_previous_day(self):
        self.bars(date(2026,9,3),100)
        self.bars(date(2026,9,4),1)
        self.conn.execute("INSERT INTO signal_data_ready(market,session_date,version,coverage,completed_at,valid) VALUES('US','2026-09-04','old','{}',now(),true)")
        with patch.object(ready.psycopg,'connect',side_effect=lambda _:nullcontext(self.conn)):
            ready.publish_ready('unused','US',date(2026,9,5),date(2026,9,5))
        self.assertFalse(self.conn.execute("SELECT valid FROM signal_data_ready WHERE market='US'").fetchone()[0])
        self.conn.execute("""INSERT INTO eod_bars(instrument_id,ts_utc,open_u,high_u,low_u,close_u,open_fa,high_fa,low_fa,close_fa,volume)
          SELECT n,'2026-09-04 21:00Z',10,10,10,10,10,10,10,10,100 FROM generate_series(2,100) n""")
        self.conn.execute("INSERT INTO daily_features(instrument_id,dt_ny,asof) SELECT instrument_id,dt_ny,asof FROM eod_bars ON CONFLICT DO NOTHING")
        with patch.object(ready.psycopg,'connect',side_effect=lambda _:nullcontext(self.conn)):
            ready.publish_ready('unused','US',date(2026,9,5),date(2026,9,5))
        self.assertTrue(self.conn.execute("SELECT valid FROM signal_data_ready WHERE market='US'").fetchone()[0])

    def test_existing_bars_refresh_and_exclude_cn(self):
        self.bars(date(2026,9,4),100)
        self.assertEqual(_load_missing_symbols(self.conn,date(2026,9,4)),[])
        symbols=_load_missing_symbols(self.conn,date(2026,9,4),refresh_existing=True)
        self.assertEqual(len(symbols),100)
        changed=_stage_and_upsert_rows(self.conn,[(1,datetime(2026,9,4,21,tzinfo=timezone.utc),12,12,12,12,200,12,1)])
        self.assertEqual(changed,1)
        self.assertEqual(self.conn.execute('SELECT close_u,volume FROM eod_bars WHERE instrument_id=1').fetchone(),(12,200))
        self.assertEqual(_stage_and_upsert_rows(self.conn,[(1,datetime(2026,9,4,21,tzinfo=timezone.utc),12,12,12,12,200,12,1)]),0)
