"""Run only in a dedicated empty local database; all fixtures roll back per test."""
from datetime import UTC, date, datetime
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import MetaData, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.exc import DBAPIError

from backend.utils import research_project_reset as reset
from backend.tests.research_fixtures import create_project
from src.models.tables import (Base, ResearchTopic, ResearchExperiment, ExperimentTrial, Strategy,
    StrategyRun, BacktestJob, PortfolioSnapshot, Transaction, Instrument, ResearchTaskDraft,
    CodexConversation, CodexConfiguration, CodexTurn)
from src.research import engineering_models

URL = os.getenv('RESEARCH_PROJECT_RESET_TEST_DATABASE_URL', '')


@skipUnless(URL, 'set RESEARCH_PROJECT_RESET_TEST_DATABASE_URL to a dedicated local quant_research_project_reset_* database')
class ResearchProjectResetTests(TestCase):
    @classmethod
    def setUpClass(cls):
        url = make_url(URL)
        if url.host not in {'localhost', '127.0.0.1'} or not url.database.startswith('quant_research_project_reset_'):
            raise RuntimeError('Only a dedicated local cleanup-test database is allowed')
        cls.engine = create_engine(URL)
        # Exercise the pre-upgrade schema. The current project links would correctly
        # prevent the legacy reset before it can exercise its rollback checks.
        legacy = MetaData()
        for table in Base.metadata.sorted_tables:
            table.to_metadata(legacy)
        for table in legacy.tables.values():
            if table.name not in (*reset.RESEARCH_TABLES, *reset.RUN_TABLES):
                for fk in table.foreign_key_constraints:
                    if fk.referred_table.name in (*reset.RESEARCH_TABLES, "strategy_runs"):
                        table.constraints.remove(fk)
        legacy.create_all(cls.engine)
        with cls.engine.connect() as c:
            if c.scalar(text('SELECT count(*) FROM research_topics')):
                raise RuntimeError('Cleanup tests require an empty fixture database')

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        self.connection = self.engine.connect()
        self.addCleanup(self.connection.close)
        self.transaction = self.connection.begin()
        self.addCleanup(self.transaction.rollback)
        self.connection.execute(text("SET LOCAL lock_timeout = '5s'; SET LOCAL statement_timeout = '20s'"))
        self.connection.execute(text('ALTER TABLE research_topics ALTER COLUMN project_id DROP NOT NULL; ALTER TABLE research_topics ALTER COLUMN research_kind DROP NOT NULL'))
        with Session(bind=self.connection, join_transaction_mode='rollback_only') as db:
            project = create_project(db)
            topic = ResearchTopic(project_id=project, research_kind='new_strategy', question='Cleanup fixture', title='Fixture', status='completed')
            legacy = ResearchTopic(question='Unassigned fixture', title='Legacy', status='completed')
            strategy = Strategy(strategy_key='cleanup', name='Keep', strategy_type='mean_reversion', version=1, status='draft', params={})
            db.add_all([topic, legacy, strategy]); db.flush()
            self.topic_id = topic.id
            self.strategy_id = strategy.id
            db.add_all([CodexConversation(id=project, project_id=project), CodexConversation(id=topic.id, topic_id=topic.id)])
            db.flush()
            turns = []
            for conversation_id in (project, topic.id):
                config = CodexConfiguration(conversation_id=conversation_id, revision=1, model='fixture', effort='low', max_auto_turns=5)
                db.add(config); db.flush()
                turn = CodexTurn(conversation_id=conversation_id, config_id=config.id, generation=1, user_text='Cleanup fixture', status='completed')
                db.add(turn); db.flush(); turns.append(turn)
            draft = ResearchTaskDraft(project_id=project, research_kind='improve_strategy', initial_text='Cleanup referenced draft',
                subjects=[{'kind': 'strategy', 'id': str(strategy.id), 'strategy_snapshot': {'id': str(strategy.id)}}],
                config_id=turns[0].config_id, generated_by_turn_id=turns[0].id, promoted_by_turn_id=turns[0].id, topic_id=topic.id, initial_turn_id=turns[1].id)
            db.add(draft); db.flush()
            instrument = Instrument(ticker_canonical='CLEANUP', share_class_figi='CLEANUP-FIGI', name='Keep market identity', asset_type='CS', exchange='XNYS', currency='USD')
            db.add(instrument); db.flush()
            research = StrategyRun(strategy_id=strategy.id, strategy_version=1, mode='backtest', status='completed')
            manual = StrategyRun(strategy_id=strategy.id, strategy_version=1, mode='backtest', status='completed')
            experiment = ResearchExperiment(research_topic_id=topic.id, idempotency_key=str(uuid4()), status='completed')
            db.add_all([research, manual, experiment]); db.flush()
            trial = ExperimentTrial(experiment_id=experiment.id, backtest_run_id=research.id, trial_key='fixture', ordinal=1,
                status='completed', sample_kind='out_of_sample', cost_scenario='base', params_hash='fixture',
                window_start=date(2024, 1, 2), window_end=date(2024, 1, 3))
            db.add(trial); db.flush()
            for run, source in ((research, 'research'), (manual, 'manual')):
                db.add(BacktestJob(run_id=run.id, source=source, status='completed', experiment_trial_id=trial.id if source == 'research' else None))
                db.add(PortfolioSnapshot(run_id=run.id, ts=datetime.now(UTC), cash=100, equity=100))
                db.add(Transaction(strategy_id=strategy.id, run_id=run.id, instrument_id=instrument.id,
                    ts=datetime.now(UTC), symbol='CLEANUP', side='BUY', qty=1, price=10))
            db.flush()

    def test_cleanup_constraints_preservation_and_repeated_execution(self):
        before = reset.preflight(self.connection)
        self.assertEqual(before['tables']['research_task_drafts']['count'], 1)
        after = reset.apply(self.connection, before)
        self.assertEqual(after['preserved'], before['preserved'])
        self.assertFalse(any(item['count'] for item in after['tables'].values()))
        self.assertEqual(self.connection.scalar(text('SELECT count(*) FROM portfolio_snapshots')), 1)
        self.assertEqual(self.connection.scalar(text('SELECT count(*) FROM transactions')), 1)
        self.assertEqual(self.connection.scalar(text('SELECT count(*) FROM instruments')), 1)
        self.assertEqual(reset.apply(self.connection, after)['fingerprint'], after['fingerprint'])
        for field in ('project_id', 'research_kind'):
            self.assertEqual(self.connection.scalar(text("SELECT is_nullable FROM information_schema.columns WHERE table_name='research_topics' AND column_name=:field"), {'field': field}), 'NO')

    def test_failure_rolls_back_rows_and_schema(self):
        before = reset.preflight(self.connection)
        with self.assertRaises(DBAPIError):
            with self.connection.begin_nested():
                original = reset.CONSTRAINT_SQL
                with patch.object(reset, 'CONSTRAINT_SQL', original + " SELECT nonexistent_cleanup_function();"):
                    reset.apply(self.connection, before)
        self.assertEqual(reset.preflight(self.connection)['fingerprint'], before['fingerprint'])
        self.assertEqual(self.connection.scalar(text("SELECT is_nullable FROM information_schema.columns WHERE table_name='research_topics' AND column_name='project_id'")), 'YES')

    def test_changed_records_and_active_work_are_rejected(self):
        before = reset.preflight(self.connection)
        self.connection.execute(text("UPDATE research_topics SET title='Changed' WHERE id=:id"), {'id': self.topic_id})
        with self.assertRaisesRegex(RuntimeError, 'changed'):
            reset.apply(self.connection, before)
        self.connection.execute(text("UPDATE experiment_trials SET status='running'"))
        with self.assertRaisesRegex(RuntimeError, 'Active'):
            reset.apply(self.connection, reset.preflight(self.connection))

    def test_reference_from_an_external_table_blocks_cleanup(self):
        self.connection.execute(text('CREATE TABLE cleanup_external_reference (topic_id VARCHAR(64) REFERENCES research_topics(id) ON DELETE CASCADE)'))
        with self.assertRaisesRegex(RuntimeError, 'external table'):
            reset.preflight(self.connection)
