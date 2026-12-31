import os
from datetime import date
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from backend.utils.sync_stock_baskets import rename_members, verified_chains
from backend.utils.backfill_ticker_events_from_massive import _preflight_intervals
from src.models.tables import MarketLifecycleReview
from src.services.market_lifecycle_service import require_settleable_window, reviewed_halts, unresolved_members


class BasketPublicationTests(TestCase):
    def test_chain_preserves_order_and_repeat_is_empty(self):
        steps = [dict(symbol="A", successor="B", instrument_id=4, effective="2025-01-01"),
                 dict(symbol="B", successor="C", instrument_id=4, effective="2025-05-01")]
        chains = verified_chains(steps, {"C": 4})
        updated, events = rename_members(["D", "A", "E", "C"], chains)
        self.assertEqual((updated, events), (["D", "C", "E"], steps))
        self.assertEqual(rename_members(updated, chains), (updated, []))

    def test_refuse_reused_wrong_order_and_multi_target(self):
        step = dict(symbol="ABC", successor="DEF", instrument_id=6, effective="2024-04-01")
        for other in [dict(step, successor="XYZ"), dict(step, symbol="DEF", successor="ABC"),
                      dict(step, symbol="DEF", successor="XYZ", instrument_id=7, effective="2025-01-01"),
                      dict(step, symbol="DEF", successor="XYZ", effective="2023-01-01")]:
            self.assertNotIn("ABC", verified_chains([step, other], {"XYZ": 6, "DEF": 6}))
        self.assertFalse(verified_chains([step], {"DEF": 9}))

    def test_later_event_import_respects_reviewed_intervals(self):
        conn = Mock()
        conn.execute.return_value.fetchall.return_value = [
            (18, "XNAS", "OLD", date(2020, 1, 1), None, True, "exact", "reviewed_identity")]
        reason = _preflight_intervals(conn, SimpleNamespace(instrument_id=8, first_bar=None), [])
        self.assertIn("reviewed history", reason)


class SettlementReviewTests(TestCase):
    def test_window_is_inclusive_and_scoped_to_the_requested_issue(self):
        engine = create_engine("sqlite://")
        MarketLifecycleReview.__table__.create(engine)
        with Session(engine) as db:
            db.add(MarketLifecycleReview(instrument_id=7, symbol="OLD", kind="merger_pending",
                starts_on=date(2026, 12, 4), ends_on=date(2026, 12, 8),
                share_class_figi="A", evidence="review 34"))
            db.commit()
            require_settleable_window(db, [7], date(2026, 12, 1), date(2026, 12, 9),
                                      verified={(7, "OLD", "A", date(2026, 12, 4))})
            with self.assertRaisesRegex(ValueError, "Merger review"):
                require_settleable_window(db, [7], date(2026, 12, 1), date(2026, 12, 9),
                                          verified={(7, "OLD", "B", date(2026, 12, 4))})
            for d in (4, 6, 8):
                with self.assertRaisesRegex(ValueError, "OLD.*2026-12-04.*review 34"):
                    require_settleable_window(db, [1, 7], date(2026, 12, d), date(2026, 12, 9))
            for d in (3, 9):
                require_settleable_window(db, [7], date(2026, 12, d), date(2026, 12, d))
            require_settleable_window(db, [1], date(2026, 12, 1), date(2026, 12, 10))
        engine.dispose()


