"""Research UI reads preserve lineage, visibility and bounded queries."""
import copy
from datetime import date
from uuid import uuid4
from unittest import TestCase
from fastapi import HTTPException
from sqlalchemy import event, select
from backend.tests import test_research_controller as fixtures
from src.models.tables import (AITask, ExperimentCandidate, ExperimentTrial, ResearchConclusion,
    ResearchExperiment, ResearchPlan, ResearchStep, ResearchTopic, Strategy, StrategyRun)
from src.research import workspace
from src.services.research_read_service import backtest_research_context
from src.services.strategy_evidence_service import strategy_evidence
from src.api.strategies import get_strategy_evidence
from src.api.research import get_research_candidates, get_research_trials, get_research_rounds, get_research_experiment, get_research_report_section


class ResearchUIReadTests(TestCase):
    setUp = fixtures.ResearchControllerTests.setUp
    tearDown = fixtures.ResearchControllerTests.tearDown
    save = fixtures.ResearchControllerTests.save
    start = fixtures.ResearchControllerTests.start

    def make_run(self, start=date(2024, 7, 1), end=date(2024, 12, 31)):
        run = StrategyRun(strategy_id=self.strategy.id, strategy_version=self.strategy.version,
            mode='backtest', status='completed', config_snapshot=copy.deepcopy(self.strategy.params),
            window_start=start, window_end=end, summary_metrics={'total_return': .12, 'trade_count': 3})
        self.db.add(run); self.db.flush()
        return run

    def test_experiment_response_omits_full_report_but_sections_remain_readable(self):
        step = self.start()
        experiment = self.db.get(ResearchExperiment, step.experiment_id)
        experiment.report = {'status': 'completed', 'sampleGeneralization': [{'outOfSampleReturn': .12}]}
        self.db.commit()
        self.assertEqual(get_research_experiment(step.experiment_id, self.db).report, {'status': 'completed'})
        section = get_research_report_section(step.experiment_id, self.db, 'report', ['sampleGeneralization'], 0, 20)
        self.assertEqual(section['items'][0]['fields'][0]['value'], .12)
        experiment.report = {}; self.db.commit()
        with self.assertRaises(HTTPException) as error:
            get_research_report_section(step.experiment_id, self.db, 'report', [], 0, 20)
        self.assertEqual(error.exception.status_code, 409)

    def test_paged_trials_cover_the_same_visible_set(self):
        experiment_id = self.start().experiment_id
        whole = get_research_trials(experiment_id, self.db)
        pages = [row for offset in range(0, len(whole), 3)
                 for row in get_research_trials(experiment_id, self.db, offset, 3)]
        self.assertEqual([t.id for t in whole], [t.id for t in pages])

    def test_trial_read_does_not_load_saved_report(self):
        experiment_id = self.start().experiment_id
        self.db.commit(); self.db.expunge_all()
        statements = []
        def record(_connection, _cursor, statement, *_args): statements.append(statement)
        event.listen(self.engine, 'before_cursor_execute', record)
        try:
            get_research_trials(experiment_id, self.db)
        finally:
            event.remove(self.engine, 'before_cursor_execute', record)
        self.assertFalse(any('research_experiments.report' in sql for sql in statements))

    def test_list_preview_is_saved_bounded_and_batched(self):
        step = self.start()
        task = self.db.scalar(select(AITask))
        self.db.add(ResearchConclusion(topic_id=self.topic['id'], task_id=task.id, text='证据结论' * 100, evidence_refs=[]))
        for i in range(8):
            self.db.add(ResearchTopic(project_id=self.project_id, research_kind="new_strategy", title=str(i), question=str(i), status='completed'))
        self.db.commit()
        counts = []
        def record(*args): counts.append(1)
        event.listen(self.engine, 'before_cursor_execute', record)
        small = workspace.list_workspace_topics(self.db,project_id=self.project_id, limit=1)
        number = len(counts); counts.clear()
        page = workspace.list_workspace_topics(self.db,project_id=self.project_id, limit=20)
        # A page containing plans needs three shared budget queries; topic count adds none.
        self.assertLessEqual(len(counts), number + 3)
        preview = next(t['conclusion_preview'] for t in page['items'] if t['id'] == self.topic['id'])
        self.assertEqual(preview['text'], ('证据结论' * 100)[:240])
        self.assertIsNotNone(preview['created_at'])

    def test_run_context_uses_own_plan_not_current_topic_plan(self):
        step = self.start(); run = self.make_run()
        trial = self.db.scalar(select(ExperimentTrial).where(ExperimentTrial.experiment_id == step.experiment_id))
        trial.backtest_run_id = run.id
        self.db.get(ResearchTopic, self.topic['id']).current_plan_id = 'different-plan'
        self.db.commit()
        context = backtest_research_context(self.db, run.id)
        self.assertEqual(context['plan_revision'], 1)
        self.assertEqual(context['experiment_id'], step.experiment_id)
        self.assertEqual(context['candidate_id'], trial.candidate_id)
        self.assertEqual(context['sample_kind'], trial.sample_kind)
        self.assertIsNone(backtest_research_context(self.db, uuid4()))

    def test_sealed_reads_and_preview_cannot_expose_results(self):
        self.payload['sealed_holdout'] = {'startDate': '2025-01-01', 'endDate': '2025-12-31'}
        step = self.start(); run = self.make_run(date(2025,1,1),date(2025,6,30))
        trial = self.db.scalar(select(ExperimentTrial).where(ExperimentTrial.experiment_id == step.experiment_id))
        trial.window_start = run.window_start; trial.window_end = run.window_end; trial.backtest_run_id = run.id
        self.db.add(ResearchConclusion(topic_id=self.topic['id'], task_id=self.db.scalar(select(AITask.id)),
            text='Do not leak', evidence_refs=[f'quant://backtest/{run.id}/summary']))
        self.db.commit()
        self.assertIsNone(workspace.list_workspace_topics(self.db,project_id=self.project_id)['items'][0]['conclusion_preview'])
        for read in (get_research_candidates, get_research_trials, get_research_rounds, get_research_experiment, get_research_report_section):
            with self.assertRaises(HTTPException) as error: read(step.experiment_id, self.db)
            self.assertEqual(error.exception.status_code, 403)
        for source in ('report', 'spec', 'manifest'):
            with self.assertRaises(HTTPException) as error:
                get_research_report_section(step.experiment_id, self.db, source, [], 0, 20)
            self.assertEqual(error.exception.status_code, 403)
        # A separate manual run must also be protected in strategy evidence.
        self.make_run(date(2025,1,1),date(2025,6,30)); self.db.commit()
        evidence = get_strategy_evidence([self.strategy.id], self.db).items[0]
        self.assertIsNone(evidence.backtest_id); self.assertIsNone(evidence.total_return)
        self.assertIn('sealed_holdout', evidence.issues)

    def test_read_seal_survives_unapproved_draft_and_retires_after_approved_opening(self):
        self.payload['sealed_holdout']={'startDate':'2025-01-01','endDate':'2025-12-31'}
        step=self.start();approved=self.db.get(ResearchPlan,step.plan_id)
        trial=self.db.scalar(select(ExperimentTrial).where(ExperimentTrial.experiment_id==step.experiment_id))
        trial.window_start=date(2025,1,1);trial.window_end=date(2025,6,30)
        draft=ResearchPlan(topic_id=approved.topic_id,revision=approved.revision+1,
            spec=copy.deepcopy(approved.spec),snapshot=copy.deepcopy(approved.snapshot))
        self.db.add(draft);self.db.flush()
        self.db.get(ResearchTopic,approved.topic_id).current_plan_id=draft.id;self.db.commit()
        with self.assertRaises(HTTPException) as caught:get_research_experiment(step.experiment_id,self.db)
        self.assertEqual(caught.exception.status_code,403)
        draft.approved_at=approved.approved_at
        self.db.add(ResearchStep(topic_id=approved.topic_id,plan_id=draft.id,sequence=2,
            step_type='holdout',executor_type='quant',status='running',output_manifest={'opened_at':approved.approved_at.isoformat()}))
        self.db.commit()
        self.assertEqual(get_research_experiment(step.experiment_id,self.db).id,step.experiment_id)

    def test_version_rules_and_algorithm_identity_are_not_inferred_from_promotion(self):
        step = self.start()
        candidate = self.db.scalar(select(ExperimentCandidate).where(ExperimentCandidate.experiment_id == step.experiment_id))
        candidate.promoted_strategy_id = self.strategy.id
        self.strategy.params = copy.deepcopy(candidate.params)
        self.db.commit()
        self.assertEqual(get_strategy_evidence([self.strategy.id], self.db).items[0].source_match, 'unknown')
        run = self.make_run()
        experiment = self.db.get(ResearchExperiment, step.experiment_id)
        run.summary_metrics = {**run.summary_metrics, 'kernel': {'strategy_revision': experiment.run_manifest['algorithmRevision']}}
        self.db.commit()
        self.assertEqual(get_strategy_evidence([self.strategy.id], self.db).items[0].source_match, 'matched')
        self.strategy.params = {**self.strategy.params, 'signal': {**self.strategy.params['signal'], 'zscore_entry': 2.5}}
        self.db.commit()
        changed = get_strategy_evidence([self.strategy.id], self.db).items[0]
        self.assertEqual(changed.evidence_status, 'configuration_changed'); self.assertEqual(changed.source_match, 'historical')
        self.strategy.version += 1; self.db.commit()
        self.assertEqual(get_strategy_evidence([self.strategy.id], self.db).items[0].evidence_status, 'missing')

    def test_shared_evidence_has_no_ten_row_limit_or_per_strategy_queries(self):
        strategies = [self.strategy]
        for i in range(11):
            strategy = Strategy(strategy_key=f'evidence-{i}', name=f'Evidence {i}', strategy_type=self.strategy.strategy_type,
                params=copy.deepcopy(self.strategy.params), status='draft', version=1)
            self.db.add(strategy); strategies.append(strategy)
        self.db.commit()
        queries=[]
        def record(*args): queries.append(1)
        event.listen(self.engine, 'before_cursor_execute', record)
        strategy_evidence(self.db, strategies[:1], {}); count=len(queries); queries.clear()
        rows=strategy_evidence(self.db, strategies, {})
        self.assertEqual(len(rows), 12); self.assertEqual(len(queries), count)

    def test_verification_seal_blocks_indirect_result_links(self):
        self.payload['sealed_holdout'] = {'startDate': '2025-01-01', 'endDate': '2025-12-31'}
        step = self.start(); run = self.make_run(date(2025, 1, 1), date(2025, 6, 30))
        candidate = self.db.scalar(select(ExperimentCandidate).where(ExperimentCandidate.experiment_id == step.experiment_id))
        candidate.promoted_strategy_id = self.strategy.id
        candidate.aggregate_metrics = {'verification': {'status': 'completed', 'runId': str(run.id)}}
        self.db.commit()
        with self.assertRaises(HTTPException) as error:
            get_research_candidates(step.experiment_id, self.db)
        self.assertEqual(error.exception.status_code, 403)
        evidence = get_strategy_evidence([self.strategy.id], self.db).items[0]
        self.assertIsNone(evidence.experiment_id)
        self.assertIsNone(evidence.verification_run_id)
        self.assertIsNone(evidence.verification_status)
        self.assertIn('sealed_holdout', evidence.issues)

    def test_evidence_http_batch_boundary_and_missing_strategy(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api.strategies import router
        from src.core.db import get_db
        app = FastAPI(); app.include_router(router)
        # Validation requests never reach the database dependency.
        app.dependency_overrides[get_db] = lambda: self.db
        client = TestClient(app)
        self.assertEqual(client.get('/api/strategies/evidence').status_code, 422)
        self.assertEqual(client.get('/api/strategies/evidence', params=[('strategy_id', str(uuid4()))] * 51).status_code, 422)
        self.assertEqual(get_strategy_evidence([uuid4()], self.db).items, [])

    def test_verification_run_retains_candidate_and_trial_context(self):
        step = self.start(); run = self.make_run()
        candidate = self.db.scalar(select(ExperimentCandidate).where(ExperimentCandidate.experiment_id == step.experiment_id))
        trial = self.db.scalar(select(ExperimentTrial).where(ExperimentTrial.candidate_id == candidate.id))
        candidate.aggregate_metrics = {'verification': {'status': 'completed', 'runId': str(run.id), 'sourceTrialId': str(trial.id)}}
        self.db.commit()
        context = backtest_research_context(self.db, run.id)
        self.assertEqual(context['candidate_id'], candidate.id)
        self.assertEqual(context['plan_revision'], 1)
        self.assertEqual(context['cost_scenario'], trial.cost_scenario)
        candidate.aggregate_metrics = {'verification': {'status': 'completed', 'runId': str(run.id)}}
        self.db.commit()
        self.assertIsNone(backtest_research_context(self.db, run.id)['sample_kind'])
