"""Evidence ownership is separate from candidate selection and execution permissions."""
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from src.models.tables import (
    BacktestJob, ExperimentCandidate, ExperimentTrial, ResearchExperiment, ResearchRetention,
    ResearchStep, ResearchTopic, StrategyRun, StrategyVersionEvent,
)
from src.services.research_experiment_service import canonical_hash
from src.services.research_read_service import ensure_experiments_visible


def _mark(db, source, reason, evidence, *, candidate_ids=(), run_id=None):
    rows = []
    for candidate_id in sorted(candidate_ids, key=str) if run_id is None else [None]:
        values = dict(candidate_id=candidate_id, run_id=run_id, source=source, reason=reason, evidence=evidence)
        rows.append(dict(id=canonical_hash([str(candidate_id), str(run_id), source, reason, evidence]), **values))
    if rows:
        db.execute(insert(ResearchRetention).on_conflict_do_nothing(index_elements=['id']), rows)


def protect_run(db, run_id, reason):
    identity = UUID(str(run_id))
    db.execute(select(StrategyRun.id).where(StrategyRun.id == identity).with_for_update()).scalar_one()
    _mark(db, 'system', reason, f'quant://backtest/{identity}/summary', run_id=identity)


def protect_strategy_evidence(db, strategy_id, reason):
    """Tags and admissions protect the exact version, never siblings in its family."""
    identity = UUID(str(strategy_id))
    # Experiments can run hundreds of parameter overrides against this same strategy ID.
    # Only the linked candidate below carries its evidence into a formal strategy.
    for run_id in db.scalars(select(StrategyRun.id).where(
            StrategyRun.strategy_id == identity, StrategyRun.mode == 'backtest',
            ~select(ExperimentTrial.id).where(ExperimentTrial.backtest_run_id == StrategyRun.id).exists(),
            ~select(BacktestJob.id).where(BacktestJob.run_id == StrategyRun.id, BacktestJob.source == 'research').exists(),
            StrategyRun.status == 'completed').order_by(StrategyRun.id)):
        protect_run(db, run_id, reason)
    for candidate in db.scalars(select(ExperimentCandidate).where(
            ExperimentCandidate.promoted_strategy_id == identity)):
        keep_candidates(db, candidate.experiment_id, [candidate.id], 'system', reason)


def keep_candidates(db, experiment_id, ids, source, reason):
    """None pins the complete matrix. Otherwise retain every cell of the selected group and control."""
    from src.research.service import ResearchError
    query = select(ExperimentCandidate.id, ExperimentCandidate.is_baseline).where(
        ExperimentCandidate.experiment_id == experiment_id)
    if ids is not None:
        query = query.where(ExperimentCandidate.id.in_(ids) | ExperimentCandidate.is_baseline.is_(True))
    rows = db.execute(query.order_by(ExperimentCandidate.id).with_for_update()).all()
    targets = {row.id for row in rows}
    if ids is not None and not targets.issuperset(ids):
        raise ResearchError('invalid_retention', 'Candidates must belong to this experiment', 422)
    if source in ('manual', 'ai'):
        completed = set(db.scalars(select(ExperimentTrial.candidate_id).where(
            ExperimentTrial.candidate_id.in_(targets), ExperimentTrial.status == 'completed')))
        if not completed or (ids is not None and not completed.issuperset(ids)):
            raise ResearchError('invalid_retention', 'Select candidates with completed evidence', 422)
    _mark(db, source, reason, f'quant://experiment/{experiment_id}/summary', candidate_ids=targets)


def retain_selection(db, experiment, selection, source):
    ensure_experiments_visible(db, [experiment])
    keep_candidates(db, experiment.id, None if selection.scope == 'experiment' else selection.candidate_ids,
                    source, selection.reason)


