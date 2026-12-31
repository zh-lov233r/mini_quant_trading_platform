"""Approved trial submission and bounded, deterministic result inspection."""
from datetime import UTC, datetime
from uuid import UUID
import math
from sqlalchemy import func, select
from sqlalchemy.orm import load_only
from src.models.tables import (ResearchTopic, ResearchStep, ResearchPlan, ResearchExperiment,
    ExperimentCandidate, ExperimentTrial, StrategyRun, BacktestJob)
from src.research.service import get, mutation, bounded, guard_window, ResearchError, check_computation_budget
from src.services.backtest_job_service import enqueue_backtest_job, normalize_backtest_progress
from src.services.research_experiment_service import canonical_hash
from src.services.native_replay import guard_replay_windows, replay_run
from src.services.research_read_service import ensure_run_visible

METRICS=("total_return","annualized_return","sharpe","sortino","max_drawdown","excess_return",
    "trade_count","closed_batch_count","win_rate","profit_factor","closed_lifecycle_count","lifecycle_win_rate","payoff_ratio","capital_utilization","turnover","total_fees",
    "benchmark_total_return","benchmark_sharpe","benchmark_max_drawdown",
    "delisting_zero_write_off","delisting_last_close_sensitivity")


def trial_results(db, experiment_id, limit=20, offset=0):
    """Page persisted trial evidence without loading prices, parameters or run details."""
    from src.services.research_read_service import ensure_experiments_visible
    if not 1 <= limit <= 50 or offset < 0:
        raise ResearchError("invalid_page", "Use a limit from 1 to 50 and a nonnegative offset", 422)
    experiment = db.scalar(select(ResearchExperiment).options(load_only(
        ResearchExperiment.id, ResearchExperiment.spec)).where(ResearchExperiment.id == UUID(str(experiment_id))))
    if experiment is None:
        raise ResearchError("not_found", "Experiment not found", 404)
    ensure_experiments_visible(db, [experiment])
    query = select(ExperimentTrial).where(ExperimentTrial.experiment_id == experiment.id)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.execute(select(ExperimentTrial, ExperimentCandidate.is_baseline)
        .outerjoin(ExperimentCandidate, ExperimentCandidate.id == ExperimentTrial.candidate_id)
        .options(load_only(ExperimentTrial.id, ExperimentTrial.ordinal, ExperimentTrial.candidate_id,
            ExperimentTrial.params_hash, ExperimentTrial.status, ExperimentTrial.sample_kind,
            ExperimentTrial.cost_scenario, ExperimentTrial.window_start, ExperimentTrial.window_end,
            ExperimentTrial.backtest_run_id, ExperimentTrial.metrics,
            ExperimentTrial.attempt, ExperimentTrial.error_code, ExperimentTrial.error_message))
        .where(ExperimentTrial.experiment_id == experiment.id)
        .order_by(ExperimentTrial.ordinal, ExperimentTrial.id).limit(limit).offset(offset))
    items = []
    for trial, baseline in rows:
        raw = trial.metrics
        if not isinstance(raw, dict):
            raise ResearchError("invalid_trial_metrics", "Saved trial metrics must be an object", 422)
        metrics = {key: raw.get(key) for key in METRICS}
        reasons = dict(raw.get("metric_unavailable_reasons") or {})
        for key, value in metrics.items():
            if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)):
                metrics[key] = None
                reasons[key] = "invalid_saved_metric"
        items.append({"id": str(trial.id), "ordinal": trial.ordinal,
            "candidate_id": str(trial.candidate_id) if trial.candidate_id else None,
            "params_hash": trial.params_hash, "is_baseline": bool(baseline),
            "status": trial.status, "sample_kind": trial.sample_kind, "cost_scenario": trial.cost_scenario,
            "window_start": trial.window_start, "window_end": trial.window_end,
            "backtest_run_id": str(trial.backtest_run_id) if trial.backtest_run_id else None,
            "backtest_deleted_at": raw.get("backtest_deleted_at"), "metrics": metrics,
            "metric_unavailable_reasons": reasons, "attempt": trial.attempt,
            "error_code": trial.error_code, "error_message": (trial.error_message or "")[:500] or None,
            "error_message_truncated": len(trial.error_message or "") > 500})
    return bounded({"schema_version": 2, "experiment_id": str(experiment.id),
        "items": items, "total": total, "limit": limit, "offset": offset,
        "next_offset": offset + len(items) if offset + len(items) < total else None})


