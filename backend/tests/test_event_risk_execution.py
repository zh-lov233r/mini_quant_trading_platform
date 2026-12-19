from datetime import date, timedelta
import unittest
from unittest.mock import patch

from src.services.event_risk_execution import (EventRiskPolicy, compile_event_risk,
    verify_event_risk_context, _hash)


def calendar():
    days = [date(2025, 11, 1) + timedelta(days=i) for i in range(100)]
    return [{"date": str(day), "opens_at": f"{day}T14:30:00+00:00",
        "closes_at": f"{day}T21:00:00+00:00"} for day in days if day.weekday() < 5]


def revision(**changes):
    return {"event_id": "trial-result", "revision": 1, "instrument_id": 1,
        "event_type": "clinical_result", "earliest_date": "2025-12-15",
        "latest_date": "2025-12-15", "date_precision": "day", "lifecycle": "expected",
        "actual_date": None, "source_published_at": "2025-11-06T12:00:00+00:00",
        "source_url": "https://example.test/official", 'source_authority': 'issuer',
        'source_excerpt': 'Expected trial results', 'source_sha256': 'evidence-hash', 'title': 'Trial',
        'symbol': 'S01', 'id': 'event-revision', 'current_revision': 1, 'status': 'approved',
        'recorded_at': '2026-11-01T12:00:00+00:00', 'reviewed_at': '2026-11-02T12:00:00+00:00',
        'review_reason': 'Verified', 'withdrawn_at': None, 'withdrawal_reason': None, **changes}


def context(events):
    events = [{k: v for k, v in item.items() if k != 'current_revision'} for item in events]
    snapshot = {"date_start": "2025-11-20", "date_end": "2025-12-31",
        "instrument_ids": [1], "coverage": {"qualified": True,
            'counts': {'known_events': int(bool(events)), 'covered_no_event': int(not events), 'unknown': 0}}, "events": events}
    from src.event_risk.service import digest
    snapshot["sha256"] = digest(snapshot)
    result = {"policy": EventRiskPolicy().model_dump(), "snapshot": snapshot, "sessions": calendar()}
    result["gates"] = compile_event_risk(snapshot, result["sessions"], result["policy"])
    result["sha256"] = _hash(result)
    return result


