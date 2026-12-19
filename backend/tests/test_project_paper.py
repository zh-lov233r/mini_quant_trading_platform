import sys
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.models.tables import (Base, PaperTradingAccount, ResearchProject, Strategy,
    StrategyAllocation, StrategyPortfolio, StrategyRun, Transaction)
from src.api.paper_accounts import StrategyPortfolioCreate, create_strategy_portfolio
from src.api.paper_accounts import router as paper_router
from src.core.db import get_db
from src.codex.security import open_session
from src.api.strategy_allocations import StrategyAllocationUpsert, upsert_strategy_allocation
from src.research import projects
from src.research.project_schemas import ProjectUpdate
from src.research.project_paper_schemas import ProjectPaperPage
from src.research.service import ResearchError
from src.services.project_paper_service import assign_portfolio, paper_page
from src.services.paper_portfolio_activation_service import activate_portfolio_for_live_trading
from src.services.paper_trading_service import run_paper_trading


class ProjectPaperTests(TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite+pysqlite:///:memory:',
            connect_args={'check_same_thread': False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.project = ResearchProject(name='A', goal='Research')
        self.other = ResearchProject(name='B', goal='Compare')
        self.account = PaperTradingAccount(name='Paper', broker_account_id='offline-broker')
        self.strategy = Strategy(strategy_key='family', name='Trend', strategy_type='ma_crossover',
            version=2, params={}, status='active')
        self.db.add_all([self.project, self.other, self.account, self.strategy]); self.db.commit()

    def tearDown(self):
        self.db.close(); self.engine.dispose()

    def portfolio(self, name='P', project=None, status='draft'):
        p = StrategyPortfolio(name=name, paper_account_id=self.account.id, project_id=project, status=status)
        self.db.add(p); self.db.commit(); return p

    def add_run(self, portfolio, *, owner=None, status='completed', frozen=True):
        cfg = {'portfolio_name': portfolio.name}
        if frozen: cfg.update(portfolio_id=str(portfolio.id), project_id=owner)
        run = StrategyRun(strategy_id=self.strategy.id, strategy_version=2, mode='paper', status=status,
            requested_at=datetime.now(timezone.utc), window_start=date(2026, 1, 2), config_snapshot={'paper_trading': cfg})
        self.db.add(run); self.db.commit(); return run

    def test_creation_is_draft_and_never_starts_execution(self):
        with patch('src.services.paper_portfolio_activation_service.run_live_paper_trading_for_portfolio') as live:
            result = create_strategy_portfolio(StrategyPortfolioCreate(paper_account_id=self.account.id,
                project_id=self.project.id, name='Prepared', strategy_ids=[self.strategy.id]), self.db)
        self.assertEqual((result.status, result.project_id), ('draft', self.project.id))
        allocation = self.db.scalar(select(StrategyAllocation))
        self.assertEqual((allocation.status, allocation.auto_run_enabled), ('draft', False))
        live.assert_not_called()
        self.assertEqual(list(self.db.scalars(select(StrategyRun))), [])
        with self.assertRaises(ValidationError):
            StrategyPortfolioCreate(paper_account_id=self.account.id, name='Unsafe', status='active')
        with self.assertRaises(HTTPException):
            upsert_strategy_allocation(StrategyAllocationUpsert(strategy_id=self.strategy.id,
                portfolio_name=result.name, allocation_pct=1, status='active', auto_run_enabled=True), self.db)

    def http_app(self):
        app = FastAPI(); app.include_router(paper_router)
        app.dependency_overrides[get_db] = lambda: self.db
        @app.post('/api/research/browser-session')
        def session(request: Request, response: Response):
            return open_session(request, response)
        return app

    def test_project_create_http_requires_csrf_and_reuses_exact_idempotency_key(self):
        body = {'paper_account_id': str(self.account.id), 'project_id': self.project.id,
            'name': 'HTTP draft', 'strategy_ids': [str(self.strategy.id)]}
        with patch('src.codex.security.secret', return_value=b'unit-secret'), TestClient(self.http_app()) as client:
            client.headers['Origin'] = 'http://localhost:3000'
            self.assertEqual(client.post('/api/strategy-portfolios', json=body).status_code, 401)
            csrf = client.post('/api/research/browser-session').json()['csrf_token']
            self.assertEqual(client.post('/api/strategy-portfolios', json=body).status_code, 403)
            headers = {'X-Research-CSRF': csrf, 'Idempotency-Key': 'create-draft'}
            first = client.post('/api/strategy-portfolios', json=body, headers=headers)
            retry = client.post('/api/strategy-portfolios', json=body, headers=headers)
            self.assertEqual((first.status_code, retry.status_code), (201, 201), retry.text)
            self.assertEqual(first.json()['id'], retry.json()['id'])
            conflict = client.post('/api/strategy-portfolios', json={**body, 'name': 'Changed'}, headers=headers)
            self.assertEqual(conflict.status_code, 409)
        self.assertEqual(len(list(self.db.scalars(select(StrategyPortfolio)))), 1)
        self.assertEqual(len(list(self.db.scalars(select(StrategyAllocation)))), 1)

    def test_membership_http_retries_replay_success_before_rechecking_cas(self):
        portfolio = self.portfolio()
        body = {'previous_project_id': None, 'project_id': self.project.id}
        path = f'/api/strategy-portfolios/{portfolio.id}/project'
        with patch('src.codex.security.secret', return_value=b'unit-secret'), TestClient(self.http_app()) as client:
            client.headers['Origin'] = 'http://localhost:3000'
            csrf = client.post('/api/research/browser-session').json()['csrf_token']
            headers = {'X-Research-CSRF': csrf, 'Idempotency-Key': 'assign-draft'}
            first = client.patch(path, json=body, headers=headers)
            retry = client.patch(path, json=body, headers=headers)
            self.assertEqual((first.status_code, retry.status_code), (200, 200), retry.text)
            self.assertEqual(first.json()['id'], retry.json()['id'])
            self.assertEqual(retry.json()['project_id'], self.project.id)
            conflict = client.patch(path, json={**body, 'project_id': self.other.id}, headers=headers)
            self.assertEqual(conflict.status_code, 409)
            headers['Idempotency-Key'] = 'new-assignment'
            self.assertEqual(client.patch(path, json=body, headers=headers).status_code, 409)

    def test_first_assignment_active_is_metadata_only_and_cas_is_required(self):
        p = self.portfolio(status='active'); old = self.add_run(p, frozen=False)
        assign_portfolio(self.db, p.id, None, self.project.id); self.db.commit()
        self.assertEqual((p.status, p.project_id), ('active', self.project.id))
        self.assertNotIn('project_id', old.config_snapshot['paper_trading'])
        with self.assertRaisesRegex(ResearchError, 'Reload'):
            assign_portfolio(self.db, p.id, None, self.other.id)
        with self.assertRaisesRegex(ResearchError, 'Archive'):
            assign_portfolio(self.db, p.id, self.project.id, self.other.id)

    def test_transfer_checks_only_its_own_pending_work_and_exposure(self):
        p = self.portfolio(project=self.project.id)
        other = self.portfolio('Other', status='active')
        self.add_run(other, status='running')
        pending = self.add_run(p, owner=self.project.id, status='queued')
        with self.assertRaisesRegex(ResearchError, 'queued or running'):
            assign_portfolio(self.db, p.id, self.project.id, self.other.id)
        pending.status = 'completed'; self.db.commit()
        txn = Transaction(strategy_id=self.strategy.id, symbol='AAPL', side='BUY', qty=1, price=100,
            ts=datetime.now(timezone.utc), meta={'source': 'alpaca_paper', 'portfolio_name': p.name,
                'broker_status': 'filled', 'fill_applied': True})
        self.db.add(txn); self.db.commit()
        with self.assertRaisesRegex(ResearchError, 'exposure'):
            assign_portfolio(self.db, p.id, self.project.id, None)
        self.db.add(Transaction(strategy_id=self.strategy.id, symbol='AAPL', side='SELL', qty=1, price=100,
            ts=datetime.now(timezone.utc), meta={'source': 'alpaca_paper', 'portfolio_name': p.name,
                'broker_status': 'filled', 'fill_applied': True})); self.db.commit()
        assign_portfolio(self.db, p.id, self.project.id, self.other.id); self.db.commit()
        self.assertEqual(p.project_id, self.other.id)
        self.assertEqual(pending.config_snapshot['paper_trading']['project_id'], self.project.id)

    def test_account_lock_and_archived_targets_block_membership(self):
        p = self.portfolio()
        with patch('src.services.project_paper_service.account_lock', side_effect=ValueError('paper_account_busy')):
            with self.assertRaisesRegex(ValueError, 'paper_account_busy'):
                assign_portfolio(self.db, p.id, None, self.project.id)
        self.project.archived_at = datetime.now(timezone.utc); self.db.commit()
        with self.assertRaisesRegex(ResearchError, 'Restore'):
            assign_portfolio(self.db, p.id, None, self.project.id)

    def test_archive_blocks_active_deployments_and_activation_checks_archived_project(self):
        p = self.portfolio(project=self.project.id, status='active')
        payload = ProjectUpdate(name=self.project.name, goal=self.project.goal, revision=1, archived=True)
        with self.assertRaisesRegex(ResearchError, 'P \\('):
            projects.update(self.db, self.project.id, payload, 'archive-blocked')
        self.assertIsNone(self.project.archived_at)
        p.status = 'draft'; self.db.commit()
        projects.update(self.db, self.project.id, payload, 'archive'); self.db.commit()
        with patch('src.services.paper_portfolio_activation_service.run_live_paper_trading_for_portfolio') as live:
            with self.assertRaisesRegex(ResearchError, 'Restore'):
                activate_portfolio_for_live_trading(self.db, p.id)
        live.assert_not_called(); self.assertEqual(p.status, 'draft')

    def test_explicit_draft_activation_does_not_enable_automatic_execution(self):
        p = self.portfolio(project=self.project.id)
        allocation = StrategyAllocation(strategy_id=self.strategy.id, portfolio_name=p.name, allocation_pct=1)
        self.db.add(allocation); self.db.commit()
        with patch('src.services.paper_portfolio_activation_service.run_live_paper_trading_for_portfolio') as live:
            activate_portfolio_for_live_trading(self.db, p.id)
        self.assertEqual((p.status, allocation.status, allocation.auto_run_enabled), ('active', 'active', False))
        live.assert_called_once()

    def test_projection_paginates_and_keeps_unknown_and_other_project_history_separate(self):
        p = self.portfolio(project=self.project.id)
        self.portfolio('Second', project=self.project.id)
        self.db.add(StrategyAllocation(strategy_id=self.strategy.id, portfolio_name=p.name, allocation_pct=1))
        self.db.commit()
        self.add_run(p, frozen=False); self.add_run(p, owner=self.project.id); latest = self.add_run(p, owner=self.other.id)
        with patch('src.services.paper_account_service.build_alpaca_client_for_account', side_effect=AssertionError('broker')):
            full = paper_page(self.db, self.project.id)
            page = ProjectPaperPage.model_validate(full)
            one = paper_page(self.db, self.project.id, 1, 1)
        self.assertEqual((one['total'], len(one['items']), one['offset']), (2, 1, 1))
        row = next(x for x in page.items if str(x.id) == str(p.id))
        self.assertEqual((row.run_count, row.project_run_count, row.unattributed_run_count, row.other_project_run_count), (3, 1, 1, 1))
        self.assertEqual((str(row.latest_run.id), row.latest_run.project_id), (str(latest.id), self.other.id))
        self.assertEqual((str(row.allocations[0].strategy_id), row.allocations[0].strategy_version), (str(self.strategy.id), 2))
        self.assertEqual(row.allocations[0].execution_unavailable_reason, 'algorithm_revision_unknown')

    def test_new_run_freezes_ownership_and_archived_project_blocks_before_broker(self):
        p = self.portfolio(project=self.project.id, status='active')
        client = Mock(); client.get_account.side_effect = RuntimeError('offline test')
        with patch('src.services.paper_trading_service.build_runtime_payload', return_value={'params': {'universe': {'symbols': ['AAPL']}}}), \
                patch('src.services.paper_trading_service._resolve_runtime_universe', side_effect=lambda db, runtime, **kw: runtime), \
                patch('src.services.paper_trading_service.acquire_market_data_read_lock'), \
                patch('src.services.paper_trading_service.log'):
            with self.assertRaisesRegex(RuntimeError, 'offline test'):
                run_paper_trading(self.db, self.strategy.id, date(2026, 1, 2), alpaca_client=client,
                    submit_orders=False, portfolio_name=p.name)
        run = self.db.scalar(select(StrategyRun))
        self.assertEqual((run.config_snapshot['paper_trading']['project_id'], run.config_snapshot['paper_trading']['portfolio_id']),
            (self.project.id, str(p.id)))
        self.project.archived_at = datetime.now(timezone.utc); self.db.commit()
        client.reset_mock()
        with patch('src.services.paper_trading_service.build_runtime_payload', return_value={'params': {}}):
            with self.assertRaisesRegex(ResearchError, 'Restore'):
                run_paper_trading(self.db, self.strategy.id, date(2026, 1, 3), alpaca_client=client, portfolio_name=p.name)
        client.get_account.assert_not_called()
