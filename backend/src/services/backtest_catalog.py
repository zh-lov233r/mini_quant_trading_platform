"""Read-only directory. Isolate trial ownership from strategy references and verification retries."""
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.models.tables import (BacktestJob, ExperimentCandidate, ExperimentTrial, ResearchExperiment,
                               ResearchTopic, Strategy, StrategyRun)
from src.research.engineering_models import ArtifactVerification
from src.services.research_read_service import sealed_backtests, sealed_windows, window_sealed


def _metrics(model, saved=None):
    fields = []
    for key in ("total_return", "max_drawdown", "sharpe", "annualized_return", "win_rate",
                "payoff_ratio", "capital_utilization"):
        # The archive compares one round trip per instrument, not one entry lot.
        stored = "lifecycle_win_rate" if key == "win_rate" else key
        value = model[stored].as_float()
        if saved is not None:
            value = func.coalesce(saved[stored].as_float(), value)
        fields.append(value.label(key))
    return fields


def _parameter_fields(params, prefix=""):
    for key, value in params.items():
        if isinstance(value, dict):
            yield from _parameter_fields(value, prefix + key + ".")
        else:
            yield prefix + key, value


def _differing_params(db, experiment_id, candidates):
    # Only read one parameter set per candidate, never one per sample/cost combination.
    trial = ExperimentTrial
    rows = db.scalars(select(trial.params).join(candidates, trial.ordinal == candidates.c.first)
                      .where(trial.experiment_id == experiment_id))
    first = dict(_parameter_fields(next(rows, {})))
    changed = set()
    for params in rows:
        fields = dict(_parameter_fields(params))
        changed.update(fields.keys() ^ first.keys())
        changed.update(k for k in fields.keys() & first.keys() if fields[k] != first[k])
    return sorted(changed)


def _visible_trials(hidden_runs):
    run = ExperimentTrial.backtest_run_id
    return run.is_(None) | run.not_in(hidden_runs)