class EventRiskExecutionTests(unittest.TestCase):
    def gates(self, events):
        return {date.fromordinal(row["date_ordinal"]): row for row in context(events)["gates"]}

    def test_five_sessions_and_pre_window_exit_preserve_next_open(self):
        gates = self.gates([revision()])
        self.assertNotIn(date(2025, 12, 3), gates)
        self.assertTrue(gates[date(2025, 12, 4)]["exit_position"])
        self.assertTrue(gates[date(2025, 12, 4)]["block_entry"])
        self.assertTrue(gates[date(2025, 12, 5)]["block_entry"])
        self.assertEqual(gates[date(2025, 12, 5)]["ranges"][0][0], date(2025, 12, 8).toordinal())

    def test_late_publication_never_rewrites_prior_sessions(self):
        gates = self.gates([revision(source_published_at="2025-12-11T22:00:00+00:00")])
        self.assertNotIn(date(2025, 12, 11), gates)
        self.assertTrue(gates[date(2025, 12, 12)]["exit_position"])

    def test_postponement_remains_blocked_and_resolution_waits_two_complete_sessions(self):
        postponed = revision(revision=2, earliest_date="2026-01-15", latest_date="2026-01-15",
            source_published_at="2025-12-11T12:00:00+00:00")
        gates = self.gates([revision(), postponed])
        self.assertTrue(gates[date(2025, 12, 31)]["block_entry"])
        resolved = revision(revision=3, lifecycle="resolved", actual_date="2025-12-12",
            source_published_at="2025-12-12T22:00:00+00:00")
        gates = self.gates([revision(), postponed, resolved])
        self.assertTrue(gates[date(2025, 12, 15)]["block_entry"])
        self.assertFalse(gates[date(2025, 12, 16)]["block_entry"])
        self.assertNotIn(date(2025, 12, 17), gates)

    def test_intraday_result_day_is_not_a_complete_session(self):
        resolved = revision(revision=2, lifecycle="resolved", actual_date="2025-12-11",
            source_published_at="2025-12-11T19:00:00+00:00")
        gates = self.gates([revision(), resolved])
        self.assertTrue(gates[date(2025, 12, 12)]["block_entry"])
        self.assertFalse(gates[date(2025, 12, 15)]["block_entry"])

    def test_missing_coverage_and_forged_gates_rejected(self):
        frozen = context([])
        frozen["snapshot"]["coverage"]["qualified"] = False
        with self.assertRaisesRegex(ValueError, "event_coverage_incomplete"):
            compile_event_risk(frozen["snapshot"], frozen["sessions"], frozen["policy"])
        frozen = context([revision()])
        frozen["gates"][0]["exit_position"] = False
        with self.assertRaisesRegex(ValueError, "fingerprint_mismatch"):
            verify_event_risk_context(frozen, [1], date(2025, 12, 1), date(2025, 12, 31))
        frozen["sha256"] = _hash({k: v for k, v in frozen.items() if k != "sha256"})
        with self.assertRaisesRegex(ValueError, "gate_mismatch"):
            verify_event_risk_context(frozen, [1], date(2025, 12, 1), date(2025, 12, 31))

    def test_empty_verified_events_have_no_gates(self):
        self.assertEqual(context([])["gates"], [])

    def test_early_close_and_result_publication_are_ordered_by_official_calendar(self):
        frozen = context([revision(source_published_at="2025-12-05T19:00:00+00:00")])
        for row in frozen['sessions']:
            if row['date'] == '2025-12-05':
                row['closes_at'] = '2025-12-05T18:00:00+00:00'
        gates = compile_event_risk(frozen['snapshot'], frozen['sessions'], frozen['policy'])
        self.assertNotIn(date(2025, 12, 5).toordinal(), [row['date_ordinal'] for row in gates])
        self.assertIn(date(2025, 12, 8).toordinal(), [row['date_ordinal'] for row in gates])

    def test_inner_snapshot_fingerprint_is_verified(self):
        frozen = context([revision()])
        frozen['snapshot']['events'][0]['source_url'] = 'https://example.test/changed'
        frozen['sha256'] = _hash({k: v for k, v in frozen.items() if k != 'sha256'})
        with self.assertRaisesRegex(ValueError, 'event_snapshot_fingerprint_mismatch'):
            verify_event_risk_context(frozen, [1], date(2025, 12, 1), date(2025, 12, 31))

    def test_month_window_uses_earliest_date_without_inventing_actual_result_day(self):
        gates = self.gates([revision(earliest_date='2025-12-01', latest_date='2025-12-31',
            date_precision='month')])
        self.assertEqual(gates[date(2025, 11, 20)]['ranges'][0][0], date(2025, 11, 24).toordinal())
        self.assertTrue(gates[date(2025, 12, 31)]['block_entry'])

    def test_pre_open_result_allows_that_full_session_to_count(self):
        gates = self.gates([revision(), revision(revision=2, lifecycle='resolved', actual_date='2025-12-11',
            source_published_at='2025-12-11T12:00:00+00:00')])
        self.assertTrue(gates[date(2025, 12, 11)]['block_entry'])
        self.assertFalse(gates[date(2025, 12, 12)]['block_entry'])

    def test_withdrawal_or_source_revision_blocks_new_execution_without_replacing_snapshot(self):
        from src.services.event_risk_execution import require_current_event_snapshot
        from src.event_risk.service import EventRiskError
        frozen = context([revision()])
        old_sha = frozen['snapshot']['sha256']
        with patch('src.event_risk.service.freeze_snapshot', return_value={'sha256': 'changed'}):
            with self.assertRaisesRegex(EventRiskError, 'changed after approval'):
                require_current_event_snapshot(object(), frozen)
        self.assertEqual(frozen['snapshot']['sha256'], old_sha)

    def test_report_metadata_and_source_page_read_frozen_revision(self):
        from types import SimpleNamespace
        from uuid import UUID
        from src.api.backtests import _event_risk_summary, get_backtest_event_risk
        frozen = context([revision()])
        run = SimpleNamespace(id=UUID('10000000-0000-0000-0000-000000000001'),
            config_snapshot={'event_risk_context': frozen},
            summary_metrics={'event_risk_blocked_entries': 4, 'event_risk_exit_signals': 1},
            window_start=date(2025, 11, 20), window_end=date(2025, 12, 31))
        self.assertEqual(_event_risk_summary(run).model_dump()['blocked_entries'], 4)
        with patch('src.api.backtests._get_run_with_strategy', return_value=(run, 'strategy')), \
                patch('src.research.service.guard_window'):
            page = get_backtest_event_risk(run.id, limit=1, offset=0, db=object())
        self.assertEqual(page.total, 1)
        self.assertEqual(page.items[0].source_sha256, 'evidence-hash')
        self.assertEqual(page.event_risk.context_sha256, frozen['sha256'])


