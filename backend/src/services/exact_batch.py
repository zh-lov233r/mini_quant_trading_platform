"""Exact backtests. CUDA checks T-close signals and the account recurrence against native witnesses.

CUDA maintains independent accounts across market sessions and input blocks. The research worker
retains a full CPU witness until a faster workload passes certification.
"""
from __future__ import annotations

import atexit
from concurrent.futures import ThreadPoolExecutor
import ctypes
from functools import cache
from hashlib import sha256
from math import isfinite
from pathlib import Path
import sys
import weakref
from threading import Barrier, BrokenBarrierError
from time import perf_counter

import numpy as np
import psutil
import quant_kernel


def first_difference(cpu, device):
    """Strict equality, including staged orders, null positions and SR history."""
    native = isinstance(cpu, quant_kernel.KernelResult) and isinstance(device, quant_kernel.KernelResult)
    if native and cpu.same_ledger(device):
        return None

    def compare(path, left, right):
        if isinstance(left, dict):
            if not isinstance(right, dict) or left.keys() != right.keys():
                return path + ".columns"
            for key in left:
                diff = compare(f"{path}.{key}", left[key], right[key])
                if diff:
                    return diff
        elif isinstance(left, np.ndarray):
            if left.shape != right.shape or left.dtype != right.dtype:
                return path + ".layout"
            equal = left == right
            if left.dtype.kind == "f":
                # NaN marks absent optional native fields. Infinite prices,
                # balances or metrics never constitute a successful comparison.
                equal &= np.isfinite(left)
                equal |= np.isnan(left) & np.isnan(right)
            if not equal.all():
                return f"{path}[{int(equal.argmin())}]"
        elif isinstance(left, (int, float, str)) or left is None:
            if left != right or (isinstance(left, float) and not isfinite(left)):
                return path
        else:
            if len(left) != len(right):
                return path + ".length"
            for i, (a, b) in enumerate(zip(left, right, strict=True)):
                if a != b:
                    return f"{path}[{i}]"
        return None

    for name in ("symbols", "signals", "trades", "positions", "equity", "universe_membership",
                 "support_resistance", "summary"):
        diff = compare(name, getattr(cpu, name), getattr(device, name))
        if diff:
            return diff
    return "native_ledger" if native else None


CUDA_SOURCE = Path(__file__).with_name("exact_orders.cu")


class DeviceFailure(RuntimeError):
    """Failure specific to the optional device, never a market data or cancellation error."""


@cache
def _windows_device(pci_bus_id):
    # WDDM can report the process budget through CUDA even while other
    # applications own several GiB. Query the driver by PCI ID, not ordinal.
    try:
        driver = ctypes.WinDLL("nvml.dll", winmode=0x800)  # System32 only
    except OSError as exc:
        raise DeviceFailure("NVML unavailable") from exc
    if driver.nvmlInit_v2():
        raise DeviceFailure("NVML initialization failed")
    atexit.register(driver.nvmlShutdown)
    handle = ctypes.c_void_p()
    if driver.nvmlDeviceGetHandleByPciBusId_v2(pci_bus_id.encode("ascii"), ctypes.byref(handle)):
        raise DeviceFailure("NVML device lookup failed")
    return driver, handle


def _windows_free_bytes(pci_bus_id):
    driver, handle = _windows_device(pci_bus_id)
    memory = (ctypes.c_ulonglong * 3)()  # nvmlMemory_t: total, free, used
    if driver.nvmlDeviceGetMemoryInfo(handle, ctypes.byref(memory)):
        raise DeviceFailure("NVML memory query failed")
    return memory[1]


