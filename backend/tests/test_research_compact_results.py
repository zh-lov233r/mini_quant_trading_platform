"""Small MCP payloads preserve stored evidence and full-experiment visibility."""
import json
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest import TestCase
from uuid import uuid4

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from backend.tests.research_fixtures import create_project
from src.mcp.server import read_uri, strategies, strategy, StrategyArgs
from src.models.tables import (Base, ExperimentCandidate, ExperimentRound, ExperimentTrial,
    ResearchExperiment, ResearchPlan, ResearchTopic)
from src.research.backtests import METRICS, trial_results
from src.research.service import ResearchError
from src.services.strategy_registry import build_strategy_catalog


class CompactResearchResultsTests(TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        topic = ResearchTopic(project_id=create_project(self.db), title="Batch results",
            question="Read the exact stored metrics", research_kind="new_strategy")
        self.db.add(topic)
        self.db.flush()
        self.topic = topic
        self.experiment = ResearchExperiment(research_topic_id=topic.id,
            idempotency_key=str(uuid4()), spec={}, status="completed")
        self.db.add(self.experiment)
        self.db.flush()
        round_ = ExperimentRound(experiment_id=self.experiment.id, ordinal=1)
        self.db.add(round_)
        self.db.flush()
        self.candidate = ExperimentCandidate(experiment_id=self.experiment.id,
            round_id=round_.id, ordinal=1, is_baseline=True, params_hash="frozen-hash")
        self.db.add(self.candidate)
        self.db.flush()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def trial(self, ordinal, **values):
        row = ExperimentTrial(experiment_id=self.experiment.id, candidate_id=self.candidate.id,
            trial_key=str(ordinal), ordinal=ordinal, params_hash="frozen-hash",
            sample_kind="out_of_sample", cost_scenario="base", status="completed",
            window_start=date(2024, 1, 2), window_end=date(2024, 12, 31),
            metrics={"total_return": ordinal / 100, "win_rate": None,
                "metric_unavailable_reasons": {"win_rate": "no_closed_trades"}}, **values)
        self.db.add(row)
        return row

    def test_directory_is_small_and_category_details_remain_available(self):
        full = build_strategy_catalog()
        page = strategies(self.db, SimpleNamespace(limit=20, offset=0))
        dump = lambda value: json.dumps(value).encode()
        self.assertLess(len(dump(page["catalog"])), len(dump(full)) / 10)
        self.assertEqual(len(page["catalog"]), len(full))
        for item in page["catalog"]:
            self.assertEqual(set(item), {"strategy_type", "label", "algorithm_revision", "history_length"})
        detail = strategy(self.db, StrategyArgs(strategy_type="support_resistance"))
        self.assertIn("parameter_schema", detail)
        self.assertIn("defaults", detail)

    def test_paged_metrics_preserve_deleted_runs_and_missing_values(self):
        for ordinal in range(1, 25):
            self.trial(ordinal)
        self.db.flush()
        first = self.db.scalar(select(ExperimentTrial).where(ExperimentTrial.ordinal == 1))
        first.metrics = {**first.metrics, "backtest_deleted_at": datetime.now(timezone.utc).isoformat()}
        self.db.commit()
        page = read_uri(self.db, f"quant://experiment/{self.experiment.id}/trials")
        self.assertEqual((page["schema_version"], page["total"], len(page["items"]), page["next_offset"]), (2, 24, 20, 20))
        row = page["items"][0]
        self.assertEqual(row["params_hash"], "frozen-hash")
        self.assertTrue(row["is_baseline"])
        self.assertEqual(row["metrics"]["total_return"], .01)
        self.assertIsNone(row["metrics"]["win_rate"])
        self.assertEqual(row["metric_unavailable_reasons"]["win_rate"], "no_closed_trades")
        self.assertEqual(set(row["metrics"]), set(METRICS))
        self.assertIsNotNone(row["backtest_deleted_at"])
        self.assertNotIn("params", row)
        end = trial_results(self.db, self.experiment.id, limit=20, offset=20)
        self.assertEqual([item["ordinal"] for item in end["items"]], [21, 22, 23, 24])
        self.assertIsNone(end["next_offset"])
        with self.assertRaises(ResearchError):
            trial_results(self.db, self.experiment.id, limit=51)

    def test_sealed_trial_beyond_first_hundred_blocks_every_page(self):
        for ordinal in range(1, 103):
            row = self.trial(ordinal)
        row.window_start, row.window_end = date(2026, 1, 2), date(2026, 6, 30)
        self.db.add(ResearchPlan(topic_id=self.topic.id, revision=1,
            spec={"sealed_holdout": {"startDate": "2026-01-01", "endDate": "2026-12-31"}},
            snapshot={}, approved_at=datetime.now(timezone.utc)))
        self.db.commit()
        with self.assertRaises(ResearchError) as raised:
            trial_results(self.db, self.experiment.id)
        self.assertEqual(raised.exception.code, "sealed_holdout")
