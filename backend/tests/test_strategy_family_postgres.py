"""Opt-in real native/job and family-concurrency acceptance on a dedicated database.

Run against an initialized local quant_strategy_family_test_* database with
DATABASE_URL and STRATEGY_FAMILY_TEST_DATABASE_URL pointing to the same target.
Records are deliberately retained for read-only API/browser acceptance.
"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from backend.tests.research_fixtures import create_project
from src.api import backtests, strategies
from src.core.db import engine as worker_engine, get_db
from src.models.tables import (BacktestJob, Instrument, MarketDataMaintenanceState, PortfolioSnapshot,
    ResearchTopic, Signal, SignalScanPlan, StockBasket, Strategy, StrategyAllocation, StrategyRun, Transaction)
from src.services.backtest_job_service import execute_backtest_job
from src.services.backtest_submission_service import submit_manual_backtest
from src.services.columnar_market_data_loader import FEATURE_FIELDS
from src.services.signal_scan_service import resolve_plan_strategies, strategy_snapshots
from src.services.strategy_registry import build_strategy_catalog
from src.services.strategy_service import create_independent_strategy, derive_strategy_version, set_current_strategy

URL = os.getenv('STRATEGY_FAMILY_TEST_DATABASE_URL', '')
NEW_YORK = ZoneInfo('America/New_York')
# A descending final close preserves distinct, eight-session lows and highs.
PRICE_CYCLE = (101, 100.5, 102, 104, 106, 104, 102, 101.5)


@skipUnless(URL, 'requires initialized dedicated local STRATEGY_FAMILY_TEST_DATABASE_URL')
class StrategyFamilyPostgresAcceptance(TestCase):
    @classmethod
    def setUpClass(cls):
        url = make_url(URL)
        if (url.drivername != 'postgresql+psycopg' or url.host not in {'localhost', '127.0.0.1'}
                or not (url.database or '').startswith('quant_strategy_family_test_')):
            raise RuntimeError('Only a dedicated local quant_strategy_family_test_* database is allowed')
        if (worker_engine.url.database, worker_engine.url.host, worker_engine.url.port) != (
                url.database, url.host, url.port):
            raise RuntimeError('DATABASE_URL must select the same dedicated database for native jobs')
        for name in ('PAPER_TRADING_SCHEDULER_ENABLED', 'PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS',
                     'PAPER_TRADING_RECONCILIATION_ENABLED', 'RESEARCH_WORKER_ENABLED'):
            if os.getenv(name) != 'false':
                raise RuntimeError(f'{name}=false is required for isolated family acceptance')
        cls.engine = create_engine(URL, pool_size=8, max_overflow=4)
        cls.artifacts = Path(os.getenv('STRATEGY_FAMILY_TEST_ARTIFACT_DIR', '/tmp/' + url.database))
        cls.artifacts.mkdir(parents=True, exist_ok=True)
        cls.evidence = []
        cls.days = []
        day = date(2023, 1, 2)
        while len(cls.days) < 260:
            if day.weekday() < 5:
                cls.days.append(day)
            day += timedelta(days=1)

    @classmethod
    def tearDownClass(cls):
        report = dict(database=make_url(URL).database, host=make_url(URL).host,
            port=make_url(URL).port or 5432, synthetic_market_data=True,
            external_requests=0, paper_submission_enabled=False, cases=cls.evidence)
        (cls.artifacts / 'family-acceptance-evidence.json').write_text(json.dumps(report, indent=2, default=str))
        cls.engine.dispose()

    def setUp(self):
        # Instrument IDs can repeat in independent fixture databases.
        cache_dir = self.enterContext(TemporaryDirectory(prefix='strategy-family-prepared-'))
        self.enterContext(patch.dict(os.environ, {'BACKTEST_PREPARED_DATASET_DIR': cache_dir}))
        self.db = Session(self.engine, autoflush=False, expire_on_commit=False)
        self.addCleanup(self.db.close)
        self.key = uuid4().hex[:12]
        self.catalog = {item['strategy_type']: item for item in build_strategy_catalog()}
        self.external = [self.enterContext(patch('requests.sessions.Session.request',
                             side_effect=AssertionError('External HTTP is forbidden in family acceptance'))),
                         self.enterContext(patch('urllib.request.urlopen',
                             side_effect=AssertionError('External HTTP is forbidden in family acceptance'))),
                         self.enterContext(patch('aiohttp.ClientSession._request', new=AsyncMock(
                             side_effect=AssertionError('External HTTP is forbidden in family acceptance'))))]
        state = self.db.get(MarketDataMaintenanceState, 1)
        if state is None:
            self.db.add(MarketDataMaintenanceState(id=1, status='ready', validation_scope='full',
                quality_report={'validation_scope': 'full', 'status': 'PASS', 'global_full': {'status': 'PASS'},
                                'fixture': 'dedicated deterministic synthetic market'}))
            self.db.commit()
        elif state.status != 'ready' or state.validation_scope != 'full':
            raise RuntimeError('The dedicated synthetic market is not ready/full; no state override is allowed')
        app = FastAPI()
        app.include_router(strategies.router)
        app.include_router(backtests.router)

        def session():
            with Session(self.engine, autoflush=False, expire_on_commit=False) as db:
                yield db

        app.dependency_overrides[get_db] = session
        self.client = self.enterContext(TestClient(app))

    def create_strategy(self, kind, suffix=''):
        params = deepcopy(self.catalog[kind]['defaults'])
        params['signal']['min_strength_score'] = 0
        if kind == 'support_resistance':
            params['signal'].update(pivot_left_bars=1, pivot_right_bars=1, bounce_confirmation_atr=.1)
            params['risk'].update(market_filter_enabled=False, min_reward_risk=.5, stop_loss_atr=.5)
        return create_independent_strategy(self.db, name=f'Family acceptance {kind} {self.key}{suffix}',
            strategy_type=kind, params=params, description='Retained isolated synthetic acceptance fixture',
            idempotency_key=self.key + kind + suffix)

    def seed_instrument(self, symbol, *, benchmark=False):
        existing = self.db.scalar(select(Instrument).where(Instrument.ticker_canonical == symbol))
        if existing is not None:
            if existing.vendor_source != 'strategy_family_fixture':
                raise RuntimeError('Existing identity is not an isolated synthetic benchmark')
            return existing
        instrument = Instrument(share_class_figi='BBG' + uuid4().hex[:9].upper(), composite_figi='fixture-' + uuid4().hex,
            ticker_canonical=symbol, exchange='XNAS', currency='USD', asset_type='ETF' if benchmark else 'CS',
            name='Synthetic ' + symbol, listed_at=self.days[0], vendor_source='strategy_family_fixture')
        self.db.add(instrument)
        self.db.flush()
        self.db.execute(text('''INSERT INTO symbol_history(instrument_id,exchange,symbol,valid_from,is_primary,source)
            VALUES(:identity,'XNAS',:symbol,:first,TRUE,'strategy_family_fixture')'''),
            dict(identity=instrument.id, symbol=symbol, first=self.days[0]))
        bars, features = [], []
        for index, day in enumerate(self.days):
            close = 100 + index * .02 if benchmark else PRICE_CYCLE[index % len(PRICE_CYCLE)]
            opening = close if benchmark else PRICE_CYCLE[(index - 1) % len(PRICE_CYCLE)]
            bars.append(dict(identity=instrument.id, ts=datetime(day.year, day.month, day.day, 21, tzinfo=timezone.utc),
                opening=opening, high=max(opening, close) + .5, low=min(opening, close) - .5, close=close))
            values = dict.fromkeys(FEATURE_FIELDS, 100.)
            values.update(atr_14=1., adv_20=1_000_000., dollar_volume_20=100_000_000.,
                          ema_15=103. if index % 8 in (2, 3, 4, 5) else 101., sma_200=102.)
            features.append(dict(identity=instrument.id, day=day, **values))
        self.db.execute(text('''INSERT INTO eod_bars(instrument_id,ts_utc,open_u,high_u,low_u,close_u,
            open_fa,high_fa,low_fa,close_fa,open_ba,high_ba,low_ba,close_ba,fwd_factor,bwd_factor,volume,vendor)
            VALUES(:identity,:ts,:opening,:high,:low,:close,:opening,:high,:low,:close,
                :opening,:high,:low,:close,1,1,2000000,'strategy_family_fixture')'''), bars)
        columns = ','.join('"' + field + '"' for field in FEATURE_FIELDS)
        placeholders = ','.join(':' + field for field in FEATURE_FIELDS)
        self.db.execute(text(f'INSERT INTO daily_features(instrument_id,dt_ny,{columns}) VALUES(:identity,:day,{placeholders})'), features)
        self.db.commit()
        return instrument

    def execute(self, run_id):
        job = self.db.scalar(select(BacktestJob).where(BacktestJob.run_id == run_id))
        self.assertEqual(job.status, 'queued')
        job.status = 'running'
        job.claimed_by = 'family-acceptance-' + self.key
        job.attempt += 1
        self.db.commit()
        execute_backtest_job(job.id, worker_id=job.claimed_by)
        self.db.expire_all()
        job = self.db.get(BacktestJob, job.id)
        self.assertEqual(job.status, 'completed', job.error_message)
        return job

    def verify_native_run(self, run, strategy, expected_params, kind):
        job = self.execute(run.id)
        self.db.refresh(run)
        self.assertEqual((run.strategy_id, run.strategy_version), (strategy.id, strategy.version))
        for name in ('signal', 'risk', 'execution'):
            self.assertEqual(run.config_snapshot[name], expected_params[name])
        self.assertEqual(run.summary_metrics['kernel']['abi'], 3)
        transactions = list(self.db.scalars(select(Transaction).where(Transaction.run_id == run.id).order_by(Transaction.ts)))
        self.assertGreater(len(transactions), 0)
        self.assertGreater(self.db.scalar(select(func.count()).select_from(Signal).where(Signal.run_id == run.id)), 0)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(PortfolioSnapshot).where(PortfolioSnapshot.run_id == run.id)), 120)
        for trade in transactions:
            signal_day = datetime.fromisoformat(trade.meta['signal_ts']).astimezone(NEW_YORK).date()
            trade_day = trade.ts.astimezone(NEW_YORK).date()
            self.assertEqual(trade_day, self.days[self.days.index(signal_day) + 1])
            self.assertEqual(float(trade.price), PRICE_CYCLE[(self.days.index(trade_day) - 1) % len(PRICE_CYCLE)])
        if kind == 'support_resistance':
            zone = transactions[0].meta['entry_signal_features']['support_resistance']['zone']
            first = self.days.index(date.fromisoformat(zone['first_pivot_date']))
            last = self.days.index(date.fromisoformat(zone['last_pivot_date']))
            self.assertEqual((zone['pivot_count'], last - first), (2, 8))
        saved_metrics = deepcopy(run.summary_metrics)
        summary = self.client.get(f'/api/backtests/{run.id}/summary')
        detail = self.client.get(f'/api/backtests/{run.id}')
        self.assertEqual((summary.status_code, detail.status_code), (200, 200), detail.text)
        self.assertEqual(summary.json()['strategy_id'], str(strategy.id))
        self.assertEqual(summary.json()['strategy_version'], strategy.version)
        self.assertEqual(summary.json()['status'], 'completed')
        self.assertEqual(summary.json()['summary_metrics']['total_return'], saved_metrics['total_return'])
        support = self.client.get(f'/api/backtests/{run.id}/support-resistance')
        self.assertEqual(support.status_code, 200, support.text)
        if kind == 'support_resistance':
            self.assertTrue(support.json()['zone_versions'])
            self.assertTrue(support.json()['events'])
        usage = self.client.get(f'/api/strategies/{strategy.id}/usage')
        self.assertEqual(usage.status_code, 200, usage.text)
        self.assertEqual(usage.json()['fixed_references']['backtests']['items'][0]['id'], str(run.id))
        self.db.refresh(run)
        self.assertEqual(run.summary_metrics, saved_metrics)
        return dict(run_uuid=str(run.id), job_uuid=str(job.id), strategy_uuid=str(strategy.id),
            strategy_version=strategy.version, transaction_count=len(transactions),
            position_size_pct=expected_params['risk']['position_size_pct'],
            first_trade_quantity=str(transactions[0].qty), total_return=saved_metrics['total_return'],
            kernel=saved_metrics['kernel'], t_plus_one_verified=True, next_open_price_verified=True,
            snapshot_count=120, report_href=f'/backtests/{run.id}', strategy_href=f'/strategies/{strategy.id}')

    def test_catalog_versions_independently_verify_and_admit_without_publication(self):
        from src.codex.security import require_browser
        # Browser authorization is covered by API tests. Here the worker must actually
        # process a separate queued native job and frozen replay for every descriptor.
        self.client.app.dependency_overrides[require_browser] = lambda: None
        for symbol in ('SPY', 'QQQ'):
            self.seed_instrument(symbol, benchmark=True)
        instrument = self.seed_instrument('VA' + self.key[:7].upper())
        basket = StockBasket(name='Algorithm checks ' + self.key, symbols=[instrument.ticker_canonical], status='active')
        self.db.add(basket)
        self.db.commit()
        for kind, descriptor in self.catalog.items():
            with self.subTest(algorithm=kind):
                strategy = create_independent_strategy(self.db, name='Verify ' + kind + self.key,
                    strategy_type=kind, params=deepcopy(descriptor['defaults']), description='Isolated catalog validation',
                    idempotency_key='check-' + self.key + kind)
                endpoint = f'/api/strategies/{strategy.id}'
                request = backtests.BacktestCreate(strategy_id=strategy.id, basket_id=basket.id,
                    start_date=self.days[140], end_date=self.days[-1], initial_cash=100_000,
                    benchmark_symbol='SPY', commission_bps=1, commission_min=1, slippage_bps=2, persist_level='full')
                run, _ = submit_manual_backtest(self.db, request)
                self.db.commit()
                self.execute(run.id)
                self.db.refresh(run)
                response = self.client.post(endpoint + '/verify', json={'run_id': str(run.id)},
                    headers={'Idempotency-Key': 'validate-' + self.key + kind})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertTrue(response.json()['matched'], response.text)
                self.assertEqual(response.json()['algorithm_revision'], descriptor['algorithm_revision'])
                admission = self.client.post(endpoint + '/admit',
                    json={'expected_main_id': None, 'message': 'Synthetic acceptance only'},
                    headers={'Idempotency-Key': 'admit-' + self.key + kind})
                self.assertEqual(admission.status_code, 200, admission.text)
                history = self.client.get(endpoint + '/history').json()
                self.assertIsNone(history['current_id'])
                self.assertEqual(history['refs'], [dict(kind='branch', name='main', strategy_id=str(strategy.id))])
                self.assertEqual(history['verified_ids'], [str(strategy.id)])
                self.assertEqual(self.db.scalar(select(func.count()).select_from(PortfolioSnapshot)
                                               .where(PortfolioSnapshot.run_id == run.id)), 120)
                print(f"Isolated native verification {kind} r{strategy.algorithm_revision}: "
                      f"120 sessions, {run.summary_metrics['trade_count']} fills, matched", flush=True)

    def test_concurrent_derivation_switch_and_fixed_uuid_references(self):
        original = self.create_strategy('trend', '-concurrent')
        project_id = create_project(self.db)
        basket = StockBasket(name='Fixed basket ' + self.key, symbols=['TEST'], status='draft')
        self.db.add(basket)
        self.db.flush()
        run = StrategyRun(strategy_id=original.id, strategy_version=1, mode='backtest', status='completed',
            window_start=self.days[140], window_end=self.days[-1], config_snapshot=deepcopy(original.params))
        allocation = StrategyAllocation(strategy_id=original.id, portfolio_name='Fixture ' + self.key,
            status='draft', auto_run_enabled=False, allocation_pct=0)
        topic = ResearchTopic(project_id=project_id, title='Fixed baseline ' + self.key,
            question='Exact UUID survives current selection', research_kind='improve_strategy',
            baseline_strategy_id=original.id, baseline_snapshot={'params': deepcopy(original.params)}, status='draft')
        fixed = SignalScanPlan(name='Fixed ' + self.key, market='US', basket_id=basket.id, version_policy='fixed',
            strategies=strategy_snapshots(self.db, [original.id]), enabled=False)
        following = SignalScanPlan(name='Following ' + self.key, market='US', basket_id=basket.id, version_policy='current',
            strategies=[{'strategy_key': original.strategy_key}], enabled=False)
        self.db.add_all([run, allocation, topic, fixed, following])
        self.db.commit()
        frozen = deepcopy(run.config_snapshot)

        def derive(index, *, shared=False):
            with Session(self.engine, autoflush=False, expire_on_commit=False) as db:
                params = deepcopy(original.params)
                params['risk']['position_size_pct'] = .15 if shared else .11 + index * .01
                version = derive_strategy_version(db, original.id, params=params, description='Concurrent parameter version',
                    idempotency_key=self.key + ('shared-derive' if shared else f'derive-{index}'))
                return version.id

        with ThreadPoolExecutor(max_workers=4) as pool:
            derived = list(pool.map(derive, range(4)))
            retried = list(pool.map(lambda index: derive(index, shared=True), range(4)))
        self.assertEqual(len(set(derived)), 4)
        self.assertEqual(len(set(retried)), 1)
        self.db.expire_all()
        rows = list(self.db.scalars(select(Strategy).where(Strategy.strategy_key == original.strategy_key).order_by(Strategy.version)))
        self.assertEqual([row.version for row in rows], [1, 2, 3, 4, 5, 6])

        def switch(identity):
            with Session(self.engine, autoflush=False, expire_on_commit=False) as db:
                return set_current_strategy(db, identity).id

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(switch, derived))
        self.db.expire_all()
        current = list(self.db.scalars(select(Strategy).where(Strategy.strategy_key == original.strategy_key,
                                                            Strategy.is_current.is_(True))))
        self.assertEqual(len(current), 1)
        self.assertIn(current[0].id, derived)
        self.assertEqual(self.db.get(StrategyRun, run.id).strategy_id, original.id)
        self.assertEqual(self.db.get(StrategyRun, run.id).config_snapshot, frozen)
        self.assertEqual(self.db.get(StrategyAllocation, allocation.id).strategy_id, original.id)
        self.assertEqual(self.db.get(ResearchTopic, topic.id).baseline_strategy_id, original.id)
        self.assertEqual(resolve_plan_strategies(self.db, self.db.get(SignalScanPlan, fixed.id))[0]['strategy_id'], str(original.id))
        self.assertEqual(resolve_plan_strategies(self.db, self.db.get(SignalScanPlan, following.id))[0]['strategy_id'], str(current[0].id))
        response = self.client.get('/api/strategies/families', params={'q': original.name})
        self.assertEqual(response.status_code, 200, response.text)
        family = response.json()['items'][0]
        self.assertEqual(family['version_count'], 6)
        self.assertEqual(family['current']['id'], str(current[0].id))
        response = self.client.get(f'/api/strategies/{original.id}/usage')
        self.assertEqual(response.status_code, 200, response.text)
        usage = response.json()
        for name in ('backtests', 'research', 'paper_allocations', 'signal_plans'):
            self.assertEqual(usage['fixed_references'][name]['total'], 1, usage)
        self.assertEqual(usage['following_signal_plans']['total'], 1)
        self.evidence.append(dict(case='concurrent_family_management', family_key=original.strategy_key,
            source_uuid=str(original.id), current_uuid=str(current[0].id), version_count=6,
            fixed_run_uuid=str(run.id), fixed_allocation_uuid=str(allocation.id), research_topic_id=topic.id,
            fixed_signal_plan_uuid=str(fixed.id), following_signal_plan_uuid=str(following.id)))

    def test_trend_and_sr_real_jobs_freeze_versions_and_expose_reports(self):
        for benchmark in ('SPY', 'QQQ'):
            self.seed_instrument(benchmark, benchmark=True)
        for kind in ('trend', 'support_resistance'):
            with self.subTest(kind=kind):
                original = self.create_strategy(kind)
                instrument = self.seed_instrument(('FTR' if kind == 'trend' else 'FSR') + self.key[:7].upper())
                basket = StockBasket(name='Native basket ' + kind + self.key, symbols=[instrument.ticker_canonical], status='active')
                self.db.add(basket)
                self.db.commit()
                request = backtests.BacktestCreate(strategy_id=original.id, basket_id=basket.id,
                    start_date=self.days[140], end_date=self.days[-1], initial_cash=100_000,
                    benchmark_symbol='SPY', commission_bps=0, commission_min=0, slippage_bps=0, persist_level='full')
                run, _ = submit_manual_backtest(self.db, request)
                self.db.commit()
                frozen = deepcopy(original.params)
                params = deepcopy(frozen)
                params['risk']['position_size_pct'] = .12
                current = derive_strategy_version(self.db, original.id, params=params, description='Current differs after queueing',
                                                  idempotency_key=self.key + kind + '-v2')
                set_current_strategy(self.db, current.id)
                self.assertNotEqual(params['risk'], frozen['risk'])
                frozen_evidence = self.verify_native_run(run, original, frozen, kind)
                frozen_snapshot = deepcopy(run.config_snapshot)
                frozen_metrics = deepcopy(run.summary_metrics)
                family_response = self.client.get('/api/strategies/families', params={'q': original.name})
                self.assertEqual(family_response.status_code, 200, family_response.text)
                family = family_response.json()['items'][0]
                self.assertEqual(family['current']['id'], str(current.id))
                current_request = request.model_copy(update={'strategy_id': UUID(family['current']['id'])})
                current_run, _ = submit_manual_backtest(self.db, current_request)
                self.db.commit()
                current_evidence = self.verify_native_run(current_run, current, params, kind)
                self.assertNotEqual(current_evidence['first_trade_quantity'], frozen_evidence['first_trade_quantity'])
                self.assertNotEqual(current_evidence['total_return'], frozen_evidence['total_return'])
                self.db.refresh(run)
                self.assertEqual(run.config_snapshot, frozen_snapshot)
                self.assertEqual(run.summary_metrics, frozen_metrics)
                for role, evidence in (('frozen_queued_version', frozen_evidence), ('new_current_version', current_evidence)):
                    self.evidence.append(dict(case='real_native_backtest', version_role=role, strategy_type=kind,
                        family_key=original.strategy_key, current_uuid=str(current.id), current_version=2,
                        instrument_id=instrument.id, symbol=instrument.ticker_canonical,
                        window=[self.days[140], self.days[-1]], **evidence))
        for client in self.external:
            client.assert_not_called()
