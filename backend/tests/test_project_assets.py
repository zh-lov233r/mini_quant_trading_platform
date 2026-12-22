from uuid import UUID, uuid4
import unittest
from unittest.mock import patch
from fastapi import FastAPI, HTTPException, Request, Response, Depends
from fastapi.testclient import TestClient
from src.core.db import get_db
from src.codex.security import open_session, require_browser

from sqlalchemy import func, select
from src.api import strategies as strategy_api
from src.models.tables import (CodexConversation, CodexTurn, ExperimentTrial, PaperTradingAccount,
    ResearchProject, ResearchTaskDraft, ResearchTopic, Strategy, StrategyAllocation, StrategyPortfolio, StrategyRun)
from src.research import project_assets as assets, service as research
from src.research.project_asset_models import ProjectStrategyLink
from src.research.project_asset_schemas import ProjectStrategyInput, ProjectStrategyUpdate, ProjectStrategyPage, ProjectOverview
from src.schemas.strategy_families import StrategyUsageOut
from src.services.strategy_family_service import strategy_usage
from backend.tests import test_strategy_families as fixtures


class ProjectAssetTests(unittest.TestCase):
    setUp = fixtures.StrategyFamilyTests.setUp
    tearDown = fixtures.StrategyFamilyTests.tearDown
    strategy = fixtures.StrategyFamilyTests.strategy
    plan = fixtures.StrategyFamilyTests.plan

    def other_project(self):
        row = ResearchProject(name='Other project', goal='Independent research')
        self.db.add(row); self.db.flush()
        return row.id

    def link(self, strategy, project=None, purpose='baseline'):
        result = assets.link_version(self.db, project or self.project_id,
            ProjectStrategyInput(strategy_id=strategy.id, purpose=purpose), uuid4().hex)
        self.db.flush()
        return result

    def test_exact_versions_are_shared_assets_and_membership_is_revision_checked(self):
        old = self.strategy(version=1, current=False)
        current = self.strategy(version=2)
        other = self.other_project()
        self.link(old); self.link(current, other, 'optimize')
        self.db.commit()
        first = ProjectStrategyPage.model_validate(assets.strategy_page(self.db, self.project_id))
        second = ProjectStrategyPage.model_validate(assets.strategy_page(self.db, other))
        self.assertEqual(first.items[0].versions[0].strategy_id, old.id)
        self.assertEqual(first.items[0].current_strategy_id, current.id)
        self.assertEqual(first.items[0].current_version, 2)
        self.assertEqual(second.items[0].versions[0].strategy_id, current.id)
        changed = assets.edit_link(self.db, self.project_id, old.id,
            ProjectStrategyUpdate(purpose='compare', note='Frozen baseline', revision=1), 'edit')
        self.assertEqual(changed['revision'], 2)
        self.db.commit()
        with self.assertRaisesRegex(research.ResearchError, 'Reload'):
            assets.remove_link(self.db, self.project_id, old.id, 1, 'old')
        self.db.rollback()
        assets.remove_link(self.db, self.project_id, old.id, 2, 'remove'); self.db.commit()
        self.assertIsNotNone(self.db.get(Strategy, old.id))
        self.assertEqual(assets.strategy_page(self.db, other)['version_count'], 1)

    def test_derived_research_and_paper_survive_unlink_and_reverse_usage(self):
        strategy = self.strategy()
        topic, _, _ = self.plan(strategy, baseline=True)
        account = PaperTradingAccount(name='Account')
        self.db.add(account); self.db.flush()
        portfolio = StrategyPortfolio(name='Paper draft', paper_account_id=account.id, project_id=self.project_id)
        self.db.add(portfolio); self.db.flush()
        self.db.add(StrategyAllocation(strategy_id=strategy.id, portfolio_name=portfolio.name,
            status='draft', auto_run_enabled=False))
        self.link(strategy); self.db.commit()
        assets.remove_link(self.db, self.project_id, strategy.id, 1, 'unlink'); self.db.commit()
        version = assets.strategy_page(self.db, self.project_id)['items'][0]['versions'][0]
        self.assertIsNone(version['manual_link'])
        self.assertEqual({source['kind'] for source in version['derived']}, {'research', 'paper'})
        usage = StrategyUsageOut.model_validate(strategy_usage(self.db, strategy.id))
        self.assertEqual(usage.projects.items[0].id, self.project_id)
        self.assertIn('Research fixture', usage.fixed_references.paper_allocations.items[0].title)
        self.assertFalse(self.db.get(StrategyPortfolio, portfolio.id).status == 'active')
        self.assertIsNotNone(self.db.get(ResearchTopic, topic.id))

    def test_family_pagination_and_literal_search_cover_over_100_versions(self):
        for index in range(105):
            row = self.strategy(f'Family {index:03d}')
            self.db.add(ProjectStrategyLink(project_id=self.project_id, strategy_id=row.id, purpose='compare'))
        special = self.strategy('Contains % underscore_')
        self.link(special); self.db.commit()
        page = assets.strategy_page(self.db, self.project_id, 20, 100)
        self.assertEqual((page['total'], page['version_count'], len(page['items'])), (106, 106, 6))
        found = assets.strategy_page(self.db, self.project_id, q='%')
        self.assertEqual(found['total'], 1)
        self.assertEqual(found['items'][0]['strategy_key'], special.strategy_key)

    def test_sealed_research_titles_are_not_project_strategy_sources(self):
        strategy = self.strategy()
        topic, _, _ = self.plan(strategy, sealed=True, baseline=True)
        self.link(strategy); self.db.commit()
        version = assets.strategy_page(self.db, self.project_id)['items'][0]['versions'][0]
        self.assertEqual(version['derived'], [])
        self.assertNotIn(topic.title, str(version))

    def test_unpromoted_draft_versions_are_derived_and_reverse_linked(self):
        strategy = self.strategy()
        draft = ResearchTaskDraft(project_id=self.project_id, initial_text='Compare this exact version',
            subjects=[{'strategy_snapshot': {'id': str(strategy.id)}}])
        self.db.add(draft); self.db.commit()
        version = assets.strategy_page(self.db, self.project_id)['items'][0]['versions'][0]
        self.assertEqual(version['derived'][0]['id'], draft.id)
        self.assertIn('draft_id=', version['derived'][0]['href'])
        self.assertEqual(strategy_usage(self.db, strategy.id)['projects']['items'][0]['id'], self.project_id)

    def test_generated_execution_draft_is_a_project_asset_without_manual_link(self):
        original = self.strategy()
        topic, plan, experiment = self.plan(original)
        generated = self.strategy('research:' + plan.id)
        plan.spec = {key:value for key,value in plan.spec.items() if key != 'strategy_id'}
        plan.snapshot = {'strategy': {'id': None}}
        experiment.spec = {**experiment.spec, 'strategyId': str(generated.id)}
        self.db.commit()
        page = assets.strategy_page(self.db, self.project_id)
        self.assertEqual(page['version_count'], 1)
        self.assertEqual(page['items'][0]['versions'][0]['strategy_id'], generated.id)
        self.assertEqual(page['items'][0]['versions'][0]['derived'][0]['id'], topic.id)
        self.assertEqual(strategy_usage(self.db, generated.id)['projects']['items'][0]['id'], self.project_id)

    def test_backtest_intake_uses_its_version_and_hides_sealed_evidence(self):
        from datetime import date
        strategy = self.strategy()
        run = StrategyRun(strategy_id=strategy.id, strategy_version=1, mode='backtest', status='completed',
            window_start=date(2025,1,1), window_end=date(2025,2,1), config_snapshot={})
        self.db.add(run); self.db.flush()
        topic = ResearchTopic(project_id=self.project_id, title='Backtest diagnosis', question='Costs?',
            research_kind='diagnosis', source={'type':'backtest','id':str(run.id),'strategy_id':str(strategy.id)})
        self.db.add(topic); self.db.commit()
        self.assertEqual(assets.strategy_page(self.db, self.project_id)['items'][0]['versions'][0]['strategy_id'], strategy.id)
        self.assertEqual(strategy_usage(self.db, strategy.id)['projects']['items'][0]['id'], self.project_id)
        self.plan(strategy, sealed=True); self.db.commit()
        self.assertEqual(assets.strategy_page(self.db, self.project_id)['version_count'], 0)

    def test_project_creation_is_atomic_and_link_protects_strategy_deletion(self):
        with patch('src.services.strategy_service.validate_strategy_params', return_value={'saved': 1}):
            result = strategy_api.create_strategy(strategy_api.StrategyCreate(name='Project creation',
                strategy_type='mean_reversion', params={}, project_id=self.project_id), self.db, 'create')
        self.assertEqual(assets.strategy_page(self.db, self.project_id)['items'][0]['versions'][0]['strategy_id'], result.id)
        self.assertTrue(strategy_api._has_version_references(self.db, self.db.get(Strategy, result.id)))
        project = self.db.get(ResearchProject, self.project_id)
        project.archived_at = self.now; self.db.commit()
        with self.assertRaises(HTTPException) as caught:
            strategy_api.create_strategy(strategy_api.StrategyCreate(name='Blocked creation',
                strategy_type='mean_reversion', params={}, project_id=self.project_id), self.db, 'blocked')
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(Strategy).where(Strategy.name == 'Blocked creation')), 0)

    def test_project_creation_requires_browser_csrf_and_cookie_covers_knowledge(self):
        app = FastAPI()
        app.include_router(strategy_api.router)
        app.dependency_overrides[get_db] = lambda: self.db
        @app.post('/api/research/browser-session')
        def session(request: Request, response: Response): return open_session(request, response)
        @app.get('/api/knowledge/probe', dependencies=[Depends(require_browser)])
        def knowledge(): return {'ok': True}
        body = dict(name='Browser project strategy', strategy_type='mean_reversion', params={}, project_id=self.project_id)
        with patch('src.codex.security.secret', return_value=b'test-secret'), TestClient(app) as client:
            client.headers['Origin'] = 'http://localhost:3000'
            self.assertEqual(client.post('/api/strategies', json=body).status_code, 401)
            token = client.post('/api/research/browser-session').json()['csrf_token']
            self.assertEqual(client.get('/api/knowledge/probe').status_code, 200)
            self.assertEqual(client.post('/api/strategies', json=body).status_code, 403)
            with patch('src.services.strategy_service.validate_strategy_params', return_value={'saved': 1}):
                result = client.post('/api/strategies', json=body, headers={'X-Research-CSRF': token, 'Idempotency-Key': 'browser-create'})
            self.assertEqual(result.status_code, 201, result.text)

    def test_overview_attributes_only_each_moved_intake_to_the_current_project(self):
        original, independent = self.other_project(), self.other_project()
        self.db.get(ResearchProject, independent).is_independent = True
        topic, _, _ = self.plan(self.strategy())
        for owner in (original, independent):
            self.db.add(CodexConversation(id=owner, project_id=owner))
        for owner, tokens, membership in [(original, 10, {}), (original, 20, {'topic_id': topic.id}),
                (independent, 40, {'assigned_project_id': self.project_id})]:
            draft = ResearchTaskDraft(project_id=owner, initial_text='Question', **membership)
            self.db.add(draft)
            self.db.flush()
            self.db.add(CodexTurn(conversation_id=owner, config_id=str(uuid4()), generation=1,
                kind='chat', status='completed', user_text='Question', started_at=self.now,
                context_manifest={'task_draft_id': draft.id}, usage={'total': {'totalTokens': tokens}}))
        self.db.commit()
        self.assertEqual(assets.overview(self.db, original)['tokens']['manual']['total_tokens'], 10)
        self.assertEqual(assets.overview(self.db, self.project_id)['tokens']['manual']['total_tokens'], 60)

    def test_overview_counts_retries_all_trials_and_unknown_usage(self):
        from datetime import date
        strategy = self.strategy()
        topic, _, experiment = self.plan(strategy, baseline=True)
        for index in range(105):
            # SQLite can interpret an all-digit UUID or one containing an exponent as numeric.
            trial_id = UUID(f"feed0000-0000-4000-8000-{index:012x}")
            self.db.add(ExperimentTrial(id=trial_id, experiment_id=experiment.id, trial_key=str(index), ordinal=index,
                sample_kind='out_of_sample', cost_scenario='base', params_hash=str(index),
                window_start=date(2025,1,1), window_end=date(2025,2,1), status='completed', attempt=2))
        conversation = CodexConversation(id=topic.id, topic_id=topic.id)
        self.db.add(conversation); self.db.flush()
        for kind, value in [('analysis', 125), ('analysis', None), ('chat', 50)]:
            self.db.add(CodexTurn(conversation_id=topic.id, config_id=str(uuid4()), generation=1,
                kind=kind, status='completed', user_text='', started_at=self.now,
                usage={'total': {'totalTokens': value}} if value is not None else None))
        from src.knowledge import extraction
        from src.knowledge.models import KnowledgeJob, KnowledgeJobStep
        global_owner = extraction.workspace(self.db, create=True)
        historical = CodexTurn(conversation_id=global_owner.id, config_id=str(uuid4()), generation=1,
            kind='knowledge', status='completed', user_text='', started_at=self.now, usage={'total': {'totalTokens': 15}})
        self.db.add(historical); self.db.flush()
        job = KnowledgeJob(kind='history_scan', title='Cross-project batch', idempotency_key='batch', request_hash='a'*64)
        self.db.add(job); self.db.flush()
        self.db.add(KnowledgeJobStep(job_id=job.id, sequence=1, stage='research', status='completed',
            input_content='A source', input_fingerprint='b'*64, sources=[{'project_id':self.project_id}], turn_id=historical.id))
        self.db.commit()
        result = ProjectOverview.model_validate(assets.overview(self.db, self.project_id))
        self.assertEqual(result.computation.scheduled, 210)
        self.assertEqual((result.computation.completed, result.computation.failed), (105,105))
        self.assertEqual(result.tokens.automatic.total_tokens, 140)
        self.assertEqual(result.tokens.automatic.unknown_turns, 1)
        self.assertEqual(result.tokens.total.total_tokens, 190)
