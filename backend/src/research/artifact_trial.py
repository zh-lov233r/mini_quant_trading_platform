"""Artifact branch of the existing durable research trial queue."""
from datetime import UTC, datetime, timedelta
import json
import math
from pathlib import Path
import tempfile
from uuid import UUID, uuid4
import numpy as np
from sqlalchemy import select
from src.core.db import SessionLocal
from src.models.tables import ExperimentTrial, ExperimentCandidate, ResearchExperiment, ResearchPlan, ResearchTopic, ResearchStep
from src.research.engineering_models import ArtifactVerification
from src.research.artifact_runtime import require_artifact, run_backtest, storage_root, digest, stop_container
from src.research.service import ResearchError, json_value, check_computation_budget, get, mutation
from src.services.prepared_dataset_service import PREPARED_INTEGER_INDEX, build_prepared_dataset_manifest, prepared_dataset_key
from src.research.artifact_dataset import prepared_for_experiment
from src.services.backtest_benchmark_service import benchmark_metrics


def cancelled(trial_id, *, verification=False):
    with SessionLocal() as db:
        trial = db.get(ExperimentTrial, UUID(str(trial_id)))
        experiment = db.get(ResearchExperiment, trial.experiment_id)
        topic = db.get(ResearchTopic, experiment.research_topic_id)
        return bool(trial.cancel_requested_at or experiment.status in {"cancel_requested", "cancelled"} or topic.status == "cancelled")


def validate_result_scope(result, instrument_ids, timestamps, date_ordinals):
    """Candidate output may only reference the approved universe and input sessions."""
    for group in (result.signals, result.trades):
        if not set(group["instrument_id"]).issubset(instrument_ids):
            raise ResearchError("invalid_runtime_result_scope", "Runtime result exceeds the approved instrument scope")
    for group, columns in ((result.signals, ("timestamp_us",)),
            (result.trades, ("execution_timestamp_us", "signal_timestamp_us")),
            (result.equity, ("timestamp_us",))):
        for column in columns:
            if not set(group[column]).issubset(timestamps):
                raise ResearchError("invalid_runtime_result_scope", "Runtime result exceeds the approved trial sessions")
    if not set(result.trades["execution_date_ordinal"]).issubset(date_ordinals):
        raise ResearchError("invalid_runtime_result_scope", "Runtime trades exceed the approved trial dates")
    if result.universe_membership and not set(result.universe_membership["date_ordinal"]).issubset(date_ordinals):
        raise ResearchError("invalid_runtime_result_scope", "Runtime universe results exceed the approved trial dates")


