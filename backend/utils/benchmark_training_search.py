"""Replay a local frozen US sample, without DB or formal trial writes."""
import argparse
import copy
import hashlib
import json
from datetime import date
from itertools import product
from pathlib import Path
from time import perf_counter

import numpy as np
import quant_kernel

from src.research.batch_search import training_events, score_gpu, rank_scores, training_result
from src.research.parameter_ranker import AXES, model_for, regime, rerank
from src.research.schemas import GpuSearch
from src.research.service import canonical_hash
from src.research.signal_execution import F, I, prefix_dataset
from src.services.prepared_dataset_service import PreparedDataset
from src.services.strategy_registry import normalize_strategy_params


def capture(root, year, cohort, *, mid_liquidity=False):
    from datetime import timedelta
    from types import SimpleNamespace
    from sqlalchemy import text
    from sqlalchemy.orm import Session
    from src.core.db import engine
    from src.research.batch_search import training_data
    from src.research.service import guard_window, json_value
    from src.research.signal_execution import _calendar
    from src.services.market_data_maintenance_service import acquire_market_data_read_lock

    start, end = date(year, 1, 1), date(year, 12, 31)
    with Session(engine) as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        acquire_market_data_read_lock(db, required_scope="forward_only")
        guard_window(db, start-timedelta(days=400), end)
        _calendar(db, "US", start-timedelta(days=400), end)
        size = 350 if mid_liquidity else 500
        ids = list(db.scalars(text("""
            SELECT i.id FROM instruments i
            WHERE i.currency='USD' AND i.exchange IN ('XNAS','XNYS','XASE') AND i.asset_type='CS'
              AND i.listed_at < :start AND (i.delisted_at IS NULL OR i.delisted_at >= :start)
              AND EXISTS (SELECT 1 FROM eod_bars e JOIN daily_features f USING (instrument_id,dt_ny)
                WHERE e.instrument_id=i.id AND e.dt_ny BETWEEN CAST(:start AS date)-14 AND CAST(:start AS date)-1
                  AND e.close_u>=5 AND f.dollar_volume_20>=:floor)
              AND (NOT :mid OR NOT EXISTS (
                SELECT 1 FROM eod_bars e JOIN daily_features f USING (instrument_id,dt_ny)
                WHERE e.instrument_id=i.id AND e.dt_ny BETWEEN CAST(:start AS date)-14 AND CAST(:start AS date)-1
                  AND e.close_u>=5 AND f.dollar_volume_20>=10000000))
            ORDER BY md5('quant-quality-'||i.id::text) LIMIT :size OFFSET :skip"""),
            {"start": start, "floor": 2000000 if mid_liquidity else 10000000, "mid": mid_liquidity,
             "size": size, "skip": cohort*size}))
        benchmark = db.execute(text(
            "SELECT id FROM instruments WHERE ticker_canonical='SPY' AND currency='USD'")).scalar_one()
        if len(ids) < 2 or benchmark in ids:
            raise ValueError("Need at least two independent stocks plus SPY")
        draft = SimpleNamespace(in_sample=SimpleNamespace(start_date=start, end_date=end), universe_policy=None)
        snapshot = dict(preflight=dict(market="US", checks=[dict(code="benchmark",
                        details=dict(instrument_id=benchmark))]), universe=dict(instrumentIds=ids))
        dataset, sessions, members, bench, _ = training_data(db, draft, snapshot)
        root.mkdir(parents=True, exist_ok=False)
        for name in ("integers", "floats"):
            np.save(root / name, getattr(dataset, name), allow_pickle=False)
        (root / "meta.json").write_text(json.dumps(json_value([dataset.sidecar, sessions, members, bench])))


