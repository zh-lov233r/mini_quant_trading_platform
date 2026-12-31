from unittest import TestCase
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select

from backend.tests import test_research_controller as controller_tests
from src.models.tables import AITask, ExperimentCandidate, ExperimentTrial, ResearchExperiment, ResearchPlan, ResearchStep, ResearchTopic
from src.research import service as research
from src.research.controller import tick
from src.research.schemas import AIResult, PlanDraft, TopicCreate
from src.services.adaptive_research_service import finalize_adaptive_round_if_ready


class FixedSelectionTests(TestCase):
    save = controller_tests.ResearchControllerTests.save
    start = controller_tests.ResearchControllerTests.start
    tearDown = controller_tests.ResearchControllerTests.tearDown

    def setUp(self):
        controller_tests.ResearchControllerTests.setUp(self)
        self.topic = research.create_topic(self.db, TopicCreate(project_id=self.project_id,
            research_kind='improve_strategy', question='Fixed cost-robustness comparison',
            baseline_strategy_id=self.strategy.id), 'fixed-topic')
        self.payload.update(selection_policy={'kind': 'oos_cost_robustness'},
            initial_candidates=[{'overrides': {'signal.zscore_entry': 1.5}},
                                {'overrides': {'signal.zscore_entry': 2.5}}])
        self.payload['search_policy'].update(maxRounds=1, maxTrials=25)
        self.db.commit()

    def finish(self, step, *, positive=True, missing=False, tie=False, archive=False):
        experiment = self.db.get(ResearchExperiment, step.experiment_id)
        candidates = {row.id: row for row in self.db.scalars(select(ExperimentCandidate)
            .where(ExperimentCandidate.experiment_id == experiment.id))}
        for trial in self.db.scalars(select(ExperimentTrial).where(ExperimentTrial.experiment_id == experiment.id)):
            candidate = candidates[trial.candidate_id]
            strict = candidate.params['signal']['zscore_entry'] == 2.5
            trial.status = 'completed'
            trial.metrics = dict(total_return=.1, sharpe=1.2, max_drawdown=.1 if candidate.is_baseline else .09,
                excess_return=.01 if candidate.is_baseline else (.02 if strict or tie else .03) if positive else 0)
            if archive:
                from src.models.tables import ParameterExploration
                trial.metrics["exploration"] = {"key": trial.id.hex}
                self.db.add(ParameterExploration(key=trial.id.hex, trial_id=trial.id))
            if missing and not candidate.is_baseline and trial.cost_scenario == 'stress':
                trial.metrics = {key: value for key, value in trial.metrics.items() if key != 'excess_return'}
        self.db.flush()
        finalize_adaptive_round_if_ready(self.db, experiment)
        self.db.commit()
        tick(self.db)
        self.db.commit()
        return self.db.get(ResearchStep, step.id)

    def test_exact_baseline_and_fixed_round_are_required(self):
        self.payload['search_policy']['maxRounds'] = 2
        with self.assertRaisesRegex(ValueError, 'maxRounds=1'):
            PlanDraft.model_validate(self.payload)
        self.payload['search_policy']['maxRounds'] = 1
        topic = research.create_topic(self.db, TopicCreate(project_id=self.project_id,
            research_kind='new_strategy', question='Missing baseline'), 'new-topic')
        with self.assertRaisesRegex(research.ResearchError, 'exact baseline'):
            research.validate_plan(self.db, topic['id'], PlanDraft.model_validate(self.payload))

    def test_no_holdout_gets_one_final_review_and_cannot_continue(self):
        step = self.finish(self.start())
        selected = step.output_manifest['selection']
        self.assertEqual(selected['status'], 'qualified')
        candidate = self.db.get(ExperimentCandidate, UUID(selected['selected_candidate_id']))
        self.assertEqual(candidate.params['signal']['zscore_entry'], 1.5)
        self.assertFalse(candidate.is_baseline)
        self.assertEqual(len(selected['candidates']), 2)
        for _ in range(3):
            tick(self.db)
        self.db.commit()
        task = self.db.scalar(select(AITask).where(AITask.step_id == step.id))
        self.assertEqual(task.task_type, 'final_review')
        self.assertEqual(self.db.scalar(select(func.count()).select_from(AITask)
            .where(AITask.step_id == step.id)), 1)
        with self.assertRaisesRegex(research.ResearchError, 'fixed matrix'):
            research.submit_result(self.db, task.id, AIResult(version=task.version, outcome='continue',
                analysis='No additional candidates', candidates=[{'overrides': {'signal.zscore_entry': 1.5}}]), 'fixed-continue')
        self.db.rollback()
        research.submit_result(self.db, task.id, AIResult(version=task.version, outcome='conclude',
            analysis='Review the saved fixed selection.',
            evidence_refs=[f'quant://experiment/{step.experiment_id}/summary']), 'fixed-conclude')
        self.db.commit()
        self.assertEqual(self.db.get(ResearchTopic, self.topic['id']).status, 'completed')

    def test_success_advances_frozen_winner_without_intermediate_ai(self):
        self.payload['sealed_holdout'] = {'startDate': '2025-01-02', 'endDate': '2025-06-30'}
        step = self.finish(self.start())
        self.assertEqual(self.db.scalar(select(func.count()).select_from(AITask)
            .where(AITask.topic_id == self.topic['id'], AITask.task_type != 'plan')), 0)
        holdout = self.db.scalar(select(ResearchStep).where(ResearchStep.plan_id == step.plan_id,
            ResearchStep.step_type == 'holdout'))
        self.assertEqual(holdout.status, 'ready')
        tick(self.db)
        self.db.commit()
        self.assertEqual(holdout.status, 'running')
        self.assertEqual(holdout.output_manifest['champion_hash'], step.output_manifest['selection']['selected_params_hash'])
        self.finish(holdout)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(AITask)
            .where(AITask.topic_id == self.topic['id'], AITask.task_type != 'plan')), 1)

    def test_fixed_screening_is_synchronized_only_for_evaluated_samples(self):
        from src.services.exploration_catalog import visible_rows
        self.finish(self.start(), positive=False, archive=True)
        rows = list(visible_rows(self.db))
        self.assertEqual({r["decision"] for r in rows}, {"baseline", "pending", "reject"})
        for row in rows:
            if row["decision"] == "reject":
                self.assertEqual(row["conditions"]["sample"], "out_of_sample")
                self.assertIn("excess_return", row["reason"])
                self.assertEqual(row["screening"]["source"], "fixed")

    def test_zero_excess_cancels_holdout_and_records_each_failed_check(self):
        self.payload['sealed_holdout'] = {'startDate': '2025-01-02', 'endDate': '2025-06-30'}
        step = self.finish(self.start(), positive=False)
        decision = step.output_manifest['selection']
        self.assertEqual(decision['status'], 'not_qualified')
        self.assertIsNone(decision['selected_candidate_id'])
        self.assertFalse(decision['candidates'][0]['checks'][0]['passed'])
        holdout = self.db.scalar(select(ResearchStep).where(ResearchStep.plan_id == step.plan_id,
            ResearchStep.step_type == 'holdout'))
        self.assertEqual(holdout.status, 'cancelled')
        self.assertIsNone(holdout.output_manifest.get('opened_at'))
        self.assertEqual(holdout.output_manifest['not_opened_reason'], 'not_qualified')
        self.assertEqual(self.db.scalar(select(func.count()).select_from(AITask)
            .where(AITask.topic_id == self.topic['id'], AITask.task_type != 'plan')), 1)

    def test_missing_metric_is_insufficient_and_hash_breaks_equal_scores(self):
        step = self.finish(self.start(), missing=True)
        self.assertEqual(step.output_manifest['selection']['status'], 'insufficient_evidence')
        from src.research.selection import select_candidate
        for trial in self.db.scalars(select(ExperimentTrial).where(ExperimentTrial.experiment_id == step.experiment_id)):
            trial.metrics = {**trial.metrics, 'excess_return': .02, 'max_drawdown': .1}
        self.db.flush()
        selected = select_candidate(self.db, self.db.get(ResearchPlan, step.plan_id), step)
        hashes = [item['params_hash'] for item in selected['candidates']]
        self.assertEqual(selected['selected_params_hash'], min(hashes))
        self.assertTrue(all(item['checks'][2]['passed'] for item in selected['candidates']))

    def test_changed_frozen_candidate_stops_before_opening_holdout(self):
        self.payload['sealed_holdout'] = {'startDate': '2025-01-02', 'endDate': '2025-06-30'}
        step = self.finish(self.start())
        candidate = self.db.get(ExperimentCandidate, UUID(step.output_manifest['selection']['selected_candidate_id']))
        candidate.params = {**candidate.params, 'signal': {**candidate.params['signal'], 'zscore_entry': 9}}
        self.db.commit()
        tick(self.db)
        self.db.commit()
        holdout = self.db.scalar(select(ResearchStep).where(ResearchStep.plan_id == step.plan_id,
            ResearchStep.step_type == 'holdout'))
        self.assertEqual((holdout.status, holdout.error_code), ('blocked', 'selection_changed'))
        self.assertIsNone(holdout.output_manifest.get('opened_at'))

    def test_changed_overrides_cannot_execute_a_different_holdout_candidate(self):
        self.payload['sealed_holdout'] = {'startDate': '2025-01-02', 'endDate': '2025-06-30'}
        step = self.finish(self.start())
        candidate = self.db.get(ExperimentCandidate, UUID(step.output_manifest['selection']['selected_candidate_id']))
        candidate.parameter_overrides = {'signal.zscore_entry': 2.5}
        self.db.commit()
        tick(self.db)
        self.db.commit()
        holdout = self.db.scalar(select(ResearchStep).where(ResearchStep.plan_id == step.plan_id,
            ResearchStep.step_type == 'holdout'))
        self.assertEqual((holdout.status, holdout.error_code), ('blocked', 'selection_changed'))
        self.assertIsNone(holdout.experiment_id)
        self.assertIsNone(holdout.output_manifest.get('opened_at'))

    def test_metrics_with_another_parameter_identity_block_selection(self):
        step = self.finish(self.start())
        from src.research.selection import select_candidate
        trial = self.db.scalar(select(ExperimentTrial).where(ExperimentTrial.experiment_id == step.experiment_id,
            ExperimentTrial.sample_kind == 'out_of_sample', ExperimentTrial.cost_scenario == 'stress'))
        trial.params_hash = 'another-parameter-set'
        self.db.flush()
        with self.assertRaisesRegex(research.ResearchError, 'different parameter identity'):
            select_candidate(self.db, self.db.get(ResearchPlan, step.plan_id), step)

    def test_drawdown_failure_and_invalid_metrics_are_recorded(self):
        step = self.finish(self.start())
        from src.research.selection import select_candidate
        for trial in self.db.scalars(select(ExperimentTrial).where(ExperimentTrial.experiment_id == step.experiment_id)):
            candidate = self.db.get(ExperimentCandidate, trial.candidate_id)
            if not candidate.is_baseline:
                trial.metrics = {**trial.metrics, 'max_drawdown': .11}
        self.db.flush()
        selected = select_candidate(self.db, self.db.get(ResearchPlan, step.plan_id), step)
        self.assertEqual(selected['status'], 'not_qualified')
        self.assertFalse(selected['candidates'][0]['checks'][2]['passed'])
        for trial in self.db.scalars(select(ExperimentTrial).where(ExperimentTrial.experiment_id == step.experiment_id)):
            trial.metrics = {**trial.metrics, 'excess_return': True, 'max_drawdown': -1}
        self.db.flush()
        selected = select_candidate(self.db, self.db.get(ResearchPlan, step.plan_id), step)
        self.assertEqual(selected['status'], 'insufficient_evidence')
        self.assertIsNone(selected['candidates'][0]['checks'][0]['value'])

    def test_technical_failure_stops_without_an_automatic_review(self):
        step = self.start()
        experiment = self.db.get(ResearchExperiment, step.experiment_id)
        experiment.status = 'failed'
        experiment.run_manifest = {**experiment.run_manifest, 'technical_failure': {
            'error_code': 'market_data_invalid', 'message': 'The frozen input changed'}}
        self.db.commit()
        tick(self.db)
        self.db.commit()
        self.assertEqual(self.db.get(ResearchTopic, self.topic['id']).status, 'waiting_user')
        self.assertEqual(self.db.scalar(select(func.count()).select_from(AITask)
            .where(AITask.topic_id == self.topic['id'], AITask.task_type != 'plan')), 0)

    def test_selection_projection_masks_newly_sealed_evidence(self):
        step = self.finish(self.start())
        from src.research.schemas import WorkspaceStepOut
        from src.research.workspace import step_preview
        visible = step_preview(self.db, step)
        WorkspaceStepOut.model_validate(visible)
        self.assertEqual(visible['selection']['status'], 'qualified')
        other = research.create_topic(self.db, TopicCreate(project_id=self.project_id,
            research_kind='new_strategy', question='New seal'), 'new-seal-topic')
        self.db.add(ResearchPlan(topic_id=other['id'], revision=1, approved_at=datetime.now(UTC),
            spec={'sealed_holdout': self.payload['out_of_sample']}, snapshot={}))
        self.db.commit()
        with self.assertRaisesRegex(research.ResearchError, 'sealed evidence'):
            research.experiment_summary(self.db, step.experiment_id)
        hidden = step_preview(self.db, step)
        WorkspaceStepOut.model_validate(hidden)
        self.assertIsNone(hidden['selection'])
        self.assertEqual(hidden['selection_unavailable_reason'], 'sealed_holdout')
