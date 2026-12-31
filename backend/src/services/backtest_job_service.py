from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import math
import os
import socket
from threading import Event, Thread
import time
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import delete, exists, func, or_, select
from sqlalchemy.orm import Session

from src.core.db import SessionLocal
from src.models.tables import (
    BacktestJob,
    ExperimentCandidate,
    ExperimentTrial,
    PortfolioSnapshot,
    ResearchExperiment,
    ResearchPlan,
    Signal,
    StrategyRun,
    Transaction,
)
from src.services.backtest_engine import BacktestCancelledError, run_backtest
from src.services.market_data_maintenance_service import assert_market_data_submission_allowed

log = logging.getLogger(__name__)
UTC = timezone.utc
JobSource = Literal["manual", "research", "verification"]
TERMINAL_BACKTEST_STATUSES = {"completed", "failed", "cancelled"}
BacktestProgressPhase = Literal[
    "queued",
    "preparing",
    "running",
    "finalizing",
    "completed",
    "failed",
    "cancelled",
]
BACKTEST_FINALIZING_STAGES = {
    "zone_versions",
    "regime_versions",
    "materialization_events",
    "run_events",
    "backtest_details",
    "committing",
}
BACKTEST_PREPARING_STAGES = {"input_validation", "input_loading", "warmup"}


class BacktestVerificationError(RuntimeError):
    pass


def delete_terminal_backtest_run(
    db: Session,
    run_id: UUID,
    *,
    expected_source: JobSource,
) -> StrategyRun:
    """Delete one terminal run and its run-scoped artifacts without touching shared data."""

    run = db.execute(
        select(StrategyRun).where(StrategyRun.id == run_id).with_for_update()
    ).scalar_one_or_none()
    if run is None:
        raise LookupError("backtest not found")
    if run.mode != "backtest":
        raise ValueError("only backtest runs can be deleted")
    if run.status not in TERMINAL_BACKTEST_STATUSES:
        raise ValueError("queued or running backtests cannot be deleted")

    job = db.execute(
        select(BacktestJob).where(BacktestJob.run_id == run_id).with_for_update()
    ).scalar_one_or_none()
    if job is not None:
        source = str(job.source)
        if job.status not in TERMINAL_BACKTEST_STATUSES:
            raise ValueError("queued or running backtest jobs cannot be deleted")
    else:
        linked_trial = db.execute(
            select(ExperimentTrial.id)
            .where(ExperimentTrial.backtest_run_id == run_id)
            .limit(1)
        ).scalar_one_or_none()
        source = "research" if linked_trial is not None else "manual"
    if source != expected_source:
        raise ValueError(f"backtest belongs to {source}, not {expected_source}")

    from src.research.retention import assert_deletable
    assert_deletable(db, run, source)

    # Transaction.run_id uses SET NULL because paper/live transactions may outlive
    # a run. Backtest transactions are run artifacts, so delete them explicitly.
    db.execute(delete(Transaction).where(Transaction.run_id == run_id))
    db.delete(run)
    db.flush()
    return run


def _clamp_percent(value: Any) -> float:
    try:
        percent = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(percent):
        return 0.0
    return round(max(0.0, min(100.0, percent)), 3)


def _optional_nonnegative_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return None


