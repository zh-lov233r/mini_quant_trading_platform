"""Bounded read models for the research dashboard.

Fixed database round-trips (no per-account/strategy queries). Counts stay in SQL;
latest evidence uses row_number; activity sources and portfolio rows are bounded.
Strategy params are read once to reuse the registry's actual readiness validation.
No trades, signals, snapshots, external APIs, initialization or execution helpers.
Measure query plans before adding indexes to the existing schema.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
import logging
from typing import Any

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from src.models.tables import (
    BacktestJob, ExperimentCandidate, ExperimentTrial, MarketDataMaintenanceState,
    PaperTradingAccount, ResearchExperiment, Strategy, StrategyAllocation,
    StrategyPortfolio, StrategyRun,
)
from src.schemas.dashboard import DashboardOverview
from src.services.backtest_worker_status_service import load_backtest_worker_status
from src.services.signal_dashboard_service import dashboard_signals
from src.services.strategy_registry import normalize_strategy_params
from src.services.strategy_evidence_service import strategy_evidence
from src.services.research_read_service import sealed_backtests, sealed_windows

log = logging.getLogger(__name__)


def _utc(value: datetime) -> datetime:
    # SQLite test fixtures return naive datetimes; production timestamps are UTC aware.
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _count(db: Session, model: Any, *conditions: Any) -> int:
    return db.scalar(select(func.count()).select_from(model).where(*conditions))


def _sum(condition: Any):
    return func.coalesce(func.sum(case((condition, 1), else_=0)), 0)


def _paper_data(db: Session, configuration_errors: dict) -> tuple[dict, dict]:
    eligible_accounts = and_(PaperTradingAccount.status == "active", PaperTradingAccount.mode == "paper")
    eligible_portfolios = and_(eligible_accounts, StrategyPortfolio.status == "active")
    allocation_active = StrategyAllocation.status == "active"
    executable = and_(allocation_active, Strategy.status == "active", Strategy.id.not_in(configuration_errors))
    schedulable = and_(allocation_active, Strategy.status == "active", StrategyAllocation.auto_run_enabled.is_(True))
    paper_cfg = StrategyRun.config_snapshot["paper_trading"]

    def latest_runs(scheduler_only: bool):
        stmt = select(
            StrategyRun.id, StrategyRun.status, StrategyRun.requested_at, StrategyRun.strategy_id,
            paper_cfg["submit_orders"].label("submit_orders"),
            paper_cfg["portfolio_name"].as_string().label("portfolio_name"),
            func.row_number().over(
                partition_by=paper_cfg["portfolio_name"].as_string(),
                order_by=(StrategyRun.requested_at.desc(), StrategyRun.id.desc()),
            ).label("rn"),
        ).where(StrategyRun.mode == "paper")
        if scheduler_only:
            stmt = stmt.where(paper_cfg["trigger"].as_string() == "scheduler")
        return stmt.subquery()

    latest, scheduled = latest_runs(False), latest_runs(True)
    allocations = (
        select(
            StrategyAllocation.portfolio_name,
            _sum(allocation_active).label("allocation_count"),
            func.coalesce(func.sum(case((allocation_active, StrategyAllocation.allocation_pct), else_=0)), 0).label("allocation_total"),
            _sum(executable).label("valid_count"), _sum(schedulable).label("auto_count"),
        ).join(Strategy, Strategy.id == StrategyAllocation.strategy_id)
        .group_by(StrategyAllocation.portfolio_name).subquery()
    )
    portfolios = (
        select(
            StrategyPortfolio.id, StrategyPortfolio.name, PaperTradingAccount.name.label("account_name"),
            StrategyPortfolio.created_at,
            func.coalesce(allocations.c.allocation_count, 0).label("allocation_count"),
            func.coalesce(allocations.c.allocation_total, 0).label("allocation_total"),
            func.coalesce(allocations.c.valid_count, 0).label("valid_count"),
            func.coalesce(allocations.c.auto_count, 0).label("auto_count"),
            latest.c.id.label("run_id"), latest.c.status.label("run_status"),
            latest.c.requested_at.label("run_at"), latest.c.submit_orders,
            latest.c.strategy_id, scheduled.c.status.label("scheduler_status"),
            scheduled.c.requested_at.label("scheduler_at"),
        ).join(PaperTradingAccount, PaperTradingAccount.id == StrategyPortfolio.paper_account_id)
        .outerjoin(allocations, allocations.c.portfolio_name == StrategyPortfolio.name)
        .outerjoin(latest, and_(latest.c.portfolio_name == StrategyPortfolio.name, latest.c.rn == 1))
        .outerjoin(scheduled, and_(scheduled.c.portfolio_name == StrategyPortfolio.name, scheduled.c.rn == 1))
        .where(eligible_portfolios).subquery()
    )
    p = portfolios.c
    summary = db.execute(select(
        func.count().label("total"), _sum(p.allocation_total > 1).label("overallocated"),
        _sum(p.allocation_count == 0).label("no_allocations"), _sum(and_(p.run_id.is_(None), p.valid_count > 0)).label("never_run"),
        _sum(and_(p.auto_count > 0, p.scheduler_status == "failed")).label("scheduler_failed"),
        func.max(case((and_(p.auto_count > 0, p.scheduler_status == "failed"), p.scheduler_at))).label("failed_at"),
    )).one()
    rows = db.execute(select(portfolios, Strategy.name.label("strategy_name"))
        .outerjoin(Strategy, Strategy.id == p.strategy_id)
        .order_by(p.run_at.desc().nulls_last(), p.id).limit(10)).all()
    return {
        "account_count": _count(db, PaperTradingAccount, eligible_accounts),
        "portfolio_count": summary.total,
        "portfolios": [{
            "portfolio_id": str(r.id), "account_name": r.account_name, "name": r.name,
            "allocation_count": r.allocation_count, "allocation_total": float(r.allocation_total),
            "auto_run_eligible": r.auto_count > 0, "latest_run_id": str(r.run_id) if r.run_id else None,
            "latest_strategy_name": r.strategy_name, "latest_run_status": r.run_status,
            "latest_run_at": r.run_at, "submit_orders": r.submit_orders if isinstance(r.submit_orders, bool) else None,
        } for r in rows],
    }, dict(summary._mapping)


def _activity(db: Session, hidden_runs, hidden_experiments) -> list[dict]:
    events = []
    # Four independently bounded sources; a run is represented once, never again as a job.
    for mode in ("backtest", "paper"):
        rows = db.execute(select(StrategyRun.id, StrategyRun.status, StrategyRun.finished_at, Strategy.name, Strategy.strategy_type)
            .join(Strategy, Strategy.id == StrategyRun.strategy_id)
            .where(StrategyRun.mode == mode, StrategyRun.id.not_in(hidden_runs) if mode == "backtest" else True,
                   StrategyRun.status.in_(["completed", "failed", "cancelled"]), StrategyRun.finished_at.is_not(None))
            .order_by(StrategyRun.finished_at.desc(), StrategyRun.id.desc()).limit(20))
        for r in rows:
            events.append(dict(id=f"run:{r.id}", category=mode, status=r.status, name=r.name, strategy_type=str(r.strategy_type),
                occurred_at=_utc(r.finished_at), href=f"/backtests/{r.id}" if mode == "backtest" else "/paper-trading"))
    for r in db.execute(select(ResearchExperiment.id, ResearchExperiment.status, ResearchExperiment.finished_at)
        .where(ResearchExperiment.finished_at.is_not(None), ResearchExperiment.id.not_in(hidden_experiments))
        .order_by(ResearchExperiment.finished_at.desc(), ResearchExperiment.id.desc()).limit(20)):
        events.append(dict(id=f"experiment:{r.id}", category="research", status=r.status, name=str(r.id),
            occurred_at=_utc(r.finished_at), href=f"/research/experiments/{r.id}"))
    for r in db.execute(select(Strategy.id, Strategy.name, Strategy.created_at, Strategy.updated_at)
        .order_by(Strategy.updated_at.desc(), Strategy.id.desc()).limit(20)):
        events.append(dict(id=f"strategy:{r.id}", category="strategy", status="updated" if r.updated_at != r.created_at else "created",
            name=r.name, occurred_at=_utc(r.updated_at), href=f"/strategies/{r.id}"))
    return sorted(events, key=lambda e: (e["occurred_at"], e["id"]), reverse=True)[:20]


def build_dashboard_overview(db: Session, *, research: dict, scheduler: dict, checked_at: datetime | None = None) -> DashboardOverview:
    now = checked_at or datetime.now(UTC)
    since = now - timedelta(hours=24)
    worker = load_backtest_worker_status(db, checked_at=now)
    strategies = list(db.execute(select(Strategy.id, Strategy.name, Strategy.strategy_type, Strategy.params,
        Strategy.version, Strategy.status, Strategy.updated_at).order_by(Strategy.updated_at.desc(), Strategy.id.desc())))
    configuration_errors = {}
    for strategy in strategies:
        try:
            normalize_strategy_params(strategy.strategy_type, strategy.params)
        except (TypeError, ValueError) as exc:
            configuration_errors[strategy.id] = str(exc)
    hidden_runs, hidden_experiments = sealed_backtests(db, sealed_windows(db))
    # Waiting means a trial has not entered the durable queue, not every queued trial.
    waiting = _count(db, ExperimentTrial, ExperimentTrial.status == "queued", ExperimentTrial.backtest_run_id.is_(None),
                     ExperimentTrial.experiment_id.not_in(hidden_experiments))
    run_counts = db.execute(select(
        _sum(StrategyRun.status == "completed").label("completed"),
        _sum(StrategyRun.status == "failed").label("failed"),
        func.max(case((StrategyRun.status == "failed", StrategyRun.finished_at))).label("failed_at"),
    ).where(StrategyRun.mode == "backtest", StrategyRun.finished_at >= since, StrategyRun.id.not_in(hidden_runs))).one()
    experiments = db.execute(select(func.count().label("total"),
        _sum(ResearchExperiment.status == "running").label("running"),
        _sum(and_(ResearchExperiment.status.in_(["failed", "partially_failed"]), ResearchExperiment.finished_at >= since)).label("failed"),
        func.max(case((and_(ResearchExperiment.status.in_(["failed", "partially_failed"]), ResearchExperiment.finished_at >= since), ResearchExperiment.finished_at))).label("failed_at"),
    ).where(ResearchExperiment.id.not_in(hidden_experiments))).one()
    candidates = db.execute(select(
        _sum(ExperimentCandidate.pareto_rank.is_not(None)).label("evaluated"),
        _sum(ExperimentCandidate.aggregate_metrics["verification"]["status"].as_string() == "completed").label("verified"),
        func.count(func.distinct(ExperimentCandidate.promoted_strategy_id)).label("promoted"),
    ).where(ExperimentCandidate.experiment_id.not_in(hidden_experiments))).one()
    paper, paper_alerts = _paper_data(db, configuration_errors)
    paper_strategies = db.scalar(select(func.count(func.distinct(StrategyAllocation.strategy_id)))
        .join(StrategyPortfolio, StrategyPortfolio.name == StrategyAllocation.portfolio_name)
        .join(PaperTradingAccount, PaperTradingAccount.id == StrategyPortfolio.paper_account_id)
        .where(StrategyAllocation.status == "active", StrategyPortfolio.status == "active",
               PaperTradingAccount.status == "active", PaperTradingAccount.mode == "paper"))
    invalid_allocation_rows = db.execute(select(StrategyAllocation.strategy_id, func.count().label("count"))
        .join(Strategy, Strategy.id == StrategyAllocation.strategy_id)
        .where(StrategyAllocation.status == "active", or_(Strategy.status != "active", Strategy.id.in_(configuration_errors)))
        .group_by(StrategyAllocation.strategy_id)).all()
    invalid_allocations = sum(r.count for r in invalid_allocation_rows)
    allocation_problem_strategies = {r.strategy_id for r in invalid_allocation_rows}
    maintenance = db.get(MarketDataMaintenanceState, 1)  # Never initialize a missing singleton.
    latest_scheduler = db.execute(select(StrategyRun.status, StrategyRun.requested_at)
        .where(StrategyRun.mode == "paper", StrategyRun.config_snapshot["paper_trading"]["trigger"].as_string() == "scheduler")
        .order_by(StrategyRun.requested_at.desc(), StrategyRun.id.desc()).limit(1)).first()
    maintenance_status = maintenance.status if maintenance else "unknown"
    limited_data = bool(maintenance and maintenance_status == 'ready' and maintenance.validation_scope == 'forward_only')
    research_status = {"disabled": "disabled", "idle": "healthy", "running": "healthy", "stopping": "degraded", "failed": "failed"}[research["state"]]
    system = [
        dict(key="market_data", status='degraded' if limited_data else {"ready": "healthy", "draining": "degraded", "updating": "degraded", "failed": "failed", "unknown": "unknown"}[maintenance_status],
             reason='maintenance_forward_only' if limited_data else f"maintenance_{maintenance_status}", observed_at=maintenance.finished_at if maintenance else None,
             validation_scope=maintenance.validation_scope if maintenance else None,
             quality_report=maintenance.quality_report if maintenance else None),
        dict(key="backtest", status="healthy" if worker["automation_available"] else "failed", reason="worker_available" if worker["automation_available"] else "worker_unavailable",
             active=worker["active_jobs"], capacity=worker["configured_concurrency"], queued=worker["queued_jobs"]),
        dict(key="research", status=research_status, reason=f"research_{research['state']}", enabled=research["enabled"],
             active=research["active_trials"], capacity=research["configured_concurrency"], queued=waiting),
        dict(key="scheduler", status=scheduler["status"], reason=f"scheduler_{scheduler['status']}", enabled=scheduler["enabled"], submit_orders=scheduler["submit_orders"],
             last_run_status=latest_scheduler.status if latest_scheduler else None, observed_at=latest_scheduler.requested_at if latest_scheduler else None),
        dict(key="broker", status="unknown", reason="broker_unchecked"),
    ]
    alerts = []

    def alert(code: str, severity: str, count: int, href: str, occurred_at: datetime | None = None):
        if count:
            alerts.append(dict(id=f"dashboard:{code}", code=code, severity=severity, count=count,
                               occurred_at=_utc(occurred_at) if occurred_at else None, href=href))

    alert("overallocated", "critical", paper_alerts["overallocated"], "/paper-trading")
    if maintenance_status in {"failed", "draining", "updating"}:
        alert("maintenance_blocked", "critical" if maintenance_status == "failed" else "warning", 1, "/backtest-tasks", maintenance.updated_at)
    if limited_data:
        alert('maintenance_forward_only', 'warning', 1, '/research', maintenance.updated_at)
    alert("backtest_blocked", "warning", worker["queued_jobs"] if not worker["automation_available"] else 0, "/backtest-tasks")
    alert("research_blocked", "warning", waiting if research_status != "healthy" else 0, "/backtest-tasks")
    alert("backtests_failed", "warning", run_counts.failed, "/backtest-tasks", run_counts.failed_at)
    alert("research_failed", "warning", experiments.failed, "/research", experiments.failed_at)
    # Combine inactive/invalid allocation references and active strategies with invalid parameters into one root category.
    invalid_strategies = sum(s.status == "active" and s.id in configuration_errors and s.id not in allocation_problem_strategies for s in strategies)
    alert("strategy_configuration", "warning", invalid_strategies, "/strategies")
    alert("allocation_configuration", "warning", invalid_allocations, "/paper-trading")
    alert("scheduler_failed", "critical", paper_alerts["scheduler_failed"], "/paper-trading", paper_alerts["failed_at"])
    alert("no_allocations", "info", paper_alerts["no_allocations"], "/paper-trading")
    alert("never_run", "info", paper_alerts["never_run"], "/paper-trading")
    signals=dashboard_signals(db)
    alert("signal_schema_missing", "critical", int(not signals["available"]), "/signals")
    alert("signals_waiting", "info", signals["waiting_data"], "/signals")
    alert("signals_failed", "warning", signals["failed"], "/signals")
    alert("signal_reports_failed", "warning", signals["report_errors"], "/signals")
    alert("signal_email_failed", "warning", signals["delivery_errors"], "/signals")
    alerts.sort(key=lambda a: ({"critical": 0, "warning": 1, "info": 2}[a["severity"]],
                              -(a["occurred_at"].timestamp() if a["occurred_at"] else 0), a["id"]))
    return DashboardOverview(
        signal_reports=signals,
        generated_at=now, system=[dict(s, checked_at=now) for s in system],
        research_kpis=dict(active_strategies=sum(s.status == "active" for s in strategies), running_experiments=experiments.running,
                           running_backtests=worker["active_jobs"], queued_backtests=worker["queued_jobs"]),
        task_summary=dict(waiting_research=waiting, completed_last_24h=run_counts.completed,
                          failed_backtests_last_24h=run_counts.failed, failed_research_last_24h=experiments.failed),
        research_progress=dict(experiments=experiments.total, evaluated_candidates=candidates.evaluated,
                               verified_candidates=candidates.verified, promoted_strategies=candidates.promoted, paper_strategies=paper_strategies),
        strategy_evidence=strategy_evidence(db, strategies[:10], configuration_errors, visibility=(hidden_runs, hidden_experiments)),
        paper_summary=paper, alerts=alerts, activity=_activity(db, hidden_runs, hidden_experiments),
    )
