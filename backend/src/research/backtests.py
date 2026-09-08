"""Approved trial submission and bounded, deterministic result inspection."""
from datetime import UTC, datetime
from uuid import UUID
import math
from sqlalchemy import select
from src.models.tables import (ResearchTopic, ResearchStep, ResearchPlan, ResearchExperiment,
    ExperimentTrial, StrategyRun, BacktestJob)
from src.research.service import get, mutation, bounded, guard_window, ResearchError, check_computation_budget
from src.services.backtest_job_service import enqueue_backtest_job, normalize_backtest_progress
from src.services.research_experiment_service import canonical_hash

METRICS=("total_return","annualized_return","sharpe","sortino","max_drawdown","excess_return",
    "trade_count","win_rate","turnover","total_fees")


def enqueue_trial(db, trial, experiment):
    trial=get(db,ExperimentTrial,trial.id,lock=True)
    if trial.backtest_run_id:
        job=db.scalar(select(BacktestJob).where(BacktestJob.run_id==trial.backtest_run_id))
        if job: return job
    if trial.status not in {"queued","running"} or experiment.status in {"cancel_requested","cancelled","failed"}:
        raise ResearchError("trial_not_submittable","Trial is not eligible for submission")
    spec=experiment.spec;universe=experiment.run_manifest["universe"];costs=trial.cost_config
    run=StrategyRun(strategy_id=UUID(spec["strategyId"]),
        strategy_version=experiment.run_manifest["strategyVersion"],mode="backtest",status="queued",
        window_start=trial.window_start,window_end=trial.window_end,initial_cash=float(spec["initialCash"]),
        benchmark_symbol=spec.get("benchmarkSymbol"),config_snapshot=trial.params)
    db.add(run);db.flush()
    trial.backtest_run_id=run.id;trial.status="running";trial.started_at=trial.started_at or datetime.now(UTC)
    persist="full" if experiment.parent_experiment_id else "summary"
    job=enqueue_backtest_job(db,run=run,source="research",experiment_trial_id=trial.id,priority=10,
        payload={"strategy_id":spec["strategyId"],"start_date":str(trial.window_start),"end_date":str(trial.window_end),
            "initial_cash":float(spec["initialCash"]),"benchmark_symbol":spec.get("benchmarkSymbol"),
            "commission_bps":float(costs.get("commissionBps",0)),"commission_min":float(costs.get("commissionMin",0)),
            "slippage_bps":float(costs.get("slippageBps",0)),"universe_symbols":None if spec.get("universePolicy") else universe["symbols"],
            "universe_metadata":universe,"universe_policy":spec.get("universePolicy"),"runtime_params_override":trial.params,"expected_algorithm_revision":experiment.run_manifest.get("algorithmRevision"),
            "persist_level":persist,"prepared_dataset":experiment.run_manifest.get("preparedDataset"),"parameter_hash":canonical_hash(trial.params)})
    run.config_snapshot={**trial.params,"run_options":{"persist_level":persist,"source":"research"}}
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
    guard_window(db,run.window_start,run.window_end)
    return bounded({"job_id":str(job.id),"run_id":str(job.run_id),"status":job.status,
        "progress":normalize_backtest_progress(job.progress,status=job.status,attempt=job.attempt,max_attempts=job.max_attempts,updated_at=job.updated_at)})


def summary(db, run_id):
    run=get(db,StrategyRun,UUID(run_id))
    if run.mode!="backtest":raise ResearchError("not_backtest","Only backtest results are exposed",403)
    guard_window(db,run.window_start,run.window_end)
    raw=run.summary_metrics or {}
    return bounded({"run_id":str(run.id),"status":run.status,"strategy_id":str(run.strategy_id),
        "strategy_version":run.strategy_version,"start_date":run.window_start,"end_date":run.window_end,
        "metrics":{k:raw.get(k) for k in METRICS},"error_message":run.error_message,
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
