import copy
import json
import os
from datetime import date
from pathlib import Path
import shutil
import tempfile
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session

from backend.tests.research_fixtures import create_project
from backend.tests.test_research_controller import plan_payload
from src.codex.scope import actor
from src.models.tables import (AITask, Base, ExperimentTrial, ResearchAudit, ResearchExperiment,
    ResearchPlan, ResearchStep, StockBasket, Strategy, StrategyRun)
from src.research import frozen_replay, service as s
from src.research.artifact_dataset import prepared_for_experiment
from src.research.controller import start_step
from src.research.schemas import PlanDraft, TopicCreate
from src.services.market_data_maintenance_service import load_market_data_maintenance_state, MarketDataMaintenanceError
from src.services.prepared_dataset_service import build_prepared_dataset_manifest, prepared_dataset_key
from src.services.strategy_registry import build_strategy_catalog


class FrozenReplayTests(TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine, expire_on_commit=False)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        env = patch.dict(os.environ, {'QUANT_ENGINEERING_ROOT': str(self.root)})
        env.start(); self.addCleanup(env.stop)
        catalog = next(x for x in build_strategy_catalog() if x['strategy_type'] == 'mean_reversion')
        self.strategy = Strategy(strategy_key='replay-fixture', name='Fixture', strategy_type='mean_reversion',
            params=copy.deepcopy(catalog['defaults']), status='draft', version=1, algorithm_revision=catalog['algorithm_revision'])
        basket = StockBasket(name='Replay fixture', symbols=['AAPL'], status='active')
        self.db.add_all([self.strategy, basket]); self.db.flush()
        self.project_id = create_project(self.db)
        topic = s.create_topic(self.db, self.topic_payload('Original'), 'original-topic')
        self.db.commit()
        preflight = {'status': 'ready', 'checks': [], 'scope_fingerprint': 'original-frozen-scope'}
        with patch('src.research.service.freeze_universe', side_effect=lambda db, draft, universe: {**universe, 'instrumentIds': [1]}), \
                patch('src.research.preflight.check_plan', return_value=preflight):
            saved = s.save_plan(self.db, topic['id'], PlanDraft.model_validate(plan_payload(basket.id, self.strategy.id)), 'save')
            self.db.commit()
            s.approve_plan(self.db, topic['id'], saved['plan_id'], 'approve')
            self.db.commit()
            self.plan = s.get(self.db, ResearchPlan, saved['plan_id'])
            step = self.db.scalar(select(ResearchStep).where(ResearchStep.plan_id == self.plan.id))
            start_step(self.db, s.get(self.db, s.ResearchTopic, topic['id']), step)
        self.source = self.db.get(ResearchExperiment, step.experiment_id)
        self.source.status, step.status = 'completed', 'completed'
        self.trials = list(self.db.scalars(select(ExperimentTrial).where(ExperimentTrial.experiment_id == self.source.id)))
        manifest = build_prepared_dataset_manifest(strategy_type='research_frozen', universe=self.plan.snapshot['universe'],
            instrument_ids=[1], coverage_date_range=(date(2023, 1, 1), date(2024, 12, 31)),
            requested_date_range=(date(2024, 1, 2), date(2024, 12, 31)), universe_policy=None)
        manifest.update(research_scope_fingerprint='original-frozen-scope', research_warmup_days=0)
        directory = self.root / 'datasets' / str(self.source.id)
        (directory / '0').mkdir(parents=True)
        hashes = {}
        for name in ('integers.npy', 'floats.npy', 'sidecar.json'):
            path = directory / '0' / name
            path.write_bytes(b'fixture: identity checks only, never executed')
            hashes['0/' + name] = frozen_replay.digest(path)
        metadata = {'manifest': manifest, 'chunks': ['0'], 'hashes': hashes,
            'key': prepared_dataset_key(manifest), 'content_sha256': s.canonical_hash(hashes)}
        (directory / 'metadata.json').write_text(json.dumps(metadata))
        self.prepared = {key: metadata[key] for key in ('manifest', 'key', 'content_sha256')}
        self.prepared['artifact_dataset_path'] = str(directory)
        self.source.run_manifest = {**self.source.run_manifest, 'preparedDataset': self.prepared}
        for trial in self.trials:
            run = StrategyRun(strategy_id=self.strategy.id, strategy_version=1, mode='backtest', status='completed',
                window_start=trial.window_start, window_end=trial.window_end, initial_cash=100000,
                summary_metrics={'research_data_fingerprint': self.prepared['content_sha256']})
            self.db.add(run); self.db.flush()
            trial.status, trial.backtest_run_id = 'completed', run.id
        self.topic = s.create_topic(self.db, self.topic_payload('Replay'), 'replay-topic')
        self.db.commit()

    def topic_payload(self, title):
        return TopicCreate(project_id=self.project_id, research_kind='new_strategy', title=title,
            question='Replay exact frozen candidate', source_type='strategy', source_id=self.strategy.id)

    def replay(self, ids=None):
        return frozen_replay.create_frozen_replay(self.db, topic_id=self.topic['id'],
            source_experiment_id=self.source.id, source_trial_ids=ids or [item.id for item in self.trials],
            idempotency_key='frozen-replay')

    def test_replay_uses_old_files_without_live_preflight_and_is_idempotent(self):
        with patch('src.research.preflight.check_plan', side_effect=AssertionError('must not reread live market inputs')):
            result = self.replay()
            self.db.commit()
            self.assertEqual(result, self.replay())
        plan = self.db.get(ResearchPlan, result['plan_id'])
        experiment = self.db.get(ResearchExperiment, UUID(result['experiment_id']))
        trials = list(self.db.scalars(select(ExperimentTrial).where(ExperimentTrial.experiment_id == experiment.id)))
        self.assertEqual(len(trials), 4)
        self.assertEqual({row.params_hash for row in trials}, {self.trials[0].params_hash})
        self.assertEqual({(t.sample_kind, t.cost_scenario, t.window_start, t.window_end, s.canonical_hash(t.cost_config)) for t in trials},
            {(t.sample_kind, t.cost_scenario, t.window_start, t.window_end, s.canonical_hash(t.cost_config)) for t in self.trials})
        self.assertEqual(experiment.parent_experiment_id, self.source.id)
        self.assertEqual(experiment.run_manifest['approved_input_fingerprint'], 'original-frozen-scope')
        self.assertEqual(result['source_dataset'], self.prepared)
        self.assertEqual(plan.snapshot['approval_origin']['source_experiment_id'], str(self.source.id))
        self.assertEqual(plan.spec['persist_level'], 'full')
        self.assertEqual(plan.spec['search_policy']['maxTrials'], 5)
        self.assertFalse(plan.snapshot['knowledge_extraction']['enabled'])
        self.assertEqual(self.db.get(ResearchStep, result['step_id']).status, 'running')
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ResearchAudit).where(ResearchAudit.tool == 'frozen_replay')), 1)
        self.assertEqual(self.db.scalar(select(AITask).where(AITask.topic_id == self.topic['id'])).status, 'completed')

    def test_rejects_duplicate_or_modified_source_cells(self):
        with self.assertRaisesRegex(s.ResearchError, 'distinct'):
            self.replay([self.trials[0].id] * 4)
        self.trials[0].cost_config = {**self.trials[0].cost_config, 'slippageBps': 999}
        with self.assertRaisesRegex(s.ResearchError, 'costs'):
            self.replay()

    def test_missing_replay_directory_never_rebuilds_from_live_inputs(self):
        result = self.replay()
        experiment = self.db.get(ResearchExperiment, UUID(result['experiment_id']))
        with patch('src.research.artifact_dataset.MarketDatasetPipeline') as pipeline:
            with self.assertRaises(s.ResearchError) as raised:
                prepared_for_experiment(self.db, experiment)
            self.assertEqual(raised.exception.code, 'frozen_replay_dataset_missing')
            pipeline.assert_not_called()

    def test_repackaged_snapshot_with_same_scope_cannot_replace_approved_bytes(self):
        result = self.replay()
        experiment = self.db.get(ResearchExperiment, UUID(result['experiment_id']))
        target = self.root / 'datasets' / str(experiment.id)
        shutil.copytree(self.prepared['artifact_dataset_path'], target)
        prepared_for_experiment(self.db, experiment)
        metadata_path = target / 'metadata.json'
        original_bytes = metadata_path.read_bytes()
        metadata_path.write_bytes(original_bytes + b'\n')
        with self.assertRaisesRegex(s.ResearchError, 'source approval'):
            prepared_for_experiment(self.db, experiment)
        metadata = json.loads(original_bytes)
        altered_file = target / '0/integers.npy'
        altered_file.write_bytes(b'repackaged content with a self-consistent new hash')
        metadata['hashes']['0/integers.npy'] = frozen_replay.digest(altered_file)
        metadata['content_sha256'] = s.canonical_hash(metadata['hashes'])
        metadata_path.write_text(json.dumps(metadata))
        with self.assertRaisesRegex(s.ResearchError, 'source approval'):
            prepared_for_experiment(self.db, experiment)

    def test_rejects_unapproved_source_and_current_algorithm_change(self):
        self.plan.approved_at = None
        with self.assertRaisesRegex(s.ResearchError, 'approved'):
            self.replay()
        self.db.rollback()
        with patch('src.research.frozen_replay.s.catalog_entry', return_value={'algorithm_revision': -1}):
            with self.assertRaisesRegex(s.ResearchError, 'revision'):
                self.replay()

    def test_rejects_tampered_snapshot_and_changed_scope(self):
        self.source.run_manifest = {**self.source.run_manifest, 'approved_input_fingerprint': 'live-current-scope'}
        with self.assertRaisesRegex(s.ResearchError, 'snapshot'):
            self.replay()
        self.db.rollback()
        (Path(self.prepared['artifact_dataset_path']) / '0/integers.npy').write_bytes(b'changed')
        with self.assertRaisesRegex(s.ResearchError, 'content changed'):
            self.replay()

    def test_current_maintenance_seals_and_model_approval_stay_blocked(self):
        state = load_market_data_maintenance_state(self.db)
        state.status = 'failed'; self.db.flush()
        with self.assertRaises(MarketDataMaintenanceError):
            self.replay()
        self.db.rollback()
        with patch('src.research.frozen_replay.guard_frozen_windows', side_effect=s.ResearchError('sealed_holdout', 'sealed')):
            with self.assertRaisesRegex(s.ResearchError, 'sealed'):
                self.replay()
        token = actor.set({'topic_id': self.topic['id']})
        try:
            with self.assertRaisesRegex(s.ResearchError, 'operator-only'):
                self.replay()
        finally:
            actor.reset(token)