class CudaOrders:
    def __init__(self, streams=1):
        import cupy as cp
        from cupy.cuda.compiler import CompileException

        self.cp = cp
        self.errors = (cp.cuda.runtime.CUDARuntimeError, cp.cuda.memory.OutOfMemoryError, CompileException)
        code = CUDA_SOURCE.read_bytes()
        self.digest = sha256(code).hexdigest()
        try:
            module = cp.RawModule(code=code.decode(), options=("--std=c++17", "--fmad=false"))
            self.kernel = module.get_function("settle")
            self.signals = module.get_function("signals")
            self.rank_signals = module.get_function("rank_signals")
            self.streams = [cp.cuda.Stream(non_blocking=True) for _ in range(streams)]
            self.name = cp.cuda.runtime.getDeviceProperties(cp.cuda.Device().id)["name"].decode()
        except self.errors as exc:
            raise DeviceFailure(type(exc).__name__) from exc
        self.calls = self.orders = self.upload = self.download = self.retries = 0
        self.elapsed = self.device_ms = self.kernel_ms = 0.

        self.market_refs = self.market = self.signal_buffers = None
        self.market_uploads = self.market_hits = self.market_bytes = 0
        self.signal_rows = self.signal_blocks = 0
        self.signal_ms = self.decision_ms = self.rank_ms = self.market_ms = 0.
        self.state = None
        self.buffers = None
        self.resident_bytes = self.peak_bytes = self.sessions = self.blocks = 0
        self.dispatched = False

    def _memory_info(self):
        free, total = self.cp.cuda.runtime.memGetInfo()
        if sys.platform == "win32":
            free = min(free, _windows_free_bytes(self.cp.cuda.Device().pci_bus_id))
        return free, total

    def _reserve(self, required):
        free, total = self._memory_info()
        if free - required < max(2 << 30, total * .15):
            raise MemoryError("device_reserve")

    def _upload_columnar(self, values):
        # cp.asarray may stage an entire matrix in pinned system memory.
        # Copy directly from contiguous host columns, with bounded driver transfers.
        cp = self.cp
        source = np.asfortranarray(values)
        target = cp.empty(source.shape, dtype=source.dtype, order="F")
        step = 64 << 20
        for offset in range(0, source.nbytes, step):
            cp.cuda.runtime.memcpy(target.data.ptr + offset, source.ctypes.data + offset,
                                   min(step, source.nbytes - offset), cp.cuda.runtime.memcpyHostToDevice)
        return target

    def bind_market(self, dataset):
        """Keep one prepared chunk on device across days and account tiles."""
        arrays = dataset.integers, dataset.floats
        if not dataset.writeable and self.market_refs and all(
                ref() is a for ref, a in zip(self.market_refs, arrays, strict=True)):
            self.market_hits += 1
            return self.generate_signals
        self.market_refs = self.market = None
        self.market_bytes = 0
        size = sum(a.nbytes for a in arrays)
        start = perf_counter()
        try:
            self._reserve(size)
            with self.streams[0]:
                self.market = tuple(self._upload_columnar(a) for a in arrays)
        except (*self.errors, MemoryError) as exc:
            raise DeviceFailure(type(exc).__name__) from exc
        if not dataset.writeable:
            self.market_refs = tuple(weakref.ref(a) for a in arrays)
        self.market_bytes = size
        self.market_uploads += 1
        self.market_ms += (perf_counter() - start) * 1000
        self.upload += size
        self._peak()
        return self.generate_signals

    def _peak(self):
        buffers = (self.buffers or []) + (self.signal_buffers or [])
        self.peak_bytes = max(self.peak_bytes, self.resident_bytes + self.market_bytes + sum(b.nbytes for b in buffers))

    def generate_signals(self, specs, state, geometry, setups):
        cp = self.cp
        started = perf_counter()
        inputs = specs, state, geometry, setups
        shapes = [(max(1, len(a)), a.shape[1]) for a in inputs] + [(len(state), 1), (len(state), 6)]
        ids, prices = self.market
        stride = np.int64(len(ids))
        try:
            if self.signal_buffers is None or any(
                    len(b) < h for b, (h, _) in zip(self.signal_buffers, shapes)):
                self.signal_buffers = None
                self._reserve(sum(h*w*8 for h, w in shapes))
                self.signal_buffers = [cp.empty(shape, dtype=cp.float64) for shape in shapes]
                self._peak()
            with self.streams[0]:
                for buf, a in zip(self.signal_buffers, inputs):
                    if len(a):
                        buf[:len(a)].set(a)
                ready, scored, ranked = cp.cuda.Event(), cp.cuda.Event(), cp.cuda.Event()
                ready.record()
                days, context, levels, factors, scratch, result = self.signal_buffers
                self.signals((len(specs),), (128,), (ids, prices, stride, days, context, levels, factors, result))
                scored.record()
                self.rank_signals((len(specs),), (128,), (ids, stride, days, scratch, result))
                ranked.record()
                host = result[:len(state)].get()
            self.decision_ms += cp.cuda.get_elapsed_time(ready, scored)
            self.rank_ms += cp.cuda.get_elapsed_time(scored, ranked)
        except (*self.errors, MemoryError) as exc:
            raise DeviceFailure(type(exc).__name__) from exc
        self.signal_ms += (perf_counter() - started) * 1000
        self.signal_rows += len(state)
        self.signal_blocks += 1
        self.upload += sum(a.nbytes for a in inputs)
        self.download += host.nbytes
        return host


    def _run(self, accounts, orders, events, reset, offset, days):
        """Only workspace pressure before the first launch of a block permits a retry."""
        cp = self.cp
        n = len(accounts)
        size = len(orders) + n
        shapes = ((n, 12), (max(1, len(orders)), 12), (max(1, len(events)), 5), (size, 8))
        if self.buffers is None or any(len(b) < h for b, (h, _) in zip(self.buffers, shapes)):
            self.buffers = None
            self._reserve(sum(h * w * 8 for h, w in shapes))
            self.buffers = [cp.empty(shape, dtype=cp.float64) for shape in shapes]
        a, o, e, y = self.buffers
        self._peak()
        host = np.empty((size, 8))
        self.dispatched = True
        step = ((n // days + len(self.streams) - 1) // len(self.streams)) * days
        pending = []
        # The callback is synchronous. Distinct streams own disjoint rows of
        # the same allocation. Global order and event offsets stay unchanged.
        for stream, start in zip(self.streams, range(0, n, step)):
            stop = min(n, start + step)
            rows = accounts[start:stop]
            left, right = int(rows[0, 0]), int(rows[-1, 2])
            first, limit = int(rows[0, 4]), int(rows[-1, 5])
            with stream:
                begin, ready, computed, done = [cp.cuda.Event() for _ in range(4)]
                begin.record()
                a[start:stop].set(rows)
                if right > left:
                    o[left:right].set(orders[left:right])
                if limit > first:
                    e[first:limit].set(events[first:limit])
                ready.record()
                self.kernel(((len(rows) // days + 63) // 64,), (64,),
                    (a[start:], o, e, self.state[offset + start // days:], y[n:], y[start:],
                     np.int32(self.state.shape[1]), np.int32(len(rows) // days), np.int32(reset), np.int32(days)))
                computed.record()
                y[start:stop].get(out=host[start:stop], blocking=False)
                if right > left:
                    y[n+left:n+right].get(out=host[n+left:n+right], blocking=False)
                done.record()
                pending.append((begin, ready, computed, done))
        for begin, ready, computed, done in pending:
            done.synchronize()
            self.kernel_ms += cp.cuda.get_elapsed_time(ready, computed)
            self.device_ms += cp.cuda.get_elapsed_time(begin, done)
        return host

    def __call__(self, accounts, orders, events, reset, days=1):
        start = perf_counter()
        n = len(accounts) // days
        try:
            if reset:
                stride = 4 + 6 * int(accounts[:, 6].max())
                if self.state is None or self.state.shape != (n, stride):
                    self.state = None
                    self._reserve(n * stride * 8)
                    self.state = self.cp.empty((n, stride), dtype=self.cp.float64)
                self.resident_bytes = self.state.nbytes
            if self.state is None or len(self.state) != n:
                raise DeviceFailure("Lost resident account batch")
            self.dispatched = False
            try:
                result = self._run(accounts, orders, events, reset, 0, days)
            except MemoryError:
                if n < 2 or self.dispatched:
                    raise
                self.retries += 1
                mid = (n // 2) * days
                cut, change = int(accounts[mid, 0]), int(accounts[mid, 4])
                tail = accounts[mid:].copy()
                tail[:, :3] -= cut
                tail[:, 4:6] -= change
                left = self._run(accounts[:mid], orders[:cut], events[:change], reset, 0, days)
                right = self._run(tail, orders[cut:], events[change:], reset, mid // days, days)
                result = np.concatenate([left[:mid], right[:n * days - mid], left[mid:], right[n * days - mid:]])
        except (*self.errors, MemoryError) as exc:
            raise DeviceFailure(type(exc).__name__) from exc
        self.elapsed += perf_counter() - start
        self.sessions += days
        self.blocks += 1
        self.calls += int(bool(len(orders)))
        self.orders += len(orders)
        self.upload += accounts.nbytes + orders.nbytes + events.nbytes
        self.download += result.nbytes
        return result

    def metrics(self):
        return dict(device=self.name, cuda_sha256=self.digest, launches_with_orders=self.calls,
                    market_uploads=self.market_uploads, market_hits=self.market_hits, market_bytes=self.market_bytes,
                    market_ms=round(self.market_ms, 3), signal_rows=self.signal_rows, signal_blocks=self.signal_blocks,
                    signal_ms=round(self.signal_ms, 3), decision_ms=round(self.decision_ms, 3), rank_ms=round(self.rank_ms, 3),
                    orders=self.orders, resident_bytes=self.resident_bytes, peak_bytes=self.peak_bytes,
                    trading_sessions=self.sessions, settlement_blocks=self.blocks, h2d_bytes=self.upload, d2h_bytes=self.download,
                    settlement_ms=round(self.elapsed * 1000, 3), kernel_ms=round(self.kernel_ms, 3),
                    stream_ms=round(self.device_ms, 3), reduced_batches=self.retries)


def account_limit(sessions, symbols, *, observed_text=0, available=None):
    """Budget a pair of ledgers, including numeric columns and arena slack."""
    if available is None:
        available = psutil.virtual_memory().available
    budget = min(512 << 20, (available - (8 << 30)) // 2)
    estimate = max(1 << 20, sessions * (16384 + 224 * symbols), 3 * observed_text)
    return max(1, min(128, budget // estimate))


def settlement_days(accounts, symbols):
    # Budget for both the block being checked and the next provisional block.
    return max(1, min(16, (64 << 20) // (2 * accounts * max(1, symbols) * 256)))


def replay_batch(datasets, runtimes, options, execute, check=None, *, workers=4, block_sessions=None):
    """Strict offline mode. Never substitute CPU results when measuring CUDA."""
    sessions = [quant_kernel.create_backtest_session(runtime, options) for runtime in runtimes]
    if not sessions:
        raise ValueError("Empty batch")
    for dataset in datasets:
        if check:
            check()
        days = block_sessions if block_sessions is not None else settlement_days(
            len(sessions), len(dataset.sidecar["symbols"])
        )
        signals = execute.bind_market(dataset) if hasattr(execute, "bind_market") else None
        quant_kernel.consume_exact_batch(sessions, dataset, execute, workers, days, signals)
    return [session.finish() for session in sessions]


# Empty until independent multi-window parity AND end-to-end speedup are measured.
# A device check is explicit. Auto never dispatches an uncertified workload.
def route(request):
    if request == "cpu":
        return "cpu", "cpu_requested"
    if request == "auto":
        return "cpu", "not_certified"
    if request == "verify":
        return "verify", None
    raise ValueError("Unknown exact backend")


class VerificationBatch:
    """Rendezvous of co-leased trials. Each thread owns its own DB session.

    Waiters keep their dataset handles alive. Only identical archived input
    chunks can use a single native view. A failed peer releases all waiters.
    """
    def __init__(self, count):
        self.items = [None] * count
        self.reason = None
        self.device = None
        self.barrier = Barrier(count, self._step, timeout=120)
        self.closed = False
        self.chunk = 0
        self.pending = None

    def abort(self):
        if not self.closed:
            self.barrier.abort()

    def _step(self):
        self.pending = None
        if self.reason:
            return
        chunks = [item[1] for item in self.items]
        if any(chunk != chunks[0] for chunk in chunks):
            self.reason = "input_mismatch"
            return
        if chunks[0] is None:
            # All peers have already compared their own ledgers. Report
            # the first mismatch in account order, independent of timing.
            self.reason = next((item[2] for item in self.items if item[2]), None)
            self.closed = True
            return
        # Only share immutable input. Frozen geometry readers can own a
        # thread-bound SQLite connection and must stay on the caller.
        if all(item[4] for item in self.items):
            worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cuda-replay")
            try:
                self.pending = worker.submit(self._verify)
            except (MemoryError, RuntimeError) as exc:
                self.reason = "device_failure:" + type(exc).__name__
            finally:
                worker.shutdown(wait=False)
        else:
            self._verify()

    def _verify(self):
        try:
            if self.device is None:
                self.device = CudaOrders()
            if any(item[3] is not None and item[3] != self.device.digest for item in self.items):
                self.reason = "device_failure:kernel_changed"
                return
            dataset = self.items[0][2]
            days = settlement_days(len(self.items), len(dataset.sidecar["symbols"]))
            quant_kernel.consume_exact_batch(
                [item[0] for item in self.items], dataset, self.device, min(4, len(self.items)), days,
                self.device.bind_market(dataset),
            )
            self.chunk += 1
        except (ImportError, OSError, DeviceFailure, MemoryError, RuntimeError, TypeError, ValueError) as exc:
            # CPU errors and cancellations occur outside this device-only boundary.
            if isinstance(exc, RuntimeError) and str(exc).startswith((
                    "Device fill mismatch at", "Device daily mismatch at", "Device signal mismatch at")):
                self.reason = "ledger_mismatch:" + str(exc)
            else:
                self.reason = "device_failure:" + type(exc).__name__

    def sync(self, index, candidate, identity, data, expected_digest=None, *, cpu_session=None):
        if self.reason:
            if cpu_session is not None:
                cpu_session.consume(data)
            return
        if identity is None:
            # same_ledger releases the GIL. Reuse the per-job threads rather
            # than serializing all comparisons inside the barrier action.
            try:
                diff = first_difference(data, candidate.finish())
                data = "ledger_mismatch:" + diff if diff else None
            except (MemoryError, RuntimeError, ValueError) as exc:
                data = "device_failure:" + type(exc).__name__
        overlap = cpu_session is not None and not data.writeable and "frozen_sr_geometry" not in data.sidecar
        self.items[index] = candidate, identity, data, expected_digest, overlap
        try:
            try:
                self.barrier.wait()
            except BrokenBarrierError:
                self.reason = self.reason or "peer_stopped"
            # Keep cancellation, heartbeat and DB callbacks on the job thread.
            if cpu_session is not None:
                cpu_session.consume(data)
        finally:
            # Pipeline chunks may be unmapped immediately on return, even
            # when the CPU raised. Drain the reader before releasing them.
            try:
                if self.pending is not None:
                    self.pending.result()
            finally:
                self.items[index] = None

    def evidence(self):
        stats = self.device.metrics() if self.device else {}
        reason = self.reason or ("no_orders" if not stats.get("orders") else None)
        return dict(requested="verify", actual="cpu" if reason else "hybrid_verified",
                    accounts=len(self.items), reason=reason, checked_chunks=self.chunk, precision="float64",
                    binary_sha256=quant_kernel.BINARY_SHA256, **stats)
