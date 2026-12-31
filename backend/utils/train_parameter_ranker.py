"""Fit expanding-year US ranking snapshots from benchmark --export-window files."""
import argparse
from collections import defaultdict
from datetime import date
from functools import lru_cache
import json
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, PositiveFloat

from backend.utils.benchmark_training_search import parameter_grid, strategy_grid
from src.research.batch_search import rank_scores
from src.research.parameter_ranker import family, features, regime, percentile, _probabilities
from src.research.schemas import GpuSearch
from src.research.service import canonical_hash
from src.services.strategy_types import StrategyType


class Event(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")
    params_hash: str
    score: float | None
    events: int = Field(ge=0)


class Window(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")
    strategy: StrategyType
    count: Literal[100, 1000] | None
    train: tuple[date, date]
    test: tuple[date, date]
    benchmark: list[tuple[str, PositiveFloat]] = Field(min_length=64, max_length=64)
    rows: list[Event]
    metrics: dict[str, tuple[float, int, float, list[float]]]
    ref: dict[str, float]


@lru_cache(maxsize=None)
def fixture(kind, count):
    if count and kind != "mean_reversion":
        raise ValueError("Only mean reversion has scale fixtures")
    return parameter_grid(strategy_grid(kind, count)[2])


def labels(reference, keys, k):
    """Tied first windows do not train the outright-winner head."""
    values = np.asarray(list(reference.values()))
    cutoff = np.sort(values)[-k]
    share = (k - np.count_nonzero(values > cutoff)) / np.count_nonzero(values == cutoff)
    y = np.asarray([reference[key] for key in keys])
    target = (y > cutoff) + share * (y == cutoff)
    unique = np.count_nonzero(values == values.max()) == 1
    return target, (y == values.max()).astype(float) if unique else None


def replay(window, model=None):
    if not window.train[0] <= window.train[1] < window.test[0] <= window.test[1]:
        raise ValueError("Validation must strictly follow training")
    days = [date.fromisoformat(day) for day, _ in window.benchmark]
    if days != sorted(set(days)) or days[0] < window.train[0] or days[-1] != window.train[1]:
        raise ValueError("Benchmark closes must be ordered and end at the training cutoff")
    grid = fixture(window.strategy, window.count)
    if (len(grid) != len(window.rows) or grid.keys() != {r.params_hash for r in window.rows}
            or grid.keys() != window.metrics.keys() or grid.keys() != window.ref.keys()
            or any(r.events and r.score is None for r in window.rows)):
        raise ValueError("Inconsistent benchmark grid")
    if model and (model["through"] >= window.train[0].year or model["strategy"] != window.strategy
                  or model["regime"] != regime(window.benchmark, window.train[1])
                  or model["cross_year"] != (window.test[1].year > window.train[1].year)):
        raise ValueError("Ineligible model")
    search = GpuSearch(mode="gpu", top_k=len(grid)//10, min_events=10, max_prefix_calls=50000)
    rows = rank_scores([r.model_dump() for r in window.rows], search, window.metrics.__getitem__,
                       strategy_type=window.strategy, grid=grid, model=model)
    return rows, search.top_k


def fit_head(x, y, weights, penalty):
    """Penalized logistic regression with equal total base weight per window."""
    if not np.any(weights):
        return None
    weights = weights / weights.sum()
    rate = weights @ y
    if not 0 < rate < 1:
        return None
    beta = np.zeros(x.shape[1])
    beta[0] = np.log(rate / (1 - rate))
    regularizer = np.diag([0.] + [penalty * rate] * (len(beta) - 1))
    for _ in range(30):
        p = 1 / (1 + np.exp(-(x @ beta)))
        hessian = x.T @ ((weights * p * (1 - p))[:, None] * x) + regularizer
        step = np.linalg.solve(hessian, x.T @ (weights * (y - p)) - regularizer @ beta)
        beta += step
        if np.max(np.abs(step)) < 1e-8:
            return beta.round(12).tolist()
    raise ValueError("Ranking model did not converge")


def confidence(history, state):
    """Shrink weak or sparse out-of-time rank lift towards half strength."""
    weight = sum(1.5 if s == state else 1. for s, _ in history)
    lift = sum((1.5 if s == state else 1.) * gain for s, gain in history)
    return round(.5 + .5 * min(1., max(0., lift / (.05 * (weight + 4)))), 12)


def rank_lift(row, heads):
    head = heads.get(row["state"], heads["all"])
    scores = _probabilities(row["features"], head["top"])
    if head["winner"]:
        scores += 4 * _probabilities(row["features"], head["winner"])
    target = row["top"]
    if row["winner"] is not None:
        target = target + 4 * row["winner"]
    mass = target.sum()
    return float((percentile(scores.round(9)) - .5) @ target / mass) if mass else 0.


def fit_snapshots(rows, year, group, history):
    # Borrow strength for sparse strategies. Matching strategy and regime each get 50% more weight.
    x = np.concatenate([r["features"] for r in rows])
    x = np.column_stack((np.ones(len(x)), x))
    top = np.concatenate([r["top"] for r in rows])
    winner = np.concatenate([r["winner"] if r["winner"] is not None else np.zeros(len(r["top"])) for r in rows])
    sizes = np.array([len(r["top"]) for r in rows])
    unique = np.repeat([r["winner"] is not None for r in rows], sizes)
    penalty = .1 if group == "mean_reversion" else 1.
    digest = canonical_hash([r["digest"] for r in rows])
    for strategy in sorted({r["strategy"] for r in rows}):
        heads = {}
        for state in sorted({"all"} | {r["state"] for r in rows}):
            scale = [(1.5 if r["strategy"] == strategy else 1.) *
                     (1.5 if r["state"] == state else 1.) for r in rows]
            weights = np.repeat(np.array(scale) / sizes, sizes)
            top_fit = fit_head(x, top, weights, penalty)
            if top_fit is None:
                break
            heads[state] = dict(top=top_fit, winner=fit_head(x, winner, weights * unique, penalty),
                                confidence=confidence(history[strategy], state))
        if "all" in heads:
            yield dict(strategy=strategy, through=year, digest=digest, windows=len(rows),
                       own_windows=sum(r["strategy"] == strategy for r in rows),
                       validation_windows=len(history[strategy]), heads=heads)


def train(paths, through):
    samples = defaultdict(list)
    seen = set()
    for path in sorted(paths):
        window = Window.model_validate_json(path.read_bytes())
        year = window.test[1].year
        if year > through:
            continue
        digest = canonical_hash(window.model_dump(mode="json"))
        if digest in seen:
            raise ValueError(f"Duplicate training window: {path}")
        seen.add(digest)
        rows, k = replay(window)
        active = [r for r in rows if "exploration_score" in r]
        if len(active) <= k:
            continue
        group = family(window.strategy)
        x = features(active, fixture(window.strategy, window.count), group)
        top, winner = labels(window.ref, [r["params_hash"] for r in active], k)
        samples[group].append(dict(year=year, start=window.train[0].year, digest=digest, strategy=window.strategy, features=x,
                                   state=regime(window.benchmark, window.train[1]), top=top, winner=winner))

    models = []
    for group, rows in sorted(samples.items()):
        rows.sort(key=lambda r: (r["year"], r["digest"]))
        history = defaultdict(list)
        previous = defaultdict(list)
        for i, year in enumerate(sorted({r["year"] for r in rows})):
            # A window ending this year can only be scored by an earlier fit that
            # also precedes its start. The first year is for internal validation only.
            for row in rows:
                if row["year"] != year:
                    continue
                strategy = row["strategy"]
                source = next((m for m in reversed(previous[strategy]) if m["through"] < row["start"]), None)
                if source:
                    history[strategy].append((row["state"], rank_lift(row, source["heads"])))
            for model in fit_snapshots([r for r in rows if r["year"] <= year], year, group, history):
                previous[model["strategy"]].append(model)
                if i:
                    models.append(model)
    if not models:
        raise ValueError("At least two completed years of usable reviews are required")
    return models


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--through", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    models = train(args.directory.glob("*.json"), args.through)
    with args.output.open("x", encoding="utf8", newline="\n") as dest:
        json.dump(models, dest, indent=2, allow_nan=False)
        dest.write("\n")
    for model in models:
        print(model["strategy"], model["through"], model["own_windows"], model["windows"])
