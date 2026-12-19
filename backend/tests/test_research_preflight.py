"""Approval/start gates and accounting use the same reviewed data contract."""
import copy
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from sqlalchemy import select
from backend.tests.test_research_controller import ResearchControllerTests
from src.models.tables import ResearchPlan, ResearchStep, ResearchTopic, ResearchExperiment, ExperimentTrial
from src.research import service
from src.research.controller import tick
from src.research.budgets import cumulative_budget
from src.research.schemas import PlanDraft
from src.research.artifact_dataset import prepared_for_experiment


class ResearchPreflightGateTests(TestCase):
    setUp = ResearchControllerTests.setUp
    tearDown = ResearchControllerTests.tearDown
    save = ResearchControllerTests.save
    start = ResearchControllerTests.start

    def test_blocked_plan_can_be_saved_but_cannot_be_approved(self):
        self.preflight.return_value = {**self.preflight.return_value, 'status': 'blocked',
            'checks': [{'code': 'corporate_actions', 'status': 'blocked', 'message': 'Review conflicting event sources', 'details': {}}]}
        identity = self.save()
        with self.assertRaisesRegex(service.ResearchError, 'Review conflicting'):
            service.approve_plan(self.db, self.topic['id'], identity, 'approve')
        self.db.rollback()
        self.assertIsNone(self.db.get(ResearchPlan, identity).approved_at)
        self.assertIsNone(self.db.scalar(select(ResearchStep)))

    def test_data_revision_after_approval_blocks_start_without_trial_allocation(self):
        identity = self.save()
        service.approve_plan(self.db, self.topic['id'], identity, 'approve'); self.db.commit()
        self.preflight.return_value = {**self.preflight.return_value, 'scope_fingerprint': 'revised-vendor-inputs'}
        tick(self.db); self.db.commit()
        step = self.db.scalar(select(ResearchStep))
        self.assertEqual((step.status, step.error_code), ('blocked', 'research_inputs_changed'))
        self.assertEqual(self.db.get(ResearchTopic, self.topic['id']).status, 'waiting_user')
        self.assertIsNone(self.db.scalar(select(ExperimentTrial)))

    def test_cumulative_counts_keep_previous_plan_attempts(self):
        step = self.start()
        trials = list(self.db.scalars(select(ExperimentTrial)))
        trials[0].status = 'failed'; trials[0].attempt = 2
        for trial in trials[1:]: trial.status = 'cancelled'
        self.db.commit()
        service.cancel(self.db, self.topic['id'], 'step', step.id, 'cancel'); self.db.commit()
        topic = self.db.get(ResearchTopic, self.topic['id']); topic.status = 'waiting_user'; self.db.commit()
        service.save_plan(self.db, topic.id, PlanDraft.model_validate(copy.deepcopy(self.payload)), 'new-plan'); self.db.commit()
        self.assertEqual(cumulative_budget(self.db, topic.id), dict(allocated=5, completed=0, failed=2, cancelled=3, plan_count=2))

    def test_worker_rechecks_approved_scope_before_first_frozen_file(self):
        step = self.start()
        experiment = self.db.get(ResearchExperiment, step.experiment_id)
        self.assertEqual(experiment.run_manifest['approved_input_fingerprint'], 'synthetic-state-machine-inputs')
        self.preflight.return_value = {**self.preflight.return_value, 'scope_fingerprint': 'changed-after-dispatch'}
        with TemporaryDirectory() as directory, patch('src.research.artifact_dataset.storage_root', return_value=Path(directory)), \
                patch('src.research.artifact_dataset.MarketDatasetPipeline') as pipeline:
            with self.assertRaisesRegex(service.ResearchError, 'changed before freezing'):
                prepared_for_experiment(self.db, experiment)
            pipeline.assert_not_called()
            self.assertFalse((Path(directory) / 'datasets' / str(experiment.id)).exists())

    def test_forward_scope_starts_approved_adaptive_but_blocks_comparison_before_allocation(self):
        from src.services.market_data_maintenance_service import load_market_data_maintenance_state, MarketDataMaintenanceError
        from src.services.adaptive_research_service import create_category_study
        from src.schemas.research import AdaptiveExperimentSpec
        state = load_market_data_maintenance_state(self.db)
        state.validation_scope = 'forward_only'
        self.db.commit()
        step = self.start()
        self.assertEqual(step.status, 'running')
        experiment = self.db.get(ResearchExperiment, step.experiment_id)
        plan = self.db.get(ResearchPlan, step.plan_id)
        with self.assertRaisesRegex(MarketDataMaintenanceError, 'full validation'):
            create_category_study(self.db, research_topic_id=self.topic['id'],
                spec=AdaptiveExperimentSpec.model_validate(experiment.spec), idempotency_key='comparison-test',
                study_kind='strategy_comparison', frozen=plan.snapshot, commit=False)
        self.assertEqual(len(list(self.db.scalars(select(ResearchExperiment)))), 1)
