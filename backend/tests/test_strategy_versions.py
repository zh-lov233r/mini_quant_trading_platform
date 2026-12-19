from backend.tests.research_fixtures import create_project
import copy
import unittest
from datetime import date
from uuid import uuid4
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from src.api.strategies import (
    _to_strategy_out, delete_strategy, rename_strategy, StrategyRename,
    StrategyStatusUpdate, update_strategy_status,
)
from src.models.tables import Base, Strategy, StrategyRun, StrategyAllocation, ResearchTopic, ResearchTaskDraft
from src.services.strategy_registry import build_runtime_payload, MEAN_REVERSION_DEFAULTS
from src.services.strategy_service import (
    create_independent_strategy, derive_strategy_version, set_current_strategy,
    StrategyCreateConflictError, StrategyNameConflictError,
)


class StrategyVersionTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite+pysqlite:///:memory:')
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.original = create_independent_strategy(self.db, name='Research strategy',
            strategy_type='mean_reversion', params=copy.deepcopy(MEAN_REVERSION_DEFAULTS),
            description='', idempotency_key='initial')

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def derive(self, key='version'):
        params = copy.deepcopy(self.original.params)
        params['signal']['lookback_window'] = 10
        return derive_strategy_version(self.db, self.original.id, params=params,
            description='', idempotency_key=key)

    def test_same_name_never_implicitly_creates_a_family_version(self):
        with self.assertRaises(StrategyNameConflictError):
            create_independent_strategy(self.db, name=self.original.name,
                strategy_type='mean_reversion', params=self.original.params,
                description='', idempotency_key='another')

    def test_derived_version_is_immutable_and_selection_keeps_fixed_references(self):
        run = StrategyRun(id=uuid4(), strategy_id=self.original.id, strategy_version=1,
            mode='backtest', status='completed', window_start=date(2025, 1, 1),
            window_end=date(2025, 2, 1))
        allocation = StrategyAllocation(strategy_id=self.original.id, portfolio_name='paper', allocation_pct=1)
        self.db.add_all([run, allocation]); self.db.commit()
        newer = self.derive()
        self.assertEqual(newer.version, 2)
        self.assertEqual(newer.parent_strategy_id, self.original.id)
        self.assertEqual(newer.status, 'draft')
        self.assertFalse(newer.is_current)
        self.assertEqual(self.original.params['signal']['lookback_window'], 20)
        self.assertEqual(self.derive().id, newer.id)
        set_current_strategy(self.db, newer.id)
        set_current_strategy(self.db, newer.id)
        self.db.expire_all()
        current = list(self.db.scalars(select(Strategy).where(Strategy.is_current.is_(True))))
        self.assertEqual([s.id for s in current], [newer.id])
        self.assertEqual(run.strategy_id, self.original.id)
        self.assertEqual(allocation.strategy_id, self.original.id)
        self.assertEqual(run.strategy_version, 1)
        with self.assertRaises(StrategyCreateConflictError):
            derive_strategy_version(self.db, self.original.id, params=self.original.params,
                description='', idempotency_key='version')

    def test_history_reads_exact_snapshot_and_unknown_algorithm_cannot_execute(self):
        historical = Strategy(strategy_key='history', name='History', strategy_type='mean_reversion',
            params={'historical_only': 1}, algorithm_revision=None)
        self.db.add(historical); self.db.commit()
        with patch('src.services.strategy_registry.normalize_strategy_params', side_effect=AssertionError('history must not normalize')):
            out = _to_strategy_out(historical)
            self.assertEqual(out.params, {'historical_only': 1})
            self.assertEqual(out.execution_unavailable_reason, 'algorithm_revision_unknown')
            with self.assertRaisesRegex(ValueError, 'algorithm_revision_unknown'):
                build_runtime_payload(historical)
        historical.algorithm_revision = 999
        self.db.commit()
        with self.assertRaisesRegex(ValueError, 'algorithm_revision_unavailable'):
            build_runtime_payload(historical)

    def test_family_rename_and_version_status_do_not_rewrite_rules(self):
        newer = self.derive()
        rename_strategy(newer.id, StrategyRename(name='Renamed family'), db=self.db)
        self.db.expire_all()
        self.assertEqual(self.original.name, 'Renamed family')
        self.assertEqual(newer.name, 'Renamed family')
        self.assertEqual(newer.strategy_key, 'Research strategy')
        update_strategy_status(self.original.id, StrategyStatusUpdate(status='archived'), db=self.db)
        self.assertEqual(newer.status, 'draft')
        self.assertEqual(self.original.params['signal']['lookback_window'], 20)

    def test_verified_integration_can_derive_from_an_unavailable_algorithm(self):
        installed_revision = self.original.algorithm_revision
        original_params = copy.deepcopy(self.original.params)
        self.original.algorithm_revision = 999
        self.db.commit()
        with self.assertRaisesRegex(ValueError, 'algorithm_revision_unavailable'):
            self.derive()
        with self.assertRaisesRegex(ValueError, 'not installed'):
            derive_strategy_version(self.db, self.original.id, params=original_params,
                description='', idempotency_key='unavailable', verified_algorithm_revision=998)
        saved = derive_strategy_version(self.db, self.original.id, params=original_params,
            description='', idempotency_key='verified', verified_algorithm_revision=installed_revision)
        self.assertEqual(saved.algorithm_revision, installed_revision)
        self.assertEqual(saved.parent_strategy_id, self.original.id)
        self.assertEqual(self.original.algorithm_revision, 999)
        self.assertEqual(self.original.params, original_params)

    def test_referenced_version_cannot_be_deleted_or_close_broker_positions(self):
        self.derive()
        with patch('src.api.strategies.inspect_strategy_delete_broker_positions') as inspect_broker:
            with self.assertRaises(HTTPException) as error:
                delete_strategy(self.original.id, close_positions=True, db=self.db)
        self.assertEqual(error.exception.status_code, 409)
        self.assertIn('strategy_version_referenced', error.exception.detail)
        inspect_broker.assert_not_called()

    def test_task_draft_reference_prevents_delete_before_topic_promotion(self):
        for kind in ('new_strategy', 'improve_strategy'):
            with self.subTest(kind=kind):
                draft = ResearchTaskDraft(project_id=create_project(self.db), initial_text='Understand this version',
                    research_kind=kind, subjects=[{'kind': 'strategy', 'id': str(self.original.id),
                        'strategy_snapshot': {'id': str(self.original.id)}}])
                self.db.add(draft); self.db.commit()
                with patch('src.api.strategies.inspect_strategy_delete_broker_positions') as inspect_broker:
                    with self.assertRaises(HTTPException) as error:
                        delete_strategy(self.original.id, close_positions=False, db=self.db)
                self.assertEqual(error.exception.status_code, 409)
                inspect_broker.assert_not_called()
                self.db.delete(draft); self.db.commit()

    def test_baseline_reference_without_source_metadata_prevents_delete(self):
        self.db.add(ResearchTopic(project_id=create_project(self.db), title='Improve rules', question='Why?',
            research_kind='improve_strategy', baseline_strategy_id=self.original.id))
        self.db.commit()
        with patch('src.api.strategies.inspect_strategy_delete_broker_positions') as inspect_broker:
            with self.assertRaises(HTTPException) as error:
                delete_strategy(self.original.id, close_positions=False, db=self.db)
        self.assertEqual(error.exception.status_code, 409)
        inspect_broker.assert_not_called()


if __name__ == '__main__':
    unittest.main()