def replay_backtest(db, topic_id, run_id, key):
    """Recompute existing approved evidence without creating or promoting a trial."""
    from src.codex.scope import actor
    from src.services.research_read_service import backtest_research_context, ensure_experiments_visible
    if not (actor.get() or {}).get("human"):
        raise ResearchError("browser_required", "Only browser users can replay a run", 403)
    context = backtest_research_context(db, run_id)
    if not context or context["topic_id"] != topic_id:
        raise ResearchError("not_found", "No research run in this topic", 404)
    experiment = db.scalar(select(ResearchExperiment)
        .join(ResearchStep, ResearchStep.experiment_id == ResearchExperiment.id)
        .join(ResearchPlan, ResearchPlan.id == ResearchStep.plan_id)
        .where(ResearchExperiment.id == context["experiment_id"], ResearchStep.topic_id == topic_id,
               ResearchPlan.topic_id == topic_id, ResearchPlan.approved_at.is_not(None)))
    run = db.scalar(select(StrategyRun).join(BacktestJob, BacktestJob.run_id == StrategyRun.id)
        .where(StrategyRun.id == run_id, StrategyRun.status == "completed",
               BacktestJob.source.in_(("research", "verification"))).with_for_update(of=StrategyRun))
    if not experiment or not run:
        raise ResearchError("not_found", "No approved completed research run", 404)
    # A newly sealed window must also block a cached idempotent response.
    ensure_experiments_visible(db, [experiment])
    guard_window(db, run.window_start, run.window_end)
    guard_replay_windows(db, run)
    return mutation(db, f"native_replay:{topic_id}", key,
                    {"run_id": str(run_id), "manifest": run.summary_metrics.get("replay_manifest")},
                    lambda: replay_run(run))


def enqueue_trial(db, trial, experiment):
    trial=get(db,ExperimentTrial,trial.id,lock=True)
    if trial.backtest_run_id:
        job=db.scalar(select(BacktestJob).where(BacktestJob.run_id==trial.backtest_run_id))
        if job: return job
    if trial.status not in {"queued","running"} or experiment.status in {"cancel_requested","cancelled","failed"}:
        raise ResearchError("trial_not_submittable","Trial is not eligible for submission")
    spec=experiment.spec;universe=experiment.run_manifest["universe"];costs=trial.cost_config
    candidate=get(db,ExperimentCandidate,trial.candidate_id)
    baseline=experiment.run_manifest.get('baseline') if candidate.is_baseline else None
    strategy_id=baseline['id'] if baseline else spec['strategyId']
    version=baseline['version'] if baseline else experiment.run_manifest['strategyVersion']
    revision=baseline['algorithm_revision'] if baseline else experiment.run_manifest.get('algorithmRevision')
    prepared=experiment.run_manifest.get('preparedDataset')
    event_context = experiment.run_manifest.get('eventRiskContext')
    if spec.get('eventRisk'):
        from src.services.event_risk_execution import verify_event_risk_context, require_current_event_snapshot
        from src.event_risk.service import EventRiskError
        if not event_context or event_context['policy'] != spec['eventRisk']:
            raise ResearchError('event_context_missing', 'Approved event risk context is missing or differs from policy')
        verify_event_risk_context(event_context, universe['instrumentIds'], trial.window_start, trial.window_end)
        try:
            require_current_event_snapshot(db, event_context)
        except EventRiskError as exc:
            raise ResearchError(exc.code, str(exc), exc.status) from exc
    if experiment.run_manifest.get('runtimeArtifactId') or experiment.run_manifest.get('dataSnapshotRequired'):
        from src.research.artifact_dataset import prepared_for_experiment
        prepared=prepared_for_experiment(db,experiment)
    run=StrategyRun(strategy_id=UUID(strategy_id),
        strategy_version=version,mode="backtest",status="queued",
        window_start=trial.window_start,window_end=trial.window_end,initial_cash=float(spec["initialCash"]),
        benchmark_symbol=spec.get("benchmarkSymbol"),config_snapshot=trial.params)
    db.add(run);db.flush()
    trial.backtest_run_id=run.id;trial.status="running";trial.started_at=trial.started_at or datetime.now(UTC)
    persist="full" if experiment.parent_experiment_id else spec.get('persistLevel', 'summary')
    exact = experiment.run_manifest.get("exact_backend")
    group = f"{experiment.id}:{trial.sample_kind}:{trial.window_start}:{trial.window_end}:{strategy_id}"
    # A frozen SR writer pins its geometry until commit. It cannot rendezvous
    # with a peer waiting for that same writer, or share its SQLite reader.
    if spec.get("strategyType") == "support_resistance" and prepared and prepared.get("artifact_dataset_path"):
        group += f":{trial.id}"
    job=enqueue_backtest_job(db,run=run,source="research",experiment_trial_id=trial.id,priority=10,max_attempts=1,
        payload={**({"exact_backend": exact, "exact_group": group,
                     "exact_binary": experiment.run_manifest["exact_binary"],
                     "exact_cuda": experiment.run_manifest["exact_cuda"]} if exact else {}),
            "strategy_id":strategy_id,"start_date":str(trial.window_start),"end_date":str(trial.window_end),
            "initial_cash":float(spec["initialCash"]),"benchmark_symbol":spec.get("benchmarkSymbol"),
            "commission_bps":float(costs.get("commissionBps",0)),"commission_min":float(costs.get("commissionMin",0)),
            "slippage_bps":float(costs.get("slippageBps",0)),"universe_symbols":None if spec.get("universePolicy") else universe["symbols"],
            "universe_metadata":universe,"universe_policy":spec.get("universePolicy"),"runtime_params_override":trial.params,"expected_algorithm_revision":revision,
            "persist_level":persist,"prepared_dataset":prepared,"parameter_hash":canonical_hash(trial.params),
            **({'event_risk_context': event_context} if event_context else {})})
    run.config_snapshot={**trial.params,"run_options":{"persist_level":persist,"source":"research"}}
    if event_context:
        run.config_snapshot = {**run.config_snapshot, 'event_risk_context': event_context}
    return job


