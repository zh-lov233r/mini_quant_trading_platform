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

    def test_alexion_uses_first_tradable_ads_open_in_2021_units(self):
        self.day=date(2021,7,22)
        self.source.update(symbol="ALXN",share_class_figi="BBG001S8QH49",delisted_at=self.day,
                           close_u=182.5,close_fa=182.5)
        self.buyer=None
        event,=self.resolve()
        self.assertEqual((event["kind"],event["date"],event["cash_component"],event["successor_open"]),
                         ("mixed","2021-07-22",60.,58.15))
        self.assertAlmostEqual(event["price"],183.528045)
        self.assertEqual(event["successor_figi"],"BBG001SB80N8")
        self.buyer={"id":23,"open_u":116.30}
        with self.assertRaisesRegex(ValueError,"quote disagrees"):
            self.resolve()

    def test_stock_uses_out_of_universe_raw_open_in_old_adjusted_units(self):
        event, = self.resolve()
        self.assertEqual((event["date"], event["instrument_id"], event["successor_id"]),
                         ("2021-10-22", 975, 999))
        self.assertAlmostEqual(event["price"], 6.63495)
        self.assertEqual(self.db.execute.call_args_list[1].args[1]["day"], self.day)

    def test_summit_uses_cash_on_first_suspended_session(self):
        day = date(2025, 2, 11)
        old = MagicMock()
        old.mappings.return_value = [dict(id=1, symbol="SUM", share_class_figi="BBG006K8P6F9",
            currency="USD", close_u=52, close_fa=52, delisted_at=day)]
        self.db.execute.side_effect = [old, []]
        event, = load_merger_settlements(self.db, [1], day, day)
        self.assertEqual((event["date"], event["kind"], event["price"]), ("2025-02-11", "cash", 52.50))
        self.assertEqual(self.db.execute.call_args_list[0].args[1]["day"], date(2025, 2, 10))

    def test_cash_takeovers_use_the_closing_session_before_vendor_delisting(self):
        for symbol, figi, last, day, close, proceeds in (
            ("ARQL", "BBG001S91TD8", date(2020, 1, 15), date(2020, 1, 16), 20.0, 20.0),
            ("CY", "BBG001S5XYK2", date(2020, 4, 15), date(2020, 4, 16), 23.83, 23.85),
            ("TECD", "BBG001S5WMD7", date(2020, 6, 29), date(2020, 6, 30), 144.95, 145.0),
            ("CERE", "BBG00VCYVLJ2", date(2024, 7, 31), date(2024, 8, 1), 44.96, 45.0),
            ("CDAY", "BBG005D7PF43", date(2026, 2, 3), date(2026, 2, 4), 69.86, 70),
            ("CFLT", "BBG007HWGYS3", date(2026, 3, 16), date(2026, 3, 17), 30.99, 31),
            ("TERN", "BBG00KK1SJ17", date(2026, 5, 4), date(2026, 5, 5), 52.95, 53),
        ):
            with self.subTest(symbol=symbol):
                row = MagicMock()
                row.mappings.return_value = [dict(self.source, symbol=symbol, share_class_figi=figi,
                    close_u=close, close_fa=close, delisted_at=date.fromordinal(day.toordinal() + 1))]
                self.db.execute.side_effect = [row, []]
                event, = load_merger_settlements(self.db, [975], day, day)
                self.assertEqual((event["date"], event["kind"], event["price"]), (day.isoformat(), "cash", proceeds))
                self.assertEqual(self.db.execute.call_args_list[-2].args[1]["day"], last)

    def test_concho_exchange_uses_first_conoco_open_after_the_holiday(self):
        self.day = date(2021, 1, 19)
        self.source.update(symbol="CXO", share_class_figi="BBG001ST88V3", close_u=65.60,close_fa=65.60,
                           delisted_at=self.day)
        self.buyer.update(open_u=45.15)
        event, = self.resolve()
        self.assertAlmostEqual(event["price"],65.919)
        self.assertEqual(self.db.execute.call_args_list[1].args[1]["day"],self.day)

    def test_maxim_uses_analog_devices_first_session_open(self):
        self.day = date(2021, 8, 26)
        self.source.update(symbol="MXIM", share_class_figi="BBG001S5TGX2", delisted_at=date(2021, 8, 27),
                           close_u=100, close_fa=100)
        self.buyer["open_u"] = 160
        event, = self.resolve()
        self.assertAlmostEqual(event["price"], 100.80)
        self.assertEqual(self.db.execute.call_args_list[1].args[1],
                         {"day": self.day, "figi": "BBG001S5ND38", "symbol": "ADI"})

    def test_ea_cash_merger_requires_the_reviewed_share_class(self):
        self.day = date(2026, 8, 5)
        self.source.update(symbol="EA", share_class_figi="BBG001S5T5C9", delisted_at=self.day,
                           close_u=209.70, close_fa=209.70)
        event, = self.resolve()
        self.assertEqual((event["date"], event["kind"], event["price"]), ("2026-08-05", "cash", 210.0))
        self.source["share_class_figi"] = "different"
        with self.assertRaisesRegex(ValueError, "identity"):
            self.resolve()

    def test_avb_uses_eqr_open_before_the_vmrk_rename(self):
        self.day = date(2026, 8, 17)
        self.source.update(symbol="AVB", share_class_figi="BBG001S7J2H8", delisted_at=date(2026, 8, 18),
                           close_u=184.06, close_fa=184.06)
        self.buyer["open_u"] = 65.96
        event, = self.resolve()
        self.assertAlmostEqual(event["price"], 184.22628)
        self.assertEqual(self.db.execute.call_args_list[1].args[1],
                         {"day": self.day, "figi": "BBG001S723L9", "symbol": "EQR"})

    def test_syy_uses_the_first_session_of_the_new_share_class(self):
        self.day = date(2026, 12, 21)
        self.source.update(symbol="SYY", share_class_figi="BBG001S5WJS8", delisted_at=date(2026, 12, 18),
                           close_u=78.66, close_fa=78.66)
        self.buyer["open_u"] = 79.38
        event, = self.resolve()
        self.assertEqual((event["date"], event["kind"], event["price"]), ("2026-12-21", "stock", 79.38))
        self.assertEqual(self.db.execute.call_args_list[1].args[1],
                         {"day": self.day, "figi": "BBG025NYZ837", "symbol": "SYY"})
        self.source["delisted_at"] = date(2026, 12, 17)
        with self.assertRaisesRegex(ValueError, "identity"):
            self.resolve()

    def test_frc_uses_only_the_first_otc_open_in_old_adjusted_units(self):
        day = date(2023, 5, 3)
        maxr, frc = MagicMock(), MagicMock()
        maxr.mappings.return_value = []
        frc.mappings.return_value = [dict(self.source, symbol="FRC", share_class_figi="BBG001TG3G38",
                                          delisted_at=day, close_u=3.51, close_fa=1.755)]
        self.db.execute.side_effect = [maxr, frc, []]
        event, = load_merger_settlements(self.db, [975], day, day)
        self.assertEqual((event["kind"], event["otc_symbol"], event["otc_open"]), ("otc", "FRCB", 0.396))
        self.assertAlmostEqual(event["price"], 0.198)
        self.assertEqual(self.db.execute.call_args_list[1].args[1]["day"], date(2023, 4, 28))

    def test_interpublic_uses_omnicom_open_after_thanksgiving(self):
        self.day = date(2025, 11, 28)
        self.source.update(symbol="IPG", share_class_figi="BBG001S6RLK5", delisted_at=self.day,
                           close_u=24, close_fa=24)
        self.buyer["open_u"] = 71.06
        event, = self.resolve()
        self.assertEqual((event["date"], event["kind"], event["consideration"]), ("2025-11-28", "stock", .344))
        self.assertAlmostEqual(event["price"], 24.44464)
        self.assertEqual(self.db.execute.call_args_list[0].args[1]["day"], date(2025, 11, 26))
        self.assertEqual(self.db.execute.call_args_list[1].args[1],
                         {"day": self.day, "figi": "BBG001S5VR10", "symbol": "OMC"})

    def test_no_price_or_wrong_share_class_cannot_be_settled(self):
        self.buyer["open_u"] = None
        with self.assertRaisesRegex(ValueError, "KRG open"):
            self.resolve()
        self.source["share_class_figi"] = "REUSED"
        with self.assertRaisesRegex(ValueError, "identity"):
            self.resolve()

    def test_kenvue_cash_and_stock_are_scaled_once_in_legacy_units(self):
        self.day = date(2026, 11, 2)
        self.source.update(symbol="KVUE", share_class_figi="BBG01C79X614", delisted_at=date(2026, 11, 3))
        self.buyer["open_u"] = 109.24
        event, = self.resolve()
        self.assertEqual((event["kind"], event["cash_component"], event["successor"]), ("mixed", 1.75, "KMB"))
        self.assertAlmostEqual(event["price"], (109.24 * 0.14625 + 3.50) / 2)

    def test_xom_uses_first_new_identity_open_and_requires_old_last_print(self):
        self.day = date(2026, 6, 23)
        self.source.update(symbol="XOM", share_class_figi="BBG001S69V32", delisted_at=date(2026, 6, 22),
                           close_u=140, close_fa=140)
        self.buyer["open_u"] = 139.46
        event, = self.resolve()
        self.assertEqual((event["date"], event["price"]), ("2026-06-23", 139.46))
        self.assertEqual(self.db.execute.call_args_list[1].args[1]["figi"], "BBG023CY9NL0")
        self.source["delisted_at"] = date(2026, 6, 21)
        with self.assertRaisesRegex(ValueError, "identity"):
            self.resolve()

    def test_us_steel_releases_stale_holding_on_first_suspended_day(self):
        self.day = date(2025, 6, 18)
        self.source.update(symbol="X", share_class_figi="BBG001S5XL75", delisted_at=None,
                           close_u=54.84, close_fa=54.84)
        old = MagicMock()
        old.mappings.return_value = [self.source]
        self.db.execute.side_effect = [old, []]
        event, = load_merger_settlements(self.db, [975], self.day, self.day)
        self.assertEqual((event["date"], event["price"], event["kind"]), ("2025-06-18", 55, "cash"))

    def test_unreviewed_merger_is_blocked_without_looking_at_future_events(self):
        self.db.execute.return_value = [(98, date(2021, 10, 20), "UNKNOWN")]
        with self.assertRaisesRegex(ValueError, "need review"):
            load_merger_settlements(self.db, [98], date(2021, 10, 1), date(2021, 10, 21))
        self.assertEqual(self.db.execute.call_count, 1)
