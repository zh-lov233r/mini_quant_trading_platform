"""Opt-in device smoke tests. Synthetic sessions do not certify market coverage."""
from datetime import date
from unittest import TestCase
import copy
import os

import numpy as np
import quant_kernel
from src.services.prepared_dataset_service import PREPARED_FLOAT_INDEX as F
from src.services.research_experiment_service import canonical_hash
from backend.tests import test_native_nine_strategy_golden as golden
from src.research import service
from src.research.schemas import GpuSearch
from src.research.batch_search import score_arrays, score_gpu, training_events, rank_scores, restore_screen, training_metrics, rolling_adjustments


class ReviewTests(TestCase):
    def test_budget_diversity_replay_and_event_floor(self):
        search = GpuSearch(mode="gpu", top_k=1, min_events=2, max_prefix_calls=1000, rerank_factor=3)
        scores = [dict(params_hash=k, events=3, score=v) for k, v in
                  zip("abcdef", [2., 2., 2., 1., 1., 1.])]
        scores.append(dict(params_hash="g", events=1, score=10.))
        calls = []
        def evaluate(key):
            calls.append(key)
            value, fills = {"a": (.1, 3), "d": (.3, 1), "e": (.4, 2)}[key]
            return value, fills, .05, [value]
        ranked = rank_scores(scores, search, evaluate, strategy_type="trend")
        self.assertEqual(calls, ["a", "d", "e"])
        self.assertEqual(ranked[0]["params_hash"], "e")
        self.assertEqual(rank_scores(scores[::-1], search, strategy_type="trend"), ranked)
        scores[1]["training_return"] = .5
        with self.assertRaises(service.ResearchError):
            rank_scores(scores, search, strategy_type="trend")

    def test_rolling_rank_uses_disjoint_labels_and_learns_both_directions(self):
        # Window 2 overlaps both 1 and 3. Only 1 -> 3 can train the slope.
        first = [0., 1., 2., 3.]
        for last, sign in [([2., 0., 1., 3.], 1), ([1., 3., 2., 0.], -1), ([1.] * 4, 0)]:
            windows = np.array([first, first, last]).T
            np.testing.assert_allclose(rolling_adjustments(windows, 8),
                                       sign * np.array([.25, -.25, -.75, .75]))

    def test_frequency_coverage_and_rolling_promotion_replay(self):
        search = GpuSearch(mode="gpu", top_k=10, min_events=1, max_prefix_calls=1000, rerank_factor=4)
        rows = [dict(params_hash=str(i), score=.01, events=i//10+1) for i in range(50)]
        calls = []
        def evaluate(key):
            calls.append(key)
            i = int(key)
            return i/100, 1, .02, [i/100, .1-i/500, abs(25-i)/100]
        ranked = rank_scores(rows, search, evaluate, strategy_type="mean_reversion")
        self.assertEqual(len(calls), 40)
        self.assertEqual([sum(r["events"] == n for r in ranked) for n in range(1, 6)], [10, 8, 5, 7, 10])
        self.assertEqual((ranked[9]["params_hash"], ranked[9]["selected_by"]), ("0", "rolling"))
        self.assertAlmostEqual(ranked[9]["rolling_adjustment"], 1.21875)
        self.assertNotIn("selected_by", ranked[10])
        self.assertTrue(all(abs(r["rolling_adjustment"]) <= 1.25 for r in ranked))
        self.assertEqual(ranked, rank_scores(copy.deepcopy(rows[::-1]), search, strategy_type="mean_reversion"))

    def test_windows_use_continuous_equity_and_include_initial_drawdown(self):
        curve = [80.] * 20 + [120.] * 20 + [100.] * 20
        total, fills, drawdown, windows = training_metrics(curve, 100., 4)
        self.assertEqual((total, fills), (0., 4))
        self.assertAlmostEqual(drawdown, .2)
        np.testing.assert_allclose(windows, [.2, .25])
        self.assertEqual(training_metrics([100., 110.], 100., 1)[3], [110 / 100 - 1])
        with self.assertRaises(service.ResearchError):
            training_metrics([100., np.nan], 100., 1)

    def test_quality_ties_diversity_and_zero_trades(self):
        search = GpuSearch(mode="gpu", top_k=2, min_events=1, max_prefix_calls=1000)
        rows = [dict(params_hash=k, events=n, score=.01) for k, n in zip("abcd", (10,10,9,7))]
        metrics = {"a": (.4, 2, .1, [.2,.2]), "b": (.3, 3, .1, [.2,.2]),
                   "c": (.1, 1, .05, [.18,.25]), "d": (0., 0, .2, [0.,0.])}
        ranked = rank_scores(rows, search, metrics.__getitem__, strategy_type="trend")
        self.assertEqual([r["params_hash"] for r in ranked], list("acbd"))
        self.assertAlmostEqual(rows[0]["quality_score"], (.75 + .5 + .875 + .5)/4)
        self.assertEqual([x.get("selected_by") for x in ranked], ["return","diversity",None,None])
        self.assertEqual(ranked, rank_scores(copy.deepcopy(rows[::-1]), search, strategy_type="trend"))
        rows[1]["window_returns"] = [0.]
        with self.assertRaises(service.ResearchError):
            rank_scores(rows, search, strategy_type="trend")

    def test_exploration_balances_reviews_and_replays_from_training_only(self):
        search = GpuSearch(mode="gpu", top_k=4, min_events=3, max_prefix_calls=1000, rerank_factor=2)
        gains = dict(a=.10, b=.09, c=.08, d=-.9, f=.02, g=.01, h=-.1, i=-.3)
        for kind, reasons, score in (
            ("mean_reversion", ["return"] + ["exploration"] * 3, (13/14 + 2/7 + 3/7 + 2/7)/4),
            ("trend", ["return", "quality", "window", "window"], (13/14 + .5 + .34375)/3),
        ):
            with self.subTest(strategy=kind):
                rows = [dict(params_hash=k, events=n, score=v) for k, n, v in
                        [(k, 10, .2) for k in "abcde"] + [(k, 8, .1) for k in "fghij"] + [("x", 2, 1.)]]
                calls = []
                def evaluate(key):
                    calls.append(key)
                    return gains[key], int(key != "d"), .4, [gains[key], .01]
                ranked = rank_scores(rows, search, evaluate, strategy_type=kind)
                self.assertEqual(calls, list("afbgchdi"))
                self.assertEqual([r["params_hash"] for r in ranked[:4]], list("abci"))
                self.assertEqual([r["selected_by"] for r in ranked[:4]], reasons)
                windows = [r["selected_window"] for r in ranked if "selected_window" in r]
                self.assertEqual(windows, [2, 1] if kind == "trend" else [])
                self.assertAlmostEqual(rows[8]["exploration_score"], score)
                self.assertNotIn("exploration_score", rows[3])
                self.assertNotIn("rolling_adjustment", ranked[0])
                self.assertEqual(ranked, rank_scores(copy.deepcopy(rows[::-1]), search, strategy_type=kind))
                self.assertNotIn("selected_by", rows[-1])

    def test_mean_reversion_size_uses_grid_before_event_filter(self):
        search = GpuSearch(mode="gpu", top_k=4, min_events=2, max_prefix_calls=1000)
        def evaluate(key):
            return .1, 1, .05, [.03, .04]
        for size, expected in ((100, (.5 + .125 + .75 + .5)/4), (101, (.5 + .125)/2)):
            rows = [dict(params_hash=str(i), events=n, score=.1)
                    for i, n in enumerate([2, 3, 4, 5] + [1]*(size-4))]
            rank_scores(rows, search, evaluate, strategy_type="mean_reversion")
            self.assertAlmostEqual(rows[0]["exploration_score"], expected)

    def test_small_grid_event_excess_can_break_a_training_tie(self):
        search = GpuSearch(mode="gpu", top_k=4, min_events=1, max_prefix_calls=1000)
        rows = [dict(params_hash=k, events=10, score=float(i)) for i, k in enumerate("abcde")]
        def evaluate(key):
            return .05, 4, .02, [.01, .02]
        ranked = rank_scores(rows, search, evaluate, strategy_type="mean_reversion")
        self.assertEqual([r["params_hash"] for r in ranked[:4]], list("aedc"))
        self.assertAlmostEqual(rows[4]["exploration_score"], (.5 + .5 + .9)/4)

    def test_repeated_training_summaries_wait_until_distinct_outcomes_are_covered(self):
        search = GpuSearch(mode="gpu", top_k=4, min_events=1, max_prefix_calls=1000)
        values = dict(a=.4, b=.4, c=.4, d=.3, e=.1)
        rows = [dict(params_hash=k, events=5, score=.01) for k in values]
        def evaluate(key):
            value = values[key]
            return value, 2, .02, [value, .01]
        ranked = rank_scores(rows, search, evaluate, strategy_type="v_reversal")
        self.assertEqual([r["params_hash"] for r in ranked], list("adebc"))
        self.assertEqual([r.get("selected_by") for r in ranked],
                         ["return", "quality", "window", "exploration", None])

    def test_short_mean_reversion_history_retains_quality_review(self):
        search = GpuSearch(mode="gpu", top_k=4, min_events=1, max_prefix_calls=1000)
        rows = [dict(params_hash=k, events=8, score=.1) for k in "abcde"]
        def evaluate(key):
            value = (ord(key) - ord("a")) / 100
            return value, 1, .01, [value]
        ordered = rank_scores(rows, search, evaluate, strategy_type="mean_reversion")
        self.assertEqual([r["params_hash"] for r in ordered[:4]], list("edcb"))
        self.assertEqual([r["selected_by"] for r in ordered[:4]], ["return"]*2+["diversity"]*2)

    def test_validation_champion_ties_and_gate_losses_use_the_full_grid(self):
        from backend.utils.benchmark_training_search import validation_metrics
        reference = {"b": (.3, 3), "a": (.3, 4), "c": (.2, 1), "d": (.1, 2), "e": (0., 0)}
        result = validation_metrics(reference, 4, set("bcde"), set("bde"), ["a"], [], ["b", "e"])
        self.assertFalse(result["first_after"])
        self.assertTrue(result["any_first_after"])
        self.assertIsNone(result["unique_first_after"])
        self.assertIsNone(result["unique_first_in_pool"])
        reference["b"] = (.25, 3)
        unique = validation_metrics(reference, 4, set(reference), set(reference), [], [], ["b", "e"])
        self.assertTrue(unique["unique_first_in_pool"])
        self.assertIs(unique["unique_first_after"], False)
        self.assertEqual(unique["unique_first_missed_at"], "ranking")
        self.assertEqual((result["tied_first"], result["distinct_returns"]), (2, 4))
        self.assertEqual([result[k] for k in ("missed_min_events", "missed_review", "missed_ranking",
                                              "retained_after")], [1, 1, 1, 1])
        self.assertEqual(result["random_expected_hits"], 1.6)

    def test_resume_requires_exact_input_and_completed_group(self):
        payload = dict(groups=1, identity="id", scores=[dict(params_hash="x", score=.1, events=3)],
                       excluded={}, reviews={})
        partial = dict(payload=payload, digest=canonical_hash(payload))
        self.assertEqual(restore_screen(partial, "id", [["x"], ["y"]])[0], 1)
        for identity, groups in [("changed", [["x"]]), ("id", [["x", "y"]])]:
            with self.assertRaises(service.ResearchError):
                restore_screen(partial, identity, groups)
        payload["scores"][0]["score"] = 1.
        with self.assertRaises(service.ResearchError):
            restore_screen(partial, "id", [["x"]])


class BatchGpuTests(TestCase):
    def setUp(self):
        if os.environ.get("QUANT_GPU_TEST") != "1":
            self.skipTest("requires CUDA and QUANT_GPU_TEST=1")

    def test_stable_device_sort_and_tile_boundaries(self):
        values = np.arange(65537)
        events = np.column_stack((values % 101, (values % 31 - 15)/32.))
        limits = np.arange(0, 102, 5)
        result = score_arrays(events, limits, batch_size=7)
        for threshold, (count, score) in zip(limits, result, strict=True):
            selected = events[events[:,0] >= threshold,1]
            self.assertEqual((count, score), (len(selected), selected.mean()))

    def test_threshold_tie_and_empty(self):
        self.assertEqual(score_gpu([(30., .125), (70., .25)], [30., 70., 90.]),
                         [(2, .1875), (1, .25), (0, None)])
        self.assertEqual(score_gpu([], [0.]), [(0, None)])

    def test_two_market_native_ledgers_and_screening(self):
        fixture = golden.NativeNineStrategyGoldenTests()
        fixture.setUp()
        for market in ("US", "CN"):
            for kind, dataset, runtime in fixture._cases():
                with self.subTest(market=market, strategy=kind):
                    if market == "CN":
                        symbols = [f"{i+1:06d}.SZ" for i in range(len(dataset.sidecar["symbols"]))]
                        dataset.sidecar.update(symbols=symbols, exchanges=["XSHE"])
                        runtime["params"]["universe"] = {"symbols": symbols, "selection_mode": "manual"}
                    if kind == "support_resistance":
                        # Match the trading fixture from test_strategy_family_postgres.
                        runtime["params"]["signal"].update(pivot_left_bars=1,pivot_right_bars=1,bounce_confirmation_atr=.1)
                        runtime["params"]["risk"].update(min_reward_risk=.5,stop_loss_atr=.5)
                        dataset.sidecar.pop("support_resistance_hydration")
                        cycle = np.array([101,100.5,102,104,106,104,102,101.5])
                        day_index = dataset.integers[:,3] - dataset.integers[:,3].min()
                        opens, closes = cycle[(day_index-1)%8], cycle[day_index%8]
                        for field, values in {"open":opens, "high":np.maximum(opens,closes)+.5,
                                "low":np.minimum(opens,closes)-.5, "close":closes,
                                "close_unadjusted":closes}.items():
                            dataset.floats[:,F[field]] = values
                    # Pattern fixtures omit the feature from the preceding synthetic warmup.
                    column = dataset.floats[:, F["ret_60d"]]
                    if np.isnan(column).all():
                        column[:] = -0.25
                    sessions = sorted({date.fromordinal(int(day)).isoformat() for day in dataset.integers[:,3]})
                    members = sorted(set(map(int, dataset.integers[:,1])))
                    thresholds = [0., 1., 5., 20., 50., 100.]
                    events = training_events(dataset, sessions, members, members[0], None,
                        copy.deepcopy(runtime), None, lambda: None)
                    scores = score_gpu(events, thresholds)
                    self.assertEqual(scores, score_gpu(events, thresholds[:2])+score_gpu(events, thresholds[2:]))
                    self.assertEqual(scores[0][0], len(events))
                    self.assertTrue(events)
                    formal = {}
                    rows = []
                    candidates = {}
                    for threshold, (count, score) in zip(thresholds, scores, strict=True):
                        candidate = copy.deepcopy(runtime)
                        candidate["params"]["signal"]["min_strength_score"] = threshold
                        key = canonical_hash(candidate["params"])
                        result = quant_kernel.run_backtest(dataset, candidate, {})
                        formal[key] = (candidate, float(result.equity["equity"][-1]), fixture._fingerprint(result))
                        rows.append(dict(params_hash=key, events=count, score=score))
                        candidates[key] = candidate
                    leaders = sorted(formal, key=lambda k:(-formal[k][1], k))[:2]
                    def evaluate(key):
                        result = quant_kernel.run_backtest(dataset, candidates[key], {})
                        return training_metrics(result.equity["equity"], 100000., len(result.trades["session_index"]))
                    search = GpuSearch(mode="gpu",top_k=2,min_events=1,max_prefix_calls=10000)
                    old = rank_scores(rows, search.model_copy(update={"rerank_factor":1}), strategy_type=kind)
                    baseline = [x["params_hash"] for x in old[:2]]
                    kept = [x["params_hash"] for x in rank_scores(rows, search, evaluate, strategy_type=kind)[:2]]
                    self.assertGreaterEqual(len(set(leaders)&set(kept)), len(set(leaders)&set(baseline)))
                    tradable = [k for k in sorted(formal,key=lambda k:(-formal[k][1], k))
                                if formal[k][2]["trades"]["rows"]][:2]
                    traded = sum(bool(row[2]["trades"]["rows"]) for row in formal.values())
                    self.assertGreater(traded, 0)
                    print(market, kind, "events", len(events), "traded", traded, "kept", len(kept),
                          "old", len(set(leaders)&set(baseline))/2, "traded_recall",
                          len(set(tradable)&set(kept))/len(tradable), "recall", len(set(leaders)&set(kept))/2, "first", leaders[0] in kept, flush=True)
                    for key in kept:
                        candidate, _, expected = formal[key]
                        replay = quant_kernel.run_backtest(dataset, candidate, {})
                        self.assertEqual(expected, fixture._fingerprint(replay))
