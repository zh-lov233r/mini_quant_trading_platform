"""Approved one-round parameter grids. Only native formal trials can win."""
from collections import Counter, defaultdict
from datetime import date, timedelta
from itertools import product
from math import prod
from time import perf_counter
import copy
import hashlib

import numpy as np

from src.research import parameter_ranker, service
from src.research.parameter_ranker import percentile as _percentile, summary as _summary
from src.schemas.research import AdaptiveCandidateProposal
from src.services.strategy_registry import required_feature_keys


SMALL_GRID_LIMIT = 100


def enumerate_grid(db, draft, params, symbols, baseline):
    import quant_kernel
    paths = sorted(draft.parameter_space)
    axes = [draft.parameter_space[p] for p in paths]
    total = prod(map(len, axes))
    if total > 10000:
        raise service.ResearchError("grid_limit", "Grid exceeds 10,000 combinations", 422)
    policy = draft.universe_policy.model_dump(mode="json", by_alias=True) if draft.universe_policy else None
    grid = {}
    invalid = duplicates = 0
    baseline_hash = baseline["params_hash"] if baseline else None
    for values in product(*axes):
        overrides = dict(zip(paths, values, strict=True))
        try:
            normalized = service.normalize_plan_candidate(db, draft, params, overrides, symbols, policy)
        except ValueError:
            invalid += 1
            continue
        key = service.canonical_hash(normalized)
        if key == baseline_hash or key in grid:
            duplicates += 1
            continue
        grid[key] = overrides
    if not grid:
        raise service.ResearchError("empty_grid", "No distinct valid candidates beyond the baseline", 422)
    gpu = draft.batch_search.mode == "gpu"
    limit = min(len(grid), draft.batch_search.top_k) if gpu else len(grid)
    scoring = None
    if gpu:
        scoring = "bullish_excess_20d_stability_v3"
        if draft.batch_search.rerank_factor > 1 and limit >= 4:
            scoring = "bullish_excess_20d_rolling_v7"
    identity = {}
    if not gpu:
        identity = dict(backend=draft.batch_search.backend, binary_sha256=quant_kernel.BINARY_SHA256)
        if draft.batch_search.backend == "verify":
            from src.services.exact_batch import CUDA_SOURCE
            identity["cuda_sha256"] = hashlib.sha256(CUDA_SOURCE.read_bytes()).hexdigest()
    return dict(**identity, mode=draft.batch_search.mode, total=total, valid=len(grid), invalid=invalid,
        duplicates=duplicates, formal=limit + int(bool(baseline)), digest=service.canonical_hash(grid),
        build=quant_kernel.BUILD_ID, rerank_limit=(min(len(grid), limit * draft.batch_search.rerank_factor)
            if gpu and draft.batch_search.rerank_factor > 1 else 0),
        scoring=scoring, tie_break="params_hash"), grid


def bind_ranker(meta, draft, preflight):
    if meta["scoring"] == "bullish_excess_20d_rolling_v7" and preflight["market"] == "US":
        state = next((item["details"]["ranking_regime"] for item in preflight["checks"]
                      if item["code"] == "benchmark" and item["status"] == "ready"), None)
        model = parameter_ranker.model_for(preflight["market"], draft.in_sample.start_date, draft.strategy_type,
                                          state, draft.out_of_sample.end_date.year > draft.in_sample.end_date.year)
        if model:
            meta["scoring"] = f"bullish_excess_20d_rank_v10_{model['through']}_{service.canonical_hash(model)}"
            return model
    return None


def approved_grid(db, draft, snapshot):
    meta, grid = enumerate_grid(db, draft, snapshot["strategy"]["params"],
        snapshot["universe"].get("symbols", []), snapshot["baseline"])
    model = bind_ranker(meta, draft, snapshot["preflight"])
    if meta != snapshot["batch_search"]:
        raise service.ResearchError("grid_changed", "Normalized grid or kernel build changed")
    return grid, model


def eligible_scores(scores, search):
    return sorted((x for x in scores if x["events"] >= search.min_events),
                  key=lambda x: (-x["score"], x["params_hash"]))


