from unittest import TestCase
from unittest.mock import patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.tests.research_fixtures import create_project
from src.core.db import get_db
from src.models.tables import Base, ResearchProject, ResearchTaskDraft
from src.research import api as topics, project_api as api


class ConversationRoutes(TestCase):
    def setUp(self):
        engine = create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.db = Session(engine, expire_on_commit=False)
        self.addCleanup(self.db.close)
        self.destination = create_project(self.db)
        project = ResearchProject(name='Hidden intake', goal='', is_independent=True)
        self.db.add(project)
        self.db.flush()
        self.origin = project.id
        self.draft = ResearchTaskDraft(project_id=self.origin, initial_text='独立研究')
        self.db.add(self.draft)
        self.db.commit()
        app = FastAPI()
        app.include_router(api.router)
        app.include_router(topics.router)
        app.dependency_overrides[get_db] = lambda: self.db
        app.dependency_overrides[api.require_browser] = lambda: None
        self.client = TestClient(app, base_url='http://localhost')
        self.addCleanup(self.client.close)

    def test_missing_ownership_columns_require_explicit_upgrade(self):
        api.require_schema(self.db)
        inspector = inspect(self.db.bind)
        columns = inspector.get_columns
        for missing in ('is_independent', 'assigned_project_id'):
            with self.subTest(column=missing), patch('src.research.api.inspect', return_value=inspector):
                inspector.get_columns = lambda table: [c for c in columns(table) if c['name'] != missing]
                with self.assertRaises(HTTPException) as error:
                    api.require_schema(self.db)
                self.assertEqual((error.exception.status_code, error.exception.detail['error_code']),
                                 (503, 'research_schema_missing'))

    def test_route_separates_intake_from_project_management(self):
        prefix = f'/api/research/projects/{self.origin}'
        self.assertEqual(self.client.get("/api/research/topics", params={"project_id": self.origin}).status_code, 403)
        for suffix in ('', '/strategies', '/drafts', '/chat/messages'):
            with self.subTest(suffix=suffix):
                response = self.client.get(prefix + suffix)
                self.assertEqual(response.status_code, 403, response.text)
        url = f'{prefix}/drafts/{self.draft.id}'
        self.assertIsNone(self.client.get(url).json()['current_project_id'])
        response = self.client.patch(url + '/project', headers={'Idempotency-Key': 'move'},
            json={'previous_project_id': self.origin, 'project_id': self.destination})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.client.get(url).json()['current_project_id'], self.destination)
        page = self.client.get('/api/research/conversations', params={'project_id': self.destination})
        self.assertEqual(page.status_code, 200, page.text)
        item, = page.json()['items']
        self.assertEqual((item['entry_id'], item['intake_project_id'], item['current_project_id']),
                         (f'draft:{self.draft.id}', self.origin, self.destination))

    def test_rejects_ambiguous_or_invalid_refresh(self):
        ids = {'entry_ids': f'draft:{self.draft.id}'}
        for params in ({'project_id': self.destination, 'independent_only': True},
                       {'entry_ids': 'draft:invalid'}, {'entry_ids': [ids['entry_ids']] * 21},
                       {**ids, 'offset': 1}, {**ids, 'q': 'text'}, {**ids, 'view': 'running'}):
            with self.subTest(params=params):
                response = self.client.get('/api/research/conversations', params=params)
                self.assertEqual(response.status_code, 422, response.text)