def normalize_backtest_progress(
    progress: dict[str, Any] | None,
    *,
    status: str,
    attempt: int,
    max_attempts: int,
    updated_at: datetime | None = None,
) -> dict[str, Any]:
    """Return the stable public progress shape, including for legacy JSON."""

    raw = dict(progress or {})
    raw_phase = str(raw.get("phase") or "")
    if status in {"completed", "failed", "cancelled"}:
        phase = status
    elif status == "queued":
        phase = "queued"
    elif raw_phase in {"preparing", "running", "finalizing"}:
        phase = raw_phase
    else:
        phase = "running"

    percent = _clamp_percent(raw.get("percent"))
    if phase in {"queued", "preparing"}:
        percent = 0.0
    elif phase == "running":
        percent = min(85.0, percent)
    elif phase == "finalizing":
        percent = max(85.0, min(99.0, percent))
    elif phase == "completed":
        percent = 100.0

    observed_at = raw.get("updated_at") or updated_at or datetime.now(UTC)
    if isinstance(observed_at, datetime):
        observed_at = observed_at.isoformat()
    else:
        try:
            datetime.fromisoformat(str(observed_at).replace("Z", "+00:00"))
        except ValueError:
            observed_at = (updated_at or datetime.now(UTC)).isoformat()
    completed_days = raw.get("completed_days")
    total_days = raw.get("total_days")
    raw_finalizing_stage = str(raw.get("finalizing_stage") or "")
    preserve_finalizing_detail = phase in {"finalizing", "failed", "cancelled"}
    finalizing_stage = (
        raw_finalizing_stage
        if preserve_finalizing_detail and raw_finalizing_stage in BACKTEST_FINALIZING_STAGES
        else None
    )
    raw_preparing_stage = str(raw.get("preparing_stage") or "")
    preparing_stage = raw_preparing_stage if phase in {"preparing", "failed", "cancelled"} and raw_preparing_stage in BACKTEST_PREPARING_STAGES else None
    completed_items = _optional_nonnegative_int(raw.get("completed_items"))
    total_items = _optional_nonnegative_int(raw.get("total_items"))
    if not preserve_finalizing_detail:
        completed_items = None
        total_items = None
    elif completed_items is not None and total_items is not None:
        completed_items = min(completed_items, total_items)
    return {
        "phase": phase,
        "percent": percent,
        "completed_days": _optional_nonnegative_int(completed_days),
        "total_days": _optional_nonnegative_int(total_days),
        "trade_date": str(raw["trade_date"]) if raw.get("trade_date") else None,
        "finalizing_stage": finalizing_stage,
        "preparing_stage": preparing_stage,
        "completed_items": completed_items,
        "total_items": total_items,
        "attempt": max(0, int(attempt or 0)),
        "max_attempts": max(1, int(max_attempts or 1)),
        "updated_at": str(observed_at),
    }


