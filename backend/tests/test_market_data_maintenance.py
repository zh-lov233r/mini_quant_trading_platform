from __future__ import annotations

from datetime import date
import unittest
import uuid

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from src.models.tables import (
    BacktestJob,
    Base,
    ResearchExperiment,
    Strategy,
    StrategyRun,
    SupportResistanceMaterialization,
)
from src.services.backtest_job_service import enqueue_backtest_job
from src.services.market_data_maintenance_service import (
    MarketDataMaintenanceError,
    acquire_market_data_read_lock,
    active_market_data_work_counts,
    assert_market_data_submission_allowed,
    begin_market_data_draining,
    begin_market_data_update,
    finish_market_data_maintenance,
    invalidate_support_resistance_materializations,
    load_market_data_maintenance_state,
    compact_quality_report,
)


class MarketDataMaintenanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.strategy = Strategy(
            strategy_key="maintenance-test",
            name="maintenance-test",
            strategy_type="trend",
            version=1,
            params={},
            status="draft",
        )
        self.db.add(self.strategy)
        self.db.commit()

    def tearDown(self) -> None:
        self.db.close()
        self.engine.dispose()

    def _run(self) -> StrategyRun:
        run = StrategyRun(
            strategy_id=self.strategy.id,
            strategy_version=1,
            mode="backtest",
            status="queued",
            window_start=date(2025, 1, 1),
            window_end=date(2025, 1, 2),
            initial_cash=100_000,
        )
        self.db.add(run)
        self.db.flush()
        return run

    def test_draining_rejects_new_manual_work_but_existing_work_can_finish(self) -> None:
        existing_run = self._run()
        existing_job = enqueue_backtest_job(
            self.db,
            run=existing_run,
            payload={"strategy_id": str(self.strategy.id)},
        )
        experiment = ResearchExperiment(
            research_topic_id="workflow-1",
            idempotency_key="maintenance-experiment",
            status="running",
            spec={},
            run_manifest={},
            progress={},
            report={},
        )
        self.db.add(experiment)
        self.db.commit()

        owner = uuid.uuid4()
        begin_market_data_draining(self.db, owner)
        self.db.commit()
        with self.assertRaises(MarketDataMaintenanceError):
            assert_market_data_submission_allowed(self.db)
        with self.assertRaises(MarketDataMaintenanceError):
            enqueue_backtest_job(
                self.db,
                run=self._run(),
                payload={"strategy_id": str(self.strategy.id)},
            )
        self.db.rollback()
        self.assertEqual(
            active_market_data_work_counts(self.db),
            {"backtest_jobs": 1, "research_experiments": 1, "signal_scans": 0},
        )

        existing_job.status = "completed"
        existing_run.status = "completed"
        experiment.status = "completed"
        self.db.commit()
        begin_market_data_update(self.db, owner, market="US")
        self.db.commit()
        self.assertEqual(load_market_data_maintenance_state(self.db).status, "updating")

    def test_failed_maintenance_stays_blocked_until_successful_rerun(self) -> None:
        first_owner = uuid.uuid4()
        begin_market_data_draining(self.db, first_owner)
        finish_market_data_maintenance(self.db, first_owner, error=RuntimeError("quality failed"))
        self.db.commit()

        with self.assertRaises(MarketDataMaintenanceError):
            assert_market_data_submission_allowed(self.db)
        with self.assertRaises(MarketDataMaintenanceError):
            acquire_market_data_read_lock(self.db)

        second_owner = uuid.uuid4()
        begin_market_data_draining(self.db, second_owner)
        begin_market_data_update(self.db, second_owner, market="US")
        finish_market_data_maintenance(self.db, second_owner,
            quality_report={'validation_scope':'full','status':'PASS','global_full':{'status':'PASS'}})
        self.db.commit()
        assert_market_data_submission_allowed(self.db)

    def test_invalidation_preserves_history_and_allows_new_current_row(self) -> None:
        common = {
            "cache_key": "a" * 64,
            "algorithm_version": "pivot-slope-regime-v3",
            "detector_params": {},
            "universe_hash": "b" * 64,
            "symbols": ["AAA"],
            "coverage_start": date(2025, 1, 1),
            "coverage_end": date(2025, 1, 31),
            "price_semantics": "forward_adjusted",
            "status": "completed",
        }
        first = SupportResistanceMaterialization(**common)
        self.db.add(first)
        self.db.commit()

        self.assertEqual(invalidate_support_resistance_materializations(self.db), 1)
        self.db.add(SupportResistanceMaterialization(**common))
        self.db.commit()
        self.assertEqual(
            self.db.query(SupportResistanceMaterialization).count(),
            2,
        )
        self.db.refresh(first)
        self.assertIsNotNone(first.invalidated_at)

    def test_forward_only_ready_requires_explicit_consumer_scope_and_retains_full_failure(self):
        owner = uuid.uuid4()
        begin_market_data_draining(self.db, owner)
        begin_market_data_update(self.db, owner, market='US')
        report = {'status': 'PASS', 'validation_scope': 'forward_only', 'global_full': {'status': 'FAIL'}}
        with self.assertRaisesRegex(MarketDataMaintenanceError, 'successful quality report'):
            finish_market_data_maintenance(self.db, owner, validation_scope='forward_only')
        state = finish_market_data_maintenance(self.db, owner, validation_scope='forward_only', quality_report=report)
        self.db.commit()
        self.assertEqual((state.status, state.validation_scope), ('ready', 'forward_only'))
        self.assertEqual(state.quality_report['global_full']['status'], 'FAIL')
        for gate in (assert_market_data_submission_allowed, acquire_market_data_read_lock):
            with self.subTest(gate=gate.__name__):
                with self.assertRaisesRegex(MarketDataMaintenanceError, 'full validation'):
                    gate(self.db)
                gate(self.db, required_scope='forward_only')
        next_owner = uuid.uuid4()
        begin_market_data_draining(self.db, next_owner)
        self.assertEqual(state.validation_scope, 'forward_only')
        acquire_market_data_read_lock(self.db, allow_draining=True, required_scope='forward_only')
        begin_market_data_update(self.db, next_owner, market='US')
        finish_market_data_maintenance(self.db, next_owner, error=RuntimeError('FA quality failed'),
            validation_scope='forward_only', quality_report={'status': 'FAIL'})
        with self.assertRaisesRegex(MarketDataMaintenanceError, 'failed'):
            acquire_market_data_read_lock(self.db, required_scope='forward_only')

    def test_quality_summary_is_bounded_json_safe_and_preserves_full_failure(self):
        report={'checked_at':date(2026,10,4),'status':'PASS','validation_scope':'forward_only',
            'corporate_action_issues':[], 'unsupported_legacy':[{'id':i} for i in range(24)],
            'global_full':{'status':'FAIL','corporate_action_issues':[{'id':i} for i in range(27)],
                'unsupported_legacy':[{'id':i} for i in range(24)]},
            'excluded_non_dependency':{'count':30,'source_fingerprint':'source','items':[{'id':i} for i in range(30)]}}
        summary=compact_quality_report(report)
        self.assertEqual(summary['checked_at'],'2026-10-04');self.assertEqual(summary['global_full']['status'],'FAIL')
        self.assertEqual(len(summary['global_full']['corporate_action_issues']),20)
        self.assertEqual(summary['excluded_non_dependency']['count'],30)
        self.assertEqual(summary['truncated']['global_corporate_action_issues'],7)
        self.assertEqual(summary['truncated']['excluded_non_dependency'],10)
        self.assertEqual(len(summary['unsupported_legacy']),20)
        self.assertEqual(summary['truncated']['unsupported_legacy'],4)
        self.assertEqual(summary['global_full']['unsupported_legacy'],summary['unsupported_legacy'])
        self.assertEqual(compact_quality_report(summary), summary)
        self.assertEqual(len(report['global_full']['corporate_action_issues']), 27)


if __name__ == "__main__":
    unittest.main()
