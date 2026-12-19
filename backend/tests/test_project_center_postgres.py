"""Opt-in contracts on a newly created, dedicated local project-center database."""
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from unittest.mock import patch
from src.models.tables import Base, ResearchProject, Strategy
from src.research import project_assets, service as research
from src.research.project_asset_models import ProjectStrategyLink
from src.research.project_asset_schemas import ProjectStrategyInput, ProjectStrategyUpdate
from src.knowledge.models import KnowledgeItem, KnowledgeRevision
from backend.utils import project_center_schema


URL = os.getenv('PROJECT_CENTER_TEST_DATABASE_URL', '')


@unittest.skipUnless(URL, 'set PROJECT_CENTER_TEST_DATABASE_URL for isolated project-center PostgreSQL contracts')
class ProjectCenterPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        url = make_url(URL)
        if url.host not in {'localhost', '127.0.0.1', '::1'} or not url.database.startswith('quant_project_center_'):
            raise RuntimeError('Only a dedicated local quant_project_center_ database is allowed')
        cls.schema = 'acceptance_' + uuid4().hex[:12]
        admin = create_engine(URL)
        with admin.begin() as connection:
            assert connection.exec_driver_sql('SELECT current_database()').scalar_one() == url.database
            connection.exec_driver_sql(f'CREATE SCHEMA {cls.schema}')
        admin.dispose()
        cls.engine = create_engine(URL)
        @event.listens_for(cls.engine, 'connect')
        def scope(connection, _):
            with connection.cursor() as cursor: cursor.execute(f'SET search_path TO {cls.schema}')
            connection.commit()
        Base.metadata.create_all(cls.engine)

    @classmethod
    def tearDownClass(cls): cls.engine.dispose()

    def fixture(self):
        with Session(self.engine) as db:
            project = ResearchProject(name='Isolated project', goal='Contract ' + uuid4().hex)
            strategy = Strategy(name='Independent version', strategy_key=uuid4().hex,
                strategy_type='mean_reversion', params={}, version=1)
            db.add_all([project, strategy]); db.flush()
            identities = project.id, strategy.id
            db.commit()
            return identities

    def test_additive_upgrade_is_repeatable_and_revision_content_is_immutable(self):
        project_id, strategy_id = self.fixture()
        with self.engine.begin() as connection:
            before = project_center_schema.preflight(connection)['existing_counts']
        for _ in range(2):
            with self.engine.begin() as connection:
                self.assertEqual(project_center_schema.apply(connection)['existing_counts'], before)
        with Session(self.engine) as db:
            item = KnowledgeItem(kind='lesson', source_project_id=project_id)
            db.add(item); db.flush()
            revision = KnowledgeRevision(item_id=item.id, revision=1, title='Retained evidence',
                summary='Summary', content='Original', source_fingerprint='a'*64)
            db.add(revision); db.flush(); identity = revision.id
            db.commit()
        with self.assertRaises(DBAPIError), self.engine.begin() as connection:
            connection.execute(text("UPDATE knowledge_revisions SET content='tampered' WHERE id=:id"), {'id': identity})
        with self.engine.begin() as connection:
            connection.execute(text("UPDATE knowledge_revisions SET status='published' WHERE id=:id"), {'id': identity})
            self.assertEqual(connection.execute(text('SELECT content FROM knowledge_revisions WHERE id=:id'), {'id': identity}).scalar_one(), 'Original')
        with Session(self.engine) as db:
            self.assertIsNone(db.get(Strategy, strategy_id).algorithm_revision)

    def test_concurrent_association_and_stale_revision_have_one_winner(self):
        project_id, strategy_id = self.fixture()
        def add(_):
            with Session(self.engine) as db:
                result = project_assets.link_version(db, project_id,
                    ProjectStrategyInput(strategy_id=strategy_id, purpose='baseline'), 'same-' + project_id)
                db.commit(); return result
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(add, range(4)))
        self.assertEqual([result['revision'] for result in results], [1]*4)
        def edit(index):
            with Session(self.engine) as db:
                try:
                    result = project_assets.edit_link(db, project_id, strategy_id,
                        ProjectStrategyUpdate(purpose='optimize', note=str(index), revision=1), f'edit-{project_id}-{index}')
                    db.commit(); return result['revision']
                except research.ResearchError as exc:
                    db.rollback(); return exc.code
        with ThreadPoolExecutor(max_workers=4) as pool:
            edits = list(pool.map(edit, range(4)))
        self.assertEqual(edits.count(2), 1)
        self.assertEqual(edits.count('project_strategy_changed'), 3)
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(ProjectStrategyLink)
                .where(ProjectStrategyLink.project_id == project_id)), 1)

    def test_two_project_knowledge_review_and_paper_draft_flow(self):
        from fastapi import FastAPI, Request, Response
        from fastapi.testclient import TestClient
        from src.core.db import get_db
        from src.research.project_api import router as projects_router
        from src.api.project_paper import router as project_paper_router
        from src.api.paper_accounts import router as paper_router
        from src.knowledge.api import router as knowledge_router
        from src.codex.security import open_session
        from src.codex.scope import actor
        from src.codex import service as codex
        from src.codex.schemas import ConfigurationInput, MessageInput
        from src.knowledge import extraction, service as knowledge, schemas
        from src.models.tables import (AITask, CodexRuntime, PaperTradingAccount,
            ResearchTopic, ResearchConclusion, ResearchPlan, StrategyPortfolio)
        from src.research.schemas import TopicCreate
        from backend.tests.test_codex_research import MODELS

        project_id, strategy_id = self.fixture()
        other_id, _ = self.fixture()
        with Session(self.engine, expire_on_commit=False) as db:
            db.add(CodexRuntime(id=1, updated_at=codex.now(), snapshot={'models': MODELS}))
            source = ResearchTopic(project_id=project_id, title='Deterministic source',
                question='Costs', research_kind='diagnosis', status='completed', source={'type':'strategy','id':str(strategy_id)})
            db.add(source); db.flush()
            task = AITask(topic_id=source.id, task_type='final_review', status='completed', requested_output_schema={})
            db.add(task); db.flush()
            db.add(ResearchConclusion(topic_id=source.id, task_id=task.id,
                text='Fixture methodology: compare approved costs.', evidence_refs=[]))
            account = PaperTradingAccount(name='Isolated ' + uuid4().hex)
            db.add(account); db.commit()
            app = FastAPI()
            for router in (projects_router, project_paper_router, paper_router, knowledge_router): app.include_router(router)
            app.dependency_overrides[get_db] = lambda: db
            @app.post('/api/research/browser-session')
            def browser(request: Request, response: Response): return open_session(request, response)
            client = TestClient(app)
            client.headers['Origin'] = 'http://localhost:3000'
            with patch('src.codex.security.secret', return_value=b'isolated-secret'), \
                    patch('src.services.paper_portfolio_activation_service.run_live_paper_trading_for_portfolio', side_effect=AssertionError('Draft must never execute')):
                csrf = client.post('/api/research/browser-session').json()['csrf_token']
                client.headers['X-Research-CSRF'] = csrf
                client.headers['Idempotency-Key'] = uuid4().hex
                linked = client.post(f'/api/research/projects/{other_id}/strategies',
                    json={'strategy_id':str(strategy_id),'purpose':'compare'})
                self.assertEqual(linked.status_code, 201, linked.text)
                configured = client.put('/api/knowledge/config', json=dict(model='a', effort='low',
                    max_auto_tokens=10000, max_auto_turns=5, timeout_seconds=600))
                self.assertEqual(configured.status_code, 200, configured.text)
                client.headers['Idempotency-Key'] = uuid4().hex
                scheduled = client.post('/api/knowledge/history-scans',
                    json={'project_id':project_id,'topic_ids':[source.id]})
                self.assertEqual(scheduled.status_code, 201, scheduled.text)
                extraction.queue(db); db.commit()
                turn = codex.claim(db); self.assertIsNotNone(turn)
                turn.status = 'running'; db.commit()
                token = actor.set(dict(conversation_id=turn.conversation_id, turn_id=turn.id, generation=turn.generation))
                try:
                    value = extraction.read_context(db, schemas.ExtractionRead())
                    while value['next_offset'] is not None:
                        value = extraction.read_context(db, schemas.ExtractionRead(offset=value['next_offset']))
                    extraction.save_result(db, schemas.ExtractionResult(coverage_note='Read complete fixture source',
                        lessons=[schemas.KnowledgeContent(title='Costs', summary='Compare costs within the approved scope',
                            content='A methodology fixture, not measured profitability.', tags=['method'])]))
                finally: actor.reset(token)
                codex.record_usage(db, turn, {'total': {'totalTokens': 123}})
                codex.finish(db, turn.id, 'completed'); db.commit()
                job = client.get('/api/knowledge/jobs/'+scheduled.json()['id']).json()
                item_id = job['item_ids'][0]
                self.assertEqual(knowledge.search(db, schemas.SearchKnowledge())['total'], 0)
                pending = client.get('/api/knowledge/items/'+item_id).json()
                client.headers['Idempotency-Key'] = uuid4().hex
                published = client.post(f'/api/knowledge/items/{item_id}/revisions/1/review',
                    json={'decision':'approve','expected_source_fingerprint':pending['source_fingerprint']})
                self.assertEqual(published.status_code, 200, published.text)
                source_overview = client.get(f'/api/research/projects/{project_id}').json()['overview']
                self.assertEqual(source_overview['tokens']['automatic']['total_tokens'], 123)
                new_topic = research.create_topic(db, TopicCreate(project_id=other_id,
                    research_kind='new_strategy', question='Costs'), uuid4().hex)
                config = codex.configure(db, new_topic['id'], ConfigurationInput(model='a',effort='low'), uuid4().hex)
                codex.enqueue_message(db, new_topic['id'], MessageInput(text='Costs',config_id=config['id']), uuid4().hex)
                db.commit()
                planning = codex.claim(db); self.assertIsNotNone(planning)
                planning.status='running'; db.commit()
                token = actor.set(dict(conversation_id=planning.conversation_id,turn_id=planning.id,generation=planning.generation))
                try:
                    knowledge.read(db, schemas.ReadKnowledge(item_id=item_id,revision=1))
                    plan = ResearchPlan(topic_id=new_topic['id'],revision=1,spec={},snapshot={})
                    db.add(plan); db.flush(); knowledge.freeze_plan(db,plan.id,planning)
                    self.assertEqual(plan.snapshot['knowledge_refs'][0]['revision'],1)
                finally: actor.reset(token)
                codex.finish(db, planning.id, 'completed'); db.commit()
                created = client.post('/api/strategy-portfolios',json=dict(name='Draft '+uuid4().hex[:12],
                    paper_account_id=str(account.id),project_id=other_id,strategy_ids=[str(strategy_id)]))
                self.assertEqual(created.status_code,201,created.text)
                self.assertEqual(created.json()['status'],'draft')
                paper = client.get(f'/api/research/projects/{other_id}/paper').json()
                self.assertEqual(paper['items'][0]['allocations'][0]['strategy_id'],str(strategy_id))
                self.assertFalse(paper['items'][0]['allocations'][0]['auto_run_enabled'])
                self.assertEqual(db.get(StrategyPortfolio,created.json()['id']).project_id,other_id)
                self.assertEqual(client.get(f'/api/research/projects/{other_id}').status_code,200)
            client.close()