def execute_trial(db, trial, experiment, *, verification_id=None):
    from src.services.backtest_engine import _load_prepared_dataset, _native_research_metrics
    from src.services.columnar_market_data_loader import close_market_dataset
    from src.services.market_data_maintenance_service import acquire_market_data_read_lock
    from src.services.native_result_repository import _prepared_rows
    manifest = experiment.run_manifest
    artifact = require_artifact(db, manifest["runtimeArtifactId"], experiment.research_topic_id)
    universe = manifest["universe"]
    instrument_ids = universe.get("instrumentIds")
    if not instrument_ids:
        raise ResearchError("artifact_universe_not_frozen", "Artifact research requires approved instrument identities")
    acquire_market_data_read_lock(db, allow_draining=True,
        required_scope='forward_only' if not verification_id and manifest.get('approved_input_fingerprint') else 'full')
    strategy = {"strategy_id": "research:" + str(experiment.id), "strategy_key": "research:" + str(experiment.id),
        "strategy_type": artifact.strategy_type, "params": trial.params, "version": 1, "status": "draft", "name": experiment.spec["name"]}
    policy = experiment.spec.get("universePolicy")
    supplied = prepared_for_experiment(db, experiment)
    dataset = supplied["manifest"]
    pipeline, _, hydration, _ = _load_prepared_dataset(db, runtime=strategy, symbols=universe.get("symbols", []),
        resolved_universe=None, start_date=trial.window_start, end_date=trial.window_end, universe_policy=policy,
        supplied=supplied, performance={})
    benchmark = pipeline.benchmark_input(experiment.spec["benchmarkSymbol"]) if experiment.spec.get("benchmarkSymbol") else None
    evidence = storage_root() / "evidence" / ("verification-" + verification_id if verification_id else "trial-" + str(trial.id)) / "result.npz"
    timestamps, date_ordinals = set(), set()
    with tempfile.TemporaryDirectory(prefix="quant-approved-dataset-") as temporary:
        chunks = []
        try:
            for index, chunk in enumerate(pipeline):
                if cancelled(trial.id):
                    raise ResearchError("engineering_cancelled", "Research computation was cancelled")
                folder = Path(temporary, str(index)); folder.mkdir()
                values = chunk.dataset
                try:
                    dates = values.integers[:, PREPARED_INTEGER_INDEX["dt_ordinal"]]
                    in_trial = (dates >= trial.window_start.toordinal()) & (dates <= trial.window_end.toordinal())
                    date_ordinals.update(np.unique(dates[in_trial]))
                    timestamps.update(np.unique(values.integers[in_trial, PREPARED_INTEGER_INDEX["ts_us"]]))
                    np.save(folder / "integers.npy", values.integers, allow_pickle=False)
                    np.save(folder / "floats.npy", values.floats, allow_pickle=False)
                    sidecar = dict(values.sidecar)
                    if hydration:
                        sidecar["support_resistance_hydration"] = hydration
                    if artifact.strategy_type == "support_resistance":
                        sidecar["support_risk_context"] = pipeline.support_risk_context(trial.params["risk"])
                    (folder / "sidecar.json").write_text(json.dumps(json_value(sidecar), allow_nan=False))
                finally:
                    close_market_dataset(values)
                chunks.append(str(index))
        finally:
            pipeline.close()
        # Dataset is now immutable input; release the market-data transaction before container work.
        db.commit()
        cost = trial.cost_config
        config = {"initial_cash": float(experiment.spec["initialCash"]), "commission_bps": float(cost.get("commissionBps", 0)),
            "commission_min": float(cost.get("commissionMin", 0)), "slippage_bps": float(cost.get("slippageBps", 0)),
            "thread_count": 2, "start_date": trial.window_start.isoformat(), "end_date": trial.window_end.isoformat()}
        container_name = "quant-artifact-verification-" + verification_id if verification_id else "quant-artifact-trial-" + str(trial.id)
        exploration = None
        if not verification_id:
            from src.services.parameter_archive import execution_key, reserve
            kernel = {"version": artifact.manifest["kernel_version"], "abi": artifact.manifest["abi_version"],
                      "build_id": artifact.manifest["build_id"], "strategy_revision": artifact.algorithm_revision}
            key = execution_key(trial, experiment, kernel, "summary", None, artifact.id)
            if key:
                source, exploration = reserve(db, key, trial)
                if source:
                    import shutil
                    prior = storage_root() / "evidence" / ("trial-" + str(source.id)) / "result.npz"
                    saved = source.metrics["artifact_evidence"]
                    if prior.is_file() and digest(prior) == saved["sha256"]:
                        if cancelled(trial.id):
                            raise ResearchError("engineering_cancelled", "Research was cancelled during reuse")
                        evidence.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(prior, evidence)
                        if digest(evidence) != saved["sha256"]:
                            raise ResearchError("artifact_verification_mismatch", "Evidence changed during reuse")
                        return {**source.metrics, "exploration": exploration,
                                "artifact_evidence": {**saved, "trial_id": str(trial.id),
                                    "uri": f"quant://experiment/{experiment.id}/summary"}}, None
                    if exploration.get("decision") == "reject":
                        raise ResearchError("archive_rejected", "Missing prior evidence; authorize a retest first")
                    from src.models.tables import ParameterExploration
                    db.get(ParameterExploration, key).trial_id = trial.id
                    exploration = {"key": key}
        result = run_backtest(artifact, {"directory": temporary, "chunks": chunks, "evidence_path": str(evidence)},
            strategy, config, cancel_check=lambda: cancelled(trial.id), name=container_name)
    if cancelled(trial.id):
        raise ResearchError("engineering_cancelled", "Research was cancelled before result persistence")
    validate_result_scope(result, set(instrument_ids), timestamps, date_ordinals)
    # Reuse the platform's typed ledger boundary validation, without inserting formal strategy rows.
    _prepared_rows(db, run_id=uuid4(), strategy_id=uuid4(), result=result, persist_level="full")
    research_metrics = _native_research_metrics(result, config["initial_cash"])
    benchmark_summary, _ = benchmark_metrics(benchmark, result, config["initial_cash"]) if benchmark else ({}, {})
    metrics = {**dict(result.summary), **research_metrics, **benchmark_summary,
        "metric_unavailable_reasons": {**research_metrics["metric_unavailable_reasons"],
            **benchmark_summary.get("metric_unavailable_reasons", {})},
        "total_transaction_cost": float(result.summary["total_fees"]) + float(result.summary["total_slippage"]),
        "execution_lag": "next_session_open", "persist_level": "full" if verification_id else "summary",
        "research_data_fingerprint": supplied['content_sha256'],
        "kernel": {"version": artifact.manifest["kernel_version"], "abi": artifact.manifest["abi_version"],
            "build_id": artifact.manifest["build_id"], "strategy_revision": artifact.algorithm_revision},
        "artifact_evidence": {"runtime_artifact_id": artifact.id, "sha256": digest(evidence),
            "uri": f"quant://experiment/{experiment.id}/summary", "trial_id": str(trial.id),
            "dataset_sha256": supplied["content_sha256"]}}
    if exploration:
        metrics["exploration"] = exploration
    json.dumps(metrics, allow_nan=False)
    return metrics, {"path": str(evidence), "sha256": digest(evidence), "dataset_key": prepared_dataset_key(dataset), "dataset_sha256": supplied["content_sha256"]}


