"""Device-only scaling test with deterministic FP64 CPU verification, no market access."""
import argparse
import hashlib
import json
from time import perf_counter
import statistics
import numpy as np

from src.research.batch_search import score_arrays


def main():
    import cupy as cp
    import psutil
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--events", type=int, default=1000000)
    parser.add_argument("--candidates", type=int, default=1000000)
    parser.add_argument("--batch-size", type=int, default=65536)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--events-only", action="store_true")
    args = parser.parse_args()
    if min(args.events, args.candidates, args.batch_size, args.repeats) < 1:
        parser.error("All limits must be positive")
    pool = cp.get_default_memory_pool()
    process = psutil.Process()
    device = cp.cuda.Device()
    print(json.dumps(dict(device=cp.cuda.runtime.getDeviceProperties(device.id)["name"].decode(),
        driver=cp.cuda.runtime.driverGetVersion(), free=device.mem_info[0], ram=psutil.virtual_memory().available)),flush=True)
    score_arrays([(1.,.01)],[0.])
    thresholds = [] if args.events_only else [10**i for i in range(2, 7) if 10**i < args.candidates]
    stages = [(args.events, k) for k in thresholds]
    stages.extend((args.events * 2**i, args.candidates) for i in range(11))
    for n, k in stages:
        pool.free_all_blocks()
        ram, free = psutil.virtual_memory().available, device.mem_info[0]
        if 128*n + 64*k > .65*ram or 32*n+24*min(k,args.batch_size) > .70*free:
            print(json.dumps(dict(stop="headroom",events=n,thresholds=k,available_ram=ram,free_gpu=free)),flush=True)
            break
        rng = np.random.default_rng(368)
        events = rng.random((n,2))
        events[:,0] *= 100.
        events[:,1] -= .5
        limits = np.linspace(0,100,k)
        start_time = perf_counter()
        timings, breakdown = [], []
        digest = None
        for _ in range(args.repeats):
            start = perf_counter()
            result = score_arrays(events,limits,batch_size=args.batch_size,timings=breakdown)
            timings.append(perf_counter()-start)
            actual = hashlib.sha256(result).hexdigest()
            if digest and actual != digest:
                raise RuntimeError("unstable results")
            digest = actual
            del result
        mem = process.memory_info()
        print(json.dumps(dict(start_time=start_time,end_time=perf_counter(),events=n,thresholds=k,seconds=timings,breakdown=breakdown,median=statistics.median(timings),
            peak_rss=getattr(mem,"peak_wset",mem.rss),gpu_pool=pool.total_bytes(),
            free_gpu=device.mem_info[0],sha256=digest)),flush=True)
        del events, limits


if __name__ == "__main__":
    main()
