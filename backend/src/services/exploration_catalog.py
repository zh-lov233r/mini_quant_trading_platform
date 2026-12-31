"""Sealed windows must remain invisible in the archive and on its map."""
from datetime import date
import os
from pathlib import Path
import re

from sqlalchemy import select
from sqlalchemy.orm import load_only
from src.models.tables import ExperimentTrial, ParameterExploration, ResearchExperiment, ResearchTopic, StrategyRun
from src.services.parameter_archive import assessment, screening_scope, stored_key, fingerprint
from src.services.research_read_service import sealed_windows, window_sealed, experiment_sealed, sealed_backtests
from src.services.strategy_registry import build_strategy_catalog

METRICS = ("total_return", "max_drawdown", "annualized_return", "sharpe", "trade_count", "delisting_zero_write_off")


def comparison_key(trial, experiment, version, kernel):
    """Only data revisions within one economic scenario can replace each other."""
    spec, manifest = experiment.spec, experiment.run_manifest
    return fingerprint([
        spec["strategyType"], version, kernel, manifest.get("runtimeArtifactId"),
        trial.params_hash, trial.sample_kind, str(trial.window_start), str(trial.window_end),
        float(spec["initialCash"]), spec.get("benchmarkSymbol"), trial.cost_scenario,
        [float(trial.cost_config.get(k, 0)) for k in ("commissionBps", "commissionMin", "slippageBps")],
        manifest.get("universe"), spec.get("universePolicy"), manifest.get("eventRiskContext"),
    ])


def catalog_metrics(metrics, run):
    saved = run.summary_metrics if run and run.summary_metrics else {}
    fields = {k: k for k in METRICS}
    fields.update(win="lifecycle_win_rate", payoff="payoff_ratio", util="capital_utilization",
                  closed="closed_lifecycle_count", elapsed_ms="elapsed_ms")
    return {key: metrics[k] if metrics.get(k) is not None else saved.get(k) for key, k in fields.items()}


def _assessment(row, scope):
    if row is None:
        return dict(decision="pending", reason=None, manual=False, screening=None)
    decision, reason, screening = assessment(row, scope)
    return dict(decision=decision, reason=reason, manual=row.decision != "pending", screening=screening)


def report_path(db, key: str) -> Path | None:
    """Open only published SRLab reports. A shared report must be visible in its entirety."""
    if not re.fullmatch(r"[0-9a-f]{64}", key):
        return None
    entry = db.get(ParameterExploration, key)
    if not entry or not entry.lab or entry.lab.get("source", "srlab") != "srlab":
        return None
    evidence = (entry.screening or {}).get("lab", {}).get("evidence")
    if not isinstance(evidence, str):
        return None
    name = evidence.partition("#")[0]
    if not re.fullmatch(r"(?:[a-zA-Z0-9_-]+/)+(?:report[.]html|(?:report|findings|结果)[.]md)", name):
        return None
    windows = sealed_windows(db)
    if windows:
        ref = ParameterExploration.screening["lab"]["evidence"].as_string()
        grouped = select(ParameterExploration.lab["conditions"]).where(
            (ref == name) | ref.startswith(name + "#", autoescape=True))
        for bounds in db.scalars(grouped):
            if not bounds or not bounds.get("start") or not bounds.get("end") or window_sealed(
                    windows, bounds["start"], bounds["end"]):
                return None
    root = Path(os.environ.get("SRLAB_REPORT_ROOT") or Path(__file__).resolve().parents[4] / "SRLab").resolve()
    path = (root / name).resolve()
    if not path.is_relative_to(root) or path.name != Path(name).name or not path.is_file():
        return None
    return path


