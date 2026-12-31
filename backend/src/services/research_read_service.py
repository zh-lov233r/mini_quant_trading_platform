"""Read-only research lineage and visibility, using saved ownership and frozen windows."""
from datetime import date
import os
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import defer
from src.models.tables import (BacktestJob, ExperimentCandidate, ExperimentRound, ExperimentTrial,
    ResearchConclusion, ResearchExperiment, ResearchPlan, ResearchStep, ResearchTopic, Strategy, StrategyRun)


def reserved_windows():
    year = os.environ.get("QUANT_BLIND_YEAR")
    return [(date(int(year), 1, 1), date(int(year), 12, 31))] if year else []


def sealed_windows(db):
    approved = select(ResearchPlan.topic_id, func.max(ResearchPlan.revision).label('revision')).where(
        ResearchPlan.approved_at.is_not(None)).group_by(ResearchPlan.topic_id).subquery()
    rows = db.execute(select(ResearchPlan.spec['sealed_holdout'], ResearchStep.output_manifest['opened_at'].as_string())
        .join(approved, and_(ResearchPlan.topic_id == approved.c.topic_id, ResearchPlan.revision == approved.c.revision))
        .outerjoin(ResearchStep, and_(ResearchStep.plan_id == ResearchPlan.id, ResearchStep.step_type == 'holdout'))
    )
    return reserved_windows() + [(date.fromisoformat(holdout['startDate']), date.fromisoformat(holdout['endDate']))
        for holdout, opened_at in rows if holdout and not opened_at]


def window_sealed(windows, start, end):
    if start is None or end is None:
        return False
    start, end = date.fromisoformat(str(start)[:10]), date.fromisoformat(str(end)[:10])
    return any(start <= last and end >= first for first, last in windows)


def experiment_sealed(windows, spec):
    return any(window_sealed(windows, spec[key]['startDate'], spec[key]['endDate'])
        for key in ('inSample', 'outOfSample') if spec.get(key))


def sealed_backtests(db, windows):
    """Separate direct date overlap from ownership, so a trial cannot reveal a sealed study."""
    from uuid import UUID
    from src.research.service import ResearchError
    if not windows:
        return set(), set()

    def overlaps(first, last):
        return or_(*(and_(first <= end, last >= start) for start, end in windows))

    # These frozen JSON fields are ISO dates. Compare them in SQL without loading
    # whole manifests, result metrics or trial parameters into the API process.
    spec = ResearchExperiment.spec
    manifest = ResearchExperiment.run_manifest["preparedDataset"]["manifest"]
    ranges = [(spec[key]["startDate"], spec[key]["endDate"]) for key in ("inSample", "outOfSample")]
    for dates in (manifest["date_range"], manifest["support_market_context"]["source_date_range"]):
        ranges.append((dates[0], dates[1]))
    hidden = set(db.scalars(select(ResearchExperiment.id).where(or_(*(
        and_(first.as_string() <= end.isoformat(), last.as_string() >= start.isoformat())
        for first, last in ranges for start, end in windows)))))
    runs = set(db.scalars(select(StrategyRun.id).where(overlaps(StrategyRun.window_start, StrategyRun.window_end))))
    trial = ExperimentTrial
    sealed_trial = overlaps(trial.window_start, trial.window_end)
    if runs:
        sealed_trial = or_(sealed_trial, trial.backtest_run_id.in_(runs))
    hidden.update(db.scalars(select(trial.experiment_id).where(sealed_trial).distinct()))

    # The candidate keeps the latest verification only. Earlier attempts retain
    # their ownership on the job, even when a later retry replaces the saved ID.
    candidate = ExperimentCandidate
    verification = candidate.aggregate_metrics["verification"]["runId"].as_string()
    job = BacktestJob
    owner = job.payload["candidate_id"].as_string()
    if runs:
        hidden.update(db.scalars(select(candidate.experiment_id).where(verification.in_([str(r) for r in runs]))))
        retry_owners = db.scalars(select(owner).where(job.source == "verification", job.run_id.in_(runs)))
        ids = [UUID(cid) for cid in retry_owners if cid]
        if ids:
            hidden.update(db.scalars(select(candidate.experiment_id).where(candidate.id.in_(ids))))
    if hidden:
        runs.update(db.scalars(select(trial.backtest_run_id).where(
            trial.experiment_id.in_(hidden), trial.backtest_run_id.is_not(None))))
        candidate_ids = []
        for cid, saved in db.execute(select(candidate.id, verification).where(candidate.experiment_id.in_(hidden))):
            candidate_ids.append(str(cid))
            if saved:
                try:
                    runs.add(UUID(saved))
                except ValueError:
                    raise ResearchError('invalid_research_evidence', 'Invalid saved verification identity', 422)
        if candidate_ids:
            runs.update(db.scalars(select(job.run_id).where(job.source == "verification", owner.in_(candidate_ids))))
        # A reused run's saved metrics can also be embedded in a different report.
        # Hide that report without propagating the seal to its independent runs.
        if runs:
            hidden.update(db.scalars(select(trial.experiment_id).where(trial.backtest_run_id.in_(runs)).distinct()))
    return runs, hidden


