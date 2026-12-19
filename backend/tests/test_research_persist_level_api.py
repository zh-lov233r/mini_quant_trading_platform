from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.codex.scope import actor
from src.codex.security import open_session
from src.core.db import get_db
from src.research import api
from src.research.schemas import PlanDraft
from src.schemas.research import AdaptiveExperimentSpec
from backend.tests.test_research_controller import plan_payload


class ResearchPersistLevelApiTests(TestCase):
    def test_runtime_artifact_and_engineering_plans_only_accept_summary(self):
        payload = plan_payload(uuid4())
        artifact_payload = {**payload, 'runtime_artifact_id': str(uuid4())}
        self.assertEqual(PlanDraft.model_validate(artifact_payload).persist_level, 'summary')
        for level in ('trades', 'full'):
            with self.subTest(level=level):
                with self.assertRaisesRegex(ValueError, 'only persist_level=summary'):
                    PlanDraft.model_validate({**artifact_payload, 'persist_level': level})
                with self.assertRaisesRegex(ValueError, 'only persist_level=summary'):
                    PlanDraft.model_validate({**payload, 'persist_level': level}, context={'engineering': True})
        draft = PlanDraft.model_validate(artifact_payload)
        spec = dict(name=draft.name, hypothesis=draft.hypothesis, strategyType=draft.strategy_type,
            runtimeArtifactId=draft.runtime_artifact_id, basketId=draft.basket_id,
            inSample=draft.in_sample, outOfSample=draft.out_of_sample,
            costScenarios=draft.cost_scenarios, searchPolicy=draft.search_policy,
            initialCandidates=draft.initial_candidates)
        self.assertEqual(AdaptiveExperimentSpec(**spec).persist_level, 'summary')
        for level in ('trades', 'full'):
            with self.subTest(experiment_level=level):
                with self.assertRaisesRegex(ValueError, 'only persistLevel=summary'):
                    AdaptiveExperimentSpec(**spec, persistLevel=level)

    def test_persistence_revision_requires_browser_csrf_and_accepts_only_its_field(self):
        app = FastAPI()
        app.include_router(api.router)
        app.post('/api/research/browser-session')(open_session)
        app.dependency_overrides[api.require_schema] = lambda: None
        app.dependency_overrides[get_db] = lambda: Mock()
        client = TestClient(app)
        client.headers['Origin'] = 'http://localhost:3000'
        path = f'/api/research/topics/{uuid4()}/plans/{uuid4()}/persist-level'
        client.headers['Idempotency-Key'] = 'persist-api'
        with patch('src.codex.security.secret', return_value=b'isolated-test-key'):
            self.assertEqual(client.post(path, json={'persist_level': 'full'}).status_code, 401)
            csrf = client.post('/api/research/browser-session').json()['csrf_token']
            self.assertEqual(client.post(path, json={'persist_level': 'full'}).status_code, 403)
            client.headers['x-research-csrf'] = csrf
            for payload in ({'persist_level': 'unbounded'}, {'persist_level': 'full', 'initial_cash': 1}):
                self.assertEqual(client.post(path, json=payload).status_code, 422)
            def saved(*args):
                self.assertEqual(actor.get(), {'human': True})
                return {'plan_id': str(uuid4()), 'revision': 2, 'status': 'waiting_user'}
            with patch.object(api.service, 'save_plan_persist_level', side_effect=saved) as save:
                response = client.post(path, json={'persist_level': 'full'})
                self.assertEqual(response.status_code, 201, response.text)
                save.assert_called_once()
            self.assertIsNone(actor.get())
