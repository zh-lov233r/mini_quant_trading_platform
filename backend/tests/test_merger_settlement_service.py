from datetime import date
from unittest import TestCase
from unittest.mock import MagicMock

from src.services.merger_settlement_service import load_merger_settlements


class MergerSettlementTests(TestCase):
    def setUp(self):
        self.db = MagicMock()
        self.db.scalars.return_value.first.return_value = None
        self.source = dict(id=975, share_class_figi="BBG001SNFH93", currency="USD",
                           symbol="RPAI", close_u=14, close_fa=7, delisted_at=date(2021, 10, 25))
        self.buyer = dict(id=999, open_u=21.3)
        self.day = date(2021, 10, 22)

    def resolve(self):
        old, new = MagicMock(), MagicMock()
        old.mappings.return_value = [self.source]
        new.mappings.return_value.one_or_none.return_value = self.buyer
        self.db.execute.side_effect = [old, new, []]
        return load_merger_settlements(self.db, [975], self.day, self.day)

    def test_stock_uses_out_of_universe_raw_open_in_old_adjusted_units(self):
        event, = self.resolve()
        self.assertEqual((event["date"], event["instrument_id"], event["successor_id"]),
                         ("2021-10-22", 975, 999))
        self.assertAlmostEqual(event["price"], 6.63495)
        self.assertEqual(self.db.execute.call_args_list[1].args[1]["day"], self.day)

    def test_no_price_or_wrong_share_class_cannot_be_settled(self):
        self.buyer["open_u"] = None
        with self.assertRaisesRegex(ValueError, "KRG open"):
            self.resolve()
        self.source["share_class_figi"] = "REUSED"
        with self.assertRaisesRegex(ValueError, "identity"):
            self.resolve()

    def test_unreviewed_merger_is_blocked_without_looking_at_future_events(self):
        self.db.execute.return_value = [(98, date(2021, 10, 20), "UNKNOWN")]
        with self.assertRaisesRegex(ValueError, "need review"):
            load_merger_settlements(self.db, [98], date(2021, 10, 1), date(2021, 10, 21))
        self.assertEqual(self.db.execute.call_count, 1)
