from datetime import date, timedelta
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
from unittest import TestCase
from unittest.mock import patch
import numpy as np
import quant_kernel
from src.research.signal_schemas import SignalStudyPlan, SignalStatistics
from src.research.signal_statistics import infer, holm
from src.research.signal_execution import execute, labels_for_event, prefix_dataset
from src.services.prepared_dataset_service import PreparedDataset, PREPARED_DATE_SENTINEL
from backend.tests import test_native_nine_strategy_golden as golden


class SignalStatisticsTests(TestCase):
    def test_all_event_description_retains_duplicates_without_changing_inference(self):
        sessions = ['2020-01-02', '2020-01-03', '2020-01-06']
        events = [{'definition_key': 'a', 'direction': 'bullish', 'origin_date': day,
            'included': index == 0, 'labels': {str(h): {'excess': value} for h in (1, 5, 10, 20, 40)}}
            for index, (day, value) in enumerate(zip(sessions, [.1, -.2, None]))]
        rows = infer(events, sessions, ['a', 'empty'], ['bullish'], SignalStatistics(), max_cells=1000000)['hypotheses']
        self.assertEqual(rows[0]['all_events']['count'], 2)
        self.assertAlmostEqual(rows[0]['all_events']['mean'], -.05)
        self.assertAlmostEqual(rows[0]['all_events']['median'], -.05)
        self.assertEqual(rows[0]['all_events']['positive_fraction'], .5)
        self.assertEqual((rows[0]['count'], rows[0]['mean']), (1, .1))
        self.assertEqual(rows[-1]['all_events'], {'count': 0, 'mean': None, 'median': None, 'positive_fraction': None})

    def test_event_weights_calendar_dependence_and_frozen_family(self):
        sessions = [(date(2010, 1, 1) + timedelta(days=offset)).isoformat() for offset in range(800)]
        events = []
        for index, day in enumerate(sessions):
            # Unequal daily counts must not turn into equal-weight daily or block means.
            for _ in range(1 + index % 3):
                excess = 0.02 + 0.04 * np.sin(index / 40)
                events.append({"definition_key": "a", "direction": "bullish", "origin_date": day,
                    "included": True, "labels": {str(h): {"excess": float(excess)} for h in (1, 5, 10, 20, 40)}})
        result = infer(events, sessions, ["a", "no_events"], ["bullish"], SignalStatistics(), max_cells=100000000)
        primary = result["hypotheses"][3]
        self.assertAlmostEqual(primary["mean"], np.mean([item["labels"]["20"]["excess"] for item in events]))
        self.assertEqual(result["family_size"], 10)
        duplicated = infer(events + events, sessions, ["a", "no_events"], ["bullish"], SignalStatistics(), max_cells=100000000)
        for field in ("mean", "lower95", "upper95", "p_value", "adjusted_p_value"):
            self.assertAlmostEqual(primary[field], duplicated["hypotheses"][3][field])
        self.assertEqual(result, infer(events, sessions, ["a", "no_events"], ["bullish"], SignalStatistics(), max_cells=100000000))
        self.assertEqual(holm({"a": .01, "b": .04, "c": .03}), {"a": .03, "c": .06, "b": .06})
        self.assertEqual(holm({"a": .01, "missing": None})["a"], .02)
        self.assertEqual(result["hypotheses"][-1]["inference_status"], "insufficient")

    def test_constant_effect_with_float_accumulation_is_insufficient_at_its_own_scale(self):
        sessions = [(date(2010, 1, 1) + timedelta(days=offset)).isoformat() for offset in range(800)]
        events = [{"definition_key": "constant", "direction": "bullish", "origin_date": day,
            "included": True, "labels": {str(h): {"excess": 1e-12} for h in (1, 5, 10, 20, 40)}}
            for index, day in enumerate(sessions) for _ in range(1 + index % 3)]
        result = infer(events, sessions, ["constant"], ["bullish"], SignalStatistics(), max_cells=100000000)
        for row in result['hypotheses']:
            self.assertEqual(row['inference_status'], 'insufficient')
            self.assertEqual(row['reasons'], ['empty_or_degenerate_resampling'])
            self.assertIsNone(row['p_value']); self.assertIsNone(row['lower95'])
        for index, event in enumerate(events):
            for label in event['labels'].values(): label['excess'] *= 1 + .2 * np.sin(index / 40)
        varying = infer(events, sessions, ['constant'], ['bullish'], SignalStatistics(), max_cells=100000000)
        self.assertTrue(all(row['inference_status'] == 'computed' for row in varying['hypotheses']))