@skipUnless(os.getenv("MARKET_DATA_TEST_DATABASE_URL"), "requires isolated PostgreSQL")
class BasketIdentityTests(TestCase):
    def test_reviewed_reuse_resolves_only_owners_in_window(self):
        from src.services.backtest_universe_service import resolve_backtest_universe

        engine = create_engine(os.environ["MARKET_DATA_TEST_DATABASE_URL"])
        self.addCleanup(engine.dispose)
        with Session(engine) as db:
            db.execute(text("""CREATE TEMP TABLE instruments AS
                SELECT 11 AS id,'DRAD' AS ticker_canonical,false AS is_active,
                       NULL::date AS listed_at,date '2025-08-22' AS delisted_at
                UNION ALL SELECT 12,'STRR',true,NULL,NULL"""))
            db.execute(text("""CREATE TEMP TABLE symbol_history AS
                SELECT 11 AS instrument_id,'STRR' AS symbol, date '2021-01-04' AS valid_from,
                       date '2025-08-21' AS valid_to,true AS is_primary,'reviewed_identity' AS source
                UNION ALL SELECT 12,'HSON','2003-03-17','2025-09-04',true,'reviewed_identity'
                UNION ALL SELECT 12,'STRR','2025-09-05',NULL,true,'reviewed_identity'"""))

            def owners(start, end):
                resolved = resolve_backtest_universe(db, ["STRR"], start_date=start, end_date=end)
                return [row.instrument_id for row in resolved.instruments]

            self.assertEqual(owners(date(2025, 3, 1), date(2025, 8, 21)), [11])
            self.assertEqual(owners(date(2025, 8, 21), date(2025, 9, 5)), [11, 12])
            self.assertEqual(owners(date(2025, 9, 5), date(2025, 9, 8)), [12])
            with self.assertRaisesRegex(ValueError, "no instruments"):
                owners(date(2025, 8, 22), date(2025, 9, 4))

    def test_reimport_preserves_closed_issue_and_rejected_class(self):
        import psycopg
        from backend.utils.backfill_instruments_and_symbol import UPSERT_INSTR, SQL_DEACTIVATE_MISSING_FIGI
        from backend.utils.backfill_ticker_events_from_massive import NormalizedEvent, _mark_resolution

        url = os.environ["MARKET_DATA_TEST_DATABASE_URL"].replace("postgresql+psycopg:", "postgresql:")
        with psycopg.connect(url) as conn:
            conn.execute("""CREATE TEMP TABLE instruments (id int, share_class_figi text unique, composite_figi text,
                cik text, ticker_canonical text, exchange text, asset_type text, share_class text, name text,
                currency text, listed_at date, delisted_at date, is_active boolean, vendor_source text, updated_at timestamptz)""")
            conn.execute("""INSERT INTO instruments(id,share_class_figi,ticker_canonical,exchange,delisted_at,is_active)
                VALUES(11,'FIGI','OLD','XNAS','2025-08-22',false)""")
            conn.execute("""CREATE TEMP TABLE symbol_history AS SELECT 11 AS instrument_id, 'NEW' AS symbol,
                true AS is_primary, 'reviewed_identity' AS source, date '2025-08-21' AS valid_to,
                date '2021-01-04' AS valid_from, 'exact' AS valid_from_precision""")
            row = dict(share_class_figi='FIGI', composite_figi=None, cik=None, ticker='OLD', exchange='XNAS',
                       type='CS', share_class=None, name='Old', currency='USD', list_date=None,
                       delisted_at='2021-01-04', active=False)
            for query in (UPSERT_INSTR, SQL_DEACTIVATE_MISSING_FIGI):
                self.assertIsNone(conn.execute(query, row).fetchone())
            conn.execute("UPDATE instruments SET listed_at='2021-01-04',is_active=true,delisted_at=NULL")
            row.update(active=True, list_date="2003-12-02", delisted_at=None, ticker="NEW")
            conn.execute(UPSERT_INSTR, row)
            self.assertEqual(conn.execute("SELECT listed_at FROM instruments").fetchone(), (date(2021, 1, 4),))
            conn.execute("""CREATE TEMP TABLE security_ticker_events AS SELECT 11 AS instrument_id,
                date '2021-01-04' AS event_date,'ticker_change' AS event_type,'OTHER' AS ticker,
                'massive' AS vendor_source,'rejected' AS resolution_status,'reviewed_identity:class' AS resolution_reason,
                NULL::text AS exchange,NULL::text AS share_class_figi,NULL::jsonb AS before_intervals,
                NULL::jsonb AS after_intervals,NULL::timestamptz AS applied_at,NULL::timestamptz AS asof""")
            _mark_resolution(conn, SimpleNamespace(instrument_id=11), [NormalizedEvent(date(2021, 1, 4), "OTHER", {})],
                             status="unresolved", reason="new import")
            self.assertEqual(conn.execute("SELECT resolution_status FROM security_ticker_events").fetchone(), ("rejected",))

    def test_cash_and_same_ticker_stock_settlement(self):
        from src.services.merger_settlement_service import load_merger_settlements

        engine = create_engine(os.environ["MARKET_DATA_TEST_DATABASE_URL"])
        self.addCleanup(engine.dispose)
        with Session(engine) as db:
            for sql in (
                "CREATE TEMP TABLE market_lifecycle_reviews (instrument_id int,kind text,starts_on date,"
                "ends_on date,symbol text,successor text,share_class_figi text,evidence text)",
                "CREATE TEMP TABLE instruments AS SELECT 1 AS id,'BBG011FS2K56' AS share_class_figi,"
                "'USD' AS currency,date '2026-05-20' AS delisted_at,'MCW' AS ticker_canonical "
                "UNION ALL SELECT 2,'BBG001S5ZT85','USD','2026-12-02',NULL "
                "UNION ALL SELECT 3,'BBG026NQCBB1','USD',NULL,'NG'",
                "CREATE TEMP TABLE symbol_history AS SELECT 1 AS instrument_id,'MCW' AS symbol,"
                "date '2021-06-25' AS valid_from,date '2026-05-19' AS valid_to,true AS is_primary "
                "UNION ALL SELECT 2,'NG','2003-12-02','2026-12-01',true "
                "UNION ALL SELECT 3,'NG','2026-12-02',NULL,true",
                "CREATE TEMP TABLE corporate_actions AS SELECT 1 AS instrument_id,'merger' AS action_type,"
                "date '2026-05-19' AS ex_date UNION ALL SELECT 2,'merger','2026-12-02'",
                "CREATE TEMP TABLE eod_bars AS SELECT 1 AS instrument_id,date '2026-05-18' AS dt_ny,"
                "7.1 AS close_u,7.1 AS close_fa,7.1 AS open_u UNION ALL SELECT 2,'2026-12-01',4.92,4.92,4.98",
            ):
                db.execute(text(sql))
            may, dec = date(2026, 5, 19), date(2026, 12, 2)
            cash, = load_merger_settlements(db, [1, 2, 3], may, may)
            self.assertEqual(cash["price"] * 100, 700)
            self.assertEqual(load_merger_settlements(db, [1], dec, dec), [])
            with self.assertRaisesRegex(ValueError, "Missing verified merger open for NG"):
                load_merger_settlements(db, [2, 3], dec, dec)
            db.execute(text("INSERT INTO eod_bars VALUES (3,'2026-12-02',5.28,5.28,5.09)"))
            stock, = load_merger_settlements(db, [2, 3], dec, dec)
            self.assertEqual((stock["instrument_id"], stock["successor_id"]), (2, 3))
            self.assertAlmostEqual(stock["price"] * 100, 509)
            self.assertEqual(load_merger_settlements(db, [3], dec, dec), [])
            db.execute(text("UPDATE eod_bars SET close_fa=3.55 WHERE instrument_id=1"))
            scaled, = load_merger_settlements(db, [1], may, may)
            self.assertAlmostEqual(scaled["price"] * 1.5, 5.25)

    def test_strr_uses_hson_open_and_fails_closed_without_it(self):
        from src.services.merger_settlement_service import load_merger_settlements

        engine = create_engine(os.environ["MARKET_DATA_TEST_DATABASE_URL"])
        self.addCleanup(engine.dispose)
        with Session(engine) as db:
            for statement in (
                "CREATE TEMP TABLE instruments AS SELECT 11 AS id,'BBG001SFBBM2' AS share_class_figi, "
                "'USD' AS currency, date '2025-08-22' AS delisted_at,'DRAD' AS ticker_canonical "
                "UNION ALL SELECT 12,'BBG001SGFTT0','USD',NULL,'STRR'",
                "CREATE TEMP TABLE symbol_history AS SELECT 11 AS instrument_id,'STRR' AS symbol, "
                "date '2021-01-04' AS valid_from,date '2025-08-21' AS valid_to,true AS is_primary "
                "UNION ALL SELECT 12,'HSON','2003-03-17','2025-09-04',true "
                "UNION ALL SELECT 12,'STRR','2025-09-05',NULL,true",
                "CREATE TEMP TABLE eod_bars AS SELECT 11 AS instrument_id, date '2025-08-21' AS dt_ny, "
                "2.13 AS close_u,2.13 AS close_fa,2.10 AS open_u",
                "CREATE TEMP TABLE corporate_actions AS SELECT 11 AS instrument_id,'merger' AS action_type, "
                "date '2025-08-22' AS ex_date",
                "CREATE TEMP TABLE market_lifecycle_reviews (instrument_id int,kind text,starts_on date,ends_on date,symbol text,successor text,share_class_figi text,evidence text)",
            ):
                db.execute(text(statement))
            day = date(2025, 8, 22)
            with self.assertRaisesRegex(ValueError, "Missing verified merger open"):
                load_merger_settlements(db, [11, 12], day, day)
            db.execute(text("INSERT INTO eod_bars VALUES (12,'2025-08-22',9.13,9.13,9.58)"))
            event, = load_merger_settlements(db, [11, 12], day, day)
            self.assertEqual((event["instrument_id"], event["successor_id"]), (11, 12))
            self.assertAlmostEqual(event["price"], 2.2034)
            self.assertEqual(load_merger_settlements(db, [12], day, day), [])

    def test_system_owner_and_partial_halt_day(self):
        engine = create_engine(os.environ["MARKET_DATA_TEST_DATABASE_URL"])
        self.addCleanup(engine.dispose)
        with Session(engine) as db:
            for statement in (
                "CREATE TEMP TABLE instruments AS SELECT 2 AS id, 'ABC' AS ticker_canonical, "
                "true AS is_active, 'us' AS locale, 'CLASS' AS share_class_figi",
                "CREATE TEMP TABLE symbol_history (instrument_id int, symbol text, valid_from date, "
                "valid_to date, is_primary boolean, source text)",
                "INSERT INTO symbol_history VALUES (1,'ABC','2018-01-01','2021-01-01',true,'vendor'),"
                "(2,'ABC','2022-01-01',NULL,true,'vendor')",
                "CREATE TEMP TABLE market_lifecycle_reviews AS SELECT 2 AS instrument_id, "
                "'CLASS' AS share_class_figi, 'halt' AS kind, date '2024-01-02' AS starts_on, NULL::date AS ends_on",
                "CREATE TEMP TABLE eod_bars AS SELECT 2 AS instrument_id, date '2024-01-02' AS dt_ny",
            ):
                db.execute(text(statement))
            self.assertEqual(unresolved_members(db, ["ABC"]), ["ABC"])
            self.assertEqual(unresolved_members(db, ["ABC"], date(2024, 1, 2), system_pool=True), [])
            self.assertEqual(unresolved_members(db, ["ABC"], date(2020, 1, 2), system_pool=True), ["ABC"])
            self.assertEqual(reviewed_halts(db, ["ABC"]), ["ABC"])
            db.execute(text("INSERT INTO eod_bars VALUES (2, '2024-01-03')"))
            self.assertEqual(reviewed_halts(db, ["ABC"]), [])