def process_trial(db, trial, experiment):
    trial.metrics, _ = execute_trial(db, trial, experiment)
    trial.status = "completed"; trial.finished_at = datetime.now(UTC)


def interrupt_trial(db, trial, experiment):
    """An orphaned isolated process is never silently dispatched a second time."""
    topic = get(db, ResearchTopic, experiment.research_topic_id, lock=True)
    trial.status = "failed"; trial.finished_at = datetime.now(UTC)
    trial.error_code = "artifact_trial_interrupted"
    trial.error_message = "The isolated execution was interrupted. Retry explicitly; each attempt consumes the approved budget."
    experiment.status = "waiting_ai"; experiment.error_code = trial.error_code; experiment.error_message = trial.error_message
    step = db.scalar(select(ResearchStep).where(ResearchStep.experiment_id == experiment.id))
    if step:
        step.status = "blocked"; step.error_code = trial.error_code; step.error_detail = trial.error_message
    topic.status = "waiting_user"; topic.updated_at = datetime.now(UTC)


def retry_interrupted_trial(db, topic_id, trial_id, key):
    from src.codex.scope import actor
    if not (actor.get() or {}).get("human"):
        raise ResearchError("human_control_required", "Interrupted runtime retry is a local browser action", 403)
    def action():
        from src.research.projects import scope_lock
        from src.research.budgets import require_trial_retry_budget
        scope_lock(db)
        topic = get(db, ResearchTopic, topic_id, lock=True)
        trial = get(db, ExperimentTrial, UUID(trial_id), lock=True)
        experiment = get(db, ResearchExperiment, trial.experiment_id, lock=True)
        step = db.scalar(select(ResearchStep).where(ResearchStep.experiment_id == experiment.id))
        if (experiment.research_topic_id != topic_id or not step or step.plan_id != topic.current_plan_id
                or topic.status in {"completed", "cancelled"}):
            raise ResearchError("stale_plan", "Retry requires the owning active approved plan")
        if trial.status != "failed" or trial.error_code != "artifact_trial_interrupted":
            raise ResearchError("artifact_trial_not_retryable", "Only an interrupted isolated trial can be retried")
        plan = get(db, ResearchPlan, step.plan_id, lock=True)
        if not plan.approved_at:
            raise ResearchError("plan_not_approved", "The owning plan must be approved before retrying")
        check_computation_budget(plan)
        require_trial_retry_budget(db, plan)
        require_artifact(db, experiment.run_manifest["runtimeArtifactId"], topic_id)
        trial.status = "queued"; trial.error_code = None; trial.error_message = None
        trial.finished_at = None; trial.cancel_requested_at = None
        db.flush()
        remaining = db.scalar(select(ExperimentTrial.id).where(ExperimentTrial.experiment_id == experiment.id,
            ExperimentTrial.status == "failed", ExperimentTrial.error_code == "artifact_trial_interrupted").limit(1))
        if not remaining:
            experiment.status = "queued"; experiment.error_code = None; experiment.error_message = None
            step.status = "running"; step.error_code = None; step.error_detail = None
            topic.status = "running"
        topic.updated_at = datetime.now(UTC)
        return {"trial_id": str(trial.id), "status": "queued", "next_attempt": trial.attempt + 1}
    return mutation(db, f"artifact_trial_retry:{topic_id}", key, {"trial_id": trial_id}, action)