def review_pool(ranked, search, *, balance_extremes):
    """Cover distinct event outcomes before expanding the best training groups."""
    if search.rerank_factor == 1:
        return
    budget = min(len(ranked), search.top_k * search.rerank_factor)
    if budget == len(ranked):
        yield ranked
        return
    buckets = defaultdict(list)
    for row in ranked:
        buckets[row["score"], row["events"]].append(row)
    # Hash order within an observational tie is independent of the grid input order.
    probes = sorted(((index, order, row) for order, group in enumerate(buckets.values())
                     for index, row in enumerate(group)))
    if search.top_k >= 4:
        if balance_extremes:
            # Keep the first half of the round robin intact. Give both selective
            # and frequent signal groups extra coverage in the remaining slots.
            ranks = _percentile([events for _, events in buckets])
            weights = 1 + abs(2 * ranks - 1)
            split = budget // 2
            probes[split:] = sorted(probes[split:], key=lambda p: ((p[0]+1) / weights[p[1]], p[1]))
        yield [row for _, _, row in probes[:budget]]
        return
    split = (budget * 3 + 4) // 5
    best = {}
    yield [row for _, _, row in probes[:split]]
    for _, order, row in probes[:split]:
        value = row["training_return"]
        best[order] = max(value, best.get(order, value))
    rest = sorted(probes[split:], key=lambda p: (-best.get(p[1], -np.inf), p[0], p[1]))
    yield [row for _, _, row in rest[:budget-split]]


def training_metrics(equity, initial_cash, fills):
    """Summarize one continuous training replay. No position resets at window boundaries."""
    curve = np.r_[initial_cash, np.asarray(equity, dtype=np.float64)]
    if len(curve) < 2 or not np.isfinite(curve).all():
        raise service.ResearchError("invalid_scores", "Missing or non-finite training equity")
    drawdown = float(np.max(1 - curve / np.maximum.accumulate(curve)))
    sessions = len(curve) - 1
    width = min(40, sessions)
    ends = np.arange(sessions, width - 1, -20)[::-1]
    starts = curve[ends - width]
    if (starts <= 0).any():
        raise service.ResearchError("invalid_scores", "Non-positive training window starting equity")
    windows = (curve[ends] / starts - 1).tolist()
    return float(curve[-1] / initial_cash - 1), fills, drawdown, windows


def rolling_adjustments(windows, top_k):
    """Learn the direction of rank dispersion from completed, non-overlapping pairs."""
    # Columns are 40-session returns with 20-session steps. At each origin t
    # the signal uses only columns through t. The next disjoint label is t+2.
    ranks = np.stack([_percentile(column) for column in windows.T])
    distance = np.abs(2 * ranks - 1)
    history = np.cumsum(distance, axis=0) / np.arange(1, len(ranks)+1)[:, None]
    # Sign of the pooled, within-fold regression slope. The label midranks
    # have mean .5 in every fold. The scale is removed by the final ranking.
    covariance = np.mean(history[:-2] * (ranks[2:] - .5))
    if abs(covariance) < 1e-12:
        return np.zeros(len(windows))
    # Sum integer midrank distances to avoid breaking mathematically equal ties.
    feature = np.rint(history[-1] * ranks.size)
    return (_percentile(feature * np.sign(covariance)) - .5) * (top_k / 4)


def rolling_order(ordered, top_k, strategy_type):
    if len(ordered) <= top_k or len(ordered[0]["window_returns"]) < 3:
        return ordered
    adjustments = rolling_adjustments(np.asarray([r["window_returns"] for r in ordered]), top_k)
    for row, value in zip(ordered, adjustments, strict=True):
        row["rolling_adjustment"] = float(value)
    return parameter_ranker.apply_adjustment(ordered, top_k, strategy_type, adjustments, "rolling")


