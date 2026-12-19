from __future__ import annotations

import copy
import os
import sys
import unittest
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.tests.research_fixtures import create_project
from src.models.tables import Base, ExperimentTrial, ResearchExperiment, ResearchTopic
from src.schemas.research import (
    CategoryStudyValidationRequest,
)
from src.services.adaptive_research_service import nondominated_sort
from src.services.research_experiment_service import (
    _claim_trial,
    _commit_trial_and_finalize_experiment,
    _finalize_if_ready,
    _recovery_stop_code,
    enforce_experiment_stop_policy,
)
from src.services.strategy_service import StrategyCreateConflictError, create_strategy_version
from src.services.strategy_registry import MEAN_REVERSION_DEFAULTS, TREND_DEFAULTS




class ExistingResult:
    def __init__(self, item):
        self.item = item

    def scalars(self):
        return self

    def first(self):
        return self.item


class ExistingStrategySession:
    def __init__(self, item):
        self.item = item

    def execute(self, _statement):
        return ExistingResult(self.item)




class ResearchExperimentServiceTests(unittest.TestCase):







    @patch("src.services.research_experiment_service._finalize_if_ready")
    @patch("src.services.research_experiment_service._refresh_progress")
    def test_time_limit_stops_experiment_from_worker_sweep(self, refresh, finalize):
        now = datetime(2026, 8, 25, tzinfo=UTC)
        experiment = SimpleNamespace(
            id=uuid.uuid4(),
            research_topic_id="test-topic",
            status="queued",
            spec={"stopPolicy": {"maxDurationSeconds": 60}},
            run_manifest={"policyStartedAt": (now - timedelta(seconds=61)).isoformat()},
        )
        db = MagicMock()

        reason = enforce_experiment_stop_policy(db, experiment, now=now)

        self.assertEqual("time_limit_reached", reason)
        condition = experiment.run_manifest["termination"]["triggeredConditions"][0]
        self.assertEqual(61, condition["elapsedSeconds"])
        refresh.assert_called_once_with(db, experiment)
        finalize.assert_called_once_with(db, experiment)

    @patch("src.services.research_experiment_service._finalize_if_ready")
    @patch("src.services.research_experiment_service._refresh_progress")
    def test_out_of_sample_target_stops_on_completed_matching_trial(self, refresh, finalize):
        now = datetime(2026, 8, 25, tzinfo=UTC)
        trial = SimpleNamespace(
            id=uuid.uuid4(),
            backtest_run_id=uuid.uuid4(),
            metrics={"total_return": 0.08},
        )
        rows = MagicMock()
        rows.scalars.return_value = [trial]
        db = MagicMock()
        db.execute.side_effect = [rows, MagicMock()]
        experiment = SimpleNamespace(
            id=uuid.uuid4(),
            research_topic_id="test-topic",
            status="running",
            spec={
                "stopPolicy": {
                    "targetMetric": {
                        "metric": "total_return",
                        "operator": "gte",
                        "value": 0.05,
                        "sampleKind": "out_of_sample",
                        "costScenario": "base",
                    }
                }
            },
            run_manifest={"policyStartedAt": now.isoformat()},
        )

        reason = enforce_experiment_stop_policy(db, experiment, now=now)

        self.assertEqual("target_reached", reason)
        condition = experiment.run_manifest["termination"]["triggeredConditions"][0]
        self.assertEqual(0.08, condition["observed"])
        self.assertEqual(str(trial.id), condition["trialId"])



    @patch("src.services.research_experiment_service.enforce_experiment_stop_policy")
    @patch("src.services.research_experiment_service._finalize_if_ready")
    def test_worker_commits_terminal_trial_before_cross_worker_finalize(self, finalize, enforce):
        events = []
        experiment = SimpleNamespace(id=uuid.uuid4())

        class FinalizeSession:
            def commit(self):
                events.append("commit")

            def expire_all(self):
                events.append("expire")

            def get(self, model, object_id):
                events.append("reload")
                return experiment

        finalize.side_effect = lambda _db, _experiment: events.append("finalize")

        enforce.side_effect = lambda _db, _experiment: events.append("enforce")

        _commit_trial_and_finalize_experiment(FinalizeSession(), experiment)

        self.assertEqual(["commit", "expire", "reload", "enforce", "finalize", "commit"], events)

    def test_worker_restart_does_not_requeue_trial_after_policy_stop(self):
        experiment = SimpleNamespace(
            status="running",
            run_manifest={
                "termination": {
                    "earlyStopped": True,
                    "reason": "time_limit_reached",
                }
            },
        )

        self.assertEqual("policy_stopped", _recovery_stop_code(experiment))
        experiment.run_manifest = {}
        self.assertIsNone(_recovery_stop_code(experiment))


class ResearchProgressPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine, autoflush=False, expire_on_commit=False)
        topic = ResearchTopic(project_id=create_project(self.db), research_kind="new_strategy",
            title="Progress", question="Progress aggregation", status="running")
        self.db.add(topic)
        self.db.flush()
        self.experiment = ResearchExperiment(research_topic_id=topic.id,
            idempotency_key=str(uuid.uuid4()), status="queued")
        self.db.add(self.experiment)
        self.db.flush()
        self.trials = [ExperimentTrial(experiment_id=self.experiment.id, trial_key=str(index),
            ordinal=index + 1, params_hash=str(index), sample_kind="out_of_sample",
            cost_scenario="base", window_start=date(2025, 1, 1), window_end=date(2025, 1, 3))
            for index in range(12)]
        self.db.add_all(self.trials)
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    @patch("src.services.research_experiment_service.RESEARCH_JOB_QUEUE_LIMIT", 2)
    def test_claim_persists_current_trial_counts_without_autoflush(self):
        self.assertEqual(_claim_trial(self.db).id, self.trials[0].id)
        self.assertEqual(_claim_trial(self.db).id, self.trials[1].id)
        self.db.refresh(self.experiment)
        self.assertEqual(self.experiment.progress,
            {"total": 12, "queued": 10, "running": 2, "completed": 0, "failed": 0, "cancelled": 0})

    def test_finalize_includes_pending_last_completion_without_autoflush(self):
        self.experiment.status = "running"
        for trial in self.trials:
            trial.status = "completed"
        self.trials[-1].status = "running"
        self.db.commit()

        self.trials[-1].status = "completed"
        _finalize_if_ready(self.db, self.experiment)
        self.assertEqual(self.experiment.status, "completed")
        self.assertEqual(self.experiment.report["counts"],
            {"total": 12, "queued": 0, "running": 0, "completed": 12, "failed": 0, "cancelled": 0})






class AdaptiveResearchContractTests(unittest.TestCase):
    def test_selected_strategy_type_cannot_be_changed(self):
        payload = {
            "researchTopicId": "workflow-1",
            "goal": "Research trend",
            "strategyType": "trend",
            "strategy": {"name": "Draft", "description": "Draft", "strategyType": "mean_reversion", "overrides": {}},
            "name": "Study",
            "hypothesis": "Test",
            "symbols": ["AAPL"],
            "inSample": {"startDate": "2020-01-01", "endDate": "2021-01-01"},
            "outOfSample": {"startDate": "2022-01-01", "endDate": "2023-01-01"},
            "costScenarios": [{"name": "base"}, {"name": "stress"}],
            "searchPolicy": {"maxRounds": 3, "maxTrials": 48, "objectives": [
                {"metric": "oos_total_return", "direction": "maximize"},
                {"metric": "oos_max_drawdown", "direction": "minimize"},
            ]},
            "initialCandidates": [{"overrides": {"risk.position_size_pct": 0.1}, "rationale": "base"}],
        }
        with self.assertRaisesRegex(ValueError, "cannot change"):
            CategoryStudyValidationRequest.model_validate(payload)

    def test_pareto_sort_handles_directions_ties_and_missing_metrics(self):
        objectives = [
            {"metric": "oos_total_return", "direction": "maximize"},
            {"metric": "oos_max_drawdown", "direction": "minimize"},
        ]
        ranks = nondominated_sort(
            [
                ("a", {"oos_total_return": 0.10, "oos_max_drawdown": 0.20}),
                ("b", {"oos_total_return": 0.12, "oos_max_drawdown": 0.25}),
                ("c", {"oos_total_return": 0.08, "oos_max_drawdown": 0.30}),
                ("d", {"oos_total_return": None, "oos_max_drawdown": 0.10}),
            ],
            objectives,
        )
        self.assertEqual(1, ranks["a"])
        self.assertEqual(1, ranks["b"])
        self.assertEqual(2, ranks["c"])
        self.assertIsNone(ranks["d"])


class StrategyIdempotencyTests(unittest.TestCase):
    @patch("src.services.strategy_service.validate_strategy_params", side_effect=lambda _db, **kwargs: kwargs["params"])
    def test_same_key_replays_only_the_same_strategy_request(self, _validate):
        existing = SimpleNamespace(
            name="Draft",
            strategy_type="mean_reversion",
            status="draft",
            params=copy.deepcopy(MEAN_REVERSION_DEFAULTS),
        )
        db = ExistingStrategySession(existing)
        replayed = create_strategy_version(
            db,
            name="Draft",
            strategy_type="mean_reversion",
            params=copy.deepcopy(MEAN_REVERSION_DEFAULTS),
            description="",
            status="draft",
            idempotency_key="same-key",
        )
        self.assertIs(existing, replayed)
        with self.assertRaises(StrategyCreateConflictError):
            create_strategy_version(
                db,
                name="Different Draft",
                strategy_type="mean_reversion",
                params=copy.deepcopy(MEAN_REVERSION_DEFAULTS),
                description="",
                status="draft",
                idempotency_key="same-key",
            )
