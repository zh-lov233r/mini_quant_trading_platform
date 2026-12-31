from datetime import date, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np

from backend.utils.train_parameter_ranker import confidence, fixture, labels, train
from src.research.batch_search import rank_scores
from src.research.parameter_ranker import model_for, regime, neighborhood, rerank, _spread
from src.research.schemas import GpuSearch


class ParameterRankerTests(TestCase):
    def test_confidence_shrinks_weak_evidence_and_weights_matching_regimes(self):
        self.assertEqual(confidence([], "range_normal"), .5)
        self.assertEqual(confidence([("up_normal", -.1)], "up_normal"), .5)
        history = [("up_normal", .1), ("down_high", -.1)]
        self.assertAlmostEqual(confidence(history, "up_normal"), .5 + .5 * .05 / .325)
        self.assertEqual(confidence(history, "down_high"), .5)
        self.assertEqual(confidence([("range_normal", .3)] * 4, "range_normal"), 1.)

    def test_neighborhood_does_not_skip_missing_levels_or_mix_fixed_settings(self):
        grid = {key: {"days": days, "mode": mode} for key, days, mode in
                [("a", 1, "x"), ("b", 2, "x"), ("c", 4, "x"), ("d", 7, "x"), ("e", 1, "y")]}
        rows = [dict(params_hash=k, quality_score=q) for k, q in zip("abde", [.2, .6, .4, .3])]
        scores = neighborhood(rows, grid, np.array([.125, .875, .625, .375]))
        self.assertEqual([r["neighbor_count"] for r in rows], [1, 1, 0, 0])
        self.assertAlmostEqual(rows[0]["neighbor_dispersion"], .2)
        np.testing.assert_allclose(scores, [.225, -.225, 0., 0.])

    def test_adaptive_delta_only_applies_in_offline_replay(self):
        grid = {key: {"risk.max_holding_days": i} for i, key in enumerate("abcd")}
        model = dict(strategy="trend", through=2024, regime="range_normal", cross_year=True, confidence=.5,
                     top=[0., 1.] + [0.] * 13, winner=None)

        def replay_rows(trial):
            rows = [dict(params_hash=key, exploration_score=1., quality_score=.5,
                         training_return=i, training_fills=1, training_drawdown=0., window_returns=[0.])
                    for i, key in enumerate("acb")]
            return {r["params_hash"]: r for r in rerank(rows, 2, model, grid, evaluate_adaptive=trial)}

        live, simulated = replay_rows(False), replay_rows(True)
        self.assertAlmostEqual(live["a"]["model_adjustment"], -4/3)
        self.assertAlmostEqual(live["a"]["neighbor_adjustment"], 4/9)
        self.assertAlmostEqual(simulated["a"]["model_adjustment"], -8/9)
        self.assertAlmostEqual(simulated["c"]["model_adjustment"], 8/9)

    def test_separate_targets_and_tie_policy(self):
        returns = dict(a=3, b=2, c=2, d=0)
        top, winner = labels(returns, "cbad", 2)
        np.testing.assert_equal(top, [.5, .5, 1., 0.])
        np.testing.assert_equal(winner, [0., 0., 1., 0.])
        returns["b"] = 3
        top, winner = labels(returns, "abcd", 1)
        np.testing.assert_equal(top, [.5, .5, 0., 0.])
        self.assertIsNone(winner)

    def test_regime_excludes_validation_and_handles_volatility(self):
        end = date(2024, 6, 30)
        closes = [((end + timedelta(days=i-63)).isoformat(), 100.) for i in range(65)]
        closes[-1] = ("2024-07-01", 10.)
        self.assertIsNone(regime(closes[1:], end))
        self.assertEqual(regime(closes, end), "range_normal")
        closes[-2] = (end.isoformat(), 110.)
        self.assertEqual(regime(closes, end), "up_high")

    def test_strategy_specific_snapshots_and_dates(self):
        args = ("trend", "range_normal", True)
        self.assertIsNone(model_for("US", date(2023, 12, 31), *args))
        self.assertIsNone(model_for("CN", date(2026, 1, 2), *args))
        trend = model_for("US", date(2025, 7, 1), *args)
        self.assertEqual(trend["through"], 2024)
        other = model_for("US", date(2025, 7, 1), "double_bottom", "range_normal", True)
        up = model_for("US", date(2025, 7, 1), "trend", "up_normal", True)
        self.assertNotEqual(trend["top"], other["top"])
        self.assertNotEqual(trend["winner"], up["winner"])

    def test_cross_year_spread_freezes_chosen_costs_and_ignores_fixed_axes(self):
        grid = {key: {"risk.max_holding_days": days, "risk.stop_loss_pct": .03}
                for key, days in zip("abcd", [1, 1, 3, 3])}
        rows = [dict(params_hash=key) for key in grid]
        _spread(rows, grid, 2, np.arange(4))
        self.assertEqual([r["coverage_penalty"] for r in rows], [0., 2., 0., 2.])

    def test_expanding_fit_ignores_later_labels_and_rejects_overlap(self):
        keys = list(fixture("mean_reversion", 100))
        with TemporaryDirectory() as tmp:
            paths = []
            for year in (2022, 2023, 2024):
                record = dict(strategy="mean_reversion", count=100,
                              train=[f"{year}-01-02", f"{year}-06-30"],
                              test=[f"{year}-07-01", f"{year}-09-30"],
                              benchmark=[[(date(year, 6, 30) - timedelta(days=i)).isoformat(), 100.]
                                         for i in reversed(range(64))],
                              rows=[dict(params_hash=h, events=20, score=.1) for h in keys],
                              metrics={h: [i/100, 1, .1, [0., i/100]] for i, h in enumerate(keys)},
                              ref={h: i/100 for i, h in enumerate(keys)})
                paths.append(Path(tmp, f"{year}.json"))
                paths[-1].write_text(json.dumps(record))
            snapshot, = train(paths, 2023)
            self.assertEqual(snapshot["windows"], 2)
            self.assertEqual(snapshot["validation_windows"], 1)
            self.assertGreater(snapshot["heads"]["all"]["top"][3], 0)
            record["ref"] = {h: -v for h, v in record["ref"].items()}
            paths[-1].write_text(json.dumps(record))
            early, later = train(paths[::-1], 2024)
            self.assertEqual(snapshot, early)
            self.assertNotEqual(snapshot["heads"], later["heads"])
            record["test"][0] = record["train"][1]
            paths[-1].write_text(json.dumps(record))
            with self.assertRaisesRegex(ValueError, "strictly follow"):
                train(paths, 2024)

    def test_model_promotes_without_expanding_pool_and_replays(self):
        search = GpuSearch(mode="gpu", top_k=4, min_events=2, max_prefix_calls=100, rerank_factor=2)
        scores = [dict(params_hash=str(i), score=.1, events=10) for i in range(9)]
        metrics = {str(i): (i/100, 1, .1, [i/100, .1]) for i in range(9)}
        grid = {str(i): {"risk.max_holding_days": i} for i in range(9)}
        model = dict(strategy="trend", through=2024, regime="range_normal", cross_year=True, confidence=1.,
                     top=[0., -1.] + [0.] * 13, winner=None)
        kw = dict(strategy_type="trend", model=model, grid=grid)
        calls = []

        def evaluate(key):
            calls.append(key)
            return metrics[key]

        ranked = rank_scores(scores, search, evaluate, **kw)
        self.assertEqual(len(calls), 8)
        self.assertEqual(ranked[0]["model_adjustment"], 3.5)
        self.assertEqual(ranked[0]["model_through"], 2024)
        self.assertAlmostEqual(ranked[0]["top_k_probability"], .705785027837)
        self.assertIsNone(ranked[0]["unique_first_probability"])
        self.assertNotIn("coverage_penalty", ranked[0])
        self.assertEqual(sum("selected_by" in r for r in ranked), 4)
        self.assertEqual([(r["params_hash"], r["selected_by"]) for r in ranked[:2]], [("0", "window"), ("1", "model")])
        self.assertEqual(rank_scores(json.loads(json.dumps(scores[::-1])), search, **kw), ranked)
        self.assertNotIn("model_adjustment", scores[-1])