def submit_backtest(db, topic_id, step_id, trial_id, key):
    def action():
        topic=get(db,ResearchTopic,topic_id,lock=True);step=get(db,ResearchStep,step_id)
        plan=get(db,ResearchPlan,step.plan_id)
        if step.topic_id!=topic.id or topic.current_plan_id!=plan.id or not plan.approved_at or topic.status!="running":
            raise ResearchError("plan_not_approved","Submit only trials of the running approved plan",403)
        check_computation_budget(plan)
        trial=get(db,ExperimentTrial,UUID(trial_id))
        if trial.experiment_id!=step.experiment_id:
            raise ResearchError("wrong_owner","Trial does not belong to this step",403)
        guard_window(db,trial.window_start,trial.window_end)
        job=enqueue_trial(db,trial,get(db,ResearchExperiment,step.experiment_id))
        return {"job_id":str(job.id),"run_id":str(job.run_id),"status":job.status}
    return mutation(db,f"submit_backtest:{topic_id}",key,{"step_id":step_id,"trial_id":trial_id},action)


def status(db, job_id):
    job=get(db,BacktestJob,UUID(job_id));run=get(db,StrategyRun,job.run_id)
    ensure_run_visible(db, run)
    failure=(job.payload or {}).get("failure") or {}
    return bounded({"job_id":str(job.id),"run_id":str(job.run_id),"status":job.status,
        "error_code":failure.get("error_code"),"error_message":job.error_message,
        "failure_stage":failure.get("stage"),"retryable":job.source!="research" and job.status=="failed",
        "progress":normalize_backtest_progress(job.progress,status=job.status,attempt=job.attempt,max_attempts=job.max_attempts,updated_at=job.updated_at)})


def summary(db, run_id):
    run=get(db,StrategyRun,UUID(run_id))
    if run.mode!="backtest":raise ResearchError("not_backtest","Only backtest results are exposed",403)
    ensure_run_visible(db, run)
    raw=run.summary_metrics or {}
    return bounded({"run_id":str(run.id),"status":run.status,"strategy_id":str(run.strategy_id),
        "strategy_version":run.strategy_version,"start_date":run.window_start,"end_date":run.window_end,
        "metrics":{k:raw.get(k) for k in METRICS},"error_message":run.error_message,
        "metric_unavailable_reasons":raw.get("metric_unavailable_reasons",{}),
        "benchmark_source":raw.get("benchmark_source"),
        "evidence_refs":[f"quant://backtest/{run.id}/summary"]})


def compare(db, run_ids, metrics):
    if len(run_ids)!=len(set(run_ids)) or not 2<=len(run_ids)<=20:
        raise ResearchError("invalid_results","Provide 2 to 20 distinct result IDs",422)
    if not metrics or any(k not in METRICS for k in metrics):
        raise ResearchError("unsupported_metric","Choose supported stored metrics",422)
    results=[summary(db,r) for r in run_ids]
    if any(r["status"]!="completed" for r in results):
        raise ResearchError("result_not_completed","Only completed results can be compared")
    baseline=results[0];comparisons=[]
    for result in results[1:]:
        values={}
        for metric in metrics:
            a=baseline["metrics"][metric];b=result["metrics"][metric]
            available=isinstance(a,(float,int)) and isinstance(b,(float,int)) and math.isfinite(a) and math.isfinite(b)
            values[metric]={"difference":b-a if available else None,
                "relative_difference":(b-a)/abs(a) if available and a!=0 else None,
                "sample_size":2 if available else 0}
        comparisons.append({"run_id":result["run_id"],"metrics":values})
    return bounded({"baseline_run_id":baseline["run_id"],"result_count":len(results),"comparisons":comparisons})


def evidence_page(db, run_id, kind, limit=50, offset=0):
    from sqlalchemy import func
    from src.models.tables import Transaction, PortfolioSnapshot
    from src.research.service import row
    summary(db,run_id)  # The same seal and backtest-only boundary applies to detailed resources.
    model=Transaction if kind=='transactions' else PortfolioSnapshot
    stmt=select(model).where(model.run_id==UUID(run_id)).order_by(model.ts,model.id)
    items=list(db.scalars(stmt.limit(limit).offset(offset)))
    total=db.scalar(select(func.count()).select_from(model).where(model.run_id==UUID(run_id)))
    return bounded({'items':[row(item) for item in items],'sample_size':len(items),'total':total,'offset':offset,'limit':limit})
