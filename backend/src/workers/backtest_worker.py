from __future__ import annotations

import argparse
from concurrent.futures import Future, ProcessPoolExecutor, ThreadPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from datetime import date
import logging
import multiprocessing
import os
import time
from uuid import UUID

from src.core.db import SessionLocal
from src.services.backtest_job_service import (
    claim_next_backtest_job,
    default_worker_id,
    execute_backtest_job,
    recover_expired_jobs,
)
from src.services.backtest_worker_config import resolve_backtest_worker_concurrency, worker_capacity

log = logging.getLogger(__name__)


def create_backtest_executor(concurrency: int) -> ProcessPoolExecutor:
    return ProcessPoolExecutor(
        max_workers=resolve_backtest_worker_concurrency(concurrency),
        mp_context=multiprocessing.get_context("spawn"),
    )


def execute_verified_jobs(job_ids: list[UUID], *, worker_id: str, lease_seconds: int) -> None:
    """Share the CUDA context only. Transactions, heartbeat and cancellation remain per job."""
    from src.services.exact_batch import VerificationBatch

    group = VerificationBatch(len(job_ids))

    def run(index):
        try:
            execute_backtest_job(job_ids[index], worker_id=worker_id, lease_seconds=lease_seconds,
                                 verification_group=group, account_index=index)
        finally:
            group.abort()

    with ThreadPoolExecutor(max_workers=len(job_ids)) as executor:
        list(executor.map(run, range(len(job_ids))))


def run_worker(*, concurrency: int, poll_seconds: float, lease_seconds: int, once: bool) -> None:
    configured_concurrency = resolve_backtest_worker_concurrency(concurrency)
    worker_id = default_worker_id()
    active: dict[Future[None], list[UUID]] = {}
    verifying = None
    with create_backtest_executor(configured_concurrency) as executor:
        while True:
            for future in list(active):
                if not future.done():
                    continue
                job_id = active.pop(future)
                if future is verifying:
                    verifying = None
                try:
                    future.result()
                except BrokenProcessPool:
                    log.exception("Backtest process pool failed", extra={"job_id": str(job_id)})
                    raise
                except Exception:
                    log.exception("Backtest worker task failed", extra={"job_id": str(job_id)})

            while verifying is None:
                capacity = worker_capacity(configured_concurrency) - sum(map(len, active.values()))
                if capacity <= 0:
                    break
                db = SessionLocal()
                try:
                    recover_expired_jobs(db)
                    job = claim_next_backtest_job(
                        db,
                        worker_id=worker_id,
                        lease_seconds=lease_seconds,
                    )
                    if job is None:
                        break
                    jobs = [job.id]
                    payload = getattr(job, "payload", None) or {}
                    verify = payload.get("exact_backend") == "verify"
                    if verify:
                        from src.services.exact_batch import account_limit

                        window = date.fromisoformat(payload["end_date"]) - date.fromisoformat(payload["start_date"])
                        # Dynamic membership is unknown until the prepared input is opened.
                        symbols = len(payload["universe_symbols"]) if payload["universe_symbols"] else 5000
                        limit = min(capacity, account_limit(window.days + 1, symbols))
                        while len(jobs) < limit:
                            peer = claim_next_backtest_job(db, worker_id=worker_id, lease_seconds=lease_seconds,
                                                           exact_group=payload["exact_group"])
                            if peer is None:
                                break
                            jobs.append(peer.id)
                finally:
                    db.close()
                if verify:
                    future = executor.submit(execute_verified_jobs, jobs, worker_id=worker_id, lease_seconds=lease_seconds)
                    verifying = future
                else:
                    future = executor.submit(execute_backtest_job, jobs[0], worker_id=worker_id, lease_seconds=lease_seconds)
                active[future] = jobs

            if once and not active:
                return
            time.sleep(max(0.1, poll_seconds))


def main() -> None:
    parser = argparse.ArgumentParser(description="Run durable PostgreSQL-backed backtest jobs.")
    parser.add_argument(
        "--concurrency",
        type=int,
        default=None,
    )
    parser.add_argument("--poll-seconds", type=float, default=1.0)
    parser.add_argument("--lease-seconds", type=int, default=120)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    concurrency = resolve_backtest_worker_concurrency(args.concurrency)
    # Spawned jobs derive their per-run CPU budget from the environment.
    os.environ["BACKTEST_WORKER_CONCURRENCY"] = str(concurrency)
    run_worker(
        concurrency=concurrency,
        poll_seconds=args.poll_seconds,
        lease_seconds=args.lease_seconds,
        once=args.once,
    )


if __name__ == "__main__":
    main()
