"""Opt-in readiness checks against rollback-only synthetic PostgreSQL market inputs."""
import copy
from datetime import date, timedelta
import os
from time import perf_counter
from unittest import TestCase, skipUnless
from uuid import uuid4

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from src.models.tables import Instrument
from src.research.preflight import check_plan
from src.research.schemas import PlanDraft
from src.services.columnar_market_data_loader import FEATURE_FIELDS
from src.services.strategy_registry import build_strategy_catalog


URL = os.getenv('RESEARCH_PREFLIGHT_TEST_DATABASE_URL', '')


@skipUnless(URL, 'set RESEARCH_PREFLIGHT_TEST_DATABASE_URL to a dedicated local quant_ai_research_upgrade_* database')
class ResearchPreflightPostgresTests(TestCase):
    @classmethod
    def setUpClass(cls):
        url = make_url(URL)
        if url.host not in {'localhost', '127.0.0.1'} or not url.database.startswith('quant_ai_research_upgrade_'):
            raise RuntimeError('Only a dedicated local research upgrade-test database is allowed')
        cls.engine = create_engine(URL)

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        self.db = Session(self.engine, autoflush=False, expire_on_commit=False)
        self.addCleanup(self.db.close)
        self.start, self.end = date(2024, 1, 2), date(2024, 1, 5)
        self.coverage_start = self.start - timedelta(days=400)
        self.seed = self.coverage_start - timedelta(days=1)
        self.stock = self.instrument('CS', date(2020, 1, 1))
        self.ipo = self.instrument('CS', date(2024, 1, 4))
        self.benchmark = self.instrument('ETF', date(2020, 1, 1))
        self.bars(self.stock.id, self.coverage_start, self.end)
        self.features(self.stock.id, self.seed, self.end)
        self.bars(self.ipo.id, date(2024, 1, 4), self.end)
        self.features(self.ipo.id, date(2024, 1, 4), self.end, warmup=True)
        self.bars(self.benchmark.id, self.start, self.end)
        self.bars(self.stock.id, date(2026, 1, 2), date(2026, 1, 2))
        self.db.execute(text("""INSERT INTO signal_market_sessions(market, session_date, is_open, source, fetched_at)
            SELECT 'US', d::date, TRUE, 'synthetic-preflight', now()
            FROM generate_series(CAST(:first AS date), CAST(:last AS date), interval '1 day') d
            ON CONFLICT (market,session_date) DO UPDATE SET is_open=TRUE"""), {'first': self.start, 'last': self.end})
        catalog = next(item for item in build_strategy_catalog() if item['strategy_type'] == 'support_resistance')
        self.params = copy.deepcopy(catalog['defaults'])
        self.draft = PlanDraft.model_validate(dict(name='Synthetic SR readiness', hypothesis='Readiness contract',
            strategy_type='support_resistance', universe_policy={'minHistorySessions': 20},
            in_sample={'startDate': '2024-01-02', 'endDate': '2024-01-03'},
            out_of_sample={'startDate': '2024-01-04', 'endDate': '2024-01-05'},
            sealed_holdout={'startDate': '2026-01-02', 'endDate': '2026-01-03'},
            benchmark_symbol=self.benchmark.ticker_canonical,
            cost_scenarios=[{'name': 'base', 'slippageBps': 1}, {'name': 'stress', 'slippageBps': 5}],
            search_policy={'maxRounds': 1, 'maxTrials': 12, 'objectives': [{'metric': 'oos_sharpe', 'direction': 'maximize'},
                {'metric': 'oos_max_drawdown', 'direction': 'minimize'}]},
            initial_candidates=[{'overrides': {}}], parameter_space={'risk.market_filter_enabled': [False]}))
        self.snapshot = {'strategy': {'params': self.params}, 'baseline': None,
            'universe': {'instrumentIds': [self.stock.id, self.ipo.id], 'symbols': [self.stock.ticker_canonical, self.ipo.ticker_canonical]}}

    def tearDown(self):
        self.db.rollback()
        self.db.close()

    def instrument(self, kind, listed):
        identity = uuid4().hex
        item = Instrument(share_class_figi=identity, ticker_canonical='Q' + identity[:10].upper(),
            exchange='XNAS', currency='USD', asset_type=kind, listed_at=listed)
        self.db.add(item); self.db.flush()
        return item

    def bars(self, identity, first, last):
        self.db.execute(text("""INSERT INTO eod_bars(instrument_id,ts_utc,open_u,high_u,low_u,close_u,
            open_fa,high_fa,low_fa,close_fa,fwd_factor,bwd_factor,volume)
            SELECT :id,(d+interval '21 hours') AT TIME ZONE 'UTC',100,101,99,100,100,101,99,100,1,1,1000000
            FROM generate_series(CAST(:first AS timestamp), CAST(:last AS timestamp), interval '1 day') d
            WHERE extract(isodow FROM d)<6 ON CONFLICT DO NOTHING"""), {'id': identity, 'first': first, 'last': last})

    def features(self, identity, first, last, *, warmup=False):
        columns = ','.join('"' + key + '"' for key in FEATURE_FIELDS)
        values = ','.join('NULL' if warmup else '20000000' if key == 'dollar_volume_20'
            else '1000000' if key == 'adv_20' else '1' if key == 'atr_14' else '100' for key in FEATURE_FIELDS)
        self.db.execute(text(f"""INSERT INTO daily_features(instrument_id,dt_ny,{columns})
            SELECT :id,d::date,{values} FROM generate_series(CAST(:first AS timestamp), CAST(:last AS timestamp), interval '1 day') d
            WHERE extract(isodow FROM d)<6 OR d::date=:seed"""),
            {'id': identity, 'first': first, 'last': last, 'seed': self.seed})

    def inspect(self):
        started = perf_counter()
        result = check_plan(self.db, self.draft, self.snapshot)
        self.elapsed_ms = (perf_counter() - started) * 1000
        self.checks = {item['code']: item for item in result['checks']}
        return result

    def ready(self):
        result = self.inspect()
        self.assertEqual(result['status'], 'ready', result['checks'])
        return result

    def test_prelisting_bars_cannot_make_missing_ipo_features_eligible(self):
        self.bars(self.ipo.id, self.coverage_start, date(2024, 1, 3))
        self.features(self.ipo.id, self.coverage_start, date(2024, 1, 3))
        self.db.execute(text("UPDATE daily_features SET dollar_volume_20=20000000 WHERE instrument_id=:id"),
                        {"id": self.ipo.id})
        self.ready()
        self.assertEqual(self.checks["features"]["details"]["eligible_unavailable_feature_rows"], 0)

    def test_readiness_preserves_ipo_nulls_and_hashes_exact_seed_not_holdout(self):
        first = self.ready()
        elapsed_ms = self.elapsed_ms
        self.assertGreater(self.checks['features']['details']['unavailable_feature_rows'], 0)
        self.assertEqual(self.checks['features']['details']['eligible_unavailable_feature_rows'], 0)
        self.assertEqual(first['scope_fingerprint'], self.ready()['scope_fingerprint'])
        self.db.execute(text('UPDATE eod_bars SET close_fa=102 WHERE instrument_id=:id AND dt_ny=:day'),
            {'id': self.stock.id, 'day': date(2026, 1, 2)})
        self.assertEqual(first['scope_fingerprint'], self.ready()['scope_fingerprint'])
        self.db.execute(text('UPDATE daily_features SET rsi_14=50 WHERE instrument_id=:id AND dt_ny=:day'),
            {'id': self.stock.id, 'day': self.seed})
        self.assertNotEqual(first['scope_fingerprint'], self.ready()['scope_fingerprint'])
        print(f"synthetic preflight (2 universe instruments): {elapsed_ms:.2f} ms")

    def test_invalid_factors_prices_stale_or_eligible_null_features_block(self):
        for assignment in ('fwd_factor=0', "fwd_factor='NaN'::float8", 'close_u=NULL', 'high_fa=99'):
            with self.subTest(assignment=assignment), self.db.begin_nested() as transaction:
                self.db.execute(text(f'UPDATE eod_bars SET {assignment} WHERE instrument_id=:id AND dt_ny=:day'),
                    {'id': self.stock.id, 'day': self.start})
                self.inspect()
                self.assertEqual(self.checks['adjusted_prices']['status'], 'blocked')
                transaction.rollback()
        for assignment in ('atr_14=NULL', "asof=asof-interval '1 day'"):
            with self.subTest(assignment=assignment), self.db.begin_nested() as transaction:
                self.db.execute(text(f'UPDATE daily_features SET {assignment} WHERE instrument_id=:id AND dt_ny=:day'),
                    {'id': self.stock.id, 'day': self.start})
                self.inspect()
                self.assertEqual(self.checks['features']['status'], 'blocked')
                transaction.rollback()

    def test_baseline_auxiliary_history_and_benchmark_actions_are_in_scope(self):
        self.bars(self.benchmark.id, self.coverage_start - timedelta(days=600), self.start - timedelta(days=1))
        baseline = copy.deepcopy(self.params)
        baseline['risk'].update(market_filter_enabled=True, market_filter_symbol=self.benchmark.ticker_canonical)
        self.snapshot['baseline'] = {'strategy_type': 'support_resistance', 'params': baseline}
        first = self.ready()
        self.assertEqual(self.checks['market_filter:' + self.benchmark.ticker_canonical]['status'], 'ready')
        self.db.execute(text('UPDATE eod_bars SET close_fa=101 WHERE instrument_id=:id AND dt_ny=:day'),
            {'id': self.benchmark.id, 'day': self.coverage_start})
        self.assertNotEqual(first['scope_fingerprint'], self.ready()['scope_fingerprint'])
        self.db.execute(text("""INSERT INTO corporate_actions(instrument_id,action_type,ex_date,split_from,split_to,vendor_event_id)
            VALUES (:id,'split','2023-06-01',1,2,'synthetic-a'), (:id,'split','2023-06-01',1,2,'synthetic-b')"""),
            {'id': self.benchmark.id})
        self.inspect()
        self.assertEqual(self.checks['corporate_actions']['status'], 'blocked')

    def test_arca_benchmark_does_not_expand_member_venues(self):
        self.benchmark.exchange = "ARCX"
        self.db.flush()
        self.ready()
        self.stock.exchange = "ARCX"
        self.db.flush()
        self.inspect()
        self.assertEqual(self.checks["market_scope"]["status"], "blocked")

    def test_market_scope_requires_matching_benchmark_and_calendar(self):
        self.stock.currency = 'CNY'; self.stock.exchange = 'XSHG'; self.db.flush()
        self.inspect()
        self.assertEqual(self.checks['market_scope']['status'], 'blocked')
        self.ipo.currency = 'CNY'
        self.ipo.exchange = 'XSHE'
        self.draft.universe_policy.exchanges = ['XSHG','XSHE']
        self.db.flush()
        self.inspect()
        self.assertEqual(self.checks['market_scope']['status'], 'ready')
        self.assertEqual(self.checks['benchmark_market']['status'], 'blocked')
        self.stock.currency = 'EUR'
        self.db.flush()
        self.inspect()
        self.assertEqual(self.checks['market_scope']['status'], 'blocked')

    def test_first_observation_events_are_not_fa_dependencies_but_prior_bars_change_that(self):
        first = date(2020, 1, 2)
        self.bars(self.stock.id, first, first)
        self.db.execute(text("""INSERT INTO corporate_actions(instrument_id,action_type,ex_date,split_from,split_to,vendor_event_id)
            VALUES (:id,'split',:day,1,2,'first-a'), (:id,'split',:day,1,2,'first-b')"""),
            {'id': self.stock.id, 'day': first})
        initial = self.ready()
        self.assertEqual(self.checks['corporate_actions']['details']['excluded_non_dependency_count'], 2)
        self.db.execute(text("UPDATE corporate_actions SET vendor_event_id='revised-first-a' WHERE instrument_id=:id AND vendor_event_id='first-a'"),
            {'id': self.stock.id})
        self.assertNotEqual(initial['scope_fingerprint'], self.ready()['scope_fingerprint'])
        with self.db.begin_nested() as transaction:
            self.bars(self.stock.id, first - timedelta(days=1), first - timedelta(days=1))
            self.inspect()
            self.assertEqual(self.checks['corporate_actions']['status'], 'blocked')
            transaction.rollback()
        # Even without a previous bar, events in the actual position window must
        # satisfy the same reviewed-event gate used when freezing split inputs.
        self.db.execute(text("""INSERT INTO corporate_actions(instrument_id,action_type,ex_date,split_from,split_to,vendor_event_id)
            VALUES (:id,'split',:day,1,2,'ipo-a'), (:id,'split',:day,1,2,'ipo-b')"""),
            {'id': self.ipo.id, 'day': date(2024, 1, 4)})
        self.inspect()
        self.assertEqual(self.checks['corporate_actions']['status'], 'blocked')

    def test_readiness_holds_maintenance_shared_lock_until_transaction_end(self):
        from src.services.market_data_maintenance_service import MARKET_DATA_ADVISORY_LOCK_KEY
        self.ready()
        with self.engine.connect() as maintenance:
            self.assertFalse(maintenance.scalar(text('SELECT pg_try_advisory_xact_lock(:key)'),
                {'key': MARKET_DATA_ADVISORY_LOCK_KEY}))

    def test_draining_allows_existing_worker_freeze_but_blocks_new_approval(self):
        from src.models.tables import MarketDataMaintenanceState
        state = self.db.get(MarketDataMaintenanceState, 1)
        if state is None:
            state = MarketDataMaintenanceState(id=1, status='ready'); self.db.add(state)
        state.status = 'draining'; self.db.flush()
        self.inspect()
        self.assertEqual(self.checks['maintenance']['status'], 'blocked')
        self.assertEqual(check_plan(self.db, self.draft, self.snapshot, allow_draining=True)['status'], 'ready')