def ensure_run_visible(db, run):
    from src.research.service import ResearchError
    runs, _ = sealed_backtests(db, sealed_windows(db))
    if run.id in runs:
        raise ResearchError('sealed_holdout', 'This backtest contains sealed evidence', 403)


def backtest_research_context(db, run_id):
    row = db.execute(select(ExperimentTrial, ResearchExperiment, ResearchTopic,
            ResearchPlan.revision, ExperimentRound.ordinal, ExperimentCandidate.ordinal)
        .join(ResearchExperiment, ResearchExperiment.id == ExperimentTrial.experiment_id)
        .join(ResearchTopic, ResearchTopic.id == ResearchExperiment.research_topic_id)
        .outerjoin(ResearchStep, ResearchStep.experiment_id == ResearchExperiment.id)
        .outerjoin(ResearchPlan, ResearchPlan.id == ResearchStep.plan_id)
        .outerjoin(ExperimentCandidate, ExperimentCandidate.id == ExperimentTrial.candidate_id)
        .outerjoin(ExperimentRound, ExperimentRound.id == ExperimentCandidate.round_id)
        .where(ExperimentTrial.backtest_run_id == run_id)).first()
    if row is not None:
        trial, experiment, topic, revision, round_ordinal, candidate_ordinal = row
        candidate_id = trial.candidate_id
    else:
        # Verification runs are linked by the candidate's persisted verification record, not a Trial FK.
        linked = db.execute(select(ExperimentCandidate, ResearchExperiment, ResearchTopic,
                ResearchPlan.revision, ExperimentRound.ordinal)
            .join(ResearchExperiment, ResearchExperiment.id == ExperimentCandidate.experiment_id)
            .join(ResearchTopic, ResearchTopic.id == ResearchExperiment.research_topic_id)
            .join(ExperimentRound, ExperimentRound.id == ExperimentCandidate.round_id)
            .outerjoin(ResearchStep, ResearchStep.experiment_id == ResearchExperiment.id)
            .outerjoin(ResearchPlan, ResearchPlan.id == ResearchStep.plan_id)
            .where(ExperimentCandidate.aggregate_metrics['verification']['runId'].as_string() == str(run_id))).first()
        if linked is None:
            return None
        candidate, experiment, topic, revision, round_ordinal = linked
        candidate_id, candidate_ordinal = candidate.id, candidate.ordinal
        from uuid import UUID
        source_id = candidate.aggregate_metrics['verification'].get('sourceTrialId')
        trial = db.get(ExperimentTrial, UUID(source_id)) if source_id else None
        if trial is not None and trial.candidate_id != candidate.id:
            trial = None
    return dict(topic_id=topic.id, topic_title=topic.title, plan_revision=revision,
        experiment_id=experiment.id, experiment_name=(experiment.spec or {}).get('name'),
        round_ordinal=round_ordinal, candidate_id=candidate_id, candidate_ordinal=candidate_ordinal,
        sample_kind=trial.sample_kind if trial else None, cost_scenario=trial.cost_scenario if trial else None)


def conclusion_previews(db, topic_ids):
    from uuid import UUID
    conclusions = list(db.scalars(select(ResearchConclusion).where(ResearchConclusion.topic_id.in_(topic_ids))))
    windows = sealed_windows(db)
    refs = {uri for c in conclusions for uri in c.evidence_refs}
    run_ids = [UUID(uri.split('/')[3]) for uri in refs if uri.startswith('quant://backtest/')]
    experiment_ids = [UUID(uri.split('/')[3]) for uri in refs if uri.startswith('quant://experiment/')]
    strategy_ids = [UUID(uri.split('/')[3]) for uri in refs if uri.startswith('quant://strategy/')]
    runs = list(db.scalars(select(StrategyRun).where(StrategyRun.id.in_(run_ids))))
    hidden_runs, hidden_experiments = sealed_backtests(db, windows)
    hidden_ids = {str(identity) for identity in hidden_runs.intersection(run_ids)}
    experiments = list(db.scalars(select(ResearchExperiment).options(defer(ResearchExperiment.report), defer(ResearchExperiment.run_manifest)).where(ResearchExperiment.id.in_(experiment_ids))))
    hidden_ids.update(str(identity) for identity in set(run_ids) - {run.id for run in runs})
    hidden_ids.update(str(identity) for identity in set(experiment_ids) - {item.id for item in experiments})
    if strategy_ids:
        hidden_ids.update(str(identity) for identity in set(strategy_ids) - set(db.scalars(select(Strategy.id).where(Strategy.id.in_(strategy_ids)))))
    hidden_ids.update(str(identity) for identity in hidden_experiments.intersection(experiment_ids))
    return {c.topic_id: {'text': c.text[:240], 'created_at': c.created_at} for c in conclusions
        if not any(uri.split('/')[3] in hidden_ids for uri in c.evidence_refs)}


def sealed_experiment_ids(db, experiments, windows):
    _, hidden = sealed_backtests(db, windows)
    return {item.id for item in experiments if item.id in hidden}


def ensure_experiments_visible(db, experiments):
    from src.research.service import ResearchError
    if sealed_experiment_ids(db, experiments, sealed_windows(db)):
        raise ResearchError('sealed_holdout', 'This experiment contains sealed evidence', 403)
