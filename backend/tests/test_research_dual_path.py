"""Research entry, baseline, adoption and project-activity contracts without live workers."""
import copy
from datetime import UTC, date, datetime, timedelta
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID, uuid4

from sqlalchemy import func, select

from backend.tests import test_research_controller as fixtures
from src.models.tables import (
    AITask, BacktestJob, CodexConfiguration, CodexConversation, CodexEvent, CodexTurn,
    ExperimentCandidate, ExperimentTrial, ResearchExperiment, ResearchPlan, ResearchProject,
    ResearchStep, ResearchTopic, Strategy, StrategyRun,
)
from src.research import adoption, budgets, projects, service as research, workbench
from src.research.controller import tick
from src.research.engineering_models import EngineeringRun, ResearchOutcome, RuntimeArtifact
from src.research.schemas import AIResult, PlanDraft, TopicCreate
from src.services.backtest_job_service import _complete_candidate_verification, BacktestVerificationError
from src.services.adaptive_research_service import finalize_adaptive_round_if_ready
from src.services.research_experiment_service import ExperimentConflictError


class ResearchDualPathTests(TestCase):
    setUp = fixtures.ResearchControllerTests.setUp
    tearDown = fixtures.ResearchControllerTests.tearDown
    save = fixtures.ResearchControllerTests.save
    start = fixtures.ResearchControllerTests.start
    finish_round = fixtures.ResearchControllerTests.finish_round

    def improve(self, *, holdout=False):
        self.topic = research.create_topic(self.db, TopicCreate(project_id=self.project_id, question='Improve the entry threshold',
            research_kind='improve_strategy', baseline_strategy_id=self.strategy.id), str(uuid4()))
        self.payload = fixtures.plan_payload(self.basket.id, self.strategy.id)
        self.payload['initial_candidates'] = [{'overrides': {'signal.zscore_entry': 1.5}}]
        self.payload['search_policy']['maxTrials'] = 17
        if holdout:
            self.payload['sealed_holdout'] = {'startDate': '2025-01-02', 'endDate': '2025-06-30'}
        self.db.commit()

    def conclude(self, step):
        task = self.finish_round(step)
        research.submit_result(self.db, task.id, AIResult(version=task.version, outcome='conclude',
            analysis='The candidate merits a separate saved version.',
            evidence_refs=[f'quant://experiment/{step.experiment_id}/summary']), str(uuid4()))
        self.db.commit()
        return self.db.scalar(select(ExperimentCandidate).where(
            ExperimentCandidate.experiment_id == step.experiment_id,
            ExperimentCandidate.is_baseline.is_(False)))

    def test_entry_types_create_no_experiment_and_require_explicit_baseline(self):
        new = research.create_topic(self.db, TopicCreate(project_id=self.project_id, question='Explore a new strategy', research_kind='new_strategy'), 'new')
        self.improve()
        self.assertEqual(new['research_kind'], 'new_strategy')
        self.assertIsNone(new['baseline_strategy_id'])
        self.assertEqual(self.topic['baseline_strategy_id'], str(self.strategy.id))
        self.assertEqual(self.topic['baseline_snapshot']['params'], self.strategy.params)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ResearchExperiment)), 0)
        with self.assertRaises(ValueError):
            TopicCreate(project_id=self.project_id, question='Missing version', research_kind='improve_strategy')
        with self.assertRaises(ValueError):
            TopicCreate(project_id=self.project_id, question='Conflicting intent', research_kind='new_strategy', baseline_strategy_id=self.strategy.id)

    def test_backtest_source_uses_saved_rules_and_recorded_algorithm(self):
        saved = copy.deepcopy(self.strategy.params)
        saved['signal']['zscore_entry'] = 2.5
        run = StrategyRun(strategy_id=self.strategy.id, strategy_version=self.strategy.version,
            mode='backtest', status='completed', window_start=date(2024, 1, 2), window_end=date(2024, 12, 31),
            config_snapshot={**saved, 'run_options': {'persist_level': 'full'}},
            summary_metrics={'kernel': {'strategy_revision': 999}})
        self.db.add(run); self.db.commit()
        topic = research.create_topic(self.db, TopicCreate(project_id=self.project_id, question='Explain this historical result',
            research_kind='improve_strategy', source_type='backtest', source_id=run.id), 'from-run')
        self.assertEqual(topic['baseline_snapshot']['params'], saved)
        self.assertEqual(topic['baseline_snapshot']['algorithm_revision'], 999)
        self.assertEqual(self.strategy.params['signal']['zscore_entry'], 2.0)
        with self.assertRaises(ValueError):
            research.validate_plan(self.db, topic['id'], PlanDraft.model_validate(self.payload))
        run.summary_metrics = {}
        self.db.commit()
        unknown = research.create_topic(self.db, TopicCreate(project_id=self.project_id, question='Preserve an unknown historical algorithm',
            research_kind='improve_strategy', source_type='backtest', source_id=run.id), 'unknown-run')
        self.assertIsNone(unknown['baseline_snapshot']['algorithm_revision'])
        with self.assertRaises(ValueError):
            research.validate_plan(self.db, unknown['id'], PlanDraft.model_validate(self.payload))

    def test_baseline_uses_identical_windows_costs_and_is_not_repeated_next_round(self):
        self.improve()
        step = self.start()
        candidates = list(self.db.scalars(select(ExperimentCandidate).where(ExperimentCandidate.experiment_id == step.experiment_id)))
        self.assertEqual(len(candidates), 2)
        baseline = next(item for item in candidates if item.is_baseline)
        candidate = next(item for item in candidates if not item.is_baseline)
        self.assertEqual(baseline.params['signal'], self.strategy.params['signal'])
        comparable = lambda item: sorted((trial.sample_kind, trial.window_start, trial.window_end,
            trial.cost_scenario, trial.cost_config['slippageBps']) for trial in item.trials)
        self.assertEqual(comparable(baseline), comparable(candidate))
        self.assertEqual(len(baseline.trials), 4)
        task = self.finish_round(step)
        research.submit_result(self.db, task.id, AIResult(version=task.version, outcome='continue',
            analysis='Compare a higher threshold.', candidates=[{'overrides': {'signal.zscore_entry': 2.5}}]), 'round-two')
        self.db.commit()
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ExperimentCandidate).where(
            ExperimentCandidate.experiment_id == step.experiment_id, ExperimentCandidate.is_baseline.is_(True))), 1)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ExperimentTrial)), 12)

    def test_approved_budget_includes_baseline_holdout_and_full_verification(self):
        self.improve(holdout=True)
        validation = research.validate_plan(self.db, self.topic['id'], PlanDraft.model_validate(self.payload))
        self.assertEqual(validation['initial_trial_count'], 8)
        self.assertEqual(validation['holdout_reserved'], 4)
        self.assertEqual(validation['verification_reserved'], 1)
        self.assertEqual(validation['discovery_budget'], 12)
        too_small = copy.deepcopy(self.payload)
        too_small['search_policy']['maxTrials'] = 12
        with self.assertRaisesRegex(research.ResearchError, 'Budget'):
            research.validate_plan(self.db, self.topic['id'], PlanDraft.model_validate(too_small))
        step = self.start()
        budget = workbench.plan_budget(self.db, self.db.get(ResearchPlan, step.plan_id))
        self.assertEqual(budget['allocated'], 8)
        self.assertEqual(budget['remaining'], 4)

    def test_verification_and_adoption_are_blocked_until_research_concludes(self):
        self.improve()
        step = self.start()
        candidate = self.db.scalar(select(ExperimentCandidate).where(ExperimentCandidate.is_baseline.is_(False)))
        for operation in (lambda: adoption.verify(self.db, self.topic['id'], candidate.id, 'early-verify'),
                          lambda: adoption.adopt(self.db, self.topic['id'], candidate.id, None, 'early-adopt')):
            with self.assertRaisesRegex(research.ResearchError, 'conclusion'):
                operation()
        self.conclude(step)
        baseline = self.db.scalar(select(ExperimentCandidate).where(ExperimentCandidate.is_baseline.is_(True)))
        with self.assertRaisesRegex(research.ResearchError, 'baseline'):
            adoption.verify(self.db, self.topic['id'], baseline.id, 'baseline')
        with self.assertRaisesRegex(research.ResearchError, 'verification'):
            adoption.adopt(self.db, self.topic['id'], candidate.id, None, 'unverified')

    def test_next_round_cannot_spend_retry_attempts_or_reserved_final_stages(self):
        self.improve(holdout=True)
        step = self.start()
        task = self.finish_round(step)
        trial = self.db.scalar(select(ExperimentTrial).where(ExperimentTrial.experiment_id == step.experiment_id))
        trial.attempt = 2; self.db.commit()
        # Eight trial rows used nine attempts; only three slots remain after final-stage reserves.
        with self.assertRaisesRegex(ExperimentConflictError, 'max_trials_reached'):
            research.submit_result(self.db, task.id, AIResult(version=task.version, outcome='continue',
                analysis='Try another threshold.', candidates=[{'overrides': {'signal.zscore_entry': 2.5}}]), 'excess-round')
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ExperimentTrial)), 8)
        experiment = self.db.get(ResearchExperiment, step.experiment_id)
        finalize_adaptive_round_if_ready(self.db, experiment)
        self.assertEqual(experiment.run_manifest['termination']['reason'], 'max_trials_reached')
        self.db.commit()
        research.submit_result(self.db, task.id, AIResult(version=task.version, outcome='conclude',
            analysis='Freeze the candidate for final comparison.',
            evidence_refs=[f'quant://experiment/{step.experiment_id}/summary']), 'finish-after-retry')
        self.db.commit(); tick(self.db); self.db.commit()
        holdout = self.db.scalar(select(ResearchStep).where(ResearchStep.plan_id == step.plan_id, ResearchStep.step_type == 'holdout'))
        self.assertEqual(holdout.status, 'running', holdout.error_detail)
        budget = workbench.plan_budget(self.db, self.db.get(ResearchPlan, step.plan_id))
        self.assertEqual((budget['allocated'], budget['holdout_reserved'], budget['verification_reserved']), (13, 0, 1))

    def test_valid_baseline_does_not_make_unrankable_candidate_eligible(self):
        self.improve()
        self.payload['search_policy']['objectives'][0]['metric']='oos_sharpe'
        step=self.start();task=self.finish_round(step)
        experiment=self.db.get(ResearchExperiment,step.experiment_id)
        candidates=list(self.db.scalars(select(ExperimentCandidate).where(ExperimentCandidate.experiment_id==experiment.id)))
        baseline=next(item for item in candidates if item.is_baseline)
        candidate=next(item for item in candidates if not item.is_baseline)
        for trial in candidate.trials:
            trial.metrics={**trial.metrics,'sharpe':None,'metric_unavailable_reasons':{'sharpe':'zero_return_variance'}}
        self.db.flush();finalize_adaptive_round_if_ready(self.db,experiment)
        self.assertEqual(baseline.pareto_rank,1)
        self.assertIsNone(candidate.pareto_rank)
        self.db.commit()
        research.submit_result(self.db,task.id,AIResult(version=task.version,outcome='conclude',
            analysis='Consider this candidate.',evidence_refs=[f'quant://experiment/{experiment.id}/summary']),'unrankable')
        self.db.commit()
        self.assertEqual(step.output_manifest['conclusion']['status'],'insufficient_evidence')
        for operation in (lambda: adoption.verify(self.db,self.topic['id'],candidate.id,'unrankable-verify'),
                          lambda: adoption.adopt(self.db,self.topic['id'],candidate.id,None,'unrankable-adopt')):
            with self.assertRaises(research.ResearchError) as caught:
                operation()
            self.assertEqual(caught.exception.code,'candidate_not_rankable')
        self.assertEqual(self.db.scalar(select(func.count()).select_from(BacktestJob)),0)

    def test_trial_retry_reserves_once_and_preserves_holdout_and_verification_budget(self):
        self.improve(holdout=True)
        step = self.start()
        plan = self.db.get(ResearchPlan, step.plan_id)
        trial = self.db.scalar(select(ExperimentTrial).where(ExperimentTrial.experiment_id == step.experiment_id))
        trial.status = 'failed'; trial.attempt = 1; self.db.flush()
        budgets.require_trial_retry_budget(self.db, plan)
        trial.status = 'queued'; self.db.flush()
        queued = workbench.plan_budget(self.db, plan)
        self.assertEqual((queued['allocated'], queued['failed'], queued['remaining']), (9, 1, 3))
        trial.status = 'running'; trial.attempt = 2; self.db.flush()
        running = workbench.plan_budget(self.db, plan)
        self.assertEqual((running['allocated'], running['failed'], running['remaining']), (9, 1, 3))
        trial.status = 'completed'; self.db.flush()
        completed = workbench.plan_budget(self.db, plan)
        self.assertEqual((completed['allocated'], completed['completed'], completed['failed']), (9, 1, 1))
        trial.status = 'failed'; trial.attempt = 5; self.db.flush()
        exhausted = workbench.plan_budget(self.db, plan)
        self.assertEqual((exhausted['allocated'], exhausted['holdout_reserved'], exhausted['verification_reserved']), (12, 4, 1))
        with self.assertRaisesRegex(research.ResearchError, 'retry budget'):
            budgets.require_trial_retry_budget(self.db, plan)
        trial.attempt = 1
        plan.snapshot = {**plan.snapshot, 'execution_started_at': (datetime.now(UTC) - timedelta(days=2)).isoformat()}
        self.db.flush()
        with self.assertRaisesRegex(research.ResearchError, 'duration'):
            budgets.require_trial_retry_budget(self.db, plan)

    def test_full_verification_and_adoption_are_idempotent_and_preserve_original(self):
        self.improve()
        step = self.start()
        candidate = self.conclude(step)
        original = copy.deepcopy(self.strategy.params)
        first = adoption.verify(self.db, self.topic['id'], candidate.id, 'verify'); self.db.commit()
        again = adoption.verify(self.db, self.topic['id'], candidate.id, 'verify-again'); self.db.commit()
        self.assertEqual(first['verification_run_id'], again['verification_run_id'])
        self.assertEqual(self.db.scalar(select(func.count()).select_from(BacktestJob)), 1)
        job = self.db.scalar(select(BacktestJob))
        self.assertEqual(job.payload['persist_level'], 'full')
        self.assertEqual(job.payload['expected_algorithm_revision'], self.strategy.algorithm_revision)
        run = self.db.get(StrategyRun, UUID(first['verification_run_id']))
        run.summary_metrics = dict(job.payload['expected_metrics']); run.status = 'completed'
        _complete_candidate_verification(self.db, payload=job.payload, run=run); self.db.commit()
        adopted = adoption.adopt(self.db, self.topic['id'], candidate.id, None, 'adopt'); self.db.commit()
        replay = adoption.adopt(self.db, self.topic['id'], candidate.id, None, 'adopt-again'); self.db.commit()
        self.assertEqual(adopted['strategy_id'], replay['strategy_id'])
        saved = self.db.get(Strategy, UUID(adopted['strategy_id']))
        self.assertEqual(saved.parent_strategy_id, self.strategy.id)
        self.assertEqual(saved.strategy_key, self.strategy.strategy_key)
        self.assertEqual(saved.version, 2)
        self.assertEqual(saved.status, 'draft')
        self.assertFalse(saved.is_current)
        self.assertEqual(self.strategy.params, original)
        self.assertEqual(saved.params['signal']['zscore_entry'], 1.5)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ResearchOutcome)), 1)
        from src.research.budgets import counts_by_plan
        self.assertEqual(counts_by_plan(self.db, [step.plan_id])[1][step.plan_id], 1)

    def test_metric_mismatch_does_not_make_a_candidate_adoptable(self):
        self.improve()
        step = self.start()
        candidate = self.conclude(step)
        state = adoption.verify(self.db, self.topic['id'], candidate.id, 'verify'); self.db.commit()
        job = self.db.scalar(select(BacktestJob))
        run = self.db.get(StrategyRun, UUID(state['verification_run_id']))
        run.summary_metrics = {**job.payload['expected_metrics'], 'total_return': 100.0}
        with self.assertRaises(BacktestVerificationError):
            _complete_candidate_verification(self.db, payload=job.payload, run=run)
        with self.assertRaisesRegex(research.ResearchError, 'verification'):
            adoption.adopt(self.db, self.topic['id'], candidate.id, None, 'bad-adopt')
        self.assertIsNone(candidate.promoted_strategy_id)

    def test_integration_requires_formal_strategy_type_even_with_exact_native_build(self):
        import quant_kernel
        step = self.start()
        candidate = self.conclude(step)
        run = EngineeringRun(topic_id=self.topic['id'], revision=1, spec={}, status='completed')
        self.db.add(run); self.db.flush()
        catalog = {'strategy_type': 'new_candidate_not_registered', 'algorithm_revision': 1}
        artifact = RuntimeArtifact(engineering_run_id=run.id, topic_id=self.topic['id'],
            strategy_type=catalog['strategy_type'], algorithm_revision=1, source_commit=quant_kernel.BUILD_ID,
            artifact_sha256='a' * 64, storage_path='/unused/accepted.whl',
            manifest={'catalog_entry': catalog}, expires_at=datetime.now(UTC) + timedelta(days=1))
        self.db.add(artifact); self.db.flush()
        outcome = ResearchOutcome(topic_id=self.topic['id'], candidate_id=str(candidate.id),
            runtime_artifact_id=artifact.id, status='pending_integration', rules=candidate.params)
        self.db.add(outcome); self.db.commit()
        with patch.object(research, 'catalog_entry', return_value=catalog), patch.object(adoption, 'save_version') as save:
            with self.assertRaises(research.ResearchError) as caught:
                adoption.integrate(self.db, self.topic['id'], outcome.id, None, 'integrate-contract-missing')
            self.assertEqual(caught.exception.code, 'algorithm_contract_not_integrated')
            save.assert_not_called()
        self.assertEqual(outcome.status, 'pending_integration')
        self.assertIsNone(outcome.strategy_id)

    def test_project_order_follows_chat_events_and_reads_or_leases_do_not_bump_activity(self):
        base = datetime.now(UTC) - timedelta(days=5)
        older = ResearchProject(name='Old project', goal='Study', created_at=base, updated_at=base)
        newer = ResearchProject(name='New project', goal='Study', created_at=base + timedelta(days=1), updated_at=base + timedelta(days=1))
        self.db.add_all([older, newer]); self.db.flush()
        conversation = CodexConversation(id=older.id, project_id=older.id)
        self.db.add(conversation); self.db.flush()
        config = CodexConfiguration(conversation_id=conversation.id, revision=1, model='test', effort='low', max_auto_turns=1)
        self.db.add(config); self.db.flush()
        turn = CodexTurn(conversation_id=conversation.id, config_id=config.id, generation=1, user_text='Discuss evidence',
            status='completed', created_at=base + timedelta(days=2))
        self.db.add(turn); self.db.commit()
        first = projects.list_projects(self.db, q='project')
        self.assertEqual([item['id'] for item in first['items']], [older.id, newer.id])
        before = first['items'][0]['last_activity_at']
        projects.detail(self.db, older.id)
        turn.lease_until = datetime.now(UTC) + timedelta(hours=1); self.db.commit()
        self.assertEqual(projects.list_projects(self.db, q='project')['items'][0]['last_activity_at'], before)
        event = CodexEvent(conversation_id=conversation.id, turn_id=turn.id, kind='completed', payload={}, created_at=base + timedelta(days=3))
        self.db.add(event); self.db.commit()
        self.assertGreater(projects.list_projects(self.db, q='project')['items'][0]['last_activity_at'], before)


if __name__ == '__main__':
    import unittest
    unittest.main()