def _trial_rows(db, experiment_id, run_id, sort, descending, offset, limit, compare, scenario, trial_ids, hidden_runs):
    trial = ExperimentTrial
    run = StrategyRun
    scope = (trial.experiment_id == experiment_id) & _visible_trials(hidden_runs)
    active = db.scalar(select(func.count()).select_from(trial).where(scope, trial.status.in_(("queued", "running"))))
    candidates = (select(trial.params_hash, func.min(trial.ordinal).label("first"),
                         func.row_number().over(order_by=func.min(trial.ordinal)).label("candidate_number"))
                  .where(scope).group_by(trial.params_hash).subquery())
    metrics = _metrics(run.summary_metrics, trial.metrics)
    stmt = select(trial.id.label("trial_id"), trial.ordinal, candidates.c.candidate_number, trial.status, trial.sample_kind,
                  trial.cost_scenario, trial.window_start, trial.window_end, trial.params,
                  trial.backtest_run_id.label("run_id"), trial.created_at.label("requested_at"),
                  run.initial_cash, *metrics).select_from(trial).join(candidates, trial.params_hash == candidates.c.params_hash
                  ).outerjoin(run, run.id == trial.backtest_run_id).where(scope)
    groups = []
    differing = []
    if compare:
        dimensions = (trial.sample_kind, trial.window_start, trial.window_end, trial.cost_scenario)
        query = (select(*dimensions, func.min(trial.ordinal).label("ordinal"), func.count().label("total"))
                 .where(scope).group_by(*dimensions).order_by(*dimensions))
        groups = [dict(r) for r in db.execute(query).mappings()]
        if groups:
            group = next((g for g in groups if g["ordinal"] == scenario), groups[0])
            stmt = stmt.where(*(column == group[column.key] for column in dimensions))
            differing = _differing_params(db, experiment_id, candidates)
    if trial_ids is not None:
        stmt = stmt.where(trial.id.in_(trial_ids))
    if run_id:
        stmt = stmt.where(trial.backtest_run_id == run_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    metric = {m.name: m for m in metrics}.get(sort, trial.ordinal)
    direction = metric.desc() if descending else metric.asc()
    rows = db.execute(stmt.order_by(direction.nulls_last(), trial.ordinal).offset(offset).limit(limit))
    return dict(items=[dict(row, source="research") for row in rows.mappings()], total=total,
                active_count=active, groups=groups, differing_params=differing)


def list_catalog(db: Session, *, source=None, experiment_id=None, topic_id=None, run_id=None,
                 sort="ordinal", descending=False, offset=0, limit=50,
                 compare=False, scenario=None, trial_ids=None):
    """Select minimal columns; never bring complete plans, trades or equity into the directory."""
    windows = sealed_windows(db)
    exp = ResearchExperiment
    trial = ExperimentTrial
    run = StrategyRun
    hidden_runs, hidden = sealed_backtests(db, windows)
    available = select(exp.id, exp.research_topic_id, ResearchTopic.title, exp.spec["name"].as_string()).outerjoin(
        ResearchTopic, ResearchTopic.id == exp.research_topic_id).where(exp.id.not_in(hidden))
    if topic_id:
        available = available.where(exp.research_topic_id == topic_id)
    if experiment_id:
        available = available.where(exp.id == experiment_id)
    experiments = {eid: dict(experiment_id=eid, experiment_name=name, topic_id=tid, topic_title=title)
                   for eid, tid, title, name in db.execute(available)}
    if experiment_id:
        if experiment_id not in experiments or source not in (None, "research"):
            return dict(items=[], total=0)
        page = _trial_rows(db, experiment_id, run_id, sort, descending, offset, limit, compare, scenario, trial_ids, hidden_runs)
        page["items"] = [{**experiments[experiment_id], **row} for row in page["items"]]
        return page

    items = []
    if source in (None, "research"):
        groups = select(trial.experiment_id, func.count(), func.count().filter(trial.status == "completed"),
                        func.count().filter(trial.status.in_(("queued", "running"))),
                        func.max(trial.created_at)).where(trial.experiment_id.in_(experiments.keys()),
                                                         _visible_trials(hidden_runs))
        if run_id:
            groups = groups.where(trial.backtest_run_id == run_id)
        for eid, count, completed, active, requested_at in db.execute(groups.group_by(trial.experiment_id)):
            items.append(dict(**experiments[eid], source="research", count=count, completed=completed,
                              status="running" if active else None, requested_at=requested_at, run_id=run_id))

    if source == "research":
        return _page(items, offset, limit)

    # A retry has its own run and job. The saved candidate may only reference the latest attempt.
    candidates = {}
    verifications = {}
    for cid, eid, saved in db.execute(select(ExperimentCandidate.id, ExperimentCandidate.experiment_id,
            ExperimentCandidate.aggregate_metrics["verification"]["runId"].as_string())):
        candidates[str(cid)] = eid
        if saved:
            verifications[saved] = eid
    if source in (None, "verification") and not run_id:
        artifact = ArtifactVerification
        for row in db.execute(select(artifact.id, artifact.experiment_id, artifact.status, artifact.created_at,
                                     *_metrics(artifact.metrics))):
            eid = UUID(row.experiment_id)
            if eid in experiments:
                items.append(dict(**experiments[eid], source="verification", evidence_id=row.id,
                                  status=row.status, requested_at=row.created_at, total_return=row.total_return,
                                  max_drawdown=row.max_drawdown, sharpe=row.sharpe,
                                  annualized_return=row.annualized_return, win_rate=row.win_rate,
                                  payoff_ratio=row.payoff_ratio, capital_utilization=row.capital_utilization))
    # Non-trial runs include older manual runs without a job. Never infer a source from a research citation.
    stmt = select(run.id.label("run_id"), Strategy.name.label("strategy_name"), run.requested_at,
                  run.status, run.window_start, run.window_end, run.initial_cash, *_metrics(run.summary_metrics),
                  BacktestJob.source, BacktestJob.payload["candidate_id"].as_string().label("candidate")
                  ).join(Strategy, Strategy.id == run.strategy_id).outerjoin(
                      BacktestJob, BacktestJob.run_id == run.id).where(run.mode == "backtest",
                      ~select(trial.id).where(trial.backtest_run_id == run.id).exists())
    if run_id:
        stmt = stmt.where(run.id == run_id)
    for row in db.execute(stmt).mappings():
        if row.run_id in hidden_runs:
            continue
        eid = verifications.get(str(row.run_id))
        kind = row.source or ("verification" if eid else "manual")
        if source and source != kind:
            continue
        if kind == "verification":
            eid = candidates.get(row.candidate, eid)
        if eid in hidden or (topic_id and eid not in experiments) or window_sealed(windows, row.window_start, row.window_end):
            continue
        items.append({**row, **experiments.get(eid, {}), "source": kind})
    return _page(items, offset, limit)


def _page(items, offset, limit):
    items.sort(key=lambda r: (r["requested_at"].astimezone(UTC) if r["requested_at"].tzinfo
                              else r["requested_at"].replace(tzinfo=UTC),
                              str(r.get("run_id") or r.get("evidence_id") or r["experiment_id"])), reverse=True)
    return dict(items=items[offset:offset+limit], total=len(items))
