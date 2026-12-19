from backend.tests.research_fixtures import create_project
"""Opt-in database triggers, concurrency and real native execution on synthetic market data."""
import copy
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
import json
import os
from pathlib import Path
from threading import Event
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import UUID, uuid4

from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from src.core.db import engine as worker_engine
from src.models.tables import (AITask, BacktestJob, ExperimentCandidate, ExperimentTrial, Instrument,
    ResearchExperiment, ResearchPlan, ResearchStep, ResearchTopic, StockBasket, Strategy, StrategyRun)
from src.research import adoption, service as research
from src.research.backtests import submit_backtest
from src.research.controller import tick
from src.research.engineering_models import EngineeringRun, RuntimeArtifact
from src.research.schemas import AIResult, PlanDraft, TopicCreate
from src.services.backtest_job_service import execute_backtest_job
from src.services.columnar_market_data_loader import FEATURE_FIELDS
from src.services.strategy_registry import build_strategy_catalog
from src.services.strategy_service import create_independent_strategy, derive_strategy_version, set_current_strategy
from backend.tests.test_research_controller import plan_payload

URL = os.getenv('RESEARCH_DUAL_PATH_TEST_DATABASE_URL', '')


@skipUnless(URL, 'set RESEARCH_DUAL_PATH_TEST_DATABASE_URL to a dedicated local quant_ai_research_upgrade_* database')
class ResearchDualPathPostgresTests(TestCase):
    @classmethod
    def setUpClass(cls):
        url = make_url(URL)
        if url.host not in {'localhost', '127.0.0.1'} or not url.database.startswith('quant_ai_research_upgrade_'):
            raise RuntimeError('Only a dedicated local research upgrade-test database is allowed')
        if worker_engine.url.database != url.database or worker_engine.url.host != url.host:
            raise RuntimeError('DATABASE_URL must select the same dedicated database for native jobs')
        cls.engine = create_engine(URL)

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        self.db = Session(self.engine, autoflush=False, expire_on_commit=False)
        self.project_id = create_project(self.db)
        self.key = uuid4().hex
        self.catalog = next(item for item in build_strategy_catalog() if item['strategy_type'] == 'mean_reversion')
        self.strategy = create_independent_strategy(self.db, name='Acceptance ' + self.key,
            strategy_type='mean_reversion', params=copy.deepcopy(self.catalog['defaults']),
            description='Isolated synthetic acceptance', idempotency_key=self.key)

    def tearDown(self):
        self.db.close()

    def parallel(self, operation):
        def invoke(index):
            with Session(self.engine, expire_on_commit=False) as db:
                return operation(db, index)
        with ThreadPoolExecutor(max_workers=4) as pool:
            return list(pool.map(invoke, range(4)))

    def test_failure_transaction_excludes_concurrent_sibling_claims(self):
        from backend.tests.test_research_failure_stop import research_fixture
        from src.services import backtest_job_service as jobs, research_experiment_service as experiments
        scope = research_fixture(self.db, self.strategy)
        fixture_id = scope.experiment.id
        def drain_fixture():
            # A claimed sibling must acknowledge cooperative cancellation before
            # the database is reusable for the real maintenance drain protocol.
            with Session(self.engine) as cleanup:
                experiments.cancel_experiment(cleanup, fixture_id)
                running = list(cleanup.execute(select(BacktestJob.id, BacktestJob.claimed_by)
                    .join(ExperimentTrial, ExperimentTrial.id == BacktestJob.experiment_trial_id)
                    .where(ExperimentTrial.experiment_id == fixture_id, BacktestJob.status == 'running')))
            for identity, worker in running:
                jobs.execute_backtest_job(identity, worker_id=worker)
            with Session(self.engine) as cleanup:
                self.assertIn(cleanup.get(ResearchExperiment, fixture_id).status, {'failed', 'cancelled'})
        self.addCleanup(drain_fixture)
        eligible = jobs._research_job_eligible
        scoped = select(ExperimentTrial.id).where(ExperimentTrial.experiment_id == scope.experiment.id)
        stopped, release = Event(), Event()

        def fail_first(identity):
            with Session(self.engine, autoflush=False, expire_on_commit=False) as db:
                experiments.lock_research_experiment(db, scope.experiment.id)
                job = db.get(BacktestJob, identity)
                run = db.get(StrategyRun, job.run_id)
                job.status = run.status = "failed"
                job.error_message = "Synthetic frozen input failure"
                job.payload = {**job.payload, "failure": {"error_code": "dataset_integrity_failed", "stage": "input_validation"}}
                jobs._finalize_linked_trial(db, job, run)
                stopped.set()
                if not release.wait(5):
                    raise AssertionError("Concurrent claim did not finish")
                db.commit()

        with patch.object(jobs, "_research_job_eligible", side_effect=lambda: eligible() & BacktestJob.experiment_trial_id.in_(scoped)), \
                patch.object(jobs, "recover_expired_jobs", return_value=0):
            first = jobs.claim_next_backtest_job(self.db, worker_id="first")
            second = jobs.claim_next_backtest_job(self.db, worker_id="second")
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(fail_first, first.id)
                try:
                    self.assertTrue(stopped.wait(5))
                    with Session(self.engine) as contender:
                        self.assertIsNone(jobs.claim_next_backtest_job(contender, worker_id="third"))
                finally:
                    release.set()
                future.result(timeout=5)
            self.db.expire_all()
            self.assertIsNotNone(self.db.get(BacktestJob, second.id).cancel_requested_at)
            self.assertIsNone(jobs.claim_next_backtest_job(self.db, worker_id="third"))
            self.assertEqual(self.db.get(ResearchStep, scope.step.id).status, "blocked")

    def test_database_immutability_and_concurrent_versions(self):
        original = copy.deepcopy(self.strategy.params)
        changed = copy.deepcopy(original); changed['signal']['zscore_entry'] = 1.5
        versions = self.parallel(lambda db, _: derive_strategy_version(db, self.strategy.id, params=changed,
            description='', idempotency_key='same-' + self.key).id)
        self.assertEqual(len(set(versions)), 1)
        versions = self.parallel(lambda db, index: derive_strategy_version(db, self.strategy.id, params=changed,
            description='', idempotency_key=f'{self.key}-{index}').id)
        self.assertEqual(len(set(versions)), 4)
        run = StrategyRun(strategy_id=self.strategy.id, strategy_version=1, mode='backtest', status='completed')
        self.db.add(run); self.db.commit()
        self.parallel(lambda db, index: set_current_strategy(db, versions[index]).id)
        self.db.expire_all()
        self.assertEqual(self.db.scalar(select(func.count()).select_from(Strategy).where(
            Strategy.strategy_key == self.strategy.strategy_key, Strategy.is_current.is_(True))), 1)
        self.assertEqual(run.strategy_id, self.strategy.id)
        self.assertEqual(self.strategy.params, original)
        with self.assertRaises(DBAPIError):
            self.db.execute(text("UPDATE strategies SET params='{}' WHERE id=:id"), {'id': self.strategy.id})
        self.db.rollback()
        topic = research.create_topic(self.db, TopicCreate(project_id=self.project_id, research_kind='new_strategy', question='Trigger acceptance'), self.key)
        engineering = EngineeringRun(topic_id=topic['id'], revision=1, spec={'bounded': True}, status='completed',
            approved_at=datetime.now(UTC), approval_snapshot={'bounded': True}, base_commit='a' * 40)
        self.db.add(engineering); self.db.flush()
        artifact = RuntimeArtifact(engineering_run_id=engineering.id, topic_id=topic['id'],
            strategy_type='mean_reversion', algorithm_revision=self.catalog['algorithm_revision'],
            source_commit='a' * 40, artifact_sha256='b' * 64, storage_path='/unused-fixture',
            manifest={'fixture': True}, expires_at=datetime.now(UTC) + timedelta(days=1))
        self.db.add(artifact); self.db.commit()
        for sql, identity in (("UPDATE research_engineering_runs SET spec='{}' WHERE id=:id", engineering.id),
                              ("UPDATE research_runtime_artifacts SET manifest='{}' WHERE id=:id", artifact.id)):
            with self.assertRaises(DBAPIError):
                self.db.execute(text(sql), {'id': identity})
            self.db.rollback()
        artifact.status = 'expired'; self.db.commit()
        self.assertEqual(self.db.get(RuntimeArtifact, artifact.id).status, 'expired')

    def execute(self, job_id):
        identity = UUID(str(job_id))
        job = self.db.get(BacktestJob, identity)
        job.status = 'running'; job.claimed_by = self.key; job.attempt += 1
        self.db.commit()
        execute_backtest_job(identity, worker_id=self.key)
        self.db.expire_all()
        job = self.db.get(BacktestJob, identity)
        self.assertEqual(job.status, 'completed', job.error_message)
        return self.db.get(StrategyRun, job.run_id)

    def finish_step(self, topic_id, step):
        self.assertIsNotNone(step.experiment_id, step.error_detail)
        trial_ids = list(self.db.scalars(select(ExperimentTrial.id).where(ExperimentTrial.experiment_id == step.experiment_id)
            .order_by(ExperimentTrial.ordinal)))
        runs = []
        for trial_id in trial_ids:
            queued = submit_backtest(self.db, topic_id, step.id, str(trial_id), str(trial_id))
            self.db.commit()
            runs.append(self.execute(queued['job_id']))
        tick(self.db); self.db.commit()
        task = self.db.scalar(select(AITask).where(AITask.step_id == step.id, AITask.status == 'waiting_external'))
        self.assertIsNotNone(task)
        research.submit_result(self.db, task.id, AIResult(version=task.version, outcome='conclude',
            analysis='Synthetic native acceptance only; no profitability inference.',
            evidence_refs=[f'quant://experiment/{step.experiment_id}/summary']), self.key + step.id)
        self.db.commit()
        return runs

    def test_real_native_baseline_holdout_verification_and_idempotent_adoption(self):
        instrument = Instrument(share_class_figi=self.key, ticker_canonical='Q' + self.key[:10].upper(),
            exchange='XNYS', listed_at=date(2020, 1, 1))
        self.db.add(instrument); self.db.flush()
        self.db.execute(text('''INSERT INTO eod_bars(instrument_id,ts_utc,open_u,high_u,low_u,close_u,open_fa,high_fa,low_fa,close_fa,fwd_factor,bwd_factor,volume)
            SELECT :id,(d+interval '21 hours') AT TIME ZONE 'UTC',100,105,95,100,100,105,95,100,1,1,1000000
            FROM generate_series('2023-12-01'::timestamp,'2024-03-29',interval '1 day') d WHERE extract(isodow FROM d)<6'''), {'id': instrument.id})
        columns = ','.join('"' + key + '"' for key in FEATURE_FIELDS)
        values = ','.join("CASE WHEN extract(day FROM d)::int%10<3 THEN -1.75 ELSE 0 END" if key == 'zscore_20'
            else '1000000' if key == 'adv_20' else '1' if key == 'atr_14' else '20' if key == 'rsi_14' else '100'
            for key in FEATURE_FIELDS)
        self.db.execute(text(f'''INSERT INTO daily_features(instrument_id,dt_ny,{columns}) SELECT :id,d::date,{values}
            FROM generate_series('2023-12-01'::timestamp,'2024-03-29',interval '1 day') d WHERE extract(isodow FROM d)<6'''), {'id': instrument.id})
        self.db.execute(text('''INSERT INTO signal_market_sessions(market,session_date,is_open,source,fetched_at)
            SELECT 'US',d::date,extract(isodow FROM d)<6,'synthetic-native-acceptance',now()
            FROM generate_series('2024-01-02'::timestamp,'2024-03-29',interval '1 day') d
            ON CONFLICT DO NOTHING'''))
        basket = StockBasket(name='Synthetic ' + self.key, symbols=[instrument.ticker_canonical], status='active')
        self.db.add(basket); self.db.commit()
        original = copy.deepcopy(self.strategy.params)
        topic = research.create_topic(self.db, TopicCreate(project_id=self.project_id, question='Validate immutable improvement end to end',
            research_kind='improve_strategy', baseline_strategy_id=self.strategy.id), self.key)
        payload = plan_payload(basket.id, self.strategy.id)
        payload.update(in_sample={'startDate': '2024-01-02', 'endDate': '2024-01-31'},
            out_of_sample={'startDate': '2024-02-01', 'endDate': '2024-02-29'},
            sealed_holdout={'startDate': '2024-03-01', 'endDate': '2024-03-29'},
            initial_candidates=[{'overrides': {'signal.zscore_entry': 1.5}}])
        payload['search_policy'].update(maxRounds=1, maxTrials=13)
        saved = research.save_plan(self.db, topic['id'], PlanDraft.model_validate(payload), self.key)
        research.approve_plan(self.db, topic['id'], saved['plan_id'], self.key)
        self.db.commit(); tick(self.db); self.db.commit()
        step = self.db.scalar(select(ResearchStep).where(ResearchStep.plan_id == saved['plan_id'], ResearchStep.sequence == 1))
        runs = self.finish_step(topic['id'], step)
        self.assertEqual(len(runs), 8)
        fingerprints = {run.summary_metrics['research_data_fingerprint'] for run in runs}
        self.assertEqual(len(fingerprints), 1)
        self.assertNotIn(None, fingerprints)
        self.assertEqual(self.db.get(ResearchTopic, topic['id']).status, 'running')
        candidate = self.db.scalar(select(ExperimentCandidate).where(ExperimentCandidate.experiment_id == step.experiment_id,
            ExperimentCandidate.is_baseline.is_(False)))
        with self.assertRaisesRegex(research.ResearchError, 'conclusion'):
            adoption.adopt(self.db, topic['id'], candidate.id, None, self.key)
        self.db.rollback(); tick(self.db); self.db.commit()
        holdout = self.db.scalar(select(ResearchStep).where(ResearchStep.plan_id == saved['plan_id'], ResearchStep.sequence == 2))
        holdout_runs = self.finish_step(topic['id'], holdout)
        self.assertEqual(len(holdout_runs), 4)
        frozen_holdout = self.db.get(ResearchExperiment, holdout.experiment_id).run_manifest['preparedDataset']['manifest']
        self.assertEqual(frozen_holdout['requested_date_range'], ['2024-03-01', '2024-03-29'])
        state = adoption.verify(self.db, topic['id'], candidate.id, self.key); self.db.commit()
        retry = adoption.verify(self.db, topic['id'], candidate.id, self.key + '-again'); self.db.commit()
        self.assertEqual(state['verification_run_id'], retry['verification_run_id'])
        job = self.db.scalar(select(BacktestJob).where(BacktestJob.run_id == UUID(state['verification_run_id'])))
        verified = self.execute(job.id)
        self.assertEqual(verified.summary_metrics['research_data_fingerprint'], next(iter(fingerprints)))
        adopted = adoption.adopt(self.db, topic['id'], candidate.id, None, self.key); self.db.commit()
        replay = adoption.adopt(self.db, topic['id'], candidate.id, None, self.key + '-again'); self.db.commit()
        self.assertEqual(adopted['strategy_id'], replay['strategy_id'])
        self.assertEqual(self.strategy.params, original)
        version = self.db.get(Strategy, UUID(adopted['strategy_id']))
        self.assertEqual(version.parent_strategy_id, self.strategy.id)
        self.assertEqual(version.version, 2)
        self.assertFalse(version.is_current)
        Path('/tmp/quant-research-dual-native-evidence.json').write_text(json.dumps({
            'database': self.engine.url.database, 'topic_id': topic['id'], 'plan_id': saved['plan_id'],
            'experiment_id': str(step.experiment_id), 'holdout_id': str(holdout.experiment_id),
            'verification_run_id': str(verified.id), 'strategy_id': str(version.id),
            'total_computations': len(runs) + len(holdout_runs) + 1,
            'data_fingerprint': next(iter(fingerprints)), 'market_data': 'deterministic synthetic fixture'}, indent=2))
