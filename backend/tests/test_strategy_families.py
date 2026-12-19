import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.tests.research_fixtures import create_project
from src.api import strategies as api
from src.core.db import get_db
from src.models.tables import (Base, ExperimentCandidate, ExperimentRound, ExperimentTrial, PaperTradingAccount,
    ResearchExperiment, ResearchPlan, ResearchStep, ResearchTaskDraft, ResearchTopic, SignalReport,
    SignalScanPlan, SignalScanRun, SignalScanStrategyRun, Strategy, StrategyAllocation, StrategyPortfolio, StrategyRun)
from src.research.engineering_models import ResearchOutcome
from src.schemas.strategy_families import StrategyFamilyPage, StrategyUsageOut
from src.services.strategy_family_service import _origins, list_strategy_families, strategy_usage


class StrategyFamilyTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite+pysqlite:///:memory:', poolclass=StaticPool,
            connect_args={'check_same_thread': False})
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.project_id = create_project(self.db)
        self.now = datetime.now(timezone.utc)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def strategy(self, key='Family', version=1, *, current=True, kind='mean_reversion', status='draft'):
        row = Strategy(strategy_key=key, name=key, version=version, is_current=current,
            strategy_type=kind, status=status, params={'saved': version},
            updated_at=self.now + timedelta(seconds=version))
        self.db.add(row)
        self.db.flush()
        return row

    def plan(self, strategy, *, sealed=False, baseline=False):
        topic = ResearchTopic(project_id=self.project_id, title='Private research title', question='Why?',
            research_kind='improve_strategy', baseline_strategy_id=strategy.id if baseline else None)
        self.db.add(topic); self.db.flush()
        window = {'startDate': '2025-01-01', 'endDate': '2025-02-01'}
        plan = ResearchPlan(topic_id=topic.id, revision=1, spec={'strategy_id': str(strategy.id),
            'in_sample': window, **({'sealed_holdout': window} if sealed else {})},
            snapshot={'strategy': {'id': str(strategy.id)}, 'universe': {'large': 'ignored'}},
            approved_at=self.now if sealed else None)
        self.db.add(plan); self.db.flush()
        experiment = ResearchExperiment(research_topic_id=topic.id, idempotency_key=uuid4().hex,
            spec={'strategyId': str(strategy.id), 'inSample': window})
        self.db.add(experiment); self.db.flush()
        self.db.add(ResearchStep(topic_id=topic.id, plan_id=plan.id, sequence=1,
            step_type='experiment', executor_type='native', experiment_id=experiment.id))
        return topic, plan, experiment

    def test_sql_family_page_matches_filters_on_one_historical_version(self):
        old = self.strategy(version=1, current=False, kind='trend', status='archived')
        current = self.strategy(version=2, kind='support_resistance', status='active')
        other = self.strategy('Other', kind='trend')
        self.db.commit()
        self.assertEqual(list_strategy_families(self.db, strategy_type='trend', status='active')['total'], 0)
        page = list_strategy_families(self.db, strategy_type='trend', status='archived', limit=1)
        StrategyFamilyPage.model_validate(page)
        self.assertEqual((page['total'], page['total_versions']), (1, 2))
        family = page['items'][0]
        self.assertEqual(family['matched_version']['id'], old.id)
        self.assertEqual(family['current'].id, current.id)
        self.assertEqual(family['current'].params, {'saved': 2})
        self.assertEqual(family['strategy_types'], ['support_resistance', 'trend'])
        self.assertEqual(family['matched_version_count'], 1)
        self.assertEqual(page['category_counts'], {'support_resistance': 1, 'trend': 1})
        page2 = list_strategy_families(self.db, limit=1, offset=1)
        self.assertEqual((len(page2['items']), page2['total'], page2['total_versions']), (1, 2, 3))
        self.assertNotEqual(page2['items'][0]['strategy_key'], list_strategy_families(self.db, limit=1)['items'][0]['strategy_key'])
        with patch('src.services.strategy_family_service._origins', wraps=_origins) as origins:
            list_strategy_families(self.db, q='Other')
        self.assertEqual([row.id for row in origins.call_args.args[1]], [other.id])

    def test_provenance_needs_owner_links_and_formal_adoption(self):
        ordinary = self.strategy('Unverified')
        ordinary.idempotency_key = 'manual-looking-key'
        ordinary.params = {'metadata': {'research_lineage': {'researchTopicId': 'forged'}}}
        carrier = self.strategy('Pending carrier')
        topic, plan, experiment = self.plan(carrier)
        carrier.strategy_key = f'research:{plan.id}'
        formal_current = self.strategy('Formal adopted')
        formal = self.strategy('Formal adopted', version=2, current=False)
        round_ = ExperimentRound(experiment_id=experiment.id, ordinal=1)
        self.db.add(round_); self.db.flush()
        run = StrategyRun(strategy_id=carrier.id, strategy_version=1, mode='backtest', status='completed',
            window_start=date(2025, 1, 1), window_end=date(2025, 2, 1))
        self.db.add(run); self.db.flush()
        candidate = ExperimentCandidate(experiment_id=experiment.id, round_id=round_.id, ordinal=1,
            params_hash='hash', promoted_strategy_id=formal.id,
            aggregate_metrics={'verification': {'runId': str(run.id), 'status': 'completed'}})
        self.db.add(candidate); self.db.flush()
        self.db.commit()
        self.assertEqual(strategy_usage(self.db, formal.id)['origin']['kind'], 'unknown')
        self.db.add(ResearchOutcome(topic_id=topic.id, candidate_id=str(candidate.id),
            strategy_id=str(formal.id), status='integrated'))
        self.db.commit()
        self.assertEqual(strategy_usage(self.db, ordinary.id)['origin']['kind'], 'unknown')
        self.assertEqual(strategy_usage(self.db, carrier.id)['origin']['kind'], 'research')
        adopted = strategy_usage(self.db, formal.id)['origin']
        self.assertEqual(adopted['kind'], 'adopted')
        self.assertEqual(adopted['verification_run_id'], run.id)
        self.assertEqual(adopted['href'], f'/research/{topic.id}?tab=plan&plan_id={plan.id}')
        self.assertEqual(list_strategy_families(self.db, origin='research')['total'], 1)
        adopted_page = list_strategy_families(self.db, origin='adopted')
        self.assertEqual((adopted_page['total'], adopted_page['total_versions']), (1, 2))
        self.assertEqual(adopted_page['items'][0]['matched_version']['id'], formal.id)
        self.assertEqual(adopted_page['items'][0]['current'].id, formal_current.id)
        self.assertEqual(list_strategy_families(self.db, origin='unknown')['total'], 2)

    def test_more_than_one_hundred_families_preserve_totals_and_historical_name_search(self):
        for index in range(105):
            current = self.strategy(f'Family {index:03}')
            current.updated_at = self.now + timedelta(seconds=index)
        historical = self.strategy('Family 104', version=2, current=False, status='archived')
        historical.name = 'Historical research alias'
        self.db.commit()
        page = list_strategy_families(self.db, limit=20, offset=100)
        self.assertEqual((len(page['items']), page['total'], page['total_versions']), (5, 105, 106))
        self.assertEqual(page['category_counts'], {'mean_reversion': 105})
        result = list_strategy_families(self.db, q='research alias', status='archived')
        self.assertEqual((result['total'], result['total_versions']), (1, 2))
        family = result['items'][0]
        self.assertEqual(family['matched_version']['id'], historical.id)
        self.assertEqual(family['current'].version, 1)
        self.assertEqual(family['current'].name, 'Family 104')

    def test_sealed_source_is_unknown_before_filtering_and_links_are_masked(self):
        carrier = self.strategy()
        topic, plan, _ = self.plan(carrier, sealed=True, baseline=True)
        carrier.strategy_key = f'research:{plan.id}'
        self.db.commit()
        self.assertEqual(list_strategy_families(self.db, origin='research')['total'], 0)
        page = list_strategy_families(self.db, origin='unknown')
        self.assertEqual((page['total'], page['total_versions']), (1, 1))
        self.assertEqual(page['items'][0]['origins'], ['unknown'])
        usage = strategy_usage(self.db, carrier.id)
        StrategyUsageOut.model_validate(usage)
        self.assertEqual(usage['origin']['visibility'], 'unavailable')
        for field in ('topic_id', 'topic_title', 'plan_id', 'experiment_id', 'href'):
            self.assertIsNone(usage['origin'][field])
        refs = usage['fixed_references']['research']
        self.assertEqual((refs['total'], refs['unavailable_count'], refs['items']), (2, 2, []))
        self.assertNotIn(topic.id, str(usage))

    def test_usage_lists_all_followers_and_exact_fixed_versions_without_writes(self):
        old = self.strategy(current=False)
        newer = self.strategy(version=2)
        for ordinal in range(25):
            self.db.add(SignalScanPlan(name=f'Follow {ordinal:02}', market='US', universe_mode='market',
                version_policy='current', strategies=[{'strategy_key': old.strategy_key}], enabled=ordinal % 2 == 0))
        fixed = SignalScanPlan(name='Fixed old', market='US', universe_mode='market', version_policy='fixed',
            strategies=[{'strategy_id': str(old.id)}], enabled=False)
        self.db.add(fixed)
        self.db.commit()
        with patch('src.api.strategies.inspect_strategy_delete_broker_positions', side_effect=AssertionError('read only')):
            usage = strategy_usage(self.db, old.id, limit=1)
        self.assertFalse(usage['is_current'])
        self.assertEqual(usage['current_strategy_id'], newer.id)
        follow = usage['following_signal_plans']
        self.assertEqual((follow['total'], len(follow['items']), follow['enabled_count'], follow['paused_count']), (25, 25, 13, 12))
        self.assertIsNone(follow['limit'])
        self.assertEqual(usage['fixed_references']['signal_plans']['items'][0]['id'], str(fixed.id))
        self.assertEqual(strategy_usage(self.db, newer.id)['fixed_references']['signal_plans']['total'], 0)
        self.assertFalse(self.db.new or self.db.dirty or self.db.deleted)

    def test_research_definitions_and_intake_references_keep_exact_uuid(self):
        old = self.strategy(current=False)
        newer = self.strategy(version=2)
        topic = ResearchTopic(project_id=self.project_id, title='Signal check', question='Q', research_kind='signal_effectiveness',
            source={'id': str(old.id)}, creation_context={'subjects': [{'strategy_snapshot': {'id': str(old.id)}}]})
        self.db.add(topic); self.db.flush()
        plan = ResearchPlan(topic_id=topic.id, revision=1, spec={'definitions': [{'strategy_id': str(old.id)}]},
            snapshot={'definitions': [{'identity': {'strategy_id': str(old.id)}}]})
        draft = ResearchTaskDraft(project_id=self.project_id, initial_text='Improve fixed rules',
            subjects=[{'strategy_snapshot': {'id': str(old.id)}}])
        self.db.add_all([plan, draft]); self.db.commit()
        refs = strategy_usage(self.db, old.id)['fixed_references']['research']
        self.assertEqual({item['id'] for item in refs['items']}, {topic.id, plan.id, draft.id})
        self.assertEqual(strategy_usage(self.db, newer.id)['fixed_references']['research']['total'], 0)

    def test_backtest_links_follow_owning_experiment_visibility(self):
        strategy = self.strategy()
        _, _, experiment = self.plan(strategy, sealed=True)
        trial_run = StrategyRun(strategy_id=strategy.id, strategy_version=1, mode='backtest', status='completed',
            window_start=date(2024, 1, 1), window_end=date(2024, 2, 1))
        verification = StrategyRun(strategy_id=strategy.id, strategy_version=1, mode='backtest', status='completed',
            window_start=date(2024, 1, 1), window_end=date(2024, 2, 1))
        manual = StrategyRun(strategy_id=strategy.id, strategy_version=1, mode='backtest', status='completed',
            window_start=date(2024, 1, 1), window_end=date(2024, 2, 1))
        self.db.add_all([trial_run, verification, manual]); self.db.flush()
        round_ = ExperimentRound(experiment_id=experiment.id, ordinal=1)
        self.db.add(round_); self.db.flush()
        candidate = ExperimentCandidate(experiment_id=experiment.id, round_id=round_.id, ordinal=1,
            params_hash='verification', aggregate_metrics={'verification': {'runId': str(verification.id)}})
        self.db.add(candidate); self.db.flush()
        self.db.add(ExperimentTrial(experiment_id=experiment.id, candidate_id=candidate.id,
            backtest_run_id=trial_run.id, trial_key='trial', ordinal=1, sample_kind='in_sample', cost_scenario='base',
            params_hash='trial', window_start=date(2024, 1, 1), window_end=date(2024, 2, 1)))
        self.db.commit()
        refs = strategy_usage(self.db, strategy.id)['fixed_references']['backtests']
        self.assertEqual((refs['total'], refs['unavailable_count']), (3, 2))
        self.assertEqual([item['id'] for item in refs['items']], [str(manual.id)])

    def test_following_delete_guard_is_scoped_and_precedes_broker(self):
        other = self.strategy('Other')
        self.db.add(SignalScanPlan(name='Following other', market='US', universe_mode='market',
            version_policy='current', strategies=[{'strategy_key': other.strategy_key}]))
        unreferenced = self.strategy('Delete candidate')
        self.db.commit()
        self.assertFalse(api._has_version_references(self.db, unreferenced))
        with patch('src.api.strategies.inspect_strategy_delete_broker_positions') as broker:
            with self.assertRaises(HTTPException) as error:
                api.delete_strategy(other.id, close_positions=True, db=self.db)
        self.assertEqual(error.exception.status_code, 409)
        broker.assert_not_called()
        old = self.strategy('Other', 2, current=False)
        self.db.commit()
        self.assertFalse(api._has_version_references(self.db, old))

    def test_usage_links_actual_portfolio_and_published_report(self):
        strategy = self.strategy()
        account = PaperTradingAccount(name='Fixture paper')
        self.db.add(account); self.db.flush()
        portfolio = StrategyPortfolio(paper_account_id=account.id, name='Owned portfolio')
        self.db.add(portfolio); self.db.flush()
        self.db.add_all([StrategyAllocation(strategy_id=strategy.id, portfolio_name=portfolio.name, allocation_pct=1),
            StrategyAllocation(strategy_id=strategy.id, portfolio_name='Orphan', allocation_pct=1)])
        scan = SignalScanRun(name='Fixed scan', request_key='scan', market='US', session_date=date(2024, 1, 1), manifest={})
        self.db.add(scan); self.db.flush()
        self.db.add(SignalScanStrategyRun(scan_id=scan.id, strategy_id=strategy.id, strategy_type='mean_reversion',
            version=1, params_hash='hash', algorithm_revision='1', runtime={}))
        report = SignalReport(scan_id=scan.id, request_key='report', language='en-US', published_at=self.now)
        self.db.add(report); self.db.commit()
        refs = strategy_usage(self.db, strategy.id)['fixed_references']
        by_name = {item['title']: item for item in refs['paper_allocations']['items']}
        self.assertEqual(by_name[portfolio.name]['href'], f'/paper-trading/portfolios/{portfolio.id}?accountId={account.id}')
        self.assertEqual(by_name['Orphan']['href'], '/strategy-allocations')
        self.assertEqual(refs['signal_scans']['items'][0]['href'], f'/signals/reports/{report.id}')

    def test_current_usage_flag_uses_the_same_observed_current_id(self):
        old = self.strategy()
        newer = self.strategy(version=2, current=False)
        self.db.commit()
        self.db.get(Strategy, old.id)
        switched = False
        def switch_before_lookup(conn, cursor, statement, parameters, context, executemany):
            nonlocal switched
            if not switched and statement.startswith('SELECT strategies.id ') and 'strategies.is_current IS 1' in statement:
                switched = True
                conn.exec_driver_sql('UPDATE strategies SET is_current = 0')
                conn.exec_driver_sql('UPDATE strategies SET is_current = 1 WHERE version = 2')
        event.listen(self.engine, 'before_cursor_execute', switch_before_lookup)
        try:
            usage = strategy_usage(self.db, old.id)
        finally:
            if event.contains(self.engine, 'before_cursor_execute', switch_before_lookup):
                event.remove(self.engine, 'before_cursor_execute', switch_before_lookup)
        self.assertEqual(usage['current_strategy_id'], newer.id)
        self.assertFalse(usage['is_current'])

    def test_family_route_precedes_uuid_route_and_validates_parameters(self):
        row = self.strategy()
        self.db.commit()
        app = FastAPI(); app.include_router(api.router)
        app.dependency_overrides[get_db] = lambda: self.db
        with TestClient(app) as client:
            self.assertEqual(client.get('/api/strategies/families').status_code, 200)
            for params in ({'origin': 'manual'}, {'limit': 0}, {'offset': -1}, {'status': 'invalid'}):
                self.assertEqual(client.get('/api/strategies/families', params=params).status_code, 422)
            self.assertEqual(client.get(f'/api/strategies/{row.id}/usage').status_code, 200)
            self.assertEqual(client.get(f'/api/strategies/{uuid4()}/usage').status_code, 404)


if __name__ == '__main__':
    unittest.main()
