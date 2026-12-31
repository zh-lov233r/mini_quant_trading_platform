"""Exact research executions. A parameter value alone never suppresses a trial."""
from datetime import UTC, datetime
from hashlib import sha256
import json
from sqlalchemy import func, insert, literal, select
from src.models.tables import (ExperimentTrial, ParameterExploration, PortfolioSnapshot,
    ResearchExperiment, Signal, StrategyRun, SupportResistanceRunEvent,
    SupportResistanceRunMaterialization, Transaction)


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def execution_key(trial, experiment, kernel, level, version, artifact=None):
    manifest = experiment.run_manifest
    # An explicitly approved reproduction must execute every requested trial.
    if "frozenReplay" in manifest:
        return None
    data = manifest.get("preparedDataset") or {}
    if not (data.get("content_sha256") and data.get("key") and kernel and level):
        return None
    return fingerprint({
        "engine": artifact or "native", "kernel": kernel,
        "strategy": experiment.spec["strategyType"], "version": version,
        "params": trial.params, "level": level, "sample": trial.sample_kind,
        "start": str(trial.window_start), "end": str(trial.window_end),
        "cost": [float(trial.cost_config.get(k, 0)) for k in ("commissionBps", "commissionMin", "slippageBps")],
        "cash": float(experiment.spec["initialCash"]), "benchmark": experiment.spec.get("benchmarkSymbol"),
        "snapshot": data["key"], "content": data["content_sha256"],
        "policy": experiment.spec.get("universePolicy"), "event": manifest.get("eventRiskContext"),
    })


def stored_key(trial, experiment, run):
    metrics = run.summary_metrics if run else trial.metrics
    if not metrics or metrics.get("backtest_deleted_at"):
        return None
    if metrics.get("research_data_fingerprint") != (experiment.run_manifest.get("preparedDataset") or {}).get("content_sha256"):
        return None
    evidence = metrics.get("artifact_evidence") or {}
    if run is None and not evidence.get("runtime_artifact_id"):
        return None
    return execution_key(trial, experiment, metrics.get("kernel"), metrics.get("persist_level"),
                         run.strategy_version if run else None, evidence.get("runtime_artifact_id"))


def screening_scope(experiment):
    # A verdict against one benchmark or one pair of cost scenarios must not
    # disqualify the same run under a different approved comparison.
    spec = experiment.spec
    return fingerprint({
        "baseline": (experiment.run_manifest.get("baseline") or {}).get("params_hash"),
        "policy": experiment.run_manifest.get("selection_policy"),
        "objectives": (spec.get("searchPolicy") or {}).get("objectives"),
        "conditions": {k: spec.get(k) for k in ("inSample", "outOfSample", "sampleKinds", "costScenarios")},
    })


def assessment(row, scope):
    auto = (row.screening or {}).get(scope)
    if row.decision == "pending" and auto:
        return auto["decision"], auto["reason"], auto
    return row.decision, row.reason, auto


def reserve(db, key, trial):
    # Transaction lock also serializes the first insertion. Failure releases the
    # claim and rolls back consumption of a one-time retest request.
    if db.get_bind().dialect.name == "postgresql":
        db.execute(select(func.pg_advisory_xact_lock(int(key[:15], 16))))
    row = db.scalar(select(ParameterExploration).where(ParameterExploration.key == key)
                    .with_for_update().execution_options(populate_existing=True))
    audit = {"key": key}
    if row is None:
        db.add(ParameterExploration(key=key, trial_id=trial.id))
        return None, audit
    scope = screening_scope(db.get(ResearchExperiment, trial.experiment_id))
    decision, reason, auto = assessment(row, scope)
    if row.force_reason:
        audit["force_reason"] = row.force_reason
        row.force_reason = None
    elif row.trial_id != trial.id and row.decision != "review":
        source = db.get(ExperimentTrial, row.trial_id)
        if source and source.status in ("running", "completed") and not source.cancel_requested_at:
            run = db.get(StrategyRun, source.backtest_run_id, with_for_update={"read": True}) if source.backtest_run_id else None
            if ((run and run.status == "completed") or (not run and source.status == "completed")) and (
                    stored_key(source, db.get(ResearchExperiment, source.experiment_id), run) == key):
                audit.update(reused_trial_id=str(source.id), decision=decision, reason=reason)
                if run:
                    audit["reused_run_id"] = str(run.id)
                return (run or source), audit
    if decision == "reject" and "force_reason" not in audit:
        raise ValueError("archive_rejected: no reusable evidence; review or authorize a retest")
    row.trial_id = trial.id
    if row.decision == "review" or "force_reason" in audit:
        audit["prior_reason"] = reason
        if auto:
            row.screening = {k: v for k, v in row.screening.items() if k != scope}
        row.decision, row.reason = "pending", None
    return None, audit


def copy_run(db, source, target, audit):
    # Keep independent ownership and deletion semantics. No broker-side tables.
    for model in (PortfolioSnapshot, Signal, Transaction, SupportResistanceRunMaterialization, SupportResistanceRunEvent):
        table = model.__table__
        columns = [c for c in table.c if c.name not in ("id", "created_at")]
        values = {"run_id": target.id, "strategy_id": target.strategy_id}
        query = select(func.gen_random_uuid(), *(
            literal(values[c.name], type_=c.type) if c.name in values else c for c in columns
        )).where(table.c.run_id == source.id)
        db.execute(insert(table).from_select(["id", *(c.name for c in columns)], query))
    target.final_equity = source.final_equity
    target.status, target.finished_at = "completed", datetime.now(UTC)
    target.config_snapshot = {**target.config_snapshot, **{k: source.config_snapshot[k]
        for k in ("universe_resolution", "support_risk_context", "merger_settlements") if k in source.config_snapshot}}
    target.summary_metrics = {**source.summary_metrics, "performance": {"archive_hit": True}, "exploration": audit}
