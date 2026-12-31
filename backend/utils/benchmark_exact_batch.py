"""Read-only FP64 exact batch comparison over local, frozen research inputs."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import hashlib
import json
from pathlib import Path
import statistics
from time import perf_counter

import numpy as np
import psutil
import quant_kernel

from backend.utils.benchmark_training_search import strategy_grid
from src.research.signal_execution import prefix_dataset
from src.services.exact_batch import CudaOrders, account_limit, first_difference, replay_batch
from src.services.prepared_dataset_service import PreparedDataset

KINDS = ("mean_reversion", "trend", "momentum_breakout", "island_reversal", "double_bottom",
         "head_shoulders_bottom", "rounded_bottom", "v_reversal", "support_resistance")


def frozen(root, symbols, offset, length):
    side, days, ids, _ = json.loads((root / "meta.json").read_bytes())
    if offset < 0 or length < 1 or offset + length > len(days) or not 0 < symbols <= len(ids):
        raise ValueError("Window or symbol count exceeds the frozen input")
    ids = ids[:symbols]
    window = days[offset:offset + length]
    if window != sorted(set(window)) or len(set(ids)) != len(ids):
        raise ValueError("Invalid dates or instrument identifiers")
    complete = PreparedDataset.opened(*(np.load(root / f"{name}.npy", mmap_mode="r", allow_pickle=False)
                                        for name in ("integers", "floats")), side)
    dataset = prefix_dataset(complete, date.fromisoformat(window[-1]), ids)
    dataset.sidecar["merger_settlements"] = [m for m in side.get("merger_settlements", [])
                                            if m["instrument_id"] in ids and m["date"] <= window[-1]]
    dataset.integers.flags.writeable = dataset.floats.flags.writeable = False
    return dataset, window


def fingerprint(dataset):
    digest = hashlib.sha256()
    for a in (dataset.integers, dataset.floats):
        digest.update(memoryview(np.asfortranarray(a).T).cast("B"))
    digest.update(json.dumps(dataset.sidecar, sort_keys=True, allow_nan=False).encode())
    return digest.hexdigest()


def sample_grid(kind, count):
    grid = strategy_grid(kind, 1000 if kind == "mean_reversion" and count > 100 else None)[2]
    if count < 1:
        raise ValueError("Need at least one account")
    # Repetition beyond the fixture is deliberately labelled as load, not evidence.
    keys = list(grid)
    cases = [keys[i % len(keys)] for i in np.linspace(0, max(len(keys), count) - 1, count, dtype=int)]
    return cases, [grid[k] for k in cases]


def measure(dataset, window, kind, *, count, batch_size, streams, workers, threads, repeats, warmup, costs,
            device=None, block_sessions=None):
    keys, runtimes = sample_grid(kind, count)
    opts = dict(initial_cash=100000., start_date=date.fromisoformat(window[0]), end_date=date.fromisoformat(window[-1]),
                thread_count=threads, commission_bps=costs[0], commission_min=costs[1], slippage_bps=costs[2])
    begin = perf_counter()
    if device is None:
        device = CudaOrders(streams)
    setup = perf_counter() - begin
    before = device.metrics()
    host = psutil.Process()
    rss = 0
    effective = 0
    diffs = []
    timings = []
    symbols = len(dataset.sidecar["symbols"])
    observed_text = 0
    batches = []
    if (batch_size is not None and not 1 <= batch_size <= 10000) or repeats < 1 or warmup < 0:
        raise ValueError("Invalid batch or repeat count")
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for rep in range(warmup + repeats):
            cpu_s = gpu_s = check_s = release_s = trades = 0
            cpu_scores, gpu_scores = [], []
            start = perf_counter()
            j = 0
            sizes = []
            while j < count:
                available = psutil.virtual_memory().available
                if available < 8 << 30:
                    raise MemoryError("RAM reserve")
                limit = batch_size or account_limit(len(window), symbols, observed_text=observed_text,
                                                    available=available)
                rs = runtimes[j:j + limit]
                sizes.append(len(rs))
                for mode in (("cpu", "gpu") if rep % 2 == 0 else ("gpu", "cpu")):
                    t = perf_counter()
                    if mode == "cpu":
                        cpu = replay_batch([dataset], rs, opts, None, workers=workers)
                        cpu_s += perf_counter() - t
                    else:
                        gpu = replay_batch([dataset], rs, opts, device, workers=workers, block_sessions=block_sessions)
                        gpu_s += perf_counter() - t
                rss = max(rss, host.memory_info().rss)
                t = perf_counter()
                effective = cpu[0].performance["thread_count"]
                observed_text = max(observed_text, max(r.performance["ledger_text_bytes"] for r in cpu))
                compared = pool.map(first_difference, cpu, gpu) if workers > 1 else map(first_difference, cpu, gpu)
                for i, diff in enumerate(compared):
                    if diff and not diffs:
                        diffs.append(dict(account=j+i, params=keys[j+i], field=diff, repeat=rep))
                    trades += cpu[i].summary["trade_count"]
                    cpu_scores.append(cpu[i].summary["total_return"])
                    gpu_scores.append(gpu[i].summary["total_return"])
                check_s += perf_counter() - t
                t = perf_counter()
                del cpu, gpu, compared
                release_s += perf_counter() - t
                j += len(rs)
            if rep >= warmup:
                batches.append(sizes)
                timings.append(dict(cpu=cpu_s, hybrid=gpu_s, compare=check_s, release=release_s, total=perf_counter()-start))
            def ranking(scores):
                return sorted(range(count), key=lambda idx: (-scores[idx], keys[idx]))
            if ranking(cpu_scores) != ranking(gpu_scores) and not diffs:
                diffs.append(dict(field="return_rank", repeat=rep))
    stats = device.metrics()
    for k, v in before.items():
        if isinstance(v, (float, int)) and k not in ("peak_bytes", "resident_bytes", "market_bytes"):
            stats[k] -= v
    median = {k: statistics.median(r[k] for r in timings) for k in timings[0]}
    return dict(kind=kind, start=window[0], end=window[-1], sessions=len(window), rows=len(dataset), count=count,
                unique=len(set(keys)), batch=batch_size, batch_sizes=batches, peak_ledger_text=observed_text,
                streams=streams, workers=workers, threads=threads,
                effective_threads=effective, costs=costs, trades=trades, diff=diffs, setup=setup,
                valid=not diffs and stats["orders"] > 0 and trades > 0,
                timings=timings, median=median, speedup=median["cpu"]/median["hybrid"],
                verified_speedup=median["cpu"]/median["total"], rss_bytes=rss, **stats)


def selection_check(root, dataset, window, kind, count, streams):
    """Offline comparison using the approved cost and drawdown rules, without archive exclusions."""
    from types import SimpleNamespace
    from src.research.selection import rank_candidates
    from src.research.signal_execution import F, I
    from src.services.backtest_benchmark_service import benchmark_metrics
    from src.services.research_experiment_service import canonical_hash

    _, _, members, benchmark_id = json.loads((root / "meta.json").read_bytes())
    if benchmark_id in members:
        raise ValueError("Benchmark must be separate from the trading universe")
    ints, floats = (np.load(root / (k + ".npy"), mmap_mode="r", allow_pickle=False)
                    for k in ("integers", "floats"))
    days = set(window)
    prices = []
    for i in np.flatnonzero(ints[:, I["instrument_id"]] == benchmark_id):
        day = date.fromordinal(int(ints[i, I["dt_ordinal"]])).isoformat()
        if day in days:
            prices.append((day, float(floats[i, F["close"]])))
    if [d for d, _ in prices] != window:
        raise ValueError("Incomplete benchmark calendar")
    benchmark = dict(symbol=str(benchmark_id), closes=prices)
    baseline = strategy_grid(kind, None)[0]
    anchor = canonical_hash(baseline["params"])
    keys, params = sample_grid(kind, count)
    grid = {anchor: baseline, **dict(zip(keys, params, strict=True))}
    if len(grid) < 2 or len(grid) > 1001:
        raise ValueError("Selection check requires 1..1000 distinct candidates")
    candidates = [SimpleNamespace(id=k, params_hash=k, is_baseline=k == anchor) for k in sorted(grid)]
    # Cross a year boundary where possible. Otherwise put the cut inside the scoring window.
    cut = next((d for d in window if d[:4] != window[0][:4]), window[len(window)//2])
    before = dataset.integers[:, I["dt_ordinal"]] < date.fromisoformat(cut).toordinal()
    chunks = []
    for mask in (before, ~before):
        if not mask.any():
            continue
        a = np.asfortranarray(dataset.integers[mask])
        a[:, I["session_index"]] -= a[0, I["session_index"]]
        chunks.append(PreparedDataset.opened(a, np.asfortranarray(dataset.floats[mask]), dataset.sidecar))
    device = CudaOrders(streams)
    cpu, hybrid = {}, {}
    failures = []
    trades = []
    for scenario, costs in (("base", (1., 1., 2.)), ("stress", (5., 2., 10.))):
        opts = dict(initial_cash=100000., start_date=date.fromisoformat(window[0]), end_date=date.fromisoformat(window[-1]),
                    thread_count=1, commission_bps=costs[0], commission_min=costs[1], slippage_bps=costs[2])
        ordered = list(grid) if scenario == "base" else list(reversed(grid))
        j = 0
        observed_text = 0
        while j < len(ordered):
            available = psutil.virtual_memory().available
            if available < 8 << 30:
                raise MemoryError("RAM reserve")
            size = account_limit(len(window), len(dataset.sidecar["symbols"]),
                                 observed_text=observed_text, available=available)
            batch = ordered[j:j + size]
            j += len(batch)
            rows = replay_batch(chunks, [grid[k] for k in batch], opts, device)
            for key, result in zip(batch, rows, strict=True):
                ref = quant_kernel.run_backtest(dataset, grid[key], opts)
                observed_text = max(observed_text, result.performance["ledger_text_bytes"])
                diff = first_difference(ref, result)
                if diff and not failures:
                    failures.append(dict(params=key, cost=scenario, field=diff))
                trades.append(ref.summary["trade_count"])
                for target, output in ((cpu, ref), (hybrid, result)):
                    metrics, _ = benchmark_metrics(benchmark, output, opts["initial_cash"])
                    target[key, scenario] = SimpleNamespace(status="completed", id=key + scenario, backtest_run_id=None,
                        metrics=dict(max_drawdown=output.summary["max_drawdown"], excess_return=metrics["excess_return"]))
            del rows, result, ref, output

    def rank(trials):
        return rank_candidates(candidates, trials, trials[anchor, "base"].metrics["max_drawdown"], {})

    decisions, qualified = rank(cpu)
    if (decisions, qualified) != rank(hybrid):
        failures.append(dict(field="selection"))
    top = [r["params_hash"] for r in qualified]
    winners = [r["params_hash"] for r in qualified if r["stress_excess_return"] == qualified[0]["stress_excess_return"]]
    return dict(kind=kind, start=window[0], end=window[-1], split=cut, baseline=anchor,
                benchmark_hash=canonical_hash(benchmark), candidates=len(grid)-1, trials=len(trades),
                trades=sum(trades), empty=trades.count(0), decision_hash=canonical_hash(decisions),
                qualified=top, winners=winners, diff=failures, **device.metrics())



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--strategy", choices=(*KINDS, "all"), default="mean_reversion")
    parser.add_argument("--symbols", type=int, default=50)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--sessions", type=int, default=60)
    parser.add_argument("--count", type=int, choices=range(1, 10001), metavar="1..10000", default=16)
    parser.add_argument("--batch-size", type=int, choices=range(1, 10001), metavar="1..10000",
                        help="Force a batch size for timing instead of adaptive sizing")
    parser.add_argument("--block-sessions", type=int, choices=range(1, 65), metavar="1..64",
                        help="Force sessions per CUDA block for timing")
    parser.add_argument("--streams", type=int, choices=(1, 2, 4), default=1)
    parser.add_argument("--workers", type=int, choices=range(1, 17), default=4)
    parser.add_argument("--threads", type=int, choices=range(1, 17), default=1)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--warmup", type=int, default=2)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--stress", action="store_true")
    modes.add_argument("--selection", action="store_true", help="Compare CPU and chunked hybrid rankings at both costs")
    args = parser.parse_args()
    dataset, days = frozen(args.root, args.symbols, args.offset, args.sessions)
    digest = fingerprint(dataset)
    mismatch = False
    for kind in KINDS if args.strategy == "all" else [args.strategy]:
        if args.selection:
            row = selection_check(args.root, dataset, days, kind, args.count, args.streams)
        else:
            row = measure(dataset, days, kind, count=args.count, batch_size=args.batch_size, streams=args.streams,
                          block_sessions=args.block_sessions, workers=args.workers, threads=args.threads,
                          repeats=args.repeats, warmup=args.warmup,
                          costs=(5., 2., 10.) if args.stress else (1., 1., 2.))
        print(json.dumps(dict(input_sha256=digest, binary=quant_kernel.BINARY_SHA256, symbols=args.symbols, **row),
                         allow_nan=False), flush=True)
        mismatch |= bool(row["diff"])
    if mismatch:
        raise SystemExit("Exact ledger differs from CPU")


if __name__ == "__main__":
    main()
