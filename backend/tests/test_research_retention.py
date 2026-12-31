"""Retention, verification approval and cleanup with local, synthetic research records."""
from unittest import TestCase
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select

from backend.tests import test_research_fixed_selection as fixtures
from src.api.explorations import retain
from src.models.tables import (
    AITask, BacktestJob, ExperimentCandidate, ExperimentTrial, ResearchRetention, ResearchStep, StrategyRun,
)
from src.research import service, workspace
from src.research.controller import tick
from src.research.schemas import AIResult, RetentionSelection
from src.services.backtest_job_service import delete_terminal_backtest_run
from src.services.exploration_catalog import visible_rows


class RetentionTests(TestCase):
    setUp = fixtures.FixedSelectionTests.setUp
    tearDown = fixtures.FixedSelectionTests.tearDown
    save = fixtures.FixedSelectionTests.save
    finish = fixtures.FixedSelectionTests.finish

    def study(self, *, authorize=False, positive=True, holdout=False):
        if holdout:
            self.payload['sealed_holdout'] = {'startDate': '2025-01-02', 'endDate': '2025-06-30'}
        plan_id = self.save()
        service.approve_plan(self.db, self.topic['id'], plan_id, 'approval', authorize,
                             analysis_budget={'max_auto_turns': 5, 'max_auto_tokens': 200, 'timeout_seconds': None})
        self.db.commit()
        tick(self.db)
        self.db.commit()
        first = self.db.scalar(select(ResearchStep).where(ResearchStep.plan_id == plan_id,
                                                       ResearchStep.sequence == 1))
        self.finish(first, positive=positive)
        self.first = first
        self.last = first
        if holdout and positive:
            tick(self.db)
            self.db.commit()
            self.last = self.finish(self.db.scalar(select(ResearchStep).where(
                ResearchStep.plan_id == plan_id, ResearchStep.step_type == 'holdout')))
        self.candidates = list(self.db.scalars(select(ExperimentCandidate).where(
            ExperimentCandidate.experiment_id == first.experiment_id, ExperimentCandidate.is_baseline.is_(False))))
        self.base = self.db.scalar(select(ExperimentCandidate.id).where(
            ExperimentCandidate.experiment_id == first.experiment_id, ExperimentCandidate.is_baseline.is_(True)))

    def conclude(self, selection=None):
        task = self.db.scalar(select(AITask).where(AITask.step_id == self.last.id))
        result = AIResult(version=task.version, outcome='conclude', analysis='Study is complete',
            evidence_refs=[f'quant://experiment/{self.last.experiment_id}/summary'], retention=selection)
        service.submit_result(self.db, task.id, result, 'conclude')
        self.db.commit()
        tick(self.db)
        self.db.commit()

    def test_candidate_scope_keeps_all_windows_and_control_without_selection_or_verification(self):
        self.study()
        selected = UUID(self.first.output_manifest['selection']['selected_candidate_id'])
        other = next(c.id for c in self.candidates if c.id != selected)
        self.conclude(dict(scope='candidate', candidate_ids=[other], reason='Counterexample'))
        marked = [r for r in visible_rows(self.db) if any(v['source'] == 'ai' for v in r['retention'])]
        self.assertEqual({r['candidate_id'] for r in marked}, {other, self.base})
        self.assertEqual(len(marked), 8)
        self.assertEqual(self.first.output_manifest['selection']['selected_candidate_id'], str(selected))
        self.assertIsNone(self.db.scalar(select(BacktestJob.id)))

    def test_manual_group_is_idempotent_rejects_foreign_candidates_and_protects_run(self):
        self.study()
        ids = [c.id for c in self.candidates]
        with self.assertRaisesRegex(HTTPException, 'belong'):
            retain(self.first.experiment_id, RetentionSelection(scope='candidate',
                candidate_ids=[uuid4()], reason='Foreign'), self.db)
        chosen = RetentionSelection(scope='related', candidate_ids=ids, reason='Check paired effect')
        for _ in range(2):
            retain(self.first.experiment_id, chosen, self.db)
        self.assertCountEqual(list(self.db.scalars(select(ResearchRetention.candidate_id))), [*ids, self.base])
        trial = self.db.scalar(select(ExperimentTrial).where(ExperimentTrial.candidate_id == self.base))
        run = StrategyRun(strategy_id=self.strategy.id, mode='backtest', status='completed', strategy_version=1)
        self.db.add(run)
        self.db.flush()
        trial.backtest_run_id = run.id
        self.db.commit()
        with self.assertRaisesRegex(ValueError, 'review is pending'):
            delete_terminal_backtest_run(self.db, run.id, expected_source='research')
        self.conclude()
        with self.assertRaisesRegex(ValueError, 'linked to protected evidence'):
            delete_terminal_backtest_run(self.db, run.id, expected_source='research')

    def test_manual_manifest_survives_delete(self):
        run = StrategyRun(strategy_id=self.strategy.id, mode='backtest', status='completed',
                          strategy_version=1, summary_metrics={'replay_manifest': 'a' * 64})
        self.db.add(run)
        self.db.commit()
        with self.assertRaisesRegex(ValueError, 'replay manifest'):
            delete_terminal_backtest_run(self.db, run.id, expected_source='manual')

    def test_adaptive_verification_ignores_retention_and_uses_one_ranked_candidate(self):
        del self.payload['selection_policy']
        self.study(authorize=True)
        best, other = sorted(self.candidates, key=lambda c: (c.pareto_rank, c.params_hash))
        self.conclude(dict(scope='candidate', candidate_ids=[other.id], reason='Unexpected result'))
        self.assertEqual(self.db.scalars(select(BacktestJob)).one().payload['candidate_id'], str(best.id))

    def test_automatic_verification_uses_frozen_winner_once_and_does_not_adopt(self):
        self.study(authorize=True, holdout=True)
        self.assertIsNone(self.db.scalar(select(BacktestJob)))
        self.conclude()
        tick(self.db)
        self.db.commit()
        job = self.db.scalars(select(BacktestJob)).one()
        self.assertEqual(job.payload['candidate_id'], self.last.output_manifest['source_candidate_id'])
        self.assertEqual(job.source, 'verification')
        self.assertIsNone(self.db.get(ExperimentCandidate, UUID(job.payload['candidate_id'])).promoted_strategy_id)
        history = workspace.plan_history(self.db, self.topic['id'])
        self.assertEqual(history['items'][0]['snapshot']['analysis_budget']['max_auto_tokens'], 200)
        self.assertEqual(history['items'][0]['auto_verification_status'], 'requested')

    def test_negative_result_protects_whole_experiment_but_consumes_no_verification(self):
        self.study(authorize=True, positive=False)
        self.conclude()
        records = list(self.db.scalars(select(ResearchRetention.candidate_id)
            .where(ResearchRetention.reason == 'none_qualified')))
        self.assertCountEqual(records, [self.base, *(c.id for c in self.candidates)])
        self.assertEqual(self.first.output_manifest['auto_verification'], 'no_champion')
        self.assertIsNone(self.db.scalar(select(BacktestJob)))

    def test_preview_preserves_report_and_run_dependencies_and_does_not_delete(self):
        from backend.utils import preview_replay_retention as inventory
        self.study()
        with TemporaryDirectory() as directory, patch.object(inventory, 'archive_root', return_value=Path(directory)):
            self.assertTrue(inventory.preview(self.db)['blocked'])
            self.conclude()
            root = Path(directory)
            (root / 'reports').mkdir()
            (root / 'reports' / 'report.json').write_text('{"manifest":"report"}', encoding='utf-8')
            self.db.add(StrategyRun(strategy_id=self.strategy.id, mode='backtest', status='completed',
                strategy_version=1, summary_metrics={'replay_manifest': 'original'}))
            self.db.flush()
            blobs = [root / (char * 64) for char in 'abcd']
            for path in blobs:
                path.write_bytes(b'xx')
            refs = {'report': set(blobs[:2]), 'original': set(blobs[1:3])}
            with patch.object(inventory, 'archive_files', side_effect=refs.__getitem__):
                audit = inventory.preview(self.db)
            self.assertEqual((audit['pinned_count'], audit['detached'], audit['detached_bytes']), (2, ['d'*64], 2))
            self.assertTrue(all(path.exists() for path in blobs))
