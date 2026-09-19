"""Shared, bounded evidence projection. Research lineage is separate from current-version evidence."""
import logging
import math
from uuid import UUID
from typing import Any
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session
from src.models.tables import (BacktestJob, ExperimentCandidate, ExperimentTrial, ResearchExperiment,
    ResearchTopic, Strategy, StrategyRun)
from src.schemas.dashboard import DashboardStrategyEvidence
from src.services.research_read_service import sealed_windows, window_sealed, sealed_experiment_ids
from src.services.strategy_registry import build_strategy_catalog
log = logging.getLogger(__name__)


def _object(value):
    return value if isinstance(value, dict) else {}


def _rules(params):
    return {k: v for k, v in params.items() if k not in {"metadata", "universe"}}


def _verification(value: Any) -> tuple[str | None, list[str]]:
    if not isinstance(value, dict):
        return None, ["invalid_research_evidence"]
    verification = value.get("verification")
    if verification is None:
        return None, []
    if not isinstance(verification, dict) or verification.get("status") not in {
        "queued", "running", "completed", "failed", "cancelled",
    }:
        return None, ["invalid_research_evidence"]
    return verification["status"], []


def strategy_evidence(db: Session, strategies: list[Any], configuration_errors: dict) -> list[DashboardStrategyEvidence]:
    selected = strategies
    if not selected:
        return []
    windows = sealed_windows(db)
    revisions = {x["strategy_type"]: x["algorithm_revision"] for x in build_strategy_catalog()}
    ids = [s.id for s in selected]
    ranked = (
        select(
            StrategyRun.id.label("run_id"), StrategyRun.strategy_id,
            func.row_number().over(
                partition_by=StrategyRun.strategy_id,
                order_by=(StrategyRun.finished_at.desc(), StrategyRun.id.desc()),
            ).label("rn"),
        )
        .join(Strategy, and_(Strategy.id == StrategyRun.strategy_id, Strategy.version == StrategyRun.strategy_version))
        .outerjoin(BacktestJob, BacktestJob.run_id == StrategyRun.id)
        .where(
            StrategyRun.strategy_id.in_(ids), StrategyRun.mode == "backtest",
            StrategyRun.status == "completed",
            or_(BacktestJob.id.is_(None), BacktestJob.source == "manual"),
            ~select(ExperimentTrial.id).where(ExperimentTrial.backtest_run_id == StrategyRun.id).exists(),
        ).subquery()
    )
    runs = {r.strategy_id: r for r in db.execute(
        select(StrategyRun.id, StrategyRun.strategy_id, StrategyRun.config_snapshot,
               StrategyRun.summary_metrics, StrategyRun.strategy_version, StrategyRun.window_start, StrategyRun.window_end, StrategyRun.finished_at)
        .join(ranked, ranked.c.run_id == StrategyRun.id).where(ranked.c.rn == 1)
    )}
    candidates = {r[0].promoted_strategy_id: r for r in db.execute(
        select(ExperimentCandidate, ResearchExperiment, ResearchTopic)
        .join(ResearchExperiment, ResearchExperiment.id == ExperimentCandidate.experiment_id)
        .outerjoin(ResearchTopic, ResearchTopic.id == ResearchExperiment.research_topic_id)
        .where(ExperimentCandidate.promoted_strategy_id.in_(ids))
        .order_by(ExperimentCandidate.updated_at, ExperimentCandidate.id)
    )}
    verification_ids = []
    for candidate, _, _ in candidates.values():
        verification = _object(candidate.aggregate_metrics).get('verification')
        if isinstance(verification, dict) and verification.get('runId'):
            try:
                verification_ids.append(UUID(verification['runId']))
            except (ValueError, TypeError, AttributeError):
                pass  # Invalid persisted reference is reported as unavailable below.
    verification_runs = {str(r.id): r for r in db.scalars(select(StrategyRun).where(StrategyRun.id.in_(verification_ids)))}
    hidden_experiments = sealed_experiment_ids(db, [e for _, e, _ in candidates.values()], windows)
    result = []
    for strategy in selected:
        item = DashboardStrategyEvidence(
            strategy_id=str(strategy.id), name=strategy.name, strategy_type=strategy.strategy_type,
            version=strategy.version, evidence_status="missing",
        )
        run = runs.get(strategy.id)
        if run is not None:
            item.backtest_id = str(run.id)
            item.window_start = run.window_start.isoformat() if run.window_start else None
            item.window_end = run.window_end.isoformat() if run.window_end else None
            item.finished_at = run.finished_at
            item.evidence_status = "available"
            if not isinstance(run.config_snapshot, dict) or not isinstance(strategy.params, dict):
                item.evidence_status = "invalid"
                item.issues.append("invalid_configuration")
            else:
                # A run resolves its own universe (basket/PIT/manual symbols). Compare strategy
                # rules, risk and execution; disclose that the run universe is separate.
                current = {k: v for k, v in strategy.params.items() if k not in {"metadata", "universe"}}
                saved = {k: run.config_snapshot.get(k) for k in current}
                if not current or current != saved:
                    item.evidence_status = "configuration_changed"
            if not isinstance(run.summary_metrics, dict):
                item.issues.append("invalid_metrics")
            elif item.evidence_status == "available":
                for key in ("total_return", "sharpe", "max_drawdown", "trade_count"):
                    value = run.summary_metrics.get(key)
                    if value is None:
                        continue
                    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                        item.issues.append("invalid_metrics")
                    elif key == "trade_count" and (value < 0 or int(value) != value):
                        item.issues.append("invalid_metrics")
                    else:
                        setattr(item, key, int(value) if key == "trade_count" else value)
        if strategy.id in configuration_errors:
            item.evidence_status = "invalid"
            item.issues.append("invalid_configuration")
        if run is not None and window_sealed(windows, run.window_start, run.window_end):
            item.backtest_id = None
            item.evidence_status = 'invalid'
            item.total_return = item.sharpe = item.max_drawdown = item.trade_count = None
            item.issues.append('sealed_holdout')
        lineage = candidates.get(strategy.id)
        if lineage is not None:
            candidate, experiment, topic = lineage
            item.source_match = 'unknown'
            hidden = experiment.id in hidden_experiments
            if hidden:
                item.issues.append('sealed_holdout')
            else:
                item.candidate_id = str(candidate.id)
                item.experiment_id = str(experiment.id)
                item.source_topic_id = topic.id if topic else None
                item.source_topic_title = topic.title if topic else None
                item.verification_status, issues = _verification(candidate.aggregate_metrics)
                item.issues.extend(issues)
                manifest = _object(experiment.run_manifest)
                if isinstance(candidate.params, dict) and isinstance(strategy.params, dict):
                    if _rules(candidate.params) != _rules(strategy.params):
                        item.source_match = 'historical'
                    elif manifest.get('algorithmRevision') is not None and manifest['algorithmRevision'] != revisions.get(strategy.strategy_type):
                        item.source_match = 'historical'
                    elif (run is not None and item.evidence_status == 'available'
                          and _object(_object(run.summary_metrics).get('kernel')).get('strategy_revision') == manifest.get('algorithmRevision')
                          and manifest.get('algorithmRevision') == revisions.get(strategy.strategy_type)
                          and manifest.get('algorithmRevision') is not None):
                        # The current-version manual run anchors this candidate's rules to the current algorithm.
                        item.source_match = 'matched'
                verification = _object(candidate.aggregate_metrics).get('verification')
                verification_run = verification_runs.get(str(verification.get('runId'))) if isinstance(verification, dict) else None
                if verification_run is not None and not window_sealed(windows, verification_run.window_start, verification_run.window_end):
                    item.verification_run_id = str(verification_run.id)
                elif isinstance(verification, dict) and verification.get('runId'):
                    item.issues.append('verification_unavailable')
        item.issues = sorted(set(item.issues))
        if item.issues:
            log.warning("Dashboard evidence unavailable strategy_id=%s reasons=%s", strategy.id, item.issues)
        result.append(item)
    return result
