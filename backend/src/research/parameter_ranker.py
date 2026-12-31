"""Frozen US parameter ranker. Only completed years preceding the training start are eligible."""
from datetime import date
from functools import lru_cache
import json
from pathlib import Path

import numpy as np

from src.services.execution_profile_service import market_states


AXES = ("risk.max_holding_days", "risk.stop_loss_pct", "signal.min_strength_score",
        "risk.take_profit_pct", "risk.stop_loss_atr", "risk.take_profit_atr", "risk.risk_per_trade_pct")


def percentile(values):
    """Midrank divided by count. Equal values get identical scores."""
    ordered = np.sort(values)
    return (np.searchsorted(ordered, values) + np.searchsorted(ordered, values, side="right")) / (2 * len(values))


def family(strategy):
    return "mean_reversion" if strategy == "mean_reversion" else "other"


def features(rows, grid, group):
    """Same within-pool coordinates for training and serving. Fixed axes have zero rank contrast."""
    columns = []
    if group == "mean_reversion":
        w = np.asarray([r["window_returns"] for r in rows])
        columns.extend([r[k] for r in rows] for k in
                       ("events", "score", "training_return", "training_drawdown", "training_fills"))
        columns.extend((w[:, -1], w.std(axis=1), w.min(axis=1), w.max(axis=1),
                        w.mean(axis=1), w[:, -1] - w[:, 0]))
    columns.extend([grid[r["params_hash"]].get(axis, 0) for r in rows] for axis in AXES)
    x = np.stack([2 * percentile(column) - 1 for column in columns], axis=1)
    if group == "other":
        x = np.column_stack((x, np.abs(x)))
    return x - x.mean(axis=0)


@lru_cache(maxsize=1)
def _snapshots():
    return json.loads(Path(__file__).with_name("parameter_ranker.json").read_text(encoding="utf8"))


def regime(closes, end):
    """Use the execution profile definitions at the last observable close."""
    past = [(day, value) for day, value in closes if day <= end.isoformat()][-64:]
    if len(past) < 64:
        return None
    last = date.fromisoformat(past[-1][0])
    return "_".join(market_states(past, last, last)[past[-1][0]])


def model_for(market, start, strategy, state, cross_year):
    if market != "US" or state is None:
        return None
    snapshot = max((m for m in _snapshots() if m["through"] < start.year and m["strategy"] == strategy),
                   key=lambda m: m["through"], default=None)
    if snapshot is None:
        return None
    heads = snapshot["heads"]
    return dict(strategy=strategy, through=snapshot["through"], digest=snapshot["digest"],
                regime=state, cross_year=cross_year, **heads.get(state, heads["all"]))


def _probabilities(x, coefficients):
    logits = coefficients[0] + np.sum(x * coefficients[1:], axis=1)
    return (1 / (1 + np.exp(-logits))).round(12)


def _spread(rows, grid, top_k, positions):
    """Greedy coverage across varying parameter axes, preserving ties by prior rank."""
    axes = np.array([[grid[r["params_hash"]].get(axis, 0) for r in rows] for axis in AXES], dtype=float)
    axes = axes[np.ptp(axes, axis=1) > 0]
    if not len(axes):
        return
    matches = np.zeros(len(rows), dtype=int)
    remaining = np.ones(len(rows), dtype=bool)
    for _ in range(top_k):
        i = np.argmin(np.where(remaining, positions + top_k * matches / len(axes), np.inf))
        remaining[i] = False
        matches += remaining * (axes == axes[:, [i]]).sum(axis=0)
    for row, value in zip(rows, top_k * matches / len(axes), strict=True):
        row["coverage_penalty"] = float(value)


def neighborhood(rows, grid, ranks):
    """Only immediately adjacent numeric settings, with every other override fixed."""
    axes = sorted(next(iter(grid.values())))
    coordinates = {key: tuple(values[a] for a in axes) for key, values in grid.items()}
    lookup = {coordinates[r["params_hash"]]: i for i, r in enumerate(rows)}
    steps = {}
    for j, column in enumerate(zip(*coordinates.values())):
        if not all(type(v) in (int, float) for v in column):
            continue
        values = sorted(set(column))
        if len(values) > 1:
            steps[j] = {v: values[max(i - 1, 0):i] + values[i + 1:i + 2] for i, v in enumerate(values)}

    support = np.zeros(len(rows))
    for i, row in enumerate(rows):
        point = coordinates[row["params_hash"]]
        neighbors = []
        for j, options in steps.items():
            for value in options[point[j]]:
                index = lookup.get(point[:j] + (value,) + point[j + 1:])
                if index is not None:
                    neighbors.append(index)
        row["neighbor_count"] = len(neighbors)
        if neighbors:
            quality = [rows[k]["quality_score"] for k in [i, *neighbors]]
            dispersion = float(np.std(quality))
            row["neighbor_dispersion"] = dispersion
            support[i] = (ranks[neighbors].mean() - .5) * (1 - 2 * dispersion)
    return support


def rerank(ordered, top_k, model, grid, *, evaluate_adaptive=False):
    """Keep the deployed adjustment fixed. Only offline validation applies the proposed delta."""
    active = [row for row in ordered if "exploration_score" in row]
    if len(active) <= top_k:
        return ordered
    group = family(model["strategy"])
    x = features(active, grid, group)
    top = _probabilities(x, model["top"])
    winner = _probabilities(x, model["winner"]) if model["winner"] else None
    scores = (top + 4 * winner).round(9) if winner is not None else top
    if np.ptp(scores) == 0:
        return ordered
    spread = group == "mean_reversion" and model["cross_year"] and model["regime"].startswith("range_")
    strength = 4 if group == "mean_reversion" else 2
    if spread:
        strength = .5
    ranks = percentile(scores)
    confidence = model["confidence"]
    support = neighborhood(active, grid, ranks)
    base = strength * top_k * (ranks - .5)
    disagreement = np.minimum(1., 2 * np.abs(support - (ranks - .5)))
    disagreement[[not row["neighbor_count"] for row in active]] = 1.
    delta = -base * (1 - confidence) * disagreement
    adjustment = base + delta if evaluate_adaptive else base
    if spread:
        _spread(active, grid, top_k, np.arange(len(active)) - adjustment)
    for i, row in enumerate(active):
        row["model_confidence"] = confidence
        row["neighbor_adjustment"] = float(delta[i])
        row["model_adjustment"] = float(adjustment[i])
        row["model_through"] = model["through"]
        row["market_regime"] = model["regime"]
        row["top_k_probability"] = float(top[i])
        row["unique_first_probability"] = float(winner[i]) if winner is not None else None
        adjustment[i] -= row.get("coverage_penalty", 0.)
    return apply_adjustment(active, top_k, group, adjustment, "model") + ordered[len(active):]


def summary(row):
    return (row["training_return"], row["training_fills"], row["training_drawdown"],
            tuple(row["window_returns"]))


def apply_adjustment(ordered, top_k, group, adjustments, reason):
    indices = np.argsort(np.arange(len(ordered)) - adjustments, kind="stable")
    if group != "mean_reversion":
        # Preserve first coverage of distinct training outcomes.
        covered = set()
        def repeat(index):
            key = summary(ordered[index])
            seen = key in covered
            covered.add(key)
            return seen
        indices = sorted(indices, key=repeat)
    ranked = [ordered[i] for i in indices]
    for row in ranked[:top_k]:
        row.setdefault("selected_by", reason)
    for row in ranked[top_k:]:
        row.pop("selected_by", None)
        row.pop("selected_window", None)
    return ranked
