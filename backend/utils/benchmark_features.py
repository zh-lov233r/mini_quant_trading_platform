"""Read-only sampling and deterministic offline daily-feature replay."""
import argparse
from dataclasses import asdict, replace
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
from time import perf_counter

import psycopg
import numpy as np
from itertools import groupby

from backend.utils.backfill_daily_features import (
    Bar, encode_state, decode_state, _compute_features_for_instrument, _group_by_instrument, _iter_bars, _psycopg_dsn,
)
from src.services.market_data_maintenance_service import MARKET_DATA_ADVISORY_LOCK_KEY


def sample(currency, count):
    with psycopg.connect(_psycopg_dsn(os.environ["DATABASE_URL"])) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        conn.execute("SELECT pg_advisory_xact_lock_shared(%s)", (MARKET_DATA_ADVISORY_LOCK_KEY,))
        if conn.execute("SELECT status FROM market_data_maintenance_state WHERE id=1").fetchone() != ("ready",):
            raise RuntimeError("Market data unavailable")
        ids = [r[0] for r in conn.execute("""
            SELECT id FROM instruments WHERE currency=%s AND
            EXISTS (SELECT 1 FROM eod_bars WHERE instrument_id=id OFFSET 300)
            ORDER BY id LIMIT %s""", (currency, count))]
        if len(ids) != count:
            raise ValueError("Insufficient histories")
        return [[asdict(b) for b in g] for g in _group_by_instrument(_iter_bars(conn, None, None, ids))]


def returns(groups, expected, repeats):
    import quant_kernel
    import cupy as cp
    segments = [list(g) for bars in groups for _, g in groupby(bars, lambda b: b.before_listing)]
    offsets = np.cumsum([0] + list(map(len, segments)), dtype=np.int64)
    prices = np.array([b.close_p for bars in groups for b in bars], dtype=np.float64)
    reference = np.array([r[2:8] for rows in expected for r in rows], dtype=np.float64)
    starts = np.repeat(offsets[:-1], np.diff(offsets))
    kernel = cp.RawKernel(r"""
    extern "C" __global__ void returns6(const double* prices, const long long* starts, double* out, int size) {
        int i = blockIdx.x * blockDim.x + threadIdx.x;
        if (i >= size) return;
        const int w[] = {1,5,20,60,120,252};
        for(int j=0; j<6; j++) {
            int prev = i-w[j];
            out[i*6+j] = prev>=starts[i] && prices[prev]!=0 ? prices[i]/prices[prev]-1 : nan("");
        }
    }""", "returns6", options=("--fmad=false",))
    print(quant_kernel.BUILD_ID, cp.cuda.runtime.getDeviceProperties(0)["name"], cp.cuda.runtime.memGetInfo())
    for threads in [1, 4, 12, 24, 0]:
        times = []
        for _ in range(repeats+1):
            start = perf_counter()
            if threads:
                actual = quant_kernel.daily_returns(prices, offsets, threads)
            else:
                out = cp.empty_like(reference)
                kernel(((len(prices)+255)//256,), (256,), (cp.asarray(prices), cp.asarray(starts), out, np.int32(len(prices))))
                actual = out.get()
            times.append(perf_counter()-start)
            np.testing.assert_array_equal(actual, reference)
        print(json.dumps(dict(returns_threads=threads or "GPU", seconds=times, median=statistics.median(times[1:]))))


def replay(groups, repeats, gpu):
    for workload in ("append", "hole", "revision", "full"):
        start_time = perf_counter()
        inputs = []
        for bars in groups:
            index = {"append": len(bars)-1, "hole": len(bars)-10, "revision": len(bars)//2, "full": 0}[workload]
            if workload == "revision":
                bars = [replace(bar, close_p=bar.close_p/2 if bar.close_p is not None else None,
                                high_p=bar.high_p/2 if bar.high_p is not None else None,
                                low_p=bar.low_p/2 if bar.low_p is not None else None)
                        if i <= index else bar for i, bar in enumerate(bars)]
                index = 0
            inputs.append((bars, bars[index].dt_ny))
        for g, d in inputs:
            if workload == "hole":
                without = _compute_features_for_instrument([b for b in g if b.dt_ny != d],d,None)
                if len(without) != 9:
                    raise ValueError("Invalid correction fixture")
        checkpoints = []
        if workload == "append":
            for bars, day in inputs:
                state = {}
                _compute_features_for_instrument(bars[:-1], day, None, state)
                checkpoints.append(encode_state(bars[0].instrument_id, bars[-2].dt_ny, state))
        times, resumed = [], []
        for _ in range(repeats+1):
            start = perf_counter()
            expected = [_compute_features_for_instrument(g, d, None) for g, d in inputs]
            times.append(perf_counter()-start)
            if checkpoints:
                start = perf_counter()
                actual = []
                for (bars, d), payload in zip(inputs, checkpoints, strict=True):
                    key = bars[0].instrument_id
                    saved = decode_state(key, bars[-2].dt_ny, payload)
                    actual.append(_compute_features_for_instrument(bars[-1:], d, None, saved))
                    encode_state(key, d, saved)
                resumed.append(perf_counter()-start)
                if actual != expected:
                    raise ValueError("Resumed rows differ")
        if gpu and workload == "full":
            returns(groups, expected, repeats)
        print(json.dumps(dict(start_time=start_time,end_time=perf_counter(),workload=workload, resumed=resumed, rows=sum(map(len, groups)),
            output=sum(map(len, expected)), cpu_seconds=times, median=statistics.median(times[1:]),
            digest=hashlib.sha256(repr(expected).encode()).hexdigest())), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--gpu", action="store_true")
    parser.add_argument("--capture", type=int)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    print(platform.platform(), os.cpu_count(), subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip())
    for market, currency in (("US", "USD"), ("CN", "CNY")):
        path = args.folder / (market + ".json")
        if args.capture:
            args.folder.mkdir(exist_ok=True, parents=True)
            data = sample(currency, args.capture)
            with path.open("x") as f:
                json.dump(data, f, default=str)
        raw = path.read_bytes()
        groups = [[Bar(**{**b, "dt_ny": date.fromisoformat(b["dt_ny"])}) for b in g] for g in json.loads(raw)]
        print(market, len(groups), len(raw), hashlib.sha256(raw).hexdigest(), flush=True)
        replay(groups, args.repeats, args.gpu)


if __name__ == "__main__":
    main()