def visible_rows(db, only=None):
    from src.models.tables import ResearchRetention
    from collections import defaultdict
    windows = sealed_windows(db)
    retention = defaultdict(list)
    for item in db.scalars(select(ResearchRetention).where(ResearchRetention.candidate_id.is_not(None))
                           .order_by(ResearchRetention.created_at, ResearchRetention.id)):
        retention[item.candidate_id].append(dict(source=item.source, reason=item.reason, evidence=item.evidence))
    query = select(ParameterExploration)
    if only:
        query = query.where(ParameterExploration.key == only)
    entries = {r.key: r for r in db.scalars(query)}
    revisions = {item["strategy_type"]: item["algorithm_revision"] for item in build_strategy_catalog()}
    for key, row in entries.items():
        if not row.lab:
            continue
        lab = row.lab
        conditions = lab["conditions"]
        source = lab.get("source", "srlab")
        if source == "native_sweep":
            strategy = lab["strategy"]
            coverage = date.fromisoformat(conditions["coverage_start"])
            if strategy not in revisions or not coverage <= date.fromisoformat(conditions["start"]) <= date.fromisoformat(conditions["end"]):
                raise ValueError("Invalid native sweep strategy or date range")
            stale = conditions["engine"]["strategy_revision"] != revisions[strategy]
            audit = lab["audit"]
        elif source == "srlab":
            strategy, coverage = "support_resistance", conditions["start"]
            stale = bool(conditions.get("excluded") or conditions.get("common_exclusions"))
            audit = {"validation": "excluded"} if stale else lab.get("audit", {"validation": "unchecked"})
        else:
            raise ValueError("Unknown offline exploration source")
        if window_sealed(windows, coverage, conditions["end"]):
            continue
        yield dict(id=key, key=key, strategy=strategy, source=source,
                   title=lab["origins"][-1]["name"], origins=lab["origins"], status="completed",
                   params=lab["params"], conditions=conditions, metrics=lab["metrics"],
                   ledger=lab["ledger"], audit=audit, **_assessment(row, "lab"),
                   stale=stale or bool(audit.get("superseded_by") or lab["metrics"].get("delisting_zero_write_off")), force_reason=None)

    by_trial = {row.trial_id: row.key for row in entries.values() if row.trial_id}
    # Trial and run IDs remain distinct even for shared results.
    stmt = (select(ExperimentTrial, ResearchExperiment, StrategyRun,
                   ResearchTopic.id, ResearchTopic.title, ResearchTopic.creation_context["creation_origin"].as_string(),
                   ResearchTopic.creation_context["task_draft_id"].as_string())
            .join(ResearchExperiment, ExperimentTrial.experiment_id == ResearchExperiment.id)
            .join(ResearchTopic, ResearchExperiment.research_topic_id == ResearchTopic.id)
            .outerjoin(StrategyRun, ExperimentTrial.backtest_run_id == StrategyRun.id)
            .where(ResearchExperiment.spec["strategyType"].as_string().is_not(None))
            .options(load_only(ResearchExperiment.id, ResearchExperiment.spec, ResearchExperiment.run_manifest),
                     load_only(StrategyRun.strategy_version, StrategyRun.summary_metrics))
            .order_by(ExperimentTrial.created_at.desc(), ExperimentTrial.id))
    hidden_runs, hidden_experiments = sealed_backtests(db, windows)
    seen = {}
    for t, experiment, run, topic_id, title, origin, draft_id in db.execute(stmt):
        spec = experiment.spec
        if experiment.id in hidden_experiments or t.backtest_run_id in hidden_runs:
            continue
        if experiment_sealed(windows, spec) or window_sealed(windows, t.window_start, t.window_end):
            continue
        metrics = t.metrics or {}
        audit = metrics.get("exploration") or {}
        key = by_trial.get(t.id) or audit.get("key")
        if not key and t.status == "completed":
            key = stored_key(t, experiment, run)
        if only and key != only:
            continue
        row = entries.get(key)
        kernel = metrics.get("kernel") or {}
        strategy = spec["strategyType"]
        data = metrics.get("research_data_fingerprint")
        comparable = comparison_key(t, experiment, run.strategy_version if run else experiment.run_manifest.get("strategyVersion"), kernel)
        superseded = bool(data and t.status == "completed" and not metrics.get("backtest_deleted_at")
                          and seen.setdefault(comparable, data) != data)
        yield dict(id=str(t.id), key=key if row else None, strategy=strategy, topic_id=topic_id,
                   candidate_id=t.candidate_id, retention=retention[t.candidate_id],
                   experiment_id=str(experiment.id), run_id=str(t.backtest_run_id) if t.backtest_run_id else None,
                   source=origin or ("platform" if draft_id else "direct"), title=title, origins=[], status=t.status, params=t.params,
                   conditions=dict(start=str(t.window_start), end=str(t.window_end), cash=spec["initialCash"],
                        commission=t.cost_config.get("commissionBps", 0), minimum=t.cost_config.get("commissionMin", 0),
                        slippage=t.cost_config.get("slippageBps", 0), benchmark=spec.get("benchmarkSymbol"),
                        engine=kernel, data=metrics.get("research_data_fingerprint"), sample=t.sample_kind),
                   metrics=catalog_metrics(metrics, run), audit=audit,
                   **_assessment(row, screening_scope(experiment)),
                   force_reason=row.force_reason if row else None,
                   stale=bool(audit.get("superseded_by") or superseded or metrics.get("backtest_deleted_at") or (kernel and not metrics.get("artifact_evidence")
                              and kernel.get("strategy_revision") != revisions.get(strategy))))


def review(db, key, action, reason):
    row = db.get(ParameterExploration, key, with_for_update=True)
    if row is None or not next(visible_rows(db, key), None):
        raise LookupError(key)
    if action == "force":
        if row.lab:
            raise ValueError("Offline evidence cannot dispatch a platform trial")
        row.force_reason = reason
    elif action == "unforce":
        row.force_reason = None
    else:
        row.decision, row.reason = action, reason if action != "pending" else None
        row.force_reason = None
    db.commit()
