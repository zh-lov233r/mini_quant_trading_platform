"""One accounting view for all approved research computations, including verification."""
from datetime import UTC, datetime, timedelta
from sqlalchemy import case, func, select
from src.models.tables import BacktestJob, ExperimentTrial, ResearchStep, ResearchPlan
from src.research.engineering_models import ArtifactVerification


def cumulative_budgets(db, topic_ids, *, owners=None, counts=None):
    """Include preserved attempts from every plan, including failed and cancelled plans."""
    if owners is None:
        owners = dict(db.execute(select(ResearchPlan.id, ResearchPlan.topic_id)
            .where(ResearchPlan.topic_id.in_(topic_ids))).all())
    if counts is None:
        counts, _ = counts_by_plan(db, list(owners))
    totals = {identity: dict(allocated=0, completed=0, failed=0, cancelled=0, plan_count=0)
        for identity in topic_ids}
    for plan_id, topic_id in owners.items():
        total = totals[topic_id]
        own = counts.get(plan_id, {})
        total['plan_count'] += 1
        total['allocated'] += sum(own.values())
        for key in ('completed', 'failed', 'cancelled'):
            total[key] += own.get(key, 0)
    return totals


def cumulative_budget(db, topic_id):
    return cumulative_budgets(db, [topic_id])[topic_id]


def counts_by_plan(db, plan_ids, *, steps=None):
    counts, verifications = {}, {}
    if not plan_ids:
        return counts, verifications
    # Queueing a retry reserves its next attempt before the worker claims it.
    attempts = case((ExperimentTrial.status == 'queued', ExperimentTrial.attempt + 1),
        (ExperimentTrial.attempt > 0, ExperimentTrial.attempt), else_=1)
    trials = db.execute(select(ResearchStep.plan_id, ExperimentTrial.status, func.count(), func.sum(attempts))
        .join(ExperimentTrial, ExperimentTrial.experiment_id == ResearchStep.experiment_id)
        .where(ResearchStep.plan_id.in_(plan_ids)).group_by(ResearchStep.plan_id, ExperimentTrial.status))
    for plan_id, status, count, allocated in trials:
        own = counts.setdefault(plan_id, {})
        own[status] = own.get(status, 0) + count
        own['failed'] = own.get('failed', 0) + allocated - count
    owner = BacktestJob.payload['research_plan_id'].as_string()
    jobs = db.execute(select(owner, BacktestJob.status, func.count()).where(
        BacktestJob.source == 'verification', owner.in_(plan_ids)).group_by(owner, BacktestJob.status))
    for plan_id, status, count in jobs:
        own = counts.setdefault(plan_id, {})
        own[status] = own.get(status, 0) + count
        verifications[plan_id] = verifications.get(plan_id, 0) + count
    artifacts = db.execute(select(ArtifactVerification.plan_id, ArtifactVerification.status, ArtifactVerification.attempt_count)
        .where(ArtifactVerification.plan_id.in_(plan_ids)))
    for plan_id, status, attempts in artifacts:
        own = counts.setdefault(plan_id, {})
        own[status] = own.get(status, 0) + 1
        own['failed'] = own.get('failed', 0) + attempts - 1
        verifications[plan_id] = verifications.get(plan_id, 0) + attempts
    signal_steps = (item for item in steps if item.executor_type == 'signal') if steps is not None else db.scalars(
        select(ResearchStep).where(ResearchStep.plan_id.in_(plan_ids), ResearchStep.executor_type == 'signal'))
    for step in signal_steps:
        own = counts.setdefault(step.plan_id, {})
        for attempt in (step.input_manifest or {}).get('attempts', []):
            status = attempt['status']
            charged = attempt['reserved_prefix_calls'] if status in {'running', 'uncertain'} else attempt['prefix_calls']
            key = 'running' if status == 'uncertain' else status
            own[key] = own.get(key, 0) + charged
    return counts, verifications


def require_trial_retry_budget(db, plan):
    """Caller holds the topic lock so concurrent retries cannot spend the same slot."""
    from src.research.service import ResearchError, check_computation_budget
    check_computation_budget(plan)
    budget = plan_budget(db, plan)
    if budget['remaining'] < 1:
        raise ResearchError('budget_exceeded', 'No approved trial retry budget remains')


def plan_budget(db, plan):
    counts, verified = counts_by_plan(db, [plan.id])
    holdout = db.scalar(select(ResearchStep).where(ResearchStep.plan_id == plan.id, ResearchStep.step_type == 'holdout'))
    holdout_started = bool(holdout and (holdout.experiment_id or (holdout.input_manifest or {}).get('attempts')))
    return projection(plan, counts.get(plan.id, {}), verified.get(plan.id, 0), holdout_started)


def deadline(plan):
    duration = ((plan.spec.get('budget') or {}).get('max_duration_seconds') if plan.spec.get('kind') == 'signal_effectiveness'
        else (plan.spec.get('stop_policy') or {}).get('maxDurationSeconds'))
    started = plan.snapshot.get('execution_started_at')
    start = datetime.fromisoformat(started) if started else plan.approved_at
    if start and start.tzinfo is None:
        start = start.replace(tzinfo=UTC)
    return start + timedelta(seconds=duration) if start and duration else None


def projection(plan, counts, verified_count, holdout_started):
    kind = plan.spec.get('kind', 'adaptive_backtest') if plan else 'adaptive_backtest'
    total = (plan.spec['max_backtests'] if kind == 'strategy_comparison' else plan.spec['budget']['max_prefix_calls']
        if kind == 'signal_effectiveness' else plan.spec['search_policy']['maxTrials']) if plan else 0
    allocated = sum(counts.values())
    holdout = plan.snapshot.get('holdout_reserved', 0) if plan and not holdout_started else 0
    verification = max(0, plan.snapshot.get('verification_reserved', 0) - verified_count) if plan else 0
    expires = deadline(plan) if plan else None
    return dict(unit='prefix_calls' if kind == 'signal_effectiveness' else 'backtests',
        limit=total, allocated=allocated, completed=counts.get('completed', 0),
        failed=counts.get('failed', 0), cancelled=counts.get('cancelled', 0),
        holdout_reserved=holdout, verification_reserved=verification,
        remaining=max(0, total-allocated-holdout-verification),
        deadline=expires.isoformat() if expires else None,
        expired=bool(expires and datetime.now(UTC) >= expires), approved=bool(plan and plan.approved_at))