def exploration_order(active, top_k, strategy_type, grid_size):
    """Use training-only ranks to explore reversals alongside training leaders."""
    windows = np.asarray([r["window_returns"] for r in active])
    weakness = _percentile(-windows.min(axis=1))
    if strategy_type == "mean_reversion":
        breadth = _percentile([r["events"] for r in active])
        if grid_size <= SMALL_GRID_LIMIT:
            # Avoid exhausting a short list on high-frequency signals with poor windows.
            # Distance from midrank rewards selective signals as well as broad ones.
            excess = _percentile([r["score"] for r in active])
            scores = (weakness + breadth + abs(2 * breadth - 1) + excess) / 4
        else:
            scores = (weakness + breadth) / 2
    else:
        recent = windows[:, -1]
        deviation = _percentile(abs(recent - np.median(recent)))
        scores = (weakness + deviation + [r["quality_score"] for r in active]) / 3
    for row, score in zip(active, scores, strict=True):
        row["exploration_score"] = float(score)

    def priority(row):
        return -row["quality_score"], row["params_hash"]

    returns = sorted(active, key=lambda r: (-r["training_return"], *priority(r)))
    exploration = sorted(active, key=lambda r: (-r["exploration_score"], *priority(r)))
    if strategy_type == "mean_reversion":
        selected = returns[:top_k // 4]
        for row in selected:
            row["selected_by"] = "return"
    else:
        selected, covered = [], set()

        def take(order, count, reason, window=None):
            for row in order:
                summary = _summary(row)
                if summary in covered:
                    continue
                covered.add(summary)
                row["selected_by"] = reason
                if window is not None:
                    row["selected_window"] = window + 1
                selected.append(row)
                count -= 1
                if not count:
                    break

        quota = top_k // 4
        take(returns, quota, "return")
        take(sorted(active, key=priority), quota, "quality")
        # Visit each complete window at most once, newest first. The median is
        # fixed over all active reviews, independent of seats already taken.
        centers = np.median(windows, axis=0)
        for index in reversed(range(len(centers))):
            if len(selected) == top_k:
                break
            def deviation(row):
                return (-abs(row["window_returns"][index] - centers[index]), *priority(row))
            before = len(selected)
            take(sorted(active, key=deviation), 1, "window", index)
            if before == len(selected):
                break
        if len(selected) < top_k:
            take(exploration, top_k - len(selected), "exploration")
    rest = [r for r in exploration if "selected_by" not in r]
    for row in rest[:top_k-len(selected)]:
        row["selected_by"] = "exploration"
    return selected + rest


def quality_order(rows, top_k, strategy_type, grid_size):
    if not rows:
        return []
    windows = np.asarray([r["window_returns"] for r in rows])
    stability = np.mean([_percentile(column) for column in windows.T], axis=0)
    returns = _percentile([r["training_return"] for r in rows])
    safety = _percentile([-r["training_drawdown"] for r in rows])
    for row, score in zip(rows, (2 * stability + returns + safety) / 4, strict=True):
        row["quality_score"] = float(score)

    split = (top_k + 1) // 2
    if windows.shape[1] >= 2 and top_k >= 4:
        active = [r for r in rows if r["training_fills"] and r["training_drawdown"] < 1]
        if len(active) >= top_k:
            ordered = exploration_order(active, top_k, strategy_type, grid_size)
            return rolling_order(ordered, top_k, strategy_type) + [
                r for r in rows if not r["training_fills"] or r["training_drawdown"] >= 1]

    def group(row):
        return row["score"], row["events"]

    # Protect the strongest training returns. Spread remaining places across
    # observed signal outcomes, including the places already taken by leaders.
    by_return = sorted(rows, key=lambda r: (not r["training_fills"], -r["training_return"], r["params_hash"]))
    leaders = by_return[:split]
    occupied = Counter(group(row) for row in leaders)
    pool = sorted(by_return[split:], key=lambda r: (not r["training_fills"], -r["quality_score"], r["params_hash"]))
    # The mean midrank is 0.5. Do not spend a coverage slot on a below-average
    # review while an equally active, above-average candidate is still available.
    def priority(row):
        bucket = group(row)
        coverage = occupied[bucket]
        occupied[bucket] += 1
        return (not row["training_fills"], row["quality_score"] < .5, coverage,
                -row["quality_score"], row["params_hash"])

    return leaders + sorted(pool, key=priority)


def rank_scores(scores, search, evaluate=None, *, strategy_type, prepare=None, model=None, grid=None):
    for row in scores:
        row.pop("selected_by", None)
        row.pop("exploration_score", None)
        row.pop("selected_window", None)
        row.pop("rolling_adjustment", None)
        row.pop("model_adjustment", None)
        row.pop("model_through", None)
        for key in ("market_regime", "top_k_probability", "unique_first_probability", "coverage_penalty",
                    "model_confidence", "neighbor_count", "neighbor_dispersion", "neighbor_adjustment"):
            row.pop(key, None)
    ranked = eligible_scores(scores, search)
    reviewed = set()
    window_count = None
    balance = strategy_type == "mean_reversion" and len(scores) <= SMALL_GRID_LIMIT
    for stage in review_pool(ranked, search, balance_extremes=balance):
        if prepare:
            prepare([row["params_hash"] for row in stage])
        for row in stage:
            if evaluate is not None:
                (row["training_return"], row["training_fills"], row["training_drawdown"],
                 row["window_returns"]) = evaluate(row["params_hash"])
            value, fills = row.get("training_return"), row.get("training_fills")
            drawdown, windows = row.get("training_drawdown"), row.get("window_returns")
            if (type(value) not in (int, float) or not np.isfinite(value)
                    or type(drawdown) not in (int, float) or not np.isfinite(drawdown) or drawdown < 0
                    or not isinstance(windows, list) or not windows
                    or any(type(w) not in (int, float) or not np.isfinite(w) for w in windows)
                    or window_count not in (None, len(windows))
                    or type(fills) is not int or fills < 0):
                raise service.ResearchError("invalid_scores", "Missing or invalid training review")
            window_count = len(windows)
            reviewed.add(row["params_hash"])
    if any({"training_return", "training_fills", "training_drawdown", "window_returns", "quality_score"}
           .intersection(row) and row["params_hash"] not in reviewed
           for row in scores):
        raise service.ResearchError("invalid_scores", "Unexpected training review")
    if search.rerank_factor > 1:
        ranked = quality_order([row for row in ranked if row["params_hash"] in reviewed],
                               search.top_k, strategy_type, len(scores))
        if model is not None:
            ranked = parameter_ranker.rerank(ranked, search.top_k, model, grid)
    for idx, row in enumerate(ranked[:search.top_k]):
        if "selected_by" in row:
            continue
        row["selected_by"] = ("event" if search.rerank_factor == 1 else
                              "return" if idx < (search.top_k + 1) // 2 else "diversity")
    return ranked


def training_result(dataset, runtime, options):
    import quant_kernel
    result = quant_kernel.run_backtest(dataset, runtime, options)
    return training_metrics(result.equity["equity"], options["initial_cash"], len(result.trades["session_index"]))


def proposals(db, draft, snapshot, evidence):
    grid, model = approved_grid(db, draft, snapshot)
    if draft.batch_search.mode == "gpu":
        if not evidence:
            raise service.ResearchError("missing_shortlist", "No verified GPU evidence")
        scores = copy.deepcopy(evidence["scores"])
        if evidence["scores_digest"] != service.canonical_hash(scores):
            raise service.ResearchError("invalid_scores", "Stored screening evidence changed")
        ranked = rank_scores(scores, draft.batch_search, strategy_type=draft.strategy_type, model=model, grid=grid)
        keys = [x["params_hash"] for x in ranked[:draft.batch_search.top_k]]
        if (keys != evidence["selected"] or len(scores) != len(grid)
                or {x["params_hash"] for x in scores} != grid.keys()
                or evidence["scores_digest"] != service.canonical_hash(scores)):
            raise service.ResearchError("invalid_scores", "GPU scores or selection changed")
        if not keys or len(set(keys)) != len(keys) or len(keys) > draft.batch_search.top_k or (
                not set(keys) <= grid.keys() or evidence["digest"] != service.canonical_hash(keys)
                or evidence["grid"] != snapshot["batch_search"]["digest"]
                or evidence["processed"] != len(grid)):
            raise service.ResearchError("invalid_shortlist", "Incomplete GPU evidence")
    else:
        keys = sorted(grid)
    return [AdaptiveCandidateProposal(overrides=grid[k], rationale=draft.batch_search.mode) for k in keys]


def score_arrays(events, thresholds, *, batch_size=65536, timings=None):
    """Stable strength order, fixed 256-event sums, inclusive threshold lookup."""
    import cupy as cp
    data = np.asarray(events, dtype=np.float64).reshape(-1, 2)
    limits = np.ascontiguousarray(thresholds, dtype=np.float64)
    if not np.isfinite(data).all() or not np.isfinite(limits).all():
        raise ValueError("Non-finite training input")
    sort_start = perf_counter()
    n = len(data)
    pool = cp.get_default_memory_pool()
    free = cp.cuda.Device().mem_info[0] + pool.free_bytes()
    if n >= 65536 and 64 * n < free * .7:
        # A strict lexicographic order of n in-range indices proves a permutation.
        order = cp.argsort(cp.asarray(-data[:, 0])).astype(cp.int32).get()
        if order.min() < 0 or order.max() >= n:
            raise service.ResearchError("gpu_mismatch", "GPU permutation outside event array")
        strength = -data[order, 0]
        if ((strength[1:] < strength[:-1]).any() or
                ((strength[1:] == strength[:-1]) & (order[1:] <= order[:-1])).any()):
            raise service.ResearchError("gpu_mismatch", "GPU sort failed CPU validation")
        sort_backend = "cuda"
    else:
        order = np.argsort(-data[:, 0], kind="stable")
        strength = -data[order, 0]
        sort_backend = "numpy"
    values = data[order, 1]
    reference_start = perf_counter()
    width = 256
    groups = (n+width-1)//width
    # The reference uses the same addition order, independent of candidate tiling.
    local = np.cumsum(np.pad(values,(0,groups*width-n)).reshape(groups,width),axis=1)
    bases = np.r_[0., np.cumsum(local[:,-1])]
    reference = np.r_[0.,(local+bases[:-1,None]).ravel()[:n]]
    device_start = perf_counter()
    module = cp.RawModule(code=r"""
    extern "C" __global__ void partial(const double* x, double* prefix, int n) {
        int start = (blockIdx.x*blockDim.x + threadIdx.x)*256;
        double s=0;
        for(int j=start; j<n && j<start+256; ++j) prefix[j+1]=(s+=x[j]);
    }
    extern "C" __global__ void carry(const double* prefix, double* base, int n) {
        base[0]=0;
        for(int i=1;i<=n/256;i++) base[i]=base[i-1]+prefix[i*256];
    }
    extern "C" __global__ void lookup(const double* strength, const double* prefix,
        const double* base, int n, const double* thresholds, int size, double* out) {
        int i=blockIdx.x*blockDim.x+threadIdx.x;
        if(i>=size) return;
        int a=0,b=n;
        while(a<b) {
            int m=a+(b-a)/2;
            if(strength[m]<=-thresholds[i]) a=m+1; else b=m;
        }
        out[2*i]=a;
        out[2*i+1]=a ? (prefix[a]+base[(a-1)/256])/a : 0.;
    }""", options=("--fmad=false",))
    prefix = cp.empty(n+1, dtype=cp.float64)
    base = cp.empty(groups+1, dtype=cp.float64)
    gpu_strength = cp.asarray(strength)
    if groups:
        module.get_function("partial")(((groups+127)//128,), (128,),
            (cp.asarray(values),prefix,np.int32(n)))
    module.get_function("carry")((1,), (1,), (prefix,base,np.int32(n)))
    lookup = module.get_function("lookup")
    result = np.empty((len(limits),2),dtype=np.float64)
    verification_s = 0.
    if groups and len(limits):
        free = cp.cuda.Device().mem_info[0] + cp.get_default_memory_pool().free_bytes()
        batch_size = min(batch_size, max(1, free // 96))
    for start in range(0,len(limits),batch_size):
        chunk = limits[start:start+batch_size]
        out = cp.empty((len(chunk),2), dtype=cp.float64)
        lookup(((len(chunk)+127)//128,), (128,), (gpu_strength,prefix,base,np.int32(n),
            cp.asarray(chunk),np.int32(len(chunk)),out))
        rows = out.get()
        verify = perf_counter()
        counts = np.searchsorted(strength,-chunk,side="right")
        expected = reference[counts]/np.maximum(counts,1)
        if (not np.array_equal(rows[:,0],counts) or not np.isfinite(rows).all()
                or not np.array_equal(rows[:,1],expected)):
            raise service.ResearchError("gpu_mismatch", "GPU event score differs from CPU")
        result[start:start+len(chunk)] = rows
        verification_s += perf_counter() - verify
    if timings is not None:
        timings.append(dict(sort_backend=sort_backend, sort_s=reference_start-sort_start, reference_s=device_start-reference_start,
                            device_and_transfers_s=perf_counter()-device_start-verification_s,
                            verification_s=verification_s))
    return result


def score_gpu(events, thresholds):
    return [(int(n), float(value) if n else None) for n, value in score_arrays(events,thresholds)]


def training_data(db, draft, snapshot):
    from src.research.signal_execution import _calendar, _merge
    from src.services.backtest_engine import _split_adjustments
    from src.services.columnar_market_data_loader import MarketDatasetPipeline, close_market_dataset
    from src.services.prepared_dataset_service import PreparedDataset, PreparedDatasetCache, build_prepared_dataset_manifest
    from src.services.backtest_universe_service import resolve_point_in_time_universe
    start, end = draft.in_sample.start_date, draft.in_sample.end_date
    lower = start - timedelta(days=400)
    service.guard_window(db, lower, end)
    preflight = snapshot["preflight"]
    sessions = list(_calendar(db, preflight["market"], start, end))
    benchmark = next(x["details"]["instrument_id"] for x in preflight["checks"] if x["code"] == "benchmark")
    policy = draft.universe_policy.model_dump(by_alias=True) if draft.universe_policy else None
    members = snapshot["universe"]["instrumentIds"]
    if policy:
        members = resolve_point_in_time_universe(db, policy, start_date=start, end_date=end).instrument_ids
        if not set(members) <= set(snapshot["universe"]["instrumentIds"]):
            raise service.ResearchError("universe_changed", "Training membership outside approved universe")
    ids = sorted(set(members) | {benchmark})
    manifest = build_prepared_dataset_manifest(strategy_type="signal_frozen", universe={"instrumentIds": ids},
        instrument_ids=ids, coverage_date_range=(lower, end), requested_date_range=(start, end), universe_policy=policy)
    manifest["bounded_source_reads"] = True
    manifest["approved_scope"] = preflight.get("scope_fingerprint")
    actions = _split_adjustments(db, instrument_ids=ids, start_date=lower, end_date=end)
    pipeline = MarketDatasetPipeline(db, PreparedDatasetCache(), manifest, {}, actions)
    chunks = []
    try:
        for chunk in pipeline:
            data = chunk.dataset
            try:
                if sum(map(len, chunks)) + len(data) > 1000000:
                    raise ValueError("Training snapshot exceeds one million rows")
                chunks.append(PreparedDataset.opened(data.integers.copy(order="F"), data.floats.copy(order="F"),
                    copy.deepcopy(data.sidecar)))
            finally:
                close_market_dataset(data)
        dataset = _merge(chunks)
        dataset.sidecar["merger_settlements"] = pipeline.merger_settlements
    finally:
        pipeline.close()
    return dataset, sessions, members, benchmark, policy


def training_rows(dataset, sessions):
    from src.research.signal_execution import _row, I
    lower = date.fromisoformat(sessions[0]).toordinal()
    upper = date.fromisoformat(sessions[-1]).toordinal()
    days = dataset.integers[:, I["dt_ordinal"]]
    if (days > upper).any():
        raise ValueError("Observation outside training")
    listed = days >= dataset.integers[:, I["listed_ordinal"]]
    ids, counts = np.unique(dataset.integers[listed & (days < lower), I["instrument_id"]], return_counts=True)
    warmup = dict(zip(ids.tolist(), counts.tolist(), strict=True))
    rows = defaultdict(dict)
    for i in np.flatnonzero(listed & (days >= lower)):
        row = _row(dataset, i)
        key = row["instrument_id"]
        history = rows[key]
        row["history_sessions"] = warmup.get(key, 0) + len(history) + 1
        history[row["dt_ny"].isoformat()] = row
    return rows


def training_events(dataset, sessions, members, benchmark, policy, runtime, context, check,
                    *, rows=None, exclusions=None):
    import quant_kernel
    from src.research.signal_execution import labels_for_event, prefix_dataset
    from src.services.backtest_universe_service import point_in_time_entry_eligible
    required = required_feature_keys(runtime["strategy_type"], runtime["params"])
    needed = quant_kernel.observation_history_length(runtime)
    if rows is None:
        rows = training_rows(dataset, sessions)
    events = []
    for index, day in enumerate(sessions[:-20]):
        if index % 10 == 0:
            check()
        latest = {}
        for key in members:
            row = rows[key].get(day)
            if not row or row["history_sessions"] < needed or any(row.get(f) is None for f in required):
                continue
            if any(not row.get(f) or row[f] <= 0 for f in ("open", "high", "low", "close")):
                continue
            if policy and not point_in_time_entry_eligible(row, policy)[0]:
                continue
            if row["symbol"] in latest:
                raise ValueError("Ambiguous daily symbol")
            latest[row["symbol"]] = key
        if not latest:
            continue
        prefix = prefix_dataset(dataset, date.fromisoformat(day), list(latest.values()), context,
            current_only=runtime["strategy_type"] in {"trend","mean_reversion","momentum_breakout"})
        runtime["params"]["universe"] = {"selection_mode": "explicit", "symbols": sorted(latest)}
        for observed in quant_kernel.observe_market(prefix, runtime)["observations"]:
            if observed["direction"] != "bullish":
                continue
            key = latest[observed["symbol"]]
            label = labels_for_event(dict(origin_date=day, direction="bullish", instrument_id=key),
                rows[key], rows[benchmark], sessions, dataset.sidecar["corporate_actions"], (20,))["20"]
            if label["status"] == "ok":
                strength = observed["metadata"].get("strength")
                events.append((strength["score"] if strength else 100., label["excess"]))
            elif exclusions is not None:
                exclusions[label["status"]] += 1
    return events


def restore_screen(partial, identity, groups):
    if not partial:
        return 0, [], defaultdict(int), {}
    payload = partial["payload"]
    offset = payload["groups"]
    expected = [key for group in groups[:offset] for key in group]
    if (identity != payload["identity"] or partial["digest"] != service.canonical_hash(payload)
            or not 0 <= offset <= len(groups)
            or [row["params_hash"] for row in payload["scores"]] != expected
            or (payload["reviews"] and offset != len(groups))):
        raise service.ResearchError("invalid_checkpoint", "Training checkpoint or input changed")
    return offset, copy.deepcopy(payload["scores"]), defaultdict(int, payload["excluded"]), dict(payload["reviews"])


def screen(db, draft, snapshot, check, *, partial=None, save=None):
    from src.services.support_resistance_risk_service import load_support_risk_context
    from src.services.market_data_maintenance_service import acquire_market_data_read_lock
    try:
        import cupy as cp
        device = cp.cuda.runtime.getDeviceProperties(cp.cuda.Device().id)["name"].decode()
    except (ImportError, RuntimeError, OSError) as exc:
        raise service.ResearchError("gpu_unavailable", "CUDA device or optional CuPy runtime unavailable") from exc
    acquire_market_data_read_lock(db, required_scope="forward_only")
    grid, model = approved_grid(db, draft, snapshot)
    groups = defaultdict(list)
    shared = {"signal.min_strength_score"}
    if draft.strategy_type in {"trend", "mean_reversion", "momentum_breakout"}:
        shared.update({"risk.max_holding_days", "risk.stop_loss_pct", "risk.take_profit_pct"})
    for key, overrides in grid.items():
        structure = {p: v for p, v in overrides.items() if p not in shared}
        groups[service.canonical_hash(structure)].append(key)
    dataset, sessions, members, benchmark, policy = training_data(db, draft, snapshot)
    search = draft.batch_search
    calls = len(groups)*max(0, len(sessions)-20)
    if calls > search.max_prefix_calls or not calls:
        raise ValueError(f"Training needs {calls} prefix calls, approved {search.max_prefix_calls}")
    fingerprint = service.canonical_hash([hashlib.sha256(a.tobytes()).hexdigest()
        for a in (dataset.integers, dataset.floats)] + [service.json_value(dataset.sidecar), sessions])
    identity = service.canonical_hash([fingerprint, snapshot["batch_search"], device,
        draft.model_dump(mode="json"), snapshot["preflight"]["scope_fingerprint"]])
    batches = list(groups.values())
    done, scores, exclusions, reviews = restore_screen(partial, identity, batches)

    def checkpoint(count):
        if save:
            payload = dict(identity=identity, groups=count, scores=[
                {k: row[k] for k in ("params_hash", "score", "events")} for row in scores],
                excluded=dict(exclusions), reviews=dict(reviews))
            save(len(scores), dict(payload=payload, digest=service.canonical_hash(payload)))

    rows = training_rows(dataset, sessions) if done < len(batches) else None
    for index, keys in enumerate(batches[done:], done+1):
        check()
        params = service.normalize_plan_candidate(db, draft, snapshot["strategy"]["params"],
            grid[keys[0]], snapshot["universe"].get("symbols", []), policy)
        thresholds = [grid[k].get("signal.min_strength_score", params["signal"].get("min_strength_score", 0)) for k in keys]
        params["signal"]["min_strength_score"] = 0
        risk = params.get("risk", {})
        context = None
        if draft.strategy_type == "support_resistance" and risk.get("market_filter_enabled"):
            context = load_support_risk_context(db, risk, draft.in_sample.start_date-timedelta(days=400),
                draft.in_sample.end_date)
        runtime = dict(strategy_id=snapshot["strategy"]["id"] or "catalog", strategy_type=draft.strategy_type, params=params)
        events = training_events(dataset, sessions, members, benchmark, policy, runtime, context, check,
                                 rows=rows, exclusions=exclusions)
        try:
            batch_scores = score_gpu(events, thresholds)
        except cp.cuda.compiler.CompileException as exc:
            raise service.ResearchError("gpu_compile_failed", "CUDA compilation failed. Check NVRTC and header paths.") from exc
        for key, (count, value) in zip(keys, batch_scores, strict=True):
            scores.append(dict(params_hash=key, events=count, score=value))
        if index == 1 or index % 32 == 0 or index == len(batches):
            checkpoint(index)

    del rows
    options = next(c for c in draft.cost_scenarios if c.name == "base").model_dump(exclude={"name"})
    options.update(initial_cash=draft.initial_cash, start_date=draft.in_sample.start_date,
                   end_date=draft.in_sample.end_date, thread_count=1)
    if search.rerank_factor > 1:
        from src.research.signal_execution import prefix_dataset
        stock = prefix_dataset(dataset, draft.in_sample.end_date, members)
        stock.sidecar["merger_settlements"] = [e for e in dataset.sidecar["merger_settlements"]
                                                if e["instrument_id"] in members]

    def review_runtime(key):
        params = service.normalize_plan_candidate(db, draft, snapshot["strategy"]["params"],
            grid[key], snapshot["universe"].get("symbols", []), policy)
        risk = params.get("risk", {})
        if draft.strategy_type == "support_resistance":
            stock.sidecar.pop("support_risk_context", None)
            if risk.get("market_filter_enabled"):
                stock.sidecar["support_risk_context"] = load_support_risk_context(
                    db, risk, draft.in_sample.start_date-timedelta(days=400), draft.in_sample.end_date)
        runtime = dict(strategy_id=snapshot["strategy"]["id"] or "catalog",
                       strategy_type=draft.strategy_type, params=params)
        return runtime

    def prepare(keys):
        from concurrent.futures import ThreadPoolExecutor
        pending = [key for key in keys if key not in reviews]
        # Keep the SQLAlchemy session and all writes on the calling thread.
        # Support strategies change market context per candidate and run serially.
        parallel = draft.strategy_type in {"trend", "mean_reversion", "momentum_breakout"}
        width = 4 if parallel else 1
        with ThreadPoolExecutor(max_workers=width) as pool:
            for start in range(0, len(pending), width):
                check()
                block = pending[start:start+width]
                runtimes = [review_runtime(key) for key in block]
                results = pool.map(lambda runtime: training_result(stock, runtime, options), runtimes)
                reviews.update(zip(block, results, strict=True))
                if len(reviews) % 32 < len(block):
                    checkpoint(len(batches))

    ranked = rank_scores(scores, search, reviews.__getitem__, strategy_type=draft.strategy_type, prepare=prepare,
                         model=model, grid=grid)
    if len(reviews) != sum("training_return" in row for row in scores):
        raise service.ResearchError("invalid_checkpoint", "Unexpected cached training review")
    selected = [x["params_hash"] for x in ranked[:search.top_k]]
    if not selected:
        raise service.ResearchError("no_eligible_events", "No candidate met the training event minimum")
    return dict(device=device, training=fingerprint, processed=len(scores), prefix_budget_used=calls,
        grid=snapshot["batch_search"]["digest"], digest=service.canonical_hash(selected), selected=selected,
        scores=scores, scores_digest=service.canonical_hash(scores), qualified=len(eligible_scores(scores, search)),
        excluded_labels=dict(exclusions), reviewed=sum("training_return" in row for row in scores))