def queue_artifact_verification(db, candidate, experiment, source_trial, plan):
    previous = db.scalar(select(ArtifactVerification).where(ArtifactVerification.candidate_id == str(candidate.id)))
    if previous:
        if previous.status == "failed":
            previous.status = "queued"; previous.attempt_count += 1
            previous.error_code = None; previous.error_message = None; previous.completed_at = None
            candidate.aggregate_metrics = {**candidate.aggregate_metrics, "verification": {"status": "queued", "verificationId": previous.id}}
        return {"status": previous.status, "verificationId": previous.id}
    verification = ArtifactVerification(candidate_id=str(candidate.id), plan_id=plan.id,
        experiment_id=str(experiment.id), source_trial_id=str(source_trial.id))
    db.add(verification); db.flush()
    state = {"status": "queued", "verificationId": verification.id}
    candidate.aggregate_metrics = {**candidate.aggregate_metrics, "verification": state}
    return state


def metrics_equal(expected, actual):
    numeric = {key: value for key, value in expected.items() if isinstance(value, (int, float)) and not isinstance(value, bool)}
    return bool(numeric) and all(isinstance(actual.get(key), (int, float)) and math.isfinite(actual[key])
        and math.isclose(float(value), float(actual[key]), rel_tol=1e-10, abs_tol=1e-10) for key, value in numeric.items())


def process_next_verification():
    with SessionLocal() as db:
        verification = db.scalar(select(ArtifactVerification).where(ArtifactVerification.status == "queued")
            .order_by(ArtifactVerification.created_at).with_for_update(skip_locked=True).limit(1))
        if not verification:
            return False
        verification.status = "running"; db.commit()
        candidate = db.get(ExperimentCandidate, UUID(verification.candidate_id))
        experiment = db.get(ResearchExperiment, UUID(verification.experiment_id))
        trial = db.get(ExperimentTrial, UUID(verification.source_trial_id))
        try:
            check_computation_budget(db.get(ResearchPlan, verification.plan_id))
            metrics, evidence = execute_trial(db, trial, experiment, verification_id=verification.id)
            if not metrics_equal(trial.metrics, metrics):
                raise ResearchError("artifact_verification_mismatch", "Full candidate rerun changed stored research metrics")
            verification.metrics = metrics; verification.evidence = evidence; verification.status = "completed"
        except (ResearchError, ValueError, OSError, KeyError) as exc:
            db.rollback(); verification = db.get(ArtifactVerification, verification.id)
            verification.status = "failed"; verification.error_code = getattr(exc, "code", "artifact_verification_failed")
            verification.error_message = str(exc)[:2000]
        verification.completed_at = datetime.now(UTC)
        candidate = db.get(ExperimentCandidate, UUID(verification.candidate_id))
        candidate.aggregate_metrics = {**candidate.aggregate_metrics, "verification": {"status": verification.status,
            "verificationId": verification.id, "metricsMatch": verification.status == "completed",
            "error_code": verification.error_code}}
        db.commit()
        return True