class NativeEventRiskTests(unittest.TestCase):
    def setup_data(self):
        import quant_kernel
        from test_native_backtest_kernel import NativeBacktestKernelTests
        helpers = NativeBacktestKernelTests()
        days = [date.fromisoformat(row["date"]) for row in calendar()
            if "2025-11-20" <= row["date"] <= "2025-12-31"]
        data = helpers._dataset([(day, {"S01": helpers._momentum_snapshot(day, 1, signal=True)}) for day in days])
        return quant_kernel, data, helpers._runtime(), days

    def test_event_exit_before_window_charges_normal_costs(self):
        kernel, data, runtime, _ = self.setup_data()
        result = kernel.run_backtest(data, runtime, {"initial_cash": 1000,
            "commission_bps": 100, "commission_min": 1, "slippage_bps": 100,
            "event_risk": context([revision()])})
        trades = result.trades
        self.assertEqual(list(trades["side"]), [1, -1])
        self.assertEqual(date.fromordinal(int(trades["execution_date_ordinal"][1])), date(2025, 12, 5))
        self.assertEqual(trades["reason"][1], "event_risk_exit")
        self.assertAlmostEqual(float(trades["price"][1]), 9.9)
        self.assertAlmostEqual(result.summary["total_fees"], sum(trades["fee"]))
        self.assertGreater(result.summary["event_risk_blocked_entries"], 0)

    def test_no_events_preserve_all_ledger_values(self):
        kernel, data, runtime, _ = self.setup_data()
        original = kernel.run_backtest(data, runtime, {"initial_cash": 1000})
        guarded = kernel.run_backtest(data, runtime, {"initial_cash": 1000, "event_risk": context([])})
        import numpy as np
        for name, values in original.trades.items():
            np.testing.assert_equal(values, guarded.trades[name])
        self.assertEqual(original.summary, {k: v for k, v in guarded.summary.items() if not k.startswith("event_risk_")})

    def test_next_session_buy_blocked_before_blackout_starts(self):
        kernel, data, runtime, _ = self.setup_data()
        result = kernel.run_backtest(data, runtime, {"initial_cash": 1000,
            "start_date": date(2025, 12, 5), "event_risk": context([revision()])})
        self.assertEqual(result.summary["trade_count"], 0)
        self.assertGreater(result.summary["event_risk_blocked_entries"], 0)

    def test_new_buy_during_pre_window_clearance_cannot_enter_on_last_safe_session(self):
        kernel, data, runtime, _ = self.setup_data()
        result = kernel.run_backtest(data, runtime, {"initial_cash": 1000,
            "start_date": date(2025, 12, 4), "event_risk": context([revision()])})
        self.assertEqual(result.summary['trade_count'], 0)
        self.assertGreater(result.summary['event_risk_blocked_entries'], 0)

    def test_chunk_boundary_preserves_frozen_event_exit_and_metadata(self):
        from test_native_backtest_kernel import NativeBacktestKernelTests
        helpers = NativeBacktestKernelTests()
        kernel, data, runtime, _ = self.setup_data()
        options = {'initial_cash': 1000, 'event_risk': context([revision()])}
        full = kernel.run_backtest(data, runtime, options)
        chunked = helpers._chunked_result(data, runtime, split_after=date(2025, 12, 4), options=options)
        helpers._assert_results_equal(full, chunked)
        import json
        exit_index = list(full.signals['reason']).index('event_risk_exit')
        metadata = json.loads(full.signals['metadata_json'][exit_index])
        self.assertEqual(metadata['event_risk'][0]['event_id'], 'trial-result')
        self.assertEqual(metadata['event_risk'][0]['revision'], 1)

    def test_support_resistance_event_exit_keeps_native_audit_serializable(self):
        import json
        import quant_kernel
        from test_native_backtest_kernel import NativeBacktestKernelTests
        from src.services.strategy_registry import normalize_strategy_params
        helper = NativeBacktestKernelTests()
        dates = [date(2025, 1, day) for day in (1, 2, 3, 6, 7)]
        ohlc = [(102.5, 103, 102, 102.5), (102, 103, 100.5, 102),
            (102, 104, 101, 103), (102, 104, 101, 103), (102, 104, 101, 103)]
        days = []
        for day, (open_, high, low, close) in zip(dates, ohlc):
            bar = helper._momentum_snapshot(day, 1)
            bar.update(open=open_, high=high, low=low, close=close, close_unadjusted=close,
                volume=100, volume_sma_20=100, atr_14=1, dollar_volume_20=100_000_000)
            days.append((day, {'S01': bar}))
        data = helper._dataset(days)
        zones = []
        for role, center in [('support', 100), ('resistance', 106)]:
            zones.append({'zone_key': role, 'effective_from': '2024-12-01', 'effective_to': None,
                'source_kind': 'low' if role == 'support' else 'high', 'role': role, 'status': 'active',
                'center': center, 'lower': center - 1, 'upper': center + 1, 'atr': 2,
                'anchor_session_index': 0, 'anchor_center': center, 'anchor_lower': center - 1,
                'anchor_upper': center + 1, 'slope_per_session': 0, 'fit_residual_atr': 0,
                'recency_weight': 0, 'last_inside': False, 'pivot_keys': [role + ':1', role + ':2'],
                'pivot_count': 2, 'touch_count': 2, 'first_pivot_date': '2024-12-01',
                'last_pivot_date': '2024-12-20', 'valid_from': '2024-12-23'})
        data.sidecar['support_resistance_hydration'] = {'1': {'zone_timeline': zones,
            'regime_timeline': [{'version': 1, 'effective_from': '2024-01-01', 'regime': 'uptrend',
                'lower_zone_key': 'support', 'upper_zone_key': 'resistance', 'reason_code': 'fixture',
                'evidence': {'reason_code': 'fixture'}}]}}
        frozen = context([revision(earliest_date='2025-01-15', latest_date='2025-01-15',
            source_published_at='2024-12-01T12:00:00+00:00')])
        frozen['snapshot'].update(date_start='2025-01-02', date_end='2025-01-07')
        frozen['sessions'] = []
        for index in range(70):
            day = date(2024, 12, 1) + timedelta(days=index)
            if day.weekday() < 5:
                frozen['sessions'].append({'date': str(day), 'opens_at': f'{day}T14:30:00+00:00',
                    'closes_at': f'{day}T21:00:00+00:00'})
        frozen['gates'] = compile_event_risk(frozen['snapshot'], frozen['sessions'], frozen['policy'])
        runtime = {'strategy_type': 'support_resistance', 'params': normalize_strategy_params('support_resistance',
            {'signal': {'min_strength_score': 0}, 'universe': {'symbols': ['S01'], 'selection_mode': 'manual'}})}
        result = quant_kernel.run_backtest(data, runtime, {'initial_cash': 10000,
            'start_date': date(2025, 1, 2), 'end_date': date(2025, 1, 7), 'event_risk': frozen})
        self.assertEqual(list(result.trades['side']), [1, -1])
        self.assertEqual(result.trades['reason'][1], 'event_risk_exit')
        self.assertEqual(date.fromordinal(int(result.trades['execution_date_ordinal'][1])), date(2025, 1, 7))
        metadata = json.loads(result.signals['metadata_json'][-1])
        self.assertIn('event_risk', metadata)
        json.dumps(metadata, allow_nan=False)


