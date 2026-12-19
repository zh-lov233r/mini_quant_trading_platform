from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from backend.tests.research_fixtures import create_project
from src.models.tables import (AITask, BacktestJob, Base, ExperimentTrial, ResearchExperiment,
    ResearchPlan, ResearchStep, ResearchTopic, Strategy, StrategyRun)
from src.research.budgets import plan_budget
from src.research.controller import tick
from src.services import backtest_job_service as jobs, research_experiment_service as experiments
from src.services.backtest_benchmark_service import BenchmarkDataError


def research_fixture(db, strategy):
    topic = ResearchTopic(project_id=create_project(db), research_kind="new_strategy", title="Failure stop",
        question="Synthetic failure boundary", status="running")
    db.add(topic); db.flush()
    plan = ResearchPlan(topic_id=topic.id, revision=1, approved_at=datetime.now(UTC),
        spec={"search_policy": {"maxTrials": 15}}, snapshot={"holdout_reserved": 2, "verification_reserved": 1})
    db.add(plan); db.flush(); topic.current_plan_id = plan.id
    experiment = ResearchExperiment(research_topic_id=topic.id, idempotency_key=str(uuid4()), status="running")
    db.add(experiment); db.flush()
    step = ResearchStep(topic_id=topic.id, plan_id=plan.id, sequence=1, step_type="discovery",
        executor_type="backtest", status="running", experiment_id=experiment.id)
    holdout = ResearchStep(topic_id=topic.id, plan_id=plan.id, sequence=2, step_type="holdout",
        executor_type="backtest", status="pending")
    db.add_all([step, holdout])
    for index in range(12):
        trial = ExperimentTrial(experiment_id=experiment.id, trial_key=str(index), ordinal=index + 1,
            params_hash=str(index), sample_kind="out_of_sample", cost_scenario="base",
            window_start=date(2025, 1, 1), window_end=date(2025, 1, 3),
            status="running" if index < 4 else "queued", attempt=1 if index < 4 else 0)
        db.add(trial); db.flush()
        if index < 4:
            run = StrategyRun(strategy_id=strategy.id, strategy_version=1, mode="backtest", status="queued",
                window_start=trial.window_start, window_end=trial.window_end)
            db.add(run); db.flush(); trial.backtest_run_id = run.id
            jobs.enqueue_backtest_job(db, run=run, source="research", experiment_trial_id=trial.id,
                max_attempts=1, payload={"strategy_id": str(strategy.id), "start_date": "2025-01-01", "end_date": "2025-01-03"})
    db.commit()
    return SimpleNamespace(topic=topic, plan=plan, experiment=experiment, step=step, holdout=holdout)


