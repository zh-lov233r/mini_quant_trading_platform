"""Storage accepts the native finite domain without changing price rounding."""
import math
import unittest
import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4
from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from src.services.support_resistance_persistence_service import _validate_persisted_zone_row, _validate_run_event_row


class SupportResistanceNumericDomainTests(unittest.TestCase):
    def zone(self):
        return dict(symbol='TEST', zone_key='zone', effective_from=date(2024, 1, 2),
            role='support', status='active', center_price=1.8e18, lower_price=1.7e18,
            upper_price=1.9e18, atr_width=1e16, slope_per_session=-1e14,
            end_center_price=1.8e18, end_lower_price=1.7e18, end_upper_price=1.9e18,
            fit_residual_atr=0.25)

    def test_large_native_prices_are_valid_but_invalid_geometry_still_fails(self):
        _validate_persisted_zone_row(self.zone())
        _validate_run_event_row(dict(symbol='TEST', event_type='touch', event_date=date(2024,1,2),
            lower_price=1.7e18, upper_price=1.9e18, payload={}))
        for field, value in [('center_price', math.inf), ('lower_price', 0),
                             ('upper_price', 1.6e18), ('atr_width', math.nan),
                             ('fit_residual_atr', 1e10)]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                _validate_persisted_zone_row({**self.zone(),field:value})


URL = os.getenv('RESEARCH_DUAL_PATH_TEST_DATABASE_URL', '')


@unittest.skipUnless(URL, 'Set the dedicated PostgreSQL research upgrade-test URL')
class SupportResistanceNumericPostgresTests(unittest.TestCase):
    def test_native_numeric_copy_and_state_hydration_round_trip(self):
        import quant_kernel
        from backend.tests.test_native_backtest_kernel import NativeBacktestKernelTests
        from src.models.tables import Instrument, Strategy, StrategyRun, SupportResistanceZoneVersion
        from src.services.native_support_state import NativeSupportState
        from src.services.strategy_registry import normalize_strategy_params
        from src.services.support_resistance_persistence_service import (
            persist_support_resistance_run, hydrate_state_from_materialization, _zone_version_rows)
        url = make_url(URL)
        self.assertIn(url.host, {'localhost', '127.0.0.1'})
        self.assertTrue(url.database.startswith('quant_ai_research_upgrade_'))
        engine = create_engine(URL)
        self.addCleanup(engine.dispose)
        for factor in (1.0, 1e16):
            with self.subTest(factor=factor), Session(engine) as db:
                stock = Instrument(share_class_figi=uuid4().hex, ticker_canonical='SRT'+uuid4().hex[:8].upper(), exchange='XNYS')
                params = normalize_strategy_params('support_resistance', {})
                strategy = Strategy(strategy_key=uuid4().hex, name='Numeric round trip', strategy_type='support_resistance', params=params, version=1)
                db.add_all([stock, strategy]); db.flush()
                days = []
                for n in range(240):
                    day = date(2024,1,1)+timedelta(days=n)
                    price = (100+5*math.sin(n/5))*factor
                    days.append((day, {stock.ticker_canonical: dict(instrument_id=stock.id, symbol=stock.ticker_canonical,
                        asset_type='CS', exchange='XNYS', dt_ny=day, ts=datetime(day.year,day.month,day.day,21,tzinfo=UTC),
                        open=price, high=price+factor, low=price-factor, close=price, close_unadjusted=price,
                        atr_14=2*factor, volume=1e6, volume_sma_20=1e6)}))
                dataset = NativeBacktestKernelTests()._dataset(days)
                runtime = {'strategy_type':'support_resistance','params':params}
                result = quant_kernel.run_backtest(dataset, runtime, {'initial_cash':100000})
                state = NativeSupportState(result, dataset)
                run = StrategyRun(strategy_id=strategy.id, strategy_version=1, mode='backtest', status='running',
                    config_snapshot=params, window_start=days[0][0], window_end=days[-1][0])
                db.add(run); db.flush()
                materialization = persist_support_resistance_run(db, run=run, runtime=runtime, state=state,
                    symbols=[stock.ticker_canonical], coverage_start=days[0][0], coverage_end=days[-1][0])
                expected = list(_zone_version_rows(materialization, state, {stock.ticker_canonical:stock.id}))
                self.assertGreater(len(expected), 0)
                saved = list(db.scalars(select(SupportResistanceZoneVersion).where(
                    SupportResistanceZoneVersion.materialization_id==materialization.id)))
                by_key = {(row.zone_key, row.version): row for row in saved}
                for row in expected:
                    stored = by_key[(row['zone_key'],row['version'])]
                    for key in ('center_price','lower_price','upper_price','atr_width','slope_per_session',
                                'end_center_price','end_lower_price','end_upper_price'):
                        self.assertIsInstance(getattr(stored,key), Decimal)
                        self.assertEqual(getattr(stored,key), row[key])
                        self.assertEqual(getattr(stored,key).as_tuple().exponent, -10)
                restored = hydrate_state_from_materialization(db, materialization).symbols[str(stock.id)]
                self.assertEqual([row['center'] for row in restored.cached_zone_timeline],
                    [float(row['center_price']) for row in expected])
                self.assertEqual(materialization.audit_schema_version, 3)
                db.rollback()  # Test-only rows never alter other isolated acceptance cases.