class SignalExecutionTests(TestCase):
    def cached_case(self, directory, *, artifact=False, support=False):
        spec = SignalStudyPlan.model_validate({'name': 'Cached study', 'hypothesis': 'Frozen observation',
            'definitions': [{'key': 'candidate', 'name': 'Candidate', 'strategy_type': 'support_resistance' if support else 'trend'}],
            'basket_id': '00000000-0000-0000-0000-000000000001', 'window': {'startDate': '2020-01-02', 'endDate': '2020-01-03'},
            'benchmark_symbol': 'SPY'})
        definition = {'identity': {'runtime_artifact_id': 'approved-artifact'} if artifact else {},
            'runtime': {'strategy_type': 'support_resistance' if support else 'trend',
                'params': {'risk': {'market_filter_enabled': True, 'market_filter_symbol': 'SPY'}} if support else {}}}
        plan = SimpleNamespace(id='plan', topic_id='topic', spec=spec.model_dump(mode='json', by_alias=True),
            snapshot={'definitions': [definition], 'universe': {'sessions': ['2020-01-02', '2020-01-03'], 'holdout_sessions': []}})
        step = SimpleNamespace(id='step', step_type='experiment', input_manifest={})
        root = Path(directory).resolve() / 'signal-studies' / step.id; root.mkdir(parents=True)
        (root / 'payload.json').write_text('{}')
        return plan, step

    def test_cached_prepare_rechecks_revoked_artifact_before_reading_payload(self):
        from src.research.signal_execution import prepare
        from src.research.service import ResearchError
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {'QUANT_ENGINEERING_ROOT': temporary}):
            plan, step = self.cached_case(temporary, artifact=True)
            with patch('src.research.service.guard_window'), patch('src.research.artifact_runtime.require_artifact',
                    side_effect=ResearchError('runtime_unavailable', 'revoked')) as runtime:
                with self.assertRaisesRegex(ResearchError, 'revoked'): prepare(None, plan, step)
            runtime.assert_called_once_with(None, 'approved-artifact', 'topic')

    def test_cached_prepare_rechecks_auxiliary_seal_and_exact_scope(self):
        from src.research.signal_execution import prepare
        from src.research.service import ResearchError
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {'QUANT_ENGINEERING_ROOT': temporary}):
            plan, step = self.cached_case(temporary, support=True)
            with patch('src.research.service.guard_window', side_effect=[None, ResearchError('sealed_holdout', 'auxiliary sealed')]) as guard, \
                    patch('src.services.support_resistance_risk_service.load_support_risk_context') as context:
                with self.assertRaisesRegex(ResearchError, 'auxiliary sealed'): prepare(None, plan, step)
            self.assertEqual(guard.call_args.args[1], date(2020, 1, 2) - timedelta(days=1000))
            context.assert_not_called()
            with patch('src.research.service.guard_window'):
                with self.assertRaisesRegex(ResearchError, 'approved scope'): prepare(None, plan, step)

    def test_registered_category_requires_no_saved_strategy_and_freezes_full_budget(self):
        from src.research.signal_execution import validate_signal_plan
        from src.research.service import ResearchError
        plan = SignalStudyPlan.model_validate({"name": "Type-level research", "hypothesis": "Native daily trend",
            "definitions": [{"key": "trend", "name": "Trend", "strategy_type": "trend"}],
            "basket_id": "00000000-0000-0000-0000-000000000001",
            "window": {"startDate": "2020-01-01", "endDate": "2020-01-03"}, "benchmark_symbol": "SPY"})
        frozen = {"instrumentIds": [1], "benchmark_id": 2, "sessions": ["2020-01-02", "2020-01-03"],
            "holdout_sessions": [], "market": "US", "closes_at": {}}
        with patch('src.research.service.guard_window'):
            result = validate_signal_plan(None, 'test', plan, frozen_universe=frozen)
            self.assertIsNone(result['definitions'][0]['identity']['strategy_id'])
            self.assertEqual(result['definitions'][0]['identity']['build_id'], quant_kernel.BUILD_ID)
            self.assertEqual(result['initial_trial_count'], 2)
            self.assertEqual(result['statistic_cells'], 100000)
            with self.assertRaises(ResearchError):
                validate_signal_plan(None, 'test', plan.model_copy(update={'budget': plan.budget.model_copy(update={'max_prefix_calls': 1})}), frozen_universe=frozen)
        with patch('quant_kernel.observe_market') as native:
            with self.assertRaisesRegex(ResearchError, 'deadline'):
                execute({'spec': plan.model_dump(mode='json', by_alias=True), 'deadline': '2000-01-01T00:00:00+00:00'})
            native.assert_not_called()

    def test_horizon_timing_missing_split_and_bearish_labels(self):
        sessions = [(date(2020, 1, 1) + timedelta(days=i)).isoformat() for i in range(8)]
        rows = {day: {"instrument_id": 1, "open": 100., "close": 110., "high": 112., "low": 98., "delisted_at": None} for day in sessions}
        benchmark = {day: {"instrument_id": 2, "open": 100., "close": 102.} for day in sessions}
        event = {"origin_date": sessions[0], "instrument_id": 1, "direction": "bullish"}
        labels = labels_for_event(event, rows, benchmark, sessions, [])
        self.assertEqual(labels["1"]["entry_date"], sessions[1]); self.assertEqual(labels["1"]["exit_date"], sessions[1])
        self.assertAlmostEqual(labels["1"]["excess"], .08)
        for invalid in (0., -100., float('inf'), float('nan')):
            changed = {**benchmark, sessions[1]: {**benchmark[sessions[1]], 'open': invalid}}
            missing = labels_for_event(event, rows, changed, sessions, [])["1"]
            self.assertEqual(missing['status'], 'missing_benchmark'); self.assertIsNone(missing['excess'])
            self.assertAlmostEqual(missing['return'], .1)
        self.assertEqual(labels["10"]["status"], "right_censored")
        incomplete_path = labels_for_event(event, {day: row for day, row in rows.items() if day != sessions[3]}, benchmark, sessions, [])["5"]
        self.assertEqual(incomplete_path['status'], 'ok')
        self.assertAlmostEqual(incomplete_path['return'], .1)
        self.assertAlmostEqual(incomplete_path['excess'], .08)
        self.assertEqual(incomplete_path['path_status'], 'missing_path_price')
        self.assertIsNone(incomplete_path['mfe']); self.assertIsNone(incomplete_path['mae'])
        self.assertEqual(labels['5']['path_status'], 'complete')
        rows[sessions[5]]["close"] = 55.
        split = labels_for_event(event, rows, benchmark, sessions, [[sessions[5], 1, 2.]])
        self.assertAlmostEqual(split["5"]["return"], .10)
        self.assertAlmostEqual(labels_for_event({**event, "direction": "bearish"}, rows, benchmark, sessions, [])["1"]["excess"], -.08)
        del rows[sessions[5]]
        self.assertEqual(labels_for_event(event, rows, benchmark, sessions, [])["5"]["status"], "missing_exit_price")
        rows[sessions[0]]["delisted_at"] = date.fromisoformat(sessions[4])
        label = labels_for_event(event, rows, benchmark, sessions, [])["5"]
        self.assertEqual(label["status"], "delisted_exit_missing"); self.assertIsNone(label["excess"])

    def test_signal_prefix_starts_at_listing(self):
        helper = golden.NativeNineStrategyGoldenTests(); helper.setUp()
        _, dataset, _ = next(case for case in helper._cases() if case[0] == "trend")
        days = np.unique(dataset.integers[dataset.integers[:, 1] == 1, 3])
        values = dataset.integers.copy(order="F")
        values[:, 7] = days[1]
        prefix = prefix_dataset(PreparedDataset.opened(values, dataset.floats, dataset.sidecar),
                                date.fromordinal(int(days[1])), [1])
        self.assertEqual(prefix.integers[:, 3].tolist(), [days[1]])

    def test_prefix_removes_future_prices_symbols_actions_and_delisting(self):
        helper = golden.NativeNineStrategyGoldenTests(); helper.setUp()
        _, dataset, runtime = next(case for case in helper._cases() if case[0] == "trend")
        day = date.fromordinal(int(dataset.integers[0, 3]))
        values = dataset.integers.copy(order="F"); values[:, 8] = day.toordinal() + 50
        sidecar = dict(dataset.sidecar)
        sidecar["symbols"] = [*sidecar["symbols"], "FUTURE_NAME"]
        sidecar["corporate_actions"] = [[(day + timedelta(days=2)).isoformat(), 1, 2.]]
        prefix = prefix_dataset(PreparedDataset.opened(values, dataset.floats, sidecar), day, [1],
            {"market": {str(day.toordinal()): {"close": 1}, str(day.toordinal() + 1): {"close": 999}}})
        self.assertTrue(np.all(prefix.integers[:, 3] <= day.toordinal()))
        self.assertEqual(set(prefix.integers[:, 8]), {PREPARED_DATE_SENTINEL})
        self.assertNotIn("FUTURE_NAME", prefix.sidecar["symbols"])
        self.assertEqual(prefix.sidecar["corporate_actions"], [])
        self.assertEqual(set(prefix.sidecar["market_context"]["market"]), {str(day.toordinal())})
        self.assertTrue(quant_kernel.observe_market(prefix, runtime)["observations"])

    def test_actual_native_observation_to_frozen_evidence_and_progress(self):
        from src.research.artifact_runtime import digest
        helper = golden.NativeNineStrategyGoldenTests(); helper.setUp()
        _, dataset, runtime = next(case for case in helper._cases() if case[0] == "trend")
        sessions = [date.fromordinal(int(day)).isoformat() for day in np.unique(dataset.integers[:, 3])]
        spec = SignalStudyPlan.model_validate({"name": "Daily trend", "hypothesis": "Trend observations predict returns",
            "definitions": [{"key": "trend", "name": "Trend", "strategy_type": "trend", "params": runtime["params"]}],
            "basket_id": "00000000-0000-0000-0000-000000000001", "window": {"startDate": sessions[0], "endDate": sessions[-1]},
            "benchmark_symbol": "S02"})
        entry = next(item for item in quant_kernel.catalog() if item["strategy_type"] == "trend")
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {"QUANT_ENGINEERING_ROOT": temporary}):
            root = Path(temporary) / "case"; root.mkdir()
            np.save(root / "integers.npy", dataset.integers, allow_pickle=False)
            np.save(root / "floats.npy", dataset.floats, allow_pickle=False)
            (root / "sidecar.json").write_text(json.dumps(dataset.sidecar, default=str))
            (root / "contexts.json").write_text("{}")
            payload = {"step_id": "native-test", "phase": "exploratory", "directory": str(root),
                "spec": spec.model_dump(mode="json", by_alias=True), "window": spec.window.model_dump(mode="json", by_alias=True),
                "sessions": sessions, "dataset_sha256": "frozen-test", "hashes": {name: digest(root / name) for name in ("integers.npy", "floats.npy", "sidecar.json", "contexts.json")},
                "universe": {"instrumentIds": [1], "benchmark_id": 2, "closes_at": {day: day + "T21:00:00+00:00" for day in sessions}},
                "definitions": [{"key": "trend", "runtime": runtime, "params_hash": "frozen-params", "history_length": 0, "required_features": ["close"],
                    "identity": {"build_id": quant_kernel.BUILD_ID, "abi_version": quant_kernel.ABI_VERSION,
                        "kernel_version": quant_kernel.KERNEL_VERSION, "algorithm_revision": entry["algorithm_revision"]}}]}
            from src.research.service import canonical_hash
            payload['dataset_sha256'] = canonical_hash(payload['hashes'])
            progress = []; result = execute(payload, progress=progress.append)
            report = json.loads(Path(result["evidence"]["path"]).read_text())
            self.assertTrue(report["events"])
            self.assertEqual(report["events"][0]["origin_date"], sessions[0])
            self.assertEqual(report["events"][0]["observed_at"], sessions[0] + "T21:00:00+00:00")
            self.assertEqual(len(report["events"][0]["event_id"]), 64)
            self.assertEqual(len({event["event_id"] for event in report["events"]}), len(report["events"]))
            self.assertEqual(progress[-1]["prefix_calls"], len(sessions))
            self.assertEqual(progress[-1]["statistic_cells"], len(sessions) * 50000)
            self.assertEqual(result["evidence"]["sha256"], digest(result["evidence"]["path"]))
            repeated = execute(payload)
            self.assertEqual(json.loads(Path(repeated["evidence"]["path"]).read_text())["events"], report["events"])