class EventRiskResearchFlowTests(unittest.TestCase):
    from backend.tests.test_research_controller import ResearchControllerTests as _Fixture
    setUp = _Fixture.setUp
    tearDown = _Fixture.tearDown
    save = _Fixture.save
    start = _Fixture.start

    def test_approval_policy_and_snapshot_reach_job_without_changing_strategy_params(self):
        from sqlalchemy import select
        from uuid import UUID
        from src.models.tables import ResearchExperiment, ExperimentTrial, BacktestJob, StrategyRun, ResearchPlan
        from src.research.backtests import submit_backtest
        from src.research.service import plan_preview, ResearchError
        frozen = context([revision()])
        self.payload.update(event_risk=frozen['policy'],
            in_sample={'startDate': '2025-11-20', 'endDate': '2025-12-10'},
            out_of_sample={'startDate': '2025-12-11', 'endDate': '2025-12-31'})
        self.preflight.return_value = {**self.preflight.return_value, 'event_risk_context': frozen}
        step = self.start()
        experiment = self.db.get(ResearchExperiment, step.experiment_id)
        self.assertEqual(experiment.run_manifest['eventRiskContext'], frozen)
        trial = self.db.scalar(select(ExperimentTrial).where(ExperimentTrial.experiment_id == experiment.id))
        with patch('src.event_risk.service.freeze_snapshot', return_value=frozen['snapshot']):
            saved = submit_backtest(self.db, self.topic['id'], step.id, str(trial.id), 'submit-event-test')
        job = self.db.get(BacktestJob, UUID(saved['job_id']))
        run = self.db.get(StrategyRun, job.run_id)
        self.assertEqual(job.payload['event_risk_context'], frozen)
        self.assertEqual(run.config_snapshot['event_risk_context'], frozen)
        self.assertEqual(job.payload['runtime_params_override'], trial.params)
        self.assertNotIn('event_risk', trial.params)
        plan = self.db.get(ResearchPlan, step.plan_id)
        self.assertNotIn('event_risk_context', plan_preview(plan)['snapshot']['preflight'])
        self.assertEqual(plan.snapshot['preflight']['event_risk_context'], frozen)
        another = self.db.scalar(select(ExperimentTrial).where(ExperimentTrial.experiment_id == experiment.id,
            ExperimentTrial.id != trial.id))
        experiment.run_manifest = {k: v for k, v in experiment.run_manifest.items() if k != 'eventRiskContext'}
        with self.assertRaisesRegex(ResearchError, 'Approved event risk context is missing'):
            submit_backtest(self.db, self.topic['id'], step.id, str(another.id), 'missing-events')


if __name__ == "__main__":
    unittest.main()
