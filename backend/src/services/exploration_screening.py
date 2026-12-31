"""Project saved screening evidence onto exact execution keys without changing trial metrics."""
from sqlalchemy import select

from src.models.tables import ExperimentCandidate, ParameterExploration, ResearchStep
from src.services.parameter_archive import assessment, screening_scope


def outcome(decision, reason, source, evidence):
    return dict(decision=decision, reason=reason, source=source, evidence=evidence)


def candidate_screening(candidate, experiment, selection, competitive):
    ref = f"quant://experiment/{experiment.id}/summary"
    if candidate.is_baseline:
        return outcome("baseline", "冻结基准对照 / Frozen baseline", "baseline", ref)
    if selection:
        saved = next(item for item in selection["candidates"] if item["candidate_id"] == str(candidate.id))
        if saved["params_hash"] != candidate.params_hash or selection["experiment_id"] != str(experiment.id):
            raise ValueError("Selection identity mismatch")
        if saved["status"] == "insufficient_evidence":
            return outcome("review", "筛选证据不足 / Insufficient evidence", "fixed", ref)
        if saved["status"] == "not_qualified":
            failed = [f'{c["cost_scenario"]} {c["metric"]} {c["value"]} (required {c["operator"]} {c["reference"]})'
                      for c in saved["checks"] if not c["passed"]]
            return outcome("reject", saved.get("archive_reason") or ", ".join(failed), "fixed", ref)
        if selection["selected_candidate_id"] == str(candidate.id):
            return outcome("keep", "通过并入选 / Qualified and selected", "fixed", ref)
        return outcome("missed", "通过但未入选 / Qualified runner-up", "fixed", ref)
    if not competitive or candidate.pareto_rank is None:
        return outcome("review", "无有效竞争排名 / No competitive rank", "pareto", ref)
    return outcome("keep" if candidate.pareto_rank == 1 else "missed",
                   f"Pareto #{candidate.pareto_rank}", "pareto", ref)


def project(experiment, candidates, selection=None, explicit=None, historical_keys=None):
    scope = screening_scope(experiment)
    competitive = sum(c.pareto_rank is not None for c in candidates) > 1
    for candidate in candidates:
        if explicit is not None:
            if candidate.id not in explicit:
                continue
            verdict = explicit[candidate.id]
        else:
            verdict = candidate_screening(candidate, experiment, selection, competitive)
        for trial in candidate.trials:
            if trial.status != "completed":
                continue
            if selection and not candidate.is_baseline and trial.sample_kind != "out_of_sample":
                continue
            audit = (trial.metrics or {}).get("exploration") or {}
            key = audit.get("key") or (historical_keys or {}).get(trial.id)
            if key:
                yield key, scope, verdict


def merge_screening(current, scope, verdict):
    saved = (current or {}).get(scope)
    if saved and (saved["decision"] == "reject" or
                  (saved["source"] in ("analysis", "fixed") and verdict["source"] == "pareto")):
        return current
    return {**(current or {}), scope: verdict}


def rejections(db, experiment, candidates):
    owners = {}
    for candidate in candidates:
        if not candidate.is_baseline:
            for trial in candidate.trials:
                audit = (trial.metrics or {}).get("exploration") or {}
                if trial.status == "completed" and audit.get("key"):
                    owners[audit["key"]] = candidate.id
    if not owners:
        return {}
    scope = screening_scope(experiment)
    rejected = {}
    for row in db.scalars(select(ParameterExploration).where(ParameterExploration.key.in_(owners)).order_by(ParameterExploration.key)):
        decision, reason, _ = assessment(row, scope)
        if decision == "reject":
            rejected[owners[row.key]] = reason
    return rejected


def eligible_champion(db, experiment):
    candidates = list(db.scalars(select(ExperimentCandidate).where(
        ExperimentCandidate.experiment_id == experiment.id, ExperimentCandidate.is_baseline.is_(False),
        ExperimentCandidate.pareto_rank.is_not(None)).order_by(ExperimentCandidate.pareto_rank, ExperimentCandidate.params_hash)))
    excluded = rejections(db, experiment, candidates)
    return next((candidate for candidate in candidates if candidate.id not in excluded), None)


def synchronize(db, experiment, candidates, *, selection=None, explicit=None):
    changes = sorted(project(experiment, candidates, selection, explicit), key=lambda v: v[0])
    if not changes:
        return
    entries = {row.key: row for row in db.scalars(select(ParameterExploration)
        .where(ParameterExploration.key.in_([key for key, _, _ in changes]))
        .order_by(ParameterExploration.key).with_for_update())}
    for key, scope, verdict in changes:
        row = entries[key]
        row.screening = merge_screening(row.screening, scope, verdict)


def sync_analysis(db, experiment, step, result):
    from src.research.service import ResearchError
    ref = f"quant://experiment/{experiment.id}/summary"
    if ref not in result.evidence_refs or experiment.run_manifest.get("selection_policy") or step.step_type == "comparison_member":
        raise ResearchError("invalid_screening", "Cite this adaptive experiment. Fixed policies cannot be overridden.", 422)
    candidates = list(db.scalars(select(ExperimentCandidate).where(ExperimentCandidate.experiment_id == experiment.id)))
    eligible = {c.id for c in candidates if not c.is_baseline and c.trials and all(
        t.status == "completed" and (t.metrics or {}).get("exploration", {}).get("key") for t in c.trials)}
    explicit = {}
    for item in result.screening:
        if item.candidate_id not in eligible or item.candidate_id in explicit:
            raise ResearchError("invalid_screening", "Expected distinct completed candidates of this experiment", 422)
        explicit[item.candidate_id] = outcome(item.decision, item.reason, "analysis", ref)
    synchronize(db, experiment, candidates, explicit=explicit)


def historical_screenings(db, experiments, historical_keys):
    for experiment in sorted(experiments.values(), key=lambda e: (e.created_at, str(e.id))):
        if experiment.status not in ("completed", "partially_failed", "waiting_ai"):
            continue
        step = db.scalar(select(ResearchStep).where(ResearchStep.experiment_id == experiment.id))
        if step is None:
            continue
        selection = (step.output_manifest or {}).get("selection")
        candidates = list(db.scalars(select(ExperimentCandidate).where(ExperimentCandidate.experiment_id == experiment.id)))
        yield from project(experiment, candidates, selection, historical_keys=historical_keys)