def strategy_grid(kind, count):
    """Use fixed research fixtures. Only vary strength and observation-independent exits or sizing."""
    params = copy.deepcopy(next(c["defaults"] for c in quant_kernel.catalog() if c["strategy_type"] == kind))
    signal = params["signal"]
    signal["min_strength_score"] = 0.
    if kind == "island_reversal":
        signal.update(left_gap_min_pct=.002, right_gap_min_pct=.002, left_volume_ratio_max=2.,
            right_volume_ratio_min=.8, previous_body_atr_min=.1, breakout_body_atr_min=.1,
            downtrend_min_drop_pct=.05, island_body_atr_max=1., exhaustion_body_atr_max=1.5)
    elif kind == "double_bottom":
        signal.update(downtrend_max_up_day_ratio=.6, downtrend_min_r_squared=.15, downtrend_min_drop_pct=.08,
            bottom_tolerance_pct=.06, neckline_min_rebound_pct=.04, rebound_up_day_ratio_min=.4,
            rebound_volume_ratio_min=.5, rebound_volume_ratio_max=2., second_bottom_volume_ratio_max=1.3,
            breakout_volume_ratio_min=1.)
    elif kind == "support_resistance":
        params["risk"]["min_reward_risk"] = .8

    thresholds = [0., 10., 20., 30., 40.]
    if count:
        thresholds = [float(i*5) for i in range(10)]
        axes = {"max_holding_days": range(1, min(10, count//10)+1),
                "stop_loss_pct": [.1] if count <= 100 else [i/100 for i in range(1, 11)]}
    elif kind == "mean_reversion":
        axes = {"max_holding_days": [1, 3, 5, 7, 10], "stop_loss_pct": [.02, .04, .06, .08]}
    elif kind == "momentum_breakout":
        axes = {"take_profit_pct": [.04, .08, .12, .16, .2], "stop_loss_pct": [.02, .04, .06, .08]}
    elif kind == "support_resistance":
        axes = {"max_holding_days": [5, 15, 25, 40], "risk_per_trade_pct": [.003, .007]}
    else:
        axes = {"take_profit_atr": [1., 2., 3., 4., 5.], "stop_loss_atr": [.5, 1., 1.5, 2.]}
    runtime = dict(strategy_type=kind, strategy_id="catalog", params=normalize_strategy_params(kind, params))
    grid = {}
    for threshold, *values in product(thresholds, *axes.values()):
        value = copy.deepcopy(runtime)
        value["params"]["signal"]["min_strength_score"] = threshold
        value["params"]["risk"].update(zip(axes, values, strict=True))
        value["params"] = normalize_strategy_params(kind, value["params"])
        grid[canonical_hash(value["params"])] = value
    assert len(grid) == (count or (40 if kind == "support_resistance" else 100))
    return runtime, thresholds, grid


def parameter_grid(grid):
    return {key: {f"{section}.{name}": value for section in ("risk", "signal")
                  for name, value in runtime["params"][section].items() if f"{section}.{name}" in AXES}
            for key, runtime in grid.items()}


def validation_metrics(reference, k, eligible, pool, old, prior, new):
    """Compare fixed shortlists against all validation trials, including ties and blocked grids."""
    leaders = sorted(reference, key=lambda key: (-reference[key][0], key))[:k]
    winners = {key for key in reference if reference[key][0] == reference[leaders[0]][0]}
    target = set(leaders)
    pool_hits = len(pool & target)
    hits = len(target.intersection(new))
    unique = len(winners) == 1
    first = leaders[0]
    missed_at = None
    if unique and first not in new:
        missed_at = "min_events" if first not in eligible else "review" if first not in pool else "ranking"
    return dict(tied_first=len(winners), any_first_after=bool(winners.intersection(new)),
        unique_first_in_pool=(first in pool) if unique else None,
        unique_first_after=(first in new) if unique else None, unique_first_missed_at=missed_at,
        distinct_returns=len({item[0] for item in reference.values()}),
        eligible=len(eligible), selected=len(new), random_expected_hits=k * len(new) / len(reference),
        random_expected_in_pool=pool_hits * len(new) / len(pool) if pool else None,
        missed_min_events=len(target - eligible), missed_review=len((target & eligible) - pool),
        missed_ranking=pool_hits - hits, pool_hits=pool_hits,
        traded=sum(bool(item[1]) for item in reference.values()), first_before=leaders[0] in old,
        first_return_only=leaders[0] in prior, retained_return_only=len(target.intersection(prior)),
        first_after=leaders[0] in new, retained_before=len(target.intersection(old)),
        retained_after=hits, digest=canonical_hash(leaders))


def measure(root, count, factor, scale=False, validation_sessions=0, end_offset=0, *,
            strategy=None, min_events=10, symbol_offset=0, export_window=None):
    import psutil
    import cupy as cp
    side, sessions, ids, bench = json.loads((root / "meta.json").read_text())
    d = PreparedDataset.opened(np.load(root / "integers.npy"), np.load(root / "floats.npy"), side)
    kind = strategy or "mean_reversion"
    if symbol_offset and (not strategy or not 0 < symbol_offset < len(ids)):
        raise ValueError("Symbol offset requires a strategy and must leave at least one stock")
    if strategy:
        size = 80 if kind == "support_resistance" else 150
        ids = ids[symbol_offset:symbol_offset+size]
    complete = d
    if end_offset:
        if not 0 < end_offset < len(sessions) - 20 or not validation_sessions:
            raise ValueError("An end offset requires validation and at least 21 training sessions")
        sessions = sessions[:-end_offset]
    validation = []
    if validation_sessions:
        if not 0 < validation_sessions < len(sessions)-20:
            raise ValueError("Leave at least 21 training sessions before validation")
        sessions, validation = sessions[:-validation_sessions], sessions[-validation_sessions:]
        d = prefix_dataset(complete, date.fromisoformat(sessions[-1]), [*ids, bench])
    runtime, thresholds, grid = strategy_grid(kind, None if strategy else count)
    count = len(grid)
    config = dict(initial_cash=100000., commission_bps=1., commission_min=1., slippage_bps=2.,
                  thread_count=1, start_date=date.fromisoformat(sessions[0]), end_date=date.fromisoformat(sessions[-1]))
    stock = prefix_dataset(d, config["end_date"], ids)
    stock.sidecar["merger_settlements"] = [e for e in side.get("merger_settlements", []) if e["instrument_id"] in ids
                                            and e["date"] <= sessions[-1]]
    start = perf_counter()
    events = training_events(d, sessions, ids, bench, None, copy.deepcopy(runtime), None, lambda: None)
    observed = perf_counter()
    scored = score_gpu(events, thresholds)
    filtered = perf_counter()
    by_threshold = dict(zip(thresholds, scored, strict=True))
    rows = []
    for key, value in grid.items():
        n, score = by_threshold[value["params"]["signal"]["min_strength_score"]]
        rows.append(dict(params_hash=key, events=n, score=score))
    search = GpuSearch(mode="gpu", top_k=count//10, min_events=min_events, max_prefix_calls=50000, rerank_factor=factor)
    k = search.top_k
    def run(key):
        return training_result(stock, grid[key], config)
    old = [row["params_hash"] for row in rank_scores(rows, search.model_copy(update={"rerank_factor": 1}), strategy_type=kind)[:k]]
    ready = perf_counter()
    from concurrent.futures import ThreadPoolExecutor
    reviews = {}
    def prepare(keys):
        with ThreadPoolExecutor(max_workers=4) as pool:
            reviews.update(zip(keys, pool.map(run, keys), strict=True))
    indices = np.flatnonzero(d.integers[:, I["instrument_id"]] == bench)
    closes = sorted((date.fromordinal(int(d.integers[i, I["dt_ordinal"]])).isoformat(),
                     float(d.floats[i, F["close"]])) for i in indices)
    benchmark = [(day, price) for day, price in closes if sessions[0] <= day <= sessions[-1]][-64:]
    state = regime(benchmark, config["end_date"])
    if export_window and (state is None or [day for day, _ in benchmark] != sessions[-64:]):
        raise ValueError("Export requires the final 64 benchmark sessions of training")
    cross_year = bool(validation and date.fromisoformat(validation[-1]).year > config["end_date"].year)
    model = model_for("US", config["start_date"], kind, state, cross_year)
    ranking = dict(strategy_type=kind, model=model, grid=parameter_grid(grid))
    new = [row["params_hash"] for row in rank_scores(rows, search, reviews.__getitem__, prepare=prepare, **ranking)[:k]]
    prior = sorted(reviews, key=lambda key: (-reviews[key][0], key))[:k]
    reviewed = perf_counter()
    if scale:
        exact = None
        for workers in [1, 2, 4, 8, 12, 16, 24]:
            t = perf_counter()
            with ThreadPoolExecutor(max_workers=workers) as pool:
                result = dict(zip(grid, pool.map(run, grid), strict=True))
            end = perf_counter()
            if exact is not None and result != exact:
                raise RuntimeError("Parallel result mismatch")
            exact = result
            print(json.dumps(dict(workers=workers, count=len(grid), start_time=t, end_time=end,
                                  seconds=end-t, digest=canonical_hash(result))), flush=True)
    else:
        exact = {key: run(key) for key in grid}
    finished = perf_counter()
    for row in rows:
        if "training_return" in row and exact[row["params_hash"]] != (
                row["training_return"], row["training_fills"], row["training_drawdown"], row["window_returns"]):
            raise ValueError("Training replay mismatch")
    order = sorted(exact, key=lambda key: (-exact[key][0], key))
    traded = [key for key in order if exact[key][1]]
    def stats(selection):
        return dict(top1=order[0] in selection, retained=len(set(order[:k]) & set(selection)),
                    traded_retained=len(set(traded[:k]) & set(selection)), digest=canonical_hash(selection))
    # Counterfactual coverage only. No exact result outside the requested review is read by rank_scores.
    sensitivity = {}
    for multiplier in (1, 3, 5, 8, 10):
        sample = [{k: row[k] for k in ("params_hash", "score", "events")} for row in rows]
        ranked = rank_scores(sample, search.model_copy(update={"rerank_factor": multiplier}), exact.__getitem__, **ranking)
        sensitivity[multiplier] = stats([row["params_hash"] for row in ranked[:k]])
    if factor in sensitivity and sensitivity[factor] != stats(new):
        raise ValueError("Review selection mismatch")
    validation_stats = None
    if validation:
        adaptive = new
        if model and factor > 1:
            sample = [{key: row[key] for key in ("params_hash", "score", "events")} for row in rows]
            ordered = rank_scores(sample, search, reviews.__getitem__, strategy_type=kind)
            simulated = rerank(ordered, k, model, ranking["grid"], evaluate_adaptive=True)
            adaptive = [row["params_hash"] for row in simulated[:k]]
        # Both shortlists are locked before the first validation price enters a native replay.
        validation_config = dict(config, start_date=date.fromisoformat(validation[0]),
                                 end_date=date.fromisoformat(validation[-1]))
        later = prefix_dataset(complete, validation_config["end_date"], ids)
        later.sidecar["merger_settlements"] = [
            e for e in side.get("merger_settlements", [])
            if e["instrument_id"] in ids and e["date"] <= validation[-1]]
        def validate(key):
            return training_result(later, grid[key], validation_config)
        with ThreadPoolExecutor(max_workers=4) as pool:
            reference = dict(zip(grid, pool.map(validate, grid), strict=True))
        eligible = {row["params_hash"] for row in rows if row["events"] >= search.min_events}
        pool = set(reviews) if factor > 1 else eligible
        validation_stats = validation_metrics(reference, k, eligible, pool, old, prior, new)
        trial = validation_metrics(reference, k, eligible, pool, old, prior, adaptive)
        validation_stats.update(adaptive_hits=trial["retained_after"], adaptive_unique_first=trial["unique_first_after"],
                                adaptive_replacements=len(set(adaptive) - set(new)),
                                market_regime=state, start=validation[0], end=validation[-1], seconds=perf_counter()-finished,
                                model_through=next((r["model_through"] for r in rows if "model_through" in r), None),
                                model_promotions=sum(r.get("selected_by") == "model" for r in rows),
                                rolling_promotions=sum(r.get("selected_by") == "rolling" for r in rows))
        if export_window:
            record = dict(strategy=kind, count=None if strategy else count, train=[sessions[0], sessions[-1]],
                          test=[validation[0], validation[-1]], metrics=exact, benchmark=benchmark,
                          rows=[{key: row[key] for key in ("params_hash", "events", "score")} for row in rows],
                          ref={key: result[0] for key, result in reference.items()})
            with export_window.open("x", encoding="utf8") as dest:
                json.dump(record, dest, allow_nan=False)
    print(json.dumps(dict(strategy=kind, symbol_offset=symbol_offset, min_events=min_events, validation=validation_stats, sensitivity=sensitivity, stages=[start, observed, filtered, ready, reviewed, finished], start=sessions[0], end=sessions[-1], symbols=len(ids), sessions=len(sessions),
        data=hashlib.sha256(d.floats.tobytes()).hexdigest(), build=quant_kernel.BUILD_ID, events=len(events),
        count=count, k=k, traded=len(traded), factor=factor, reviewed=sum("training_return" in r for r in rows),
        old=stats(old), return_only=stats(prior) if prior else None, new=stats(new), observations_s=observed-start, scoring_s=filtered-observed,
        review_s=reviewed-ready, exact_s=finished-reviewed, rss=getattr(psutil.Process().memory_info(),
        "peak_wset", psutil.Process().memory_info().rss), pool=cp.get_default_memory_pool().total_bytes())), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--count", type=int, choices=[10, 100, 1000], default=100)
    mode.add_argument("--strategy", choices=[c["strategy_type"] for c in quant_kernel.catalog()],
                      help="Fixed cross-strategy fixture instead of a mean-reversion scale test")
    parser.add_argument("--min-events", type=int, default=10)
    parser.add_argument("--symbol-offset", type=int, default=0, help="Skip this many stocks in a strategy fixture")
    parser.add_argument("--factor", type=int, choices=range(1, 11), default=8)
    parser.add_argument("--validation-sessions", type=int, default=0)
    parser.add_argument("--end-offset", type=int, default=0)
    parser.add_argument("--cohort", type=int, choices=[0, 1, 2, 3], default=0)
    parser.add_argument("--mid-liquidity", action="store_true", help="Capture a batch of up to 350 stocks with prior turnover from USD 2M to below 10M")
    parser.add_argument("--capture", type=int, metavar="YEAR")
    parser.add_argument("--scale", action="store_true")
    parser.add_argument("--export-window", type=Path, help="Write a new offline US ranker training window")
    args = parser.parse_args()
    if args.export_window and (args.validation_sessions != 60 or not args.strategy and args.count == 10):
        parser.error("--export-window requires a 60-session validation and at least 40 candidates")
    if args.capture:
        capture(args.root, args.capture, args.cohort, mid_liquidity=args.mid_liquidity)
    measure(args.root, args.count, args.factor, args.scale, args.validation_sessions, args.end_offset,
            strategy=args.strategy, min_events=args.min_events, symbol_offset=args.symbol_offset, export_window=args.export_window)