class ResearchFailureStopTests(TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine, autoflush=False, expire_on_commit=False)
        strategy = Strategy(strategy_key="failure-test", name="Failure test", strategy_type="trend", version=1, params={}, status="draft")
        self.db.add(strategy); self.db.commit()
        self.scope = research_fixture(self.db, strategy)

    def tearDown(self):
        self.db.close(); self.engine.dispose()

    def test_two_claimed_workers_stop_siblings_on_first_failure_and_preserve_budget(self):
        first = jobs.claim_next_backtest_job(self.db, worker_id="one")
        second = jobs.claim_next_backtest_job(self.db, worker_id="two")
        self.assertNotEqual(first.id, second.id)
        before = plan_budget(self.db, self.scope.plan)
        with patch.object(jobs, "SessionLocal", side_effect=lambda: Session(self.engine, autoflush=False, expire_on_commit=False)), \
                patch.object(jobs, "Thread"), patch.object(jobs, "log"), \
                patch.object(jobs, "run_backtest", side_effect=BenchmarkDataError("benchmark_data_incomplete", "Missing SPY session")) as native:
            jobs.execute_backtest_job(first.id, worker_id="one")
            jobs.execute_backtest_job(second.id, worker_id="two")
            self.assertEqual(native.call_count, 1)
        self.db.expire_all()
        self.assertIsNone(jobs.claim_next_backtest_job(self.db, worker_id="three"))
        self.assertIsNone(experiments._claim_trial(self.db))
        self.assertEqual(jobs.eligible_queued_job_count(self.db), 0)
        state = self.db.get(ResearchExperiment, self.scope.experiment.id)
        self.assertEqual(state.status, "failed")
        self.assertEqual(state.progress, {"total": 12, "queued": 0, "running": 0, "completed": 0, "failed": 1, "cancelled": 11})
        self.assertEqual(state.run_manifest["technical_failure"]["error_code"], "benchmark_data_incomplete")
        self.assertEqual(self.db.get(ResearchStep, self.scope.step.id).status, "blocked")
        self.assertEqual(self.db.get(ResearchTopic, self.scope.topic.id).status, "waiting_user")
        from src.research.backtests import status
        visible = status(self.db, str(first.id))
        self.assertEqual((visible["error_code"], visible["failure_stage"], visible["retryable"]),
            ("benchmark_data_incomplete", "preparing", False))
        after = plan_budget(self.db, self.scope.plan)
        for key in ("allocated", "holdout_reserved", "verification_reserved", "remaining"):
            self.assertEqual(after[key], before[key], key)
        # Even an inconsistent/stale topic status cannot open holdout or request analysis.
        self.db.get(ResearchTopic, self.scope.topic.id).status = "running"
        self.db.commit(); tick(self.db); self.db.commit()
        self.assertEqual(self.db.scalar(select(func.count()).select_from(AITask)), 0)
        self.assertEqual(self.db.get(ResearchStep, self.scope.holdout.id).status, "pending")

    def test_artifact_or_preparation_exception_stops_the_same_experiment(self):
        trial = self.db.scalar(select(ExperimentTrial).where(ExperimentTrial.experiment_id == self.scope.experiment.id,
            ExperimentTrial.backtest_run_id.is_(None)).order_by(ExperimentTrial.ordinal))
        trial.status = "running"; trial.attempt = 1; self.db.commit()
        with patch.object(experiments, "SessionLocal", side_effect=lambda: Session(self.engine, autoflush=False, expire_on_commit=False)), \
                patch.object(experiments, "_claim_trial", side_effect=lambda db: db.get(ExperimentTrial, trial.id)), \
                patch("src.research.backtests.enqueue_trial", side_effect=BenchmarkDataError("benchmark_not_frozen", "Snapshot missing benchmark")), \
                patch.object(experiments, "log"):
            self.assertTrue(experiments.process_next_trial())
        self.db.expire_all()
        self.assertEqual(self.db.get(ExperimentTrial, trial.id).status, "failed")
        self.assertEqual(self.db.get(ResearchStep, self.scope.step.id).error_code, "benchmark_not_frozen")
        self.assertEqual(self.db.get(ResearchTopic, self.scope.topic.id).status, "waiting_user")

    def test_research_lease_failure_stops_siblings_without_automatic_retry(self):
        first = jobs.claim_next_backtest_job(self.db, worker_id="lost")
        first.max_attempts = 3
        first.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
        self.db.commit()
        self.assertEqual(jobs.recover_expired_jobs(self.db), 1)
        self.db.expire_all()
        self.assertEqual((first.status, first.attempt), ("failed", 1))
        failure = self.db.get(ResearchExperiment, self.scope.experiment.id).run_manifest["technical_failure"]
        self.assertEqual(failure["error_code"], "worker_lease_expired")
        self.assertIsNone(jobs.claim_next_backtest_job(self.db, worker_id="replacement"))

    def test_isolated_runtime_failure_preserves_its_error_and_stops_siblings(self):
        from src.research.service import ResearchError
        trial = self.db.scalar(select(ExperimentTrial).where(ExperimentTrial.experiment_id == self.scope.experiment.id,
            ExperimentTrial.backtest_run_id.is_(None)).order_by(ExperimentTrial.ordinal))
        self.scope.experiment.run_manifest = {"runtimeArtifactId": "artifact"}
        trial.status = "running"; trial.attempt = 1; self.db.commit()
        with patch.object(experiments, "SessionLocal", side_effect=lambda: Session(self.engine, autoflush=False, expire_on_commit=False)), \
                patch.object(experiments, "_claim_trial", side_effect=lambda db: db.get(ExperimentTrial, trial.id)), \
                patch("src.research.artifact_trial.process_trial", side_effect=ResearchError("dataset_integrity_failed", "Snapshot changed")), \
                patch.object(experiments, "log"):
            self.assertTrue(experiments.process_next_trial())
        self.db.expire_all()
        self.assertEqual(self.db.get(ResearchStep, self.scope.step.id).error_code, "dataset_integrity_failed")
        self.assertEqual(self.db.get(ResearchTopic, self.scope.topic.id).status, "waiting_user")

    def test_progress_preserves_failed_preparation_stage_and_does_not_invent_completion(self):
        progress = jobs.normalize_backtest_progress({"phase": "preparing", "preparing_stage": "warmup", "percent": 80},
            status="running", attempt=1, max_attempts=1)
        self.assertEqual((progress["phase"], progress["preparing_stage"], progress["percent"]), ("preparing", "warmup", 0.))
        failed = jobs.normalize_backtest_progress(progress, status="failed", attempt=1, max_attempts=1)
        self.assertEqual((failed["phase"], failed["preparing_stage"], failed["percent"]), ("failed", "warmup", 0.))
