"""Opt-in transaction checks on an empty, dedicated local token-efficiency database."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
import os
from pathlib import Path
from unittest import TestCase, skipUnless
from uuid import uuid4

from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from backend.tests.research_fixtures import create_project
from src.codex import service as codex
from src.models.tables import (Base, AITask, CodexConfiguration, CodexConversation, CodexTurn,
    ExperimentCandidate, ExperimentRound, ExperimentTrial, ResearchExperiment, ResearchPlan,
    ResearchStep, ResearchTopic, Strategy)
from src.research.controller import tick
from src.research.selection import EXECUTION_RULES
from src.services.research_experiment_service import canonical_hash

URL = os.getenv("TOKEN_EFFICIENCY_TEST_DATABASE_URL")


@skipUnless(URL, "requires a dedicated local TOKEN_EFFICIENCY_TEST_DATABASE_URL")
class TokenEfficiencyPostgresTests(TestCase):
    @classmethod
    def setUpClass(cls):
        url = make_url(URL)
        if url.host not in {"localhost", "127.0.0.1", "::1"} or not url.database.startswith("quant_token_efficiency_"):
            raise RuntimeError("Only a dedicated local quant_token_efficiency_* database is allowed")
        cls.engine = create_engine(URL)
        Base.metadata.create_all(cls.engine)

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        self.db = Session(self.engine, expire_on_commit=False)
        self.addCleanup(self.db.close)
        params = {"signal": {"threshold": 1}}
        strategy = Strategy(strategy_key=uuid4().hex, name="Frozen baseline", strategy_type="mean_reversion",
            version=1, params=params, algorithm_revision=1, is_current=True)
        self.db.add(strategy)
        self.db.flush()
        self.topic = ResearchTopic(project_id=create_project(self.db), title="Fixed transaction acceptance",
            question="Keep one final review", research_kind="improve_strategy",
            baseline_strategy_id=strategy.id, baseline_snapshot=params, status="running")
        self.db.add(self.topic)
        self.db.flush()
        baseline = {"id": str(strategy.id), "params_hash": canonical_hash(params)}
        self.plan = ResearchPlan(topic_id=self.topic.id, revision=1,
            approved_at=datetime.now(timezone.utc),
            spec={"selection_policy": {"kind": "oos_cost_robustness", "cost_scenarios": ["base", "stress"]},
                "out_of_sample": {"startDate": "2025-01-01", "endDate": "2025-12-31"}},
            snapshot={"baseline": baseline, "execution_protocol": EXECUTION_RULES})
        self.db.add(self.plan)
        self.db.flush()
        self.topic.current_plan_id = self.plan.id
        experiment = ResearchExperiment(research_topic_id=self.topic.id, idempotency_key=uuid4().hex,
            status="completed", spec={}, run_manifest={"baseline": baseline})
        self.db.add(experiment)
        self.db.flush()
        round_ = ExperimentRound(experiment_id=experiment.id, ordinal=1, status="completed")
        self.db.add(round_)
        self.db.flush()
        for ordinal, is_baseline in enumerate((True, False), 1):
            rules = params if is_baseline else {"signal": {"threshold": 2}}
            candidate = ExperimentCandidate(experiment_id=experiment.id, round_id=round_.id,
                ordinal=ordinal, is_baseline=is_baseline, params=rules, params_hash=canonical_hash(rules))
            self.db.add(candidate)
            self.db.flush()
            for scenario in ("base", "stress"):
                self.db.add(ExperimentTrial(experiment_id=experiment.id, candidate_id=candidate.id,
                    trial_key=f"{ordinal}-{scenario}", ordinal=(ordinal-1)*2+(scenario=="stress")+1,
                    params=rules, params_hash=candidate.params_hash, sample_kind="out_of_sample", cost_scenario=scenario,
                    status="completed", window_start=date(2025, 1, 1), window_end=date(2025, 12, 31),
                    metrics={"excess_return": .03, "max_drawdown": .1 if is_baseline else .08}))
        self.step = ResearchStep(topic_id=self.topic.id, plan_id=self.plan.id, sequence=1,
            step_type="discovery", executor_type="quant", status="running", experiment_id=experiment.id)
        self.db.add(self.step)
        self.db.commit()

    def test_concurrent_controller_and_analysis_admission_are_idempotent(self):
        def controller(_):
            with Session(self.engine) as db:
                tick(db)
                db.commit()
        with ThreadPoolExecutor(max_workers=4) as workers:
            list(workers.map(controller, range(4)))
        self.db.expire_all()
        tasks = list(self.db.scalars(select(AITask).where(AITask.topic_id == self.topic.id)))
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0].task_type, "final_review")
        self.assertEqual(self.db.get(ResearchStep, self.step.id).output_manifest["selection"]["status"], "qualified")
        config = CodexConfiguration(conversation_id=self.topic.id, revision=1, model="fixture",
            effort="low", max_auto_turns=3, max_auto_tokens=100)
        conversation = CodexConversation(id=self.topic.id, topic_id=self.topic.id, paused=False)
        self.db.add(conversation)
        self.db.flush()
        self.db.add(config)
        self.db.flush()
        conversation.config_id = conversation.approved_config_id = config.id
        conversation.approved_plan_id = self.plan.id
        self.db.add(CodexTurn(conversation_id=self.topic.id, config_id=config.id, plan_id=self.plan.id,
            generation=1, kind="analysis", status="completed", user_text="Previous plan",
            started_at=datetime.now(timezone.utc), usage={"total": {"totalTokens": 60}}))
        self.db.commit()

        def admit(_):
            with Session(self.engine) as db:
                codex.queue_analyses(db)
                db.commit()
        with ThreadPoolExecutor(max_workers=4) as workers:
            list(workers.map(admit, range(4)))
        self.db.expire_all()
        queued = list(self.db.scalars(select(CodexTurn).where(CodexTurn.ai_task_id == tasks[0].id)))
        self.assertEqual(len(queued), 1)
        queued[0].status = "completed"
        queued[0].started_at = datetime.now(timezone.utc)
        self.db.commit()
        codex.record_usage(self.db, queued[0], {"last": {"totalTokens": 1}, "total": {"totalTokens": 50}})
        self.db.commit()
        self.assertTrue(conversation.paused)
        self.assertEqual(codex.token_usage(self.db, self.topic.id, 100)["overrun_tokens"], 10)

    def test_additive_budget_upgrade_is_idempotent_and_preserves_rows(self):
        schema = "token_upgrade_" + uuid4().hex
        sql = (Path(__file__).resolve().parents[1] / "utils" / "codex_token_budget.sql").read_text()
        with self.engine.begin() as db:
            db.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
            db.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
            db.exec_driver_sql("CREATE TABLE codex_configurations (id TEXT PRIMARY KEY)")
            db.exec_driver_sql("INSERT INTO codex_configurations VALUES ('preserved')")
            db.exec_driver_sql(sql)
            db.exec_driver_sql(sql)
            self.assertEqual(db.exec_driver_sql("SELECT id, max_auto_tokens FROM codex_configurations").one(),
                             ("preserved", None))