def retain_analysis(db, task, step, result):
    from src.research.service import ResearchError, get
    if task.task_type not in ('analyze', 'final_review') or not step.experiment_id or (
            f'quant://experiment/{step.experiment_id}/summary' not in result.evidence_refs):
        raise ResearchError('invalid_retention', 'Cite the experiment assigned to this analysis', 422)
    retain_selection(db, get(db, ResearchExperiment, step.experiment_id), result.retention, 'ai')


def retain_references(db, refs, *, narrowed=None):
    """Consume references only after their owner and visibility have been validated."""
    for uri in sorted(set(refs)):
        if uri.startswith('quant://backtest/'):
            protect_run(db, uri.split('/')[3], 'conclusion')
        elif uri.startswith('quant://experiment/'):
            identity = UUID(uri.split('/')[3])
            if identity != narrowed:
                keep_candidates(db, identity, None, 'rule', 'conclusion')


def retain_conclusion(db, plan, step, result):
    """Keep cited runs, contrasts, selected candidates and genuinely negative findings."""
    retain_references(db, result.evidence_refs, narrowed=step.experiment_id if result.retention else None)
    for step in db.scalars(select(ResearchStep).where(
            ResearchStep.plan_id == plan.id, ResearchStep.experiment_id.is_not(None)).order_by(ResearchStep.sequence)):
        exp_id = step.experiment_id
        selection = (step.output_manifest or {}).get('selection')
        if selection and selection['status'] == 'not_qualified':
            keep_candidates(db, exp_id, None, 'rule', 'none_qualified')
        elif (step.output_manifest or {}).get('conclusion', {}).get('status') == 'insufficient_evidence':
            keep_candidates(db, exp_id, None, 'rule', 'insufficient_evidence')
        elif selection and selection['status'] == 'qualified':
            keep_candidates(db, exp_id, [UUID(selection['selected_candidate_id'])], 'rule', 'selected')
        elif step.step_type in ('holdout', 'comparison_member'):
            keep_candidates(db, exp_id, None, 'rule', step.step_type)
        else:
            ranked = db.execute(select(ExperimentCandidate.id, ExperimentCandidate.pareto_rank,
                ExperimentCandidate.is_baseline).where(ExperimentCandidate.experiment_id == exp_id,
                ExperimentCandidate.pareto_rank.is_not(None))).all()
            front = [row.id for row in ranked if row.pareto_rank == 1 and not row.is_baseline]
            if len(ranked) > 1 and front:
                keep_candidates(db, exp_id, front, 'rule', 'pareto')


def pending_reviews():
    return select(ResearchStep.experiment_id).join(ResearchTopic, ResearchStep.topic_id == ResearchTopic.id).where(
        ResearchStep.experiment_id.is_not(None),
        (ResearchTopic.status.not_in(['completed', 'cancelled'])) |
        (ResearchStep.output_manifest['auto_verification'].as_string() == 'pending'))


def assert_deletable(db, run, source):
    if source in ('manual', 'verification') and (run.summary_metrics or {}).get('replay_manifest'):
        raise ValueError('evidence_retained: replay manifest requires this original run')
    target = ResearchRetention.run_id == run.id
    trial = db.execute(select(ExperimentTrial.candidate_id, ExperimentTrial.experiment_id).where(
        ExperimentTrial.backtest_run_id == run.id)).first()
    if trial:
        db.scalar(select(ExperimentCandidate.id).where(ExperimentCandidate.id == trial.candidate_id).with_for_update())
        if db.scalar(pending_reviews().where(ResearchStep.experiment_id == trial.experiment_id)):
            raise ValueError('evidence_retained: research or review is pending')
        target |= ResearchRetention.candidate_id == trial.candidate_id
    if db.scalar(select(ResearchRetention.id).where(target).limit(1)) or db.scalar(
            select(StrategyVersionEvent.id).where(StrategyVersionEvent.run_id == run.id).limit(1)):
        raise ValueError('evidence_retained: this run is linked to protected evidence')