def _job_progress(
    job: BacktestJob,
    phase: BacktestProgressPhase,
    *,
    percent: float | None,
    preserve: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    raw = dict(job.progress or {}) if preserve else {}
    raw.update(
        {
            "phase": phase,
            "attempt": job.attempt,
            "max_attempts": job.max_attempts,
            "updated_at": (now or datetime.now(UTC)).isoformat(),
        }
    )
    if percent is not None:
        raw["percent"] = percent
    return normalize_backtest_progress(
        raw,
        status=phase,
        attempt=job.attempt,
        max_attempts=job.max_attempts,
        updated_at=now,
    )


def default_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def progress_update_interval_seconds(progress: dict[str, Any]) -> float:
    phase = str(progress.get("phase") or "running")
    if phase == "running":
        return 5.0
    if phase == "finalizing":
        return 1.0
    return 0.0


def _with_worker_performance(
    summary_metrics: dict[str, Any] | None,
    *,
    job: BacktestJob,
    worker_active_ms: float,
) -> dict[str, Any]:
    metrics = dict(summary_metrics or {})
    performance = dict(metrics.get("performance") or {})
    queue_wait_ms = 0.0
    if job.created_at is not None and job.claimed_at is not None:
        queue_wait_ms = max((job.claimed_at - job.created_at).total_seconds() * 1000.0, 0.0)
    engine_total_ms = float(performance.get("engine_total_ms") or performance.get("total_ms") or 0.0)
    performance.update(
        {
            "queue_wait_ms": round(queue_wait_ms, 3),
            "worker_active_ms": round(max(worker_active_ms, 0.0), 3),
            "finalization_overhead_ms": round(max(worker_active_ms - engine_total_ms, 0.0), 3),
        }
    )
    metrics["performance"] = performance
    return metrics


def eligible_queued_job_count(db: Session, *, now: datetime | None = None) -> int:
    observed_at = now or datetime.now(UTC)
    return int(
        db.execute(
            select(func.count())
            .select_from(BacktestJob)
            .where(
                BacktestJob.status == "queued",
                BacktestJob.available_at <= observed_at,
                _research_job_eligible(),
            )
        ).scalar_one()
    )


def _research_job_eligible():
    return or_(BacktestJob.source != "research", exists(select(ExperimentTrial.id)
        .join(ResearchExperiment, ResearchExperiment.id == ExperimentTrial.experiment_id)
        .where(ExperimentTrial.id == BacktestJob.experiment_trial_id,
            ResearchExperiment.status.in_({"queued", "running"}),
            ResearchExperiment.run_manifest["technical_failure"].as_string().is_(None))))


def _lock_job_research(db, job, *, skip_locked=False):
    if job.source != "research" or job.experiment_trial_id is None:
        return None
    from src.services.research_experiment_service import lock_research_experiment
    experiment_id = db.scalar(select(ExperimentTrial.experiment_id).where(ExperimentTrial.id == job.experiment_trial_id))
    return lock_research_experiment(db, experiment_id, skip_locked=skip_locked)


def enqueue_backtest_job(
    db: Session,
    *,
    run: StrategyRun,
    payload: dict[str, Any],
    source: JobSource = "manual",
    experiment_trial_id: UUID | None = None,
    priority: int = 0,
    max_attempts: int = 2,
) -> BacktestJob:
    existing = db.execute(select(BacktestJob).where(BacktestJob.run_id == run.id)).scalar_one_or_none()
    if existing is not None:
        return existing
    if source == "manual":
        assert_market_data_submission_allowed(db)
    job = BacktestJob(
        run_id=run.id,
        experiment_trial_id=experiment_trial_id,
        source=source,
        status="queued",
        priority=priority,
        max_attempts=max(1, max_attempts),
        payload=payload,
        progress={},
    )
    db.add(job)
    db.flush()
    job.progress = _job_progress(job, "queued", percent=0.0)
    return job


def retry_failed_backtest_job(db: Session, run_id: UUID) -> StrategyRun:
    assert_market_data_submission_allowed(db)
    job = db.execute(
        select(BacktestJob).where(BacktestJob.run_id == run_id).with_for_update()
    ).scalar_one_or_none()
    if job is None:
        raise ValueError("backtest job not found")
    if job.source == "research":
        raise ValueError("research trials must be retried through their experiment workflow")
    if job.source not in {"manual", "verification"}:
        raise ValueError("backtest source cannot be retried")
    if job.status != "failed":
        raise ValueError("only failed backtests can be retried")
    original_payload = dict(job.payload or {})
    if original_payload.get("retried_by_run_id"):
        raise ValueError("backtest has already been retried")

    run = db.get(StrategyRun, run_id)
    if run is None:
        raise ValueError("backtest run not found")
    candidate = None
    verification: dict[str, Any] | None = None
    aggregate: dict[str, Any] | None = None
    if job.source == "verification":
        if original_payload.get('research_plan_id'):
            from src.models.tables import ResearchPlan
            from src.research.service import get
            from src.research.adoption import require_verification_budget
            plan = get(db, ResearchPlan, original_payload['research_plan_id'], lock=True)
            require_verification_budget(db, plan)
        candidate_id = original_payload.get("candidate_id")
        candidate = db.get(ExperimentCandidate, UUID(str(candidate_id))) if candidate_id else None
        if candidate is None:
            raise ValueError("verification candidate no longer exists")
        aggregate = dict(candidate.aggregate_metrics or {})
        verification = dict(aggregate.get("verification") or {})
        current_run_id = verification.get("runId")
        if current_run_id and str(current_run_id) != str(run.id):
            raise ValueError("verification has already been retried")

    retry_run = StrategyRun(
        strategy_id=run.strategy_id,
        strategy_version=run.strategy_version,
        mode="backtest",
        status="queued",
        window_start=run.window_start,
        window_end=run.window_end,
        initial_cash=run.initial_cash,
        benchmark_symbol=run.benchmark_symbol,
        config_snapshot=dict(run.config_snapshot or {}),
        summary_metrics={},
    )
    db.add(retry_run)
    db.flush()
    enqueue_backtest_job(
        db,
        run=retry_run,
        source=job.source,
        priority=job.priority,
        max_attempts=job.max_attempts,
        payload={**original_payload, "retry_of_run_id": str(run.id)},
    )
    job.payload = {**original_payload, "retried_by_run_id": str(retry_run.id)}

    if candidate is not None and aggregate is not None and verification is not None:
        for key in ("error", "failedAt", "cancelledAt", "verifiedAt"):
            verification.pop(key, None)
        verification.update(
            {
                "status": "queued",
                "runId": str(retry_run.id),
                "previousRunId": str(run.id),
                "retriedAt": datetime.now(UTC).isoformat(),
            }
        )
        aggregate["verification"] = verification
        candidate.aggregate_metrics = aggregate

    db.commit()
    db.refresh(retry_run)
    return retry_run


def request_backtest_cancel(db: Session, run_id: UUID, *, commit: bool = True) -> BacktestJob:
    job = db.execute(select(BacktestJob).where(BacktestJob.run_id == run_id).with_for_update()).scalar_one_or_none()
    if job is None:
        raise ValueError("backtest job not found")
    if job.status in {"completed", "failed", "cancelled"}:
        return job
    job.cancel_requested_at = datetime.now(UTC)
    experiment_id = None
    if job.status == "queued":
        job.status = "cancelled"
        job.progress = _job_progress(job, "cancelled", percent=None, preserve=True)
        run = db.get(StrategyRun, run_id)
        if run is not None:
            run.status = "cancelled"
            run.finished_at = datetime.now(UTC)
            run.error_message = "backtest cancelled before execution"
        if run is not None:
            experiment_id = _finalize_linked_trial(db, job, run)
        if job.source == "verification":
            _cancel_candidate_verification(db, dict(job.payload or {}))
    if commit:
        db.commit()
        _finalize_research_experiment(db, experiment_id)
        db.refresh(job)
    else:
        db.flush()
    return job


def recover_expired_jobs(db: Session, *, now: datetime | None = None) -> int:
    observed_at = now or datetime.now(UTC)
    jobs = list(
        db.execute(
            select(BacktestJob).where(
                BacktestJob.status == "running",
                BacktestJob.lease_expires_at.is_not(None),
                BacktestJob.lease_expires_at < observed_at,
            )
        ).scalars()
    )
    experiment_ids: set[UUID] = set()
    for job in jobs:
        _lock_job_research(db, job)
        db.refresh(job)
        if job.status != "running":
            continue
        run = db.get(StrategyRun, job.run_id)
        if job.cancel_requested_at is not None:
            job.status = "cancelled"
            job.progress = _job_progress(job, "cancelled", percent=None, preserve=True, now=observed_at)
            if run is not None:
                run.status = "cancelled"
                run.finished_at = observed_at
                run.error_message = "backtest cancelled after worker lease expired"
        elif job.source != "research" and job.attempt < job.max_attempts:
            job.status = "queued"
            job.available_at = observed_at
            job.progress = _job_progress(job, "queued", percent=0.0, now=observed_at)
            if run is not None:
                run.status = "queued"
                run.started_at = None
                run.finished_at = None
                run.error_message = None
        else:
            job.status = "failed"
            job.error_message = "backtest worker lease expired and retry budget was exhausted"
            job.payload = {**job.payload, "failure": {"error_code": "worker_lease_expired", "stage": job.progress.get("phase")}}
            job.progress = _job_progress(job, "failed", percent=None, preserve=True, now=observed_at)
            if run is not None:
                run.status = "failed"
                run.finished_at = observed_at
                run.error_message = job.error_message
        job.claimed_by = None
        job.claimed_at = None
        job.heartbeat_at = None
        job.lease_expires_at = None
        _sync_verification_terminal(db, job)
        if run is not None and job.status in {"failed", "cancelled"}:
            experiment_id = _finalize_linked_trial(db, job, run)
            if experiment_id is not None:
                experiment_ids.add(experiment_id)
    if jobs:
        db.commit()
        for experiment_id in experiment_ids:
            _finalize_research_experiment(db, experiment_id)
    return len(jobs)


def claim_next_backtest_job(
    db: Session,
    *,
    worker_id: str,
    lease_seconds: int = 120,
    exact_group: str | None = None,
) -> BacktestJob | None:
    now = datetime.now(UTC)
    recover_expired_jobs(db, now=now)
    stmt = (
        select(BacktestJob)
        .where(BacktestJob.status == "queued", BacktestJob.available_at <= now, _research_job_eligible())
        .order_by(BacktestJob.priority.desc(), BacktestJob.created_at, BacktestJob.id)
        .limit(1)
    )
    if exact_group is not None:
        stmt = stmt.where(BacktestJob.source == "research",
                          BacktestJob.payload["exact_group"].as_string() == exact_group,
                          BacktestJob.payload["exact_backend"].as_string() == "verify")
    job = db.execute(stmt).scalar_one_or_none()
    if job is None:
        db.rollback()
        return None
    if job.source == "research":
        experiment = _lock_job_research(db, job, skip_locked=True)
        if experiment is None or experiment.status not in {"queued", "running"} or (experiment.run_manifest or {}).get("technical_failure"):
            db.rollback()
            return None
    job = db.scalar(select(BacktestJob).where(BacktestJob.id == job.id, BacktestJob.status == "queued")
        .with_for_update(skip_locked=True).execution_options(populate_existing=True))
    if job is None:
        db.rollback()
        return None
    if job.cancel_requested_at is not None:
        job.status = "cancelled"
        job.progress = _job_progress(job, "cancelled", percent=None, preserve=True, now=now)
        run = db.get(StrategyRun, job.run_id)
        if run is not None:
            run.status = "cancelled"
            run.finished_at = now
        _sync_verification_terminal(db, job)
        db.commit()
        return None
    job.status = "running"
    job.attempt += 1
    job.progress = _job_progress(job, "preparing", percent=0.0, now=now)
    job.claimed_by = worker_id
    job.claimed_at = now
    job.heartbeat_at = now
    job.lease_expires_at = now + timedelta(seconds=max(30, lease_seconds))
    run = db.get(StrategyRun, job.run_id)
    if run is not None:
        run.status = "running"
    db.commit()
    db.refresh(job)
    return job


def _job_cancel_requested(job_id: UUID) -> bool:
    db = SessionLocal()
    try:
        value = db.execute(
            select(BacktestJob.cancel_requested_at).where(BacktestJob.id == job_id)
        ).scalar_one_or_none()
        return value is not None
    finally:
        db.close()


def _update_job_progress(
    job_id: UUID,
    worker_id: str,
    progress: dict[str, Any],
    *,
    lease_seconds: int,
) -> None:
    db = SessionLocal()
    try:
        job = db.get(BacktestJob, job_id)
        if job is None or job.status != "running" or job.claimed_by != worker_id:
            return
        now = datetime.now(UTC)
        job.progress = normalize_backtest_progress(
            {**progress, "attempt": job.attempt, "max_attempts": job.max_attempts, "updated_at": now},
            status="running",
            attempt=job.attempt,
            max_attempts=job.max_attempts,
            updated_at=now,
        )
        job.heartbeat_at = now
        job.lease_expires_at = now + timedelta(seconds=max(30, lease_seconds))
        db.commit()
    finally:
        db.close()


def _heartbeat_job(job_id: UUID, worker_id: str, *, lease_seconds: int) -> None:
    db = SessionLocal()
    try:
        job = db.get(BacktestJob, job_id)
        if job is None or job.status != "running" or job.claimed_by != worker_id:
            return
        now = datetime.now(UTC)
        job.heartbeat_at = now
        job.lease_expires_at = now + timedelta(seconds=max(30, lease_seconds))
        db.commit()
    finally:
        db.close()


def _heartbeat_loop(
    stop_event: Event,
    job_id: UUID,
    worker_id: str,
    lease_seconds: int,
) -> None:
    interval = max(5.0, min(30.0, lease_seconds / 3.0))
    while not stop_event.wait(interval):
        try:
            _heartbeat_job(job_id, worker_id, lease_seconds=lease_seconds)
        except Exception:
            log.exception("Backtest heartbeat failed", extra={"job_id": str(job_id)})


def _finalize_linked_trial(db: Session, job: BacktestJob, run: StrategyRun) -> UUID | None:
    if job.experiment_trial_id is None:
        return None
    trial = db.get(ExperimentTrial, job.experiment_trial_id)
    if trial is None:
        return None
    if job.status == "completed":
        trial.status = "completed"
        trial.metrics = dict(run.summary_metrics or {})
        trial.error_code = None
        trial.error_message = None
    elif job.status == "cancelled":
        trial.status = "cancelled"
        trial.error_code = "cancelled"
        trial.error_message = job.error_message
    else:
        trial.status = "failed"
        trial.error_code = (job.payload.get("failure") or {}).get("error_code", "trial_failed")
        trial.error_message = job.error_message
    trial.finished_at = datetime.now(UTC)
    if job.status == "failed":
        from src.services.research_experiment_service import stop_on_trial_failure
        stop_on_trial_failure(db, trial, stage=(job.payload.get("failure") or {}).get("stage"))
    return trial.experiment_id


def _finalize_research_experiment(db: Session, experiment_id: UUID | None) -> None:
    if experiment_id is None:
        return
    experiment = db.get(ResearchExperiment, experiment_id)
    if experiment is None:
        return
    # Local import avoids coupling the queue claim path to research planning.
    from src.services.research_experiment_service import _commit_trial_and_finalize_experiment

    _commit_trial_and_finalize_experiment(db, experiment)


def _complete_candidate_verification(
    db: Session,
    *,
    payload: dict[str, Any],
    run: StrategyRun,
) -> None:
    candidate_id = payload.get("candidate_id")
    if not candidate_id:
        raise BacktestVerificationError("verification candidate is missing")
    candidate = db.get(ExperimentCandidate, UUID(str(candidate_id)))
    if candidate is None:
        raise BacktestVerificationError("verification candidate no longer exists")
    expected = dict(payload.get("expected_metrics") or {})
    observed = dict(run.summary_metrics or {})
    tolerance = float(payload.get("metric_tolerance") or 1e-10)
    mismatches: list[str] = []
    for key, expected_value in expected.items():
        if expected_value is None:
            if observed.get(key) is not None:
                mismatches.append(key)
            continue
        if not isinstance(expected_value, (int, float)) or isinstance(expected_value, bool):
            continue
        observed_value = observed.get(key)
        if not isinstance(observed_value, (int, float)) or not math.isclose(
            float(observed_value),
            float(expected_value),
            rel_tol=tolerance,
            abs_tol=tolerance,
        ):
            mismatches.append(key)
    if mismatches:
        raise BacktestVerificationError(
            "verification metrics differ: " + ", ".join(sorted(mismatches))
        )
    aggregate = dict(candidate.aggregate_metrics or {})
    verification = dict(aggregate.get("verification") or {})
    verification.update(
        {
            "status": "completed",
            "runId": str(run.id),
            "verifiedAt": datetime.now(UTC).isoformat(),
            "metricTolerance": tolerance,
        }
    )
    aggregate["verification"] = verification
    candidate.aggregate_metrics = aggregate


def _fail_candidate_verification(db: Session, payload: dict[str, Any], message: str) -> None:
    candidate_id = payload.get("candidate_id")
    if not candidate_id:
        return
    candidate = db.get(ExperimentCandidate, UUID(str(candidate_id)))
    if candidate is None:
        return
    aggregate = dict(candidate.aggregate_metrics or {})
    verification = dict(aggregate.get("verification") or {})
    verification.update(
        {"status": "failed", "error": message[:2000], "failedAt": datetime.now(UTC).isoformat()}
    )
    aggregate["verification"] = verification
    candidate.aggregate_metrics = aggregate


def _cancel_candidate_verification(db: Session, payload: dict[str, Any]) -> None:
    candidate_id = payload.get("candidate_id")
    if not candidate_id:
        return
    candidate = db.get(ExperimentCandidate, UUID(str(candidate_id)))
    if candidate is None:
        return
    aggregate = dict(candidate.aggregate_metrics or {})
    verification = dict(aggregate.get("verification") or {})
    verification.update(
        {"status": "cancelled", "cancelledAt": datetime.now(UTC).isoformat()}
    )
    aggregate["verification"] = verification
    candidate.aggregate_metrics = aggregate


def _sync_verification_terminal(db: Session, job: BacktestJob) -> None:
    if job.source != "verification":
        return
    if job.status == "failed":
        _fail_candidate_verification(db, dict(job.payload or {}), job.error_message or "Verification failed")
    elif job.status == "cancelled":
        _cancel_candidate_verification(db, dict(job.payload or {}))


def execute_backtest_job(
    job_id: UUID,
    *,
    worker_id: str,
    lease_seconds: int = 120,
    verification_group=None,
    account_index: int = 0,
) -> None:
    worker_started = time.perf_counter()
    db = SessionLocal()
    last_progress_write = 0.0
    last_progress_key: tuple[str, str] | None = None
    heartbeat_stop: Event | None = None
    heartbeat_thread: Thread | None = None
    try:
        job = db.get(BacktestJob, job_id)
        if job is None or job.status != "running" or job.claimed_by != worker_id:
            return
        if job.cancel_requested_at is not None:
            raise BacktestCancelledError("backtest cancelled before execution")
        payload = dict(job.payload or {})
        if job.source == "research" and payload.get("exact_backend"):
            import quant_kernel
            if payload["exact_binary"] != quant_kernel.BINARY_SHA256:
                raise BacktestVerificationError("Approved native build changed. Review a new search plan.")
        prepared = payload.get("prepared_dataset") if job.source in {"research", "verification"} else None
        forward_research = job.source == "research" and bool(
            prepared and prepared["manifest"].get("research_scope_fingerprint")
        )
        if job.source == "verification" and payload.get("research_plan_id"):
            from src.research.service import check_computation_budget, get
            check_computation_budget(get(db, ResearchPlan, payload["research_plan_id"]))
        heartbeat_stop = Event()
        heartbeat_thread = Thread(
            target=_heartbeat_loop,
            args=(heartbeat_stop, job.id, worker_id, lease_seconds),
            name=f"backtest-heartbeat-{job.id}",
            daemon=True,
        )
        heartbeat_thread.start()
        run = db.get(StrategyRun, job.run_id)
        if run is None:
            raise ValueError("backtest run not found")
        # A retry starts from an empty run-scoped detail set. The shared
        # support/resistance materialization remains reusable.
        db.execute(delete(Signal).where(Signal.run_id == run.id))
        db.execute(delete(Transaction).where(Transaction.run_id == run.id))
        db.execute(delete(PortfolioSnapshot).where(PortfolioSnapshot.run_id == run.id))
        db.commit()

        def report(progress: dict[str, Any]) -> None:
            nonlocal last_progress_key, last_progress_write
            now = time.monotonic()
            phase = str(progress.get("phase") or "running")
            progress_key = (phase, str(progress.get("finalizing_stage") or progress.get("preparing_stage") or ""))
            interval = progress_update_interval_seconds(progress)
            if progress_key == last_progress_key and now - last_progress_write < interval:
                return
            last_progress_key = progress_key
            last_progress_write = now
            _update_job_progress(
                job.id,
                worker_id,
                progress,
                lease_seconds=lease_seconds,
            )

        run_backtest(
            db=db,
            strategy_id=payload["strategy_id"],
            start_date=datetime.fromisoformat(payload["start_date"]).date(),
            end_date=datetime.fromisoformat(payload["end_date"]).date(),
            initial_cash=float(payload.get("initial_cash") or 100_000.0),
            benchmark_symbol=payload.get("benchmark_symbol"),
            commission_bps=payload.get("commission_bps"),
            commission_min=payload.get("commission_min"),
            slippage_bps=payload.get("slippage_bps"),
            universe_symbols=payload.get("universe_symbols"),
            universe_metadata=payload.get("universe_metadata"),
            universe_policy=payload.get("universe_policy"),
            existing_run_id=run.id,
            runtime_params_override=payload.get("runtime_params_override"),
            expected_algorithm_revision=payload.get("expected_algorithm_revision"),
            persist_level=payload.get("persist_level") or "full",
            cancel_check=lambda: _job_cancel_requested(job.id),
            progress_callback=report,
            prepared_dataset=prepared,
            event_risk_context=payload.get('event_risk_context') if job.source == 'research' else None,
            research_trial_id=job.experiment_trial_id if job.source == "research" else None,
            required_validation_scope="forward_only" if forward_research else "full",
            **(dict(exact_backend=payload["exact_backend"], exact_cuda=payload["exact_cuda"],
                    verification_group=verification_group,
                    account_index=account_index) if job.source == "research" and payload.get("exact_backend") else {}),
        )
        job = db.get(BacktestJob, job.id)
        run = db.get(StrategyRun, run.id)
        assert job is not None and run is not None
        # Progress is written through a separate heartbeat session while the
        # engine runs. Refresh before the terminal transition so finalizing
        # day counters are not replaced by this session's stale preparing JSON.
        _lock_job_research(db, job)
        db.refresh(job)
        if job.cancel_requested_at is not None:
            raise BacktestCancelledError("backtest cancelled before completion")
        if job.source == "verification":
            _complete_candidate_verification(db, payload=payload, run=run)
        job.status = "completed"
        completed_at = datetime.now(UTC)
        job.progress = _job_progress(job, "completed", percent=100.0, preserve=True, now=completed_at)
        job.heartbeat_at = completed_at
        job.lease_expires_at = None
        job.error_message = None
        if payload.get("exact_backend"):
            job.payload = {**job.payload, "exact_execution": run.summary_metrics["performance"]["exact_execution"]}
        experiment_id = _finalize_linked_trial(db, job, run)
        run.summary_metrics = _with_worker_performance(
            run.summary_metrics,
            job=job,
            worker_active_ms=(time.perf_counter() - worker_started) * 1000.0,
        )
        db.commit()
        _finalize_research_experiment(db, experiment_id)
    except Exception as exc:
        db.rollback()
        job = db.get(BacktestJob, job_id)
        if job is None:
            raise
        _lock_job_research(db, job)
        db.refresh(job)
        run = db.get(StrategyRun, job.run_id)
        failure_stage = job.progress.get("finalizing_stage") or job.progress.get("preparing_stage") or job.progress.get("phase")
        cancelled = isinstance(exc, BacktestCancelledError) or job.cancel_requested_at is not None
        if cancelled:
            job.status = "cancelled"
            job.error_message = str(exc)
            job.progress = _job_progress(job, "cancelled", percent=None, preserve=True)
        elif isinstance(exc, BacktestVerificationError):
            job.status = "failed"
            job.error_message = str(exc)[:2000]
            job.progress = _job_progress(job, "failed", percent=None, preserve=True)
        elif job.source != "research" and job.attempt < job.max_attempts:
            job.status = "queued"
            job.available_at = datetime.now(UTC) + timedelta(seconds=5)
            job.error_message = str(exc)[:2000]
            job.progress = _job_progress(job, "queued", percent=0.0)
            if run is not None:
                run.status = "queued"
                run.started_at = None
                run.finished_at = None
                run.error_message = None
        else:
            job.status = "failed"
            job.error_message = str(exc)[:2000]
            job.progress = _job_progress(job, "failed", percent=None, preserve=True)
        if job.status == "failed":
            job.payload = {**job.payload, "failure": {"error_code": getattr(exc, "code", "trial_failed"),
                "stage": failure_stage}}
        job.claimed_by = None
        job.claimed_at = None
        job.heartbeat_at = None
        job.lease_expires_at = None
        _sync_verification_terminal(db, job)
        if run is not None and job.status in {"failed", "cancelled"}:
            run.status = job.status
            run.finished_at = datetime.now(UTC)
            run.error_message = job.error_message
            experiment_id = _finalize_linked_trial(db, job, run)
        else:
            experiment_id = None
        db.commit()
        _finalize_research_experiment(db, experiment_id)
        if job.status == "failed":
            log.exception("Backtest job exhausted retries", extra={"job_id": str(job_id)})
    finally:
        if heartbeat_stop is not None:
            heartbeat_stop.set()
        if heartbeat_thread is not None:
            heartbeat_thread.join(timeout=5.0)
        db.close()
