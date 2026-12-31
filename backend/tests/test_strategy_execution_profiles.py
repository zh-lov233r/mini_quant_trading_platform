from datetime import date, timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import quant_kernel

from src.services.execution_profile_service import (
    bind_profile_calendar, freeze_paper_opening_basis, market_states, paper_opening_scale,
)
from src.services.strategy_research_presets import PRESETS
from src.services.strategy_registry import build_strategy_catalog, normalize_strategy_params


class ExecutionProfileTests(unittest.TestCase):
    def test_signal_calendar_uses_only_closes_available_on_the_signal_day(self):
        first = date(2020, 1, 1)
        closes = [((first + timedelta(days=i)).isoformat(), 100.) for i in range(64)]
        day = first + timedelta(days=63)
        after = day + timedelta(days=1)
        series = closes + [(after.isoformat(), 120.)]
        states = market_states(series, day, after)
        self.assertEqual(states, {day.isoformat(): ("range", "normal"), after.isoformat(): ("up", "high")})
        self.assertEqual(market_states(closes, day, day)[day.isoformat()], states[day.isoformat()])
        runtime = {"params": {"signal": {"execution_profile": "rank_range"}}}
        self.assertEqual(bind_profile_calendar(runtime, states)["profile_signal_dates"], [day.toordinal()])
        with self.assertRaisesRegex(ValueError, "required SPY"):
            bind_profile_calendar(runtime, states, expected_days=[after + timedelta(days=1)])
        with self.assertRaisesRegex(ValueError, "63 prior"):
            market_states(closes[1:], day, day)

    def test_spy_close_is_unavailable_at_an_earlier_markets_signal_time(self):
        from src.services.execution_profile_service import require_profile_us_instruments
        from src.services.signal_scan_service import validate_strategy_market

        runtime = {"strategy_type": "double_bottom", "params": {"signal": {"execution_profile": "rank_range"}, "risk": {}}}
        db = MagicMock()
        with self.assertRaisesRegex(ValueError, "cross_market"):
            validate_strategy_market(db, runtime, "CN")
        validate_strategy_market(db, runtime, "US")
        db.scalars.return_value = [12]
        with self.assertRaisesRegex(ValueError, "US instruments"):
            require_profile_us_instruments(db, [12, 37])
        require_profile_us_instruments(db, [12])

    def test_published_profile_choices_and_presets_agree(self):
        for item in build_strategy_catalog():
            kind = item["strategy_type"]
            fields = item["parameter_schema"]["properties"]["signal"]["properties"]
            options = {p["values"]["signal.execution_profile"] for p in PRESETS.get(kind, [])
                       if "signal.execution_profile" in p["values"]}
            if options:
                self.assertEqual(set(fields["execution_profile"]["enum"]), options | {"off"})
                self.assertEqual(item["defaults"]["signal"]["execution_profile"], "off")
                for option in options:
                    params = normalize_strategy_params(kind, {"signal": {"execution_profile": option}})
                    self.assertEqual(params["signal"]["execution_profile"], option)
            else:
                self.assertNotIn("execution_profile", fields)
        with self.assertRaises(ValueError):
            normalize_strategy_params("double_bottom", {"signal": {"execution_profile": "entry_always"}})

    def test_split_at_the_next_open_preserves_the_gap_in_atr_units(self):
        db = MagicMock()
        db.execute.return_value.all.return_value = [(7, 100.)]
        event = SimpleNamespace(instrument_id=7, metadata={"opening_budget_basis": {"close": 50., "atr": 2.}})
        freeze_paper_opening_basis(db, [event], date(2022, 1, 3))
        basis = event.metadata["opening_budget_basis"]
        self.assertEqual(basis, {"close": 100., "atr": 4.})
        self.assertEqual(quant_kernel.opening_budget_scale(100., 4., 103.), 1.)
        with patch("src.services.corporate_action_service.load_effective_actions", return_value=[
            {"action_type": "split", "split_from": 1, "split_to": 2}
        ]):
            self.assertEqual(paper_opening_scale(db, 7, date(2022, 1, 3), date(2022, 1, 4), basis, 51.6), .6)
