from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from src.models.tables import (
    BacktestJob,
    SignalScanRun,
    SignalDataReady,
    MarketDataMaintenanceState,
    ResearchExperiment,
    SupportResistanceMaterialization,
)


UTC = timezone.utc
MARKET_DATA_MAINTENANCE_STATE_ID = 1
MARKET_DATA_ADVISORY_LOCK_KEY = 7_314_582_019
TERMINAL_EXPERIMENT_STATUSES = {"completed", "partially_failed", "failed", "cancelled"}
ValidationScope = Literal["full", "forward_only"]


class MarketDataMaintenanceError(ValueError):
    code = "market_data_maintenance"


def validate_quality_report(validation_scope: ValidationScope, quality_report: dict[str, Any] | None) -> None:
    if not quality_report or quality_report.get('validation_scope') != validation_scope or quality_report.get('status') not in {'PASS', 'WARN'}:
        raise MarketDataMaintenanceError('A successful quality report for the requested validation scope is required')
    global_status = (quality_report.get('global_full') or {}).get('status')
    if global_status not in {'PASS', 'WARN', 'FAIL'}:
        raise MarketDataMaintenanceError('The global full-validation result must remain explicit')
    if validation_scope == 'full' and global_status == 'FAIL':
        raise MarketDataMaintenanceError('Full validation cannot certify a failed global quality report')


def compact_quality_report(report: dict[str, Any]) -> dict[str, Any]:
    """Bound persisted/UI evidence; the full quality report remains in the audit output."""
    global_full = report.get('global_full') or {}
    excluded = report.get('excluded_non_dependency') or {}
    issues, global_issues = report.get('corporate_action_issues', []), global_full.get('corporate_action_issues', [])
    legacy, global_legacy = report.get('unsupported_legacy', []), global_full.get('unsupported_legacy', [])
    excluded_items, warnings = excluded.get('items', []), report.get('warnings', [])
    previous_truncated = report.get('truncated') or {}
    truncated = {key: previous_truncated.get(key, 0) + max(0, len(items) - 20)
        for key, items in (
            ('corporate_action_issues', issues), ('global_corporate_action_issues', global_issues),
            ('unsupported_legacy', legacy), ('global_unsupported_legacy', global_legacy),
            ('excluded_non_dependency', excluded_items), ('warnings', warnings))}
    summary = {key: report.get(key) for key in ('checked_at', 'status', 'validation_scope', 'critical_counts', 'failures')}
    summary.update(corporate_action_issues=issues[:20], unsupported_legacy=legacy[:20], warnings=warnings[:20],
        global_full={**{key: global_full.get(key) for key in ('status', 'critical_counts', 'failures')},
            'corporate_action_issues': global_issues[:20], 'unsupported_legacy': global_legacy[:20]},
        excluded_non_dependency={**{key: excluded.get(key) for key in ('count', 'source_fingerprint')}, 'items': excluded_items[:20]},
        truncated=truncated)
    return json.loads(json.dumps(summary, default=str))


def load_market_data_maintenance_state(
    db: Session,
    *,
    for_update: bool = False,
) -> MarketDataMaintenanceState:
    statement = select(MarketDataMaintenanceState).where(
        MarketDataMaintenanceState.id == MARKET_DATA_MAINTENANCE_STATE_ID
    )
    if for_update:
        statement = statement.with_for_update()
    state = db.execute(statement).scalar_one_or_none()
    if state is None:
        state = MarketDataMaintenanceState(id=MARKET_DATA_MAINTENANCE_STATE_ID, status="ready")
        db.add(state)
        db.flush()
    return state


def _require_validation_scope(state, required_scope: ValidationScope) -> None:
    if state.validation_scope != "full" and required_scope != "forward_only":
        raise MarketDataMaintenanceError(
            "market data is validated for forward-adjusted research only; full validation is required for this operation"
        )


def assert_market_data_submission_allowed(db: Session, *, required_scope: ValidationScope = "full") -> None:
    state = load_market_data_maintenance_state(db, for_update=True)
    if state.status != "ready":
        raise MarketDataMaintenanceError(
            f"market data maintenance is {state.status}; new strategy work is temporarily disabled"
        )
    _require_validation_scope(state, required_scope)


