from datetime import date
import os
import unittest

import psycopg

from backend.utils.dated_identity import listing_date, review_events
from backend.utils.repair_dated_identity import apply_changes


class DatedFixture:
    def setUp(self):
        self.item = dict(id=1, listed_at=None, delisted_at=None, cik="01",
                         share_class_figi="class", composite_figi="composite")
        self.panel = {}
        for symbol, day in [("OLD", "2020-01-02"), ("OLD", "2020-01-03"), ("NEW", "2020-01-06")]:
            self.panel[symbol, day] = dict(self.item, symbol=symbol, ticker=symbol, status=200,
                                           date=day, primary_exchange="XNAS", list_date="2019-06-10")
        self.events = [dict(self.item, id=i, ticker=t, event_date=date(2020, 1, d), exchange="XNAS")
                       for i, t, d in [(1, "OLD", 2), (2, "NEW", 6)]]
        self.interval = dict(id=7, instrument_id=1, symbol="NEW", valid_from=date(1900, 1, 1),
                             valid_to=None, source="massive", exchange="XNAS", valid_from_precision="unknown")

    def review(self):
        return review_events(self.item, self.events, [self.interval], self.panel,
                             {date(2020, 1, 6): date(2020, 1, 3)})


class DatedIdentityTests(DatedFixture, unittest.TestCase):
    def test_two_dates_and_consistent_share_identity(self):
        x, y, z = self.panel.values()
        first = date(2020, 1, 2)
        self.assertEqual(listing_date(self.item, [x, dict(y, composite_figi="venue")], first), date(2019, 6, 10))
        for wrong in (x, dict(y, cik="other"), dict(y, share_class_figi="other"), dict(y, list_date="2019-06-11")):
            self.assertIsNone(listing_date(self.item, [x, wrong], first))
        self.assertIsNone(listing_date(self.item, [x, y, z], date(2018, 1, 1)))
        self.assertIsNone(listing_date(dict(self.item, listed_at=first), [x, y], first))

    def test_wrong_issuer_cannot_authorize_rename(self):
        self.panel["OLD", "2020-01-03"]["cik"] = "another"
        self.assertEqual(self.review(), ({}, {}))

    def test_duplicate_requires_prior_same_identity(self):
        self.events = self.events[1:]
        self.assertEqual(self.review(), ({}, {}))
        self.panel["NEW", "2020-01-03"] = dict(self.panel["NEW", "2020-01-06"], date="2020-01-03")
        self.assertEqual(self.review(), ({2: "rejected"}, {}))



@unittest.skipUnless(os.environ.get("TEST_POSTGRESQL_URL"), "requires isolated PostgreSQL")
class IdentityDatabaseTests(DatedFixture, unittest.TestCase):
    def test_split_preserves_unknown_prefix_and_exact_effective_dates(self):
        decisions, edits = self.review()
        self.assertEqual(decisions, {1: "applied", 2: "applied"})
        with psycopg.connect(os.environ["TEST_POSTGRESQL_URL"]) as db:
            db.execute("""CREATE TEMP TABLE instruments(id int,listed_at date,updated_at timestamptz);
                CREATE TEMP TABLE symbol_history(id serial primary key,instrument_id int,symbol text,
                exchange text,valid_from date,valid_to date,source text,valid_from_precision text,
                mic text,currency text,is_primary boolean,updated_at timestamptz,asof timestamptz);
                CREATE TEMP TABLE security_ticker_events(id int,resolution_status text,resolution_reason text,
                    before_intervals jsonb,after_intervals jsonb,applied_at timestamptz,asof timestamptz);
                INSERT INTO instruments VALUES(1,NULL,NULL);
                INSERT INTO symbol_history VALUES(7,1,'NEW','XNAS','1900-01-01',NULL,'massive','unknown',
                    'XNAS','USD',true,NULL,NULL);
                INSERT INTO security_ticker_events VALUES(1,'unresolved'),(2,'unresolved')""")
            apply_changes(db, dict(changes=[dict(item=self.item, listed=date(2019, 6, 10), decisions=decisions,
                                                edits=edits, before=[self.interval], events=self.events)]))
            self.assertEqual(db.execute("SELECT listed_at FROM instruments").fetchone()[0], date(2019, 6, 10))
            self.assertEqual(db.execute("""SELECT symbol,valid_from,valid_to,valid_from_precision
                FROM symbol_history ORDER BY valid_from""").fetchall(), [
                ("NEW", date(1900, 1, 1), date(2020, 1, 1), "unknown"),
                ("OLD", date(2020, 1, 2), date(2020, 1, 5), "exact"),
                ("NEW", date(2020, 1, 6), None, "exact")])
            self.assertEqual(db.execute("SELECT count(*) FROM security_ticker_events WHERE resolution_status='applied' "
                                        "AND jsonb_array_length(after_intervals)=3").fetchone()[0], 2)
