"""Offline capacity probe. Synthetic observations and native results stay in memory."""
import argparse
import copy
from datetime import date
import json
from time import perf_counter

import quant_kernel
from backend.tests.test_native_nine_strategy_golden import NativeNineStrategyGoldenTests
from src.research.batch_search import score_gpu, training_events
from src.services.research_experiment_service import canonical_hash


def measure(kind, dataset, runtime, count, keep):
    sessions = sorted({date.fromordinal(int(x)).isoformat() for x in dataset.integers[:,3]})
    ids = sorted(set(map(int, dataset.integers[:,1])))
    thresholds = [i*100/count for i in range(count)]
    start = perf_counter()
    events = training_events(dataset, sessions, ids, ids[0], None, copy.deepcopy(runtime), None, lambda: None)
    observed = perf_counter()
    scored = score_gpu(events, thresholds)
    screened = perf_counter()
    grid = {}
    for i, threshold in enumerate(thresholds):
        params = copy.deepcopy(runtime)
        params["params"]["signal"]["min_strength_score"] = threshold
        grid[canonical_hash(params["params"])] = (params, scored[i])
    selected = sorted((key for key, (_, score) in grid.items() if score[0]),
                      key=lambda k: (-grid[k][1][1], k))[:keep]
    def run(key):
        result = quant_kernel.run_backtest(dataset, grid[key][0], {"initial_cash":100000.})
        return float(result.equity["equity"][-1]), NativeNineStrategyGoldenTests._fingerprint(result)
    before = perf_counter()
    exact = {key:run(key) for key in grid}
    after = perf_counter()
    for key in selected:
        if run(key) != exact[key]:
            raise RuntimeError("Formal ledger mismatch")
    finished = perf_counter()
    leaders = sorted(exact, key=lambda k: (-exact[k][0], k))[:keep]
    tradable = [k for k in sorted(exact, key=lambda k: (-exact[k][0], k)) if exact[k][1]["trades"]["rows"]][:keep]
    print(json.dumps(dict(strategy=kind, traded_leaders_recall=(
        len(set(tradable)&set(selected))/len(tradable) if tradable and selected else None), symbols=len(ids), sessions=len(sessions), candidates=len(grid),
        event_seconds=observed-start, gpu_with_reference_seconds=screened-observed,
        exact_seconds=after-before, replay_seconds=finished-after, events=len(events),
        selected=len(selected), first_retained=leaders[0] in selected if selected else None,
        recall=len(set(leaders)&set(selected))/len(leaders) if selected else None,
        traded=sum(bool(result["trades"]["rows"]) for _,result in exact.values()))), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbols", type=int, default=500)
    parser.add_argument("--sessions", type=int, default=252)
    parser.add_argument("--count", type=int, default=100)
    parser.add_argument("--keep", type=int, default=10)
    parser.add_argument("--market", choices=["US","CN"], default="US")
    args = parser.parse_args()
    if not 1 <= args.keep <= args.count or args.sessions < 21 or args.symbols < 2:
        parser.error("Use at least 2 stocks, 21 sessions and 1 <= keep <= count")
    fixture = NativeNineStrategyGoldenTests()
    fixture.setUp()
    fixture.SYMBOL_COUNT, fixture.SESSION_COUNT = args.symbols, args.sessions
    kind = "mean_reversion"
    dataset = fixture.helper._dataset(fixture._stateless_days(kind))
    runtime = fixture._runtime(kind)
    if args.market == "CN":
        dataset.sidecar.update(symbols=[f"{i+1:06d}.SZ" for i in range(args.symbols)], exchanges=["XSHE"])
    print(args.market, quant_kernel.BUILD_ID, flush=True)
    measure(kind, dataset, runtime, args.count, args.keep)


if __name__ == "__main__":
    main()