def acquire_market_data_read_lock(db: Session, *, allow_draining: bool = False, required_scope: ValidationScope = "full") -> None:
    """Hold the shared PostgreSQL lock until the caller's transaction ends."""

    if db.get_bind().dialect.name == "postgresql":
        db.execute(
            text("SELECT pg_advisory_xact_lock_shared(:key)"),
            {"key": MARKET_DATA_ADVISORY_LOCK_KEY},
        )
    state = load_market_data_maintenance_state(db)
    if state.status != "ready" and not (allow_draining and state.status == "draining"):
        raise MarketDataMaintenanceError(
            f"market data maintenance is {state.status}; strategy execution is unavailable"
        )
    _require_validation_scope(state, required_scope)


def active_market_data_work_counts(db: Session) -> dict[str, int]:
    jobs = int(
        db.scalar(
            select(func.count()).select_from(BacktestJob).where(
                BacktestJob.status.in_(("queued", "running"))
            )
        )
        or 0
    )
    experiments = int(
        db.scalar(
            select(func.count()).select_from(ResearchExperiment).where(
                ResearchExperiment.status.not_in(TERMINAL_EXPERIMENT_STATUSES)
            )
        )
        or 0
    )
    scans = int(db.scalar(select(func.count()).select_from(SignalScanRun).where(SignalScanRun.status.in_(("queued", "running")))) or 0)
    return {"backtest_jobs": jobs, "research_experiments": experiments, "signal_scans": scans}


def begin_market_data_draining(db: Session, owner_token: UUID) -> MarketDataMaintenanceState:
    state = load_market_data_maintenance_state(db, for_update=True)
    if state.status in {"draining", "updating"} and state.owner_token != owner_token:
        raise MarketDataMaintenanceError("another market data maintenance run is active")
    state.status = "draining"
    state.owner_token = owner_token
    state.requested_at = datetime.now(UTC)
    state.started_at = None
    state.finished_at = None
    state.error_message = None
    db.flush()
    return state


def begin_market_data_update(db: Session, owner_token: UUID, *, market: str) -> MarketDataMaintenanceState:
    state = load_market_data_maintenance_state(db, for_update=True)
    if state.status != "draining" or state.owner_token != owner_token:
        raise MarketDataMaintenanceError("market data maintenance ownership changed while draining")
    counts = active_market_data_work_counts(db)
    if any(counts.values()):
        raise MarketDataMaintenanceError("market data work is still active")
    db.execute(update(SignalDataReady).where(SignalDataReady.market == market).values(valid=False))
    state.status = "updating"
    state.started_at = datetime.now(UTC)
    db.flush()
    return state


def invalidate_support_resistance_materializations(db: Session) -> int:
    result = db.execute(
        update(SupportResistanceMaterialization)
        .where(SupportResistanceMaterialization.invalidated_at.is_(None))
        .values(invalidated_at=datetime.now(UTC))
    )
    return int(result.rowcount or 0)


def finish_market_data_maintenance(
    db: Session,
    owner_token: UUID,
    *,
    error: BaseException | None = None,
    validation_scope: ValidationScope = "full",
    quality_report: dict[str, Any] | None = None,
) -> MarketDataMaintenanceState:
    state = load_market_data_maintenance_state(db, for_update=True)
    if state.owner_token != owner_token:
        raise MarketDataMaintenanceError("market data maintenance ownership changed")
    if error is None:
        validate_quality_report(validation_scope, quality_report)
    state.status = "failed" if error is not None else "ready"
    state.validation_scope = validation_scope
    state.quality_report = compact_quality_report(quality_report) if quality_report else {}
    state.finished_at = datetime.now(UTC)
    state.error_message = str(error)[:2000] if error is not None else None
    state.owner_token = None
    db.flush()
    return state


def market_data_maintenance_snapshot(db: Session) -> dict[str, Any]:
    state = load_market_data_maintenance_state(db)
    return {
        "status": state.status,
        "validation_scope": state.validation_scope,
        "quality_report": state.quality_report,
        "requested_at": state.requested_at,
        "started_at": state.started_at,
        "finished_at": state.finished_at,
        "error_message": state.error_message,
    }
