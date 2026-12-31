from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from src.api.backtests import CatalogPage, get_backtest_tasks, retry_backtest
from src.services.backtest_catalog import list_catalog
from src.api.research import cancel_research_trial, get_research_worker_status
from src.models.tables import (
    BacktestJob,
    Base,
    ExperimentCandidate,
    ExperimentRound,
    ExperimentTrial,
    ResearchExperiment,
    Strategy,
    StrategyRun,
)
from src.services.backtest_job_service import request_backtest_cancel
from src.services.research_experiment_service import _finish_cancelled_claim


class BacktestTaskApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.strategy = Strategy(
            strategy_key="task-center",
            name="Task Center Strategy",
            strategy_type="trend",
            params={},
            status="active",
            version=1,
        )
        self.db.add(self.strategy)
        self.db.commit()

    def tearDown(self) -> None:
        self.db.close()
        self.engine.dispose()

    def make_run(self, *, status: str, requested_at: datetime | None = None) -> StrategyRun:
        run = StrategyRun(
            strategy_id=self.strategy.id,
            strategy_version=1,
            mode="backtest",
            status=status,
            requested_at=requested_at or datetime.now(UTC),
            window_start=date(2025, 1, 1),
            window_end=date(2025, 1, 31),
            initial_cash=100_000,
            config_snapshot={},
            summary_metrics={},
        )
        self.db.add(run)
        self.db.flush()
        return run

    def make_experiment(self, *, name: str = "Research Study") -> ResearchExperiment:
        experiment = ResearchExperiment(
            research_topic_id=f"workflow-{uuid4()}",
            idempotency_key=str(uuid4()),
            status="running",
            spec={"name": name, "strategyId": str(self.strategy.id)},
            run_manifest={},
            progress={},
            report={},
        )
        self.db.add(experiment)
        self.db.flush()
        return experiment

    def make_trial(self, experiment: ResearchExperiment, *, ordinal: int, status: str = "queued", run: StrategyRun | None = None) -> ExperimentTrial:
        trial = ExperimentTrial(
            experiment_id=experiment.id,
            backtest_run_id=run.id if run is not None else None,
            trial_key=f"trial-{ordinal}",
            ordinal=ordinal,
            status=status,
            sample_kind="out_of_sample",
            cost_scenario="base",
            params={},
            params_hash=f"{ordinal:064x}",
            window_start=date(2025, 1, 1),
            window_end=date(2025, 1, 31),
            cost_config={},
            metrics={},
        )
        self.db.add(trial)
        self.db.flush()
        return trial

    def test_catalog_evidence_without_run_retains_saved_metrics(self):
        experiment = self.make_experiment()
        trial = self.make_trial(experiment, ordinal=1, status="completed")
        trial.metrics = {"total_return": 0.12, "max_drawdown": 0.02}
        self.db.commit()
        row, = CatalogPage.model_validate(list_catalog(self.db, experiment_id=experiment.id)).items
        self.assertIsNone(row.run_id)
        self.assertEqual((row.total_return, row.max_drawdown, row.sharpe), (0.12, 0.02, None))

    def test_catalog_groups_before_paging_and_sorts_across_pages(self):
        experiment = self.make_experiment()
        for i in range(1, 53):
            run = self.make_run(status="completed")
            run.summary_metrics = {"total_return": i / 100, "max_drawdown": 0.05}
            self.make_trial(experiment, ordinal=i, run=run, status="completed")
        self.make_trial(experiment, ordinal=53, status="cancelled")
        manual = self.make_run(status="completed")
        other = self.make_experiment()
        self.make_trial(other, ordinal=1, status="queued")
        self.db.commit()
        groups = CatalogPage.model_validate(list_catalog(self.db))
        self.assertEqual(groups.total, 3)
        self.assertEqual([r.run_id for r in groups.items if r.source == "manual"], [manual.id])
        group = next(r for r in groups.items if r.experiment_id == experiment.id)
        self.assertEqual((group.count, group.completed), (53, 52))
        self.assertIsNone(group.status)
        self.assertEqual(next(r.status for r in groups.items if r.experiment_id == other.id), "running")
        page = list_catalog(self.db, experiment_id=experiment.id, sort="total_return", descending=True, limit=5)
        self.assertEqual([r["ordinal"] for r in page["items"]], [52, 51, 50, 49, 48])
        self.assertIsNone(page["items"][0]["sharpe"])
        with patch("src.services.backtest_catalog.sealed_windows", return_value=[(date(2025,1,1),date(2025,1,31))]):
            self.assertEqual(list_catalog(self.db)["total"], 0)
            self.assertEqual(list_catalog(self.db, experiment_id=experiment.id)["total"], 0)

    def test_comparison_ranks_by_scenario_and_tracks_the_whole_experiment(self):
        experiment = self.make_experiment()
        trials = []
        for number in range(27):
            t = self.make_trial(experiment, ordinal=number, status="running" if number == 25 else "completed")
            t.params = {"signal": {"lookback": 50 if number == 25 else 20, "min": 1}}
            if number != 25:
                t.metrics = {"lifecycle_win_rate": .4 + .01 * number, "win_rate": .95, "payoff_ratio": 2.1,
                             "annualized_return": .17, "capital_utilization": .41}
            trials.append(t)
        trials[-1].sample_kind = "in_sample"
        trials[-1].params_hash = trials[0].params_hash
        self.db.commit()

        def page():
            return CatalogPage.model_validate(list_catalog(self.db, experiment_id=experiment.id,
                compare=True, scenario=0, sort="win_rate", descending=True, limit=25))

        first = page()
        self.assertEqual((first.total, first.active_count, first.items[0].ordinal), (26, 1, 24))
        self.assertEqual([g.total for g in first.groups], [1, 26])
        self.assertEqual(first.differing_params, ["signal.lookback"])
        best = first.items[0]
        self.assertEqual((best.payoff_ratio, best.annualized_return, best.capital_utilization), (2.1, .17, .41))
        trials[25].status = "completed"
        run = self.make_run(status="completed")
        run.summary_metrics = {"lifecycle_win_rate": .9, "win_rate": .2}
        trials[25].backtest_run_id = run.id
        self.db.commit()
        final = page()
        self.assertEqual((final.active_count, final.items[0].ordinal, final.items[0].win_rate), (0, 25, .9))
        saved = list_catalog(self.db, experiment_id=experiment.id, trial_ids=[trials[0].id, trials[-1].id])
        self.assertEqual([row["candidate_number"] for row in saved["items"]], [1, 1])

    def test_cancel_request_does_not_keep_finished_jobs_active(self):
        from src.services.backtest_task_service import _stage

        for status in ("cancelled", "completed", "failed", "running"):
            job = BacktestJob(status=status, cancel_requested_at=datetime.now(UTC))
            expected = "cancel_requested" if status == "running" else status
            self.assertEqual(_stage(job=job, run=None), expected)

    def test_aggregates_all_sources_without_duplicate_research_run(self) -> None:
        old = datetime.now(UTC) - timedelta(days=2)
        legacy = self.make_run(status="completed", requested_at=old)
        legacy.finished_at = old + timedelta(minutes=1)

        manual = self.make_run(status="queued")
        self.db.add(BacktestJob(
            run_id=manual.id,
            source="manual",
            status="queued",
            payload={},
            progress={"phase": "queued", "percent": 0, "attempt": 0, "max_attempts": 2, "updated_at": datetime.now(UTC).isoformat()},
        ))

        experiment = self.make_experiment()
        waiting = self.make_trial(experiment, ordinal=1)
        research_run = self.make_run(status="running")
        running = self.make_trial(experiment, ordinal=2, status="running", run=research_run)
        self.db.add(BacktestJob(
            run_id=research_run.id,
            experiment_trial_id=running.id,
            source="research",
            status="running",
            attempt=1,
            payload={},
            progress={"phase": "running", "percent": 42, "attempt": 1, "max_attempts": 2, "updated_at": datetime.now(UTC).isoformat()},
        ))

        verification = self.make_run(status="queued")
        round_row = ExperimentRound(experiment_id=experiment.id, ordinal=1, status="running", proposal={}, validation_issues=[], result_summary={})
        self.db.add(round_row)
        self.db.flush()
        candidate = ExperimentCandidate(experiment_id=experiment.id, round_id=round_row.id, ordinal=1, parameter_overrides={}, params={}, params_hash="f" * 64, aggregate_metrics={})
        self.db.add(candidate)
        self.db.flush()
        self.db.add(BacktestJob(run_id=verification.id, source="verification", status="queued", payload={"candidate_id": str(candidate.id)}, progress={}))
        self.db.commit()

        page = get_backtest_tasks(self.db, source=None, stage=None, limit=25, offset=0)

        self.assertEqual(page.total, 5)
        self.assertEqual({item.source for item in page.items}, {"manual", "research", "verification"})
        self.assertEqual(sum(item.run_id == research_run.id for item in page.items), 1)
        waiting_item = next(item for item in page.items if item.trial_id == waiting.id)
        running_item = next(item for item in page.items if item.trial_id == running.id)
        self.assertEqual(waiting_item.stage, "waiting_research")
        self.assertEqual(running_item.stage, "running")
        self.assertEqual(running_item.progress.percent, 42)
        self.assertEqual(page.items[-1].run_id, legacy.id)

    def test_filters_and_paginates_after_active_first_sort(self) -> None:
        for index in range(3):
            run = self.make_run(status="completed", requested_at=datetime.now(UTC) - timedelta(days=index + 1))
            run.finished_at = run.requested_at
        experiment = self.make_experiment()
        self.make_trial(experiment, ordinal=1)
        self.db.commit()

        active = get_backtest_tasks(self.db, source=None, stage="active", limit=25, offset=0)
        history = get_backtest_tasks(self.db, source="manual", stage="completed", limit=2, offset=1)

        self.assertEqual(active.total, 1)
        self.assertEqual(active.counts, {"completed": 3, "waiting_research": 1})
        self.assertEqual(active.items[0].stage, "waiting_research")
        self.assertEqual(history.total, 3)
        self.assertEqual(len(history.items), 2)

    def test_only_terminal_manual_tasks_are_deletable(self) -> None:
        deletable_ids = set()
        for status in ("completed", "failed", "cancelled"):
            run = self.make_run(status=status)
            deletable_ids.add(run.id)
            self.db.add(BacktestJob(run_id=run.id, source="manual", status=status, payload={}, progress={}))

        legacy = self.make_run(status="completed")
        deletable_ids.add(legacy.id)
        active = self.make_run(status="running")
        terminal_run_active_job = self.make_run(status="completed")
        research = self.make_run(status="completed")
        verification = self.make_run(status="failed")
        self.db.add_all([
            BacktestJob(run_id=active.id, source="manual", status="running", payload={}, progress={}),
            BacktestJob(run_id=terminal_run_active_job.id, source="manual", status="running", payload={}, progress={}),
            BacktestJob(run_id=research.id, source="research", status="completed", payload={}, progress={}),
            BacktestJob(run_id=verification.id, source="verification", status="failed", payload={}, progress={}),
        ])
        self.db.commit()

        page = get_backtest_tasks(self.db, source=None, stage=None, limit=25, offset=0)
        by_run_id = {item.run_id: item for item in page.items}

        self.assertEqual({run_id for run_id, item in by_run_id.items() if item.deletable}, deletable_ids)
        self.assertFalse(by_run_id[active.id].deletable)
        self.assertFalse(by_run_id[terminal_run_active_job.id].deletable)
        self.assertFalse(by_run_id[research.id].deletable)
        self.assertFalse(by_run_id[verification.id].deletable)

    def test_cancel_queued_trial_is_immediate_and_idempotent(self) -> None:
        experiment = self.make_experiment()
        trial = self.make_trial(experiment, ordinal=1)
        self.db.commit()

        first = cancel_research_trial(experiment.id, trial.id, self.db)
        second = cancel_research_trial(experiment.id, trial.id, self.db)

        self.assertEqual(first.status, "cancelled")
        self.assertIsNotNone(first.cancel_requested_at)
        self.assertEqual(second.status, "cancelled")

    def test_cancel_running_trial_before_job_is_cooperative(self) -> None:
        experiment = self.make_experiment()
        trial = self.make_trial(experiment, ordinal=1, status="running")
        self.db.commit()

        requested = cancel_research_trial(experiment.id, trial.id, self.db)
        current = self.db.get(ExperimentTrial, trial.id)
        assert current is not None
        self.assertEqual(requested.status, "running")
        self.assertIsNotNone(requested.cancel_requested_at)
        self.assertTrue(_finish_cancelled_claim(self.db, current, experiment))
        self.assertEqual(self.db.get(ExperimentTrial, trial.id).status, "cancelled")

    def test_cancel_rejects_trial_from_another_experiment(self) -> None:
        owner = self.make_experiment(name="Owner")
        other = self.make_experiment(name="Other")
        trial = self.make_trial(owner, ordinal=1)
        self.db.commit()

        with self.assertRaises(HTTPException) as raised:
            cancel_research_trial(other.id, trial.id, self.db)

        self.assertEqual(raised.exception.status_code, 404)

    def test_verification_cancel_updates_candidate_state(self) -> None:
        experiment = self.make_experiment()
        round_row = ExperimentRound(experiment_id=experiment.id, ordinal=1, status="completed", proposal={}, validation_issues=[], result_summary={})
        self.db.add(round_row)
        self.db.flush()
        candidate = ExperimentCandidate(experiment_id=experiment.id, round_id=round_row.id, ordinal=1, parameter_overrides={}, params={}, params_hash="a" * 64, aggregate_metrics={"verification": {"status": "queued"}})
        self.db.add(candidate)
        self.db.flush()
        run = self.make_run(status="queued")
        self.db.add(BacktestJob(run_id=run.id, source="verification", status="queued", payload={"candidate_id": str(candidate.id)}, progress={}))
        self.db.commit()

        request_backtest_cancel(self.db, run.id)
        self.db.refresh(candidate)

        self.assertEqual(candidate.aggregate_metrics["verification"]["status"], "cancelled")

    def test_failed_verification_is_retryable_and_points_candidate_to_new_run(self) -> None:
        experiment = self.make_experiment()
        round_row = ExperimentRound(experiment_id=experiment.id, ordinal=1, status="completed", proposal={}, validation_issues=[], result_summary={})
        self.db.add(round_row)
        self.db.flush()
        candidate = ExperimentCandidate(experiment_id=experiment.id, round_id=round_row.id, ordinal=1, parameter_overrides={}, params={}, params_hash="b" * 64, aggregate_metrics={})
        self.db.add(candidate)
        self.db.flush()
        run = self.make_run(status="failed")
        candidate.aggregate_metrics = {"verification": {"status": "failed", "runId": str(run.id), "error": "boom"}}
        self.db.add(BacktestJob(run_id=run.id, source="verification", status="failed", payload={"candidate_id": str(candidate.id)}, progress={}))
        self.db.commit()

        before = get_backtest_tasks(self.db, source="verification", stage="failed", limit=25, offset=0)
        retry = retry_backtest(run.id, self.db)
        self.db.refresh(candidate)
        after = get_backtest_tasks(self.db, source="verification", stage=None, limit=25, offset=0)

        attempts = CatalogPage.model_validate(list_catalog(self.db, source="verification"))
        self.assertEqual({row.run_id for row in attempts.items}, {retry.id, run.id})
        self.assertEqual({row.experiment_id for row in attempts.items}, {experiment.id})
        self.assertTrue(before.items[0].retryable)
        self.assertNotEqual(retry.id, run.id)
        self.assertEqual(retry.status, "queued")
        self.assertEqual(candidate.aggregate_metrics["verification"]["status"], "queued")
        self.assertEqual(candidate.aggregate_metrics["verification"]["runId"], str(retry.id))
        self.assertFalse(next(item for item in after.items if item.run_id == run.id).retryable)

    def test_research_worker_status_reports_queue_and_capacity(self) -> None:
        experiment = self.make_experiment()
        self.make_trial(experiment, ordinal=1)
        self.db.commit()
        from src.models.tables import ResearchWorkerHeartbeat
        self.db.add(ResearchWorkerHeartbeat(id=1,updated_at=datetime.now(UTC),snapshot={
            "enabled":True,"state":"idle","configured_concurrency":2,"active_trials":0,"available_slots":2}))
        self.db.commit()
        status = get_research_worker_status(SimpleNamespace(), self.db)

        self.assertTrue(status.enabled)
        self.assertEqual(status.state, "idle")
        self.assertEqual(status.queued_trials, 1)


if __name__ == "__main__":
    unittest.main()
