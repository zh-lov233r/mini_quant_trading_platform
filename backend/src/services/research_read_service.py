"""Read-only research lineage and visibility, using saved ownership and frozen windows."""
from datetime import date
from sqlalchemy import and_, func, select
from sqlalchemy.orm import defer
from src.models.tables import (ExperimentCandidate, ExperimentRound, ExperimentTrial,
    ResearchConclusion, ResearchExperiment, ResearchPlan, ResearchStep, ResearchTopic, Strategy, StrategyRun)


def sealed_windows(db):
    approved = select(ResearchPlan.topic_id, func.max(ResearchPlan.revision).label('revision')).where(
        ResearchPlan.approved_at.is_not(None)).group_by(ResearchPlan.topic_id).subquery()
    rows = db.execute(select(ResearchPlan.spec['sealed_holdout'], ResearchStep.output_manifest['opened_at'].as_string())
        .join(approved, and_(ResearchPlan.topic_id == approved.c.topic_id, ResearchPlan.revision == approved.c.revision))
        .outerjoin(ResearchStep, and_(ResearchStep.plan_id == ResearchPlan.id, ResearchStep.step_type == 'holdout'))
    )
    return [(date.fromisoformat(holdout['startDate']), date.fromisoformat(holdout['endDate']))
        for holdout, opened_at in rows if holdout and not opened_at]


def window_sealed(windows, start, end):
    if start is None or end is None:
        return False
    start, end = date.fromisoformat(str(start)[:10]), date.fromisoformat(str(end)[:10])
    return any(start <= last and end >= first for first, last in windows)


def experiment_sealed(windows, spec):
    return any(window_sealed(windows, spec[key]['startDate'], spec[key]['endDate'])
        for key in ('inSample', 'outOfSample') if spec.get(key))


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
    hidden_ids = {str(run.id) for run in runs
        if window_sealed(windows, run.window_start, run.window_end)}
    experiments = list(db.scalars(select(ResearchExperiment).options(defer(ResearchExperiment.report), defer(ResearchExperiment.run_manifest)).where(ResearchExperiment.id.in_(experiment_ids))))
    hidden_ids.update(str(identity) for identity in set(run_ids) - {run.id for run in runs})
    hidden_ids.update(str(identity) for identity in set(experiment_ids) - {item.id for item in experiments})
    if strategy_ids:
        hidden_ids.update(str(identity) for identity in set(strategy_ids) - set(db.scalars(select(Strategy.id).where(Strategy.id.in_(strategy_ids)))))
    hidden_ids.update(str(identity) for identity in sealed_experiment_ids(db, experiments, windows))
    return {c.topic_id: {'text': c.text[:240], 'created_at': c.created_at} for c in conclusions
        if not any(uri.split('/')[3] in hidden_ids for uri in c.evidence_refs)}


def sealed_experiment_ids(db, experiments, windows):
    """Batch visibility for frozen windows, trials and verification references."""
    from uuid import UUID
    from src.research.service import ResearchError
    ids = [item.id for item in experiments]
    hidden = {item.id for item in experiments if experiment_sealed(windows, item.spec or {})}
    hidden.update(identity for identity, start, end in db.execute(select(
        ExperimentTrial.experiment_id, ExperimentTrial.window_start, ExperimentTrial.window_end)
        .where(ExperimentTrial.experiment_id.in_(ids)).distinct()) if window_sealed(windows, start, end))
    verification_owners = {}
    for identity, verification in db.execute(select(ExperimentCandidate.experiment_id, ExperimentCandidate.aggregate_metrics['verification'])
            .where(ExperimentCandidate.experiment_id.in_(ids))):
        if isinstance(verification, dict) and isinstance(verification.get('runId'), str):
            try:
                run_id = UUID(verification['runId'])
            except ValueError:
                raise ResearchError('invalid_research_evidence', 'Invalid saved verification identity', 422)
            verification_owners.setdefault(run_id, set()).add(identity)
    for run_id, start, end in db.execute(select(StrategyRun.id, StrategyRun.window_start, StrategyRun.window_end)
            .where(StrategyRun.id.in_(verification_owners))):
        if window_sealed(windows, start, end):
            hidden.update(verification_owners[run_id])
    return hidden


def ensure_experiments_visible(db, experiments):
    from src.research.service import ResearchError
    if sealed_experiment_ids(db, experiments, sealed_windows(db)):
        raise ResearchError('sealed_holdout', 'This experiment contains sealed evidence', 403)
