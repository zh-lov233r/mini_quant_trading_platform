"""Read-only activity classification and saved analysis for the research workbench."""
from uuid import UUID
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import defer
from src.models.tables import (AITask, CodexConversation, CodexTurn, ExperimentCandidate,
    ExperimentRound, ExperimentTrial, ResearchConclusion, ResearchExperiment, ResearchPlan, ResearchProject, ResearchStep, ResearchTopic)
from src.research import service as s


def read_experiment(db, experiment_id):
    experiment = db.get(ResearchExperiment, experiment_id, options=[defer(ResearchExperiment.report), defer(ResearchExperiment.run_manifest)])
    if experiment is None:
        raise s.ResearchError('not_found', 'Experiment not found', 404)
    return experiment


def activity_query():
    task_status = select(AITask.status).where(AITask.topic_id == ResearchTopic.id).order_by(AITask.created_at.desc(), AITask.id.desc()).limit(1).correlate(ResearchTopic).scalar_subquery()
    turn_status = select(CodexTurn.status).where(CodexTurn.conversation_id == CodexConversation.id).order_by(case((CodexTurn.status.in_(['dispatching','running','uncertain']),0),(CodexTurn.status=='queued',1),else_=2), CodexTurn.created_at.desc(), CodexTurn.id.desc()).limit(1).correlate(CodexConversation).scalar_subquery()
    pending = task_status.in_(['waiting_external', 'blocked'])
    blocked_step = select(ResearchStep.id).where(ResearchStep.plan_id == ResearchTopic.current_plan_id, ResearchStep.status == 'blocked').correlate(ResearchTopic).exists()
    ai = case((turn_status.in_(['queued','dispatching','running','uncertain']), turn_status),
        (ResearchTopic.status.in_(['completed','cancelled']), 'idle'),
        (and_(pending, CodexConversation.driver == 'external_codex'), 'waiting_external'),
        (task_status == 'blocked', 'blocked'), (CodexConversation.paused.is_(True), 'paused'),
        (and_(pending, CodexConversation.config_id.is_not(None)), 'pending'),
        (pending, 'unconfigured'), else_='idle')
    attention = and_(ResearchTopic.status.not_in(['completed','cancelled']), or_(ResearchTopic.status == 'waiting_user',
        blocked_step, ai.in_(['paused','blocked','uncertain','waiting_external','unconfigured']),
        and_(ResearchTopic.status.in_(['draft','planning']), ai == 'idle')))
    progressing = and_(ResearchTopic.status.not_in(['completed','cancelled']), ~attention)
    return select(ResearchTopic.id.label('topic_id'), ai.label('ai_state'), attention.label('needs_attention'), progressing.label('progressing')).outerjoin(CodexConversation, CodexConversation.topic_id == ResearchTopic.id)


def activity(db, ids):
    return {r.topic_id: dict(ai_state=r.ai_state, needs_attention=r.needs_attention, progressing=r.progressing)
        for r in db.execute(activity_query().where(ResearchTopic.id.in_(ids)))}


def round_progress(db, experiment_ids):
    latest = select(ExperimentRound.experiment_id, func.max(ExperimentRound.ordinal).label('ordinal')).where(ExperimentRound.experiment_id.in_(experiment_ids)).group_by(ExperimentRound.experiment_id).subquery()
    rounds = list(db.execute(select(ExperimentRound.id, ExperimentRound.experiment_id, ExperimentRound.ordinal)
        .join(latest, and_(latest.c.experiment_id == ExperimentRound.experiment_id, latest.c.ordinal == ExperimentRound.ordinal))))
    result = {str(r.experiment_id): dict(round_id=str(r.id), ordinal=r.ordinal, total=0, queued=0, running=0, completed=0, failed=0, cancelled=0) for r in rounds}
    owners = {r.id: str(r.experiment_id) for r in rounds}
    for round_id, status, count in db.execute(select(ExperimentCandidate.round_id, ExperimentTrial.status, func.count())
        .join(ExperimentTrial, ExperimentTrial.candidate_id == ExperimentCandidate.id).where(ExperimentCandidate.round_id.in_(owners)).group_by(ExperimentCandidate.round_id, ExperimentTrial.status)):
        own = result[owners[round_id]]; own['total'] += count
        if status in own: own[status] += count
        elif status == 'cancel_requested': own['running'] += count
    return result


def analysis_page(db, topic_id, task_id, offset=0, limit=1000):
    task = s.get(db, AITask, task_id)
    if task.topic_id != topic_id: raise s.ResearchError('wrong_topic', 'Analysis belongs to another topic', 404)
    result = task.result or {}; refs = result.get('evidence_refs', [])
    reason = None
    try:
        if task.step_id:
            step = s.get(db, ResearchStep, task.step_id)
            if step.experiment_id:
                from src.services.research_read_service import ensure_experiments_visible
                ensure_experiments_visible(db, [read_experiment(db, step.experiment_id)])
        for uri in refs:
            s.validate_evidence(db, topic_id, [uri])
            # Topic evidence ownership and sealed backtest/experiment checks are authoritative.
            kind, identity = uri.split('/')[2:4]
            if kind == 'experiment':
                from src.services.research_read_service import ensure_experiments_visible
                ensure_experiments_visible(db, [read_experiment(db, UUID(identity))])
            elif kind == 'backtest':
                from src.models.tables import StrategyRun
                run = s.get(db, StrategyRun, UUID(identity)); s.guard_window(db, run.window_start, run.window_end)
            elif kind == 'strategy':
                from src.models.tables import Strategy
                s.get(db, Strategy, UUID(identity))
    except s.ResearchError as exc:
        reason = exc.code
    text = result.get('analysis', '') if not reason else ''
    is_final = db.scalar(select(ResearchConclusion.id).where(ResearchConclusion.topic_id == topic_id, ResearchConclusion.task_id == task.id)) is not None
    return dict(is_final=is_final, task_id=task.id, topic_id=topic_id, step_id=task.step_id, outcome=result.get('outcome'),
        created_at=task.completed_at or task.created_at, text=text[offset:offset + limit], total=len(text), offset=offset,
        next_offset=offset + limit if offset + limit < len(text) else None,
        evidence_refs=refs if not reason else [], unavailable_reason=reason)


def latest_analysis(db, topic_id, step_id=None):
    stmt = select(AITask).where(AITask.topic_id == topic_id, AITask.status == 'completed', AITask.task_type != 'plan', AITask.result['analysis'].as_string().is_not(None))
    if step_id is not None: stmt = stmt.where(AITask.step_id == step_id)
    task = db.scalar(stmt.order_by(AITask.completed_at.desc(), AITask.id.desc()).limit(1))
    return analysis_page(db, topic_id, task.id) if task else None


def experiment_workspace(db, experiment_id):
    from src.research import workspace
    from src.services.research_read_service import ensure_experiments_visible
    e = read_experiment(db, experiment_id)
    ensure_experiments_visible(db, [e])
    topic = s.get(db, ResearchTopic, e.research_topic_id)
    step = db.scalar(select(ResearchStep).where(ResearchStep.experiment_id == e.id))
    plan = s.get(db, ResearchPlan, step.plan_id) if step else None
    project = db.get(ResearchProject, topic.project_id) if topic.project_id else None
    summary = workspace.summaries(db, [topic])[topic.id]
    if plan:
        summary = {**summary, 'budget': plan_budget(db, plan)}
    next_steps = [] if not step else list(db.scalars(select(ResearchStep).where(ResearchStep.plan_id == step.plan_id, ResearchStep.sequence > step.sequence).order_by(ResearchStep.sequence)))
    return dict(id=str(e.id), name=e.spec.get('name', str(e.id)), status=e.status, topic_id=topic.id, topic_title=topic.title,
        project_id=topic.project_id, project_name=project.name if project else None, plan_id=step.plan_id if step else None,
        plan_revision=plan.revision if plan else None, is_current_plan=bool(step and topic.current_plan_id == step.plan_id),
        summary=summary, round_progress=round_progress(db, [e.id]).get(str(e.id)),
        analysis=latest_analysis(db, topic.id, step.id) if step else None,
        next_steps=[dict(id=x.id, type=x.step_type, status=x.status, experiment_id=str(x.experiment_id) if x.experiment_id else None) for x in next_steps],
        events=[dict(round=r.ordinal, status=r.status, at=r.finished_at or r.started_at) for r in db.scalars(select(ExperimentRound).where(ExperimentRound.experiment_id == e.id).order_by(ExperimentRound.ordinal.desc()).limit(10))],
        error_code=e.error_code, error_message=e.error_message, updated_at=e.updated_at)


def project_counts(db, project_ids):
    flags = activity_query().subquery()
    rows = db.execute(select(ResearchTopic.project_id, func.count(),
        func.sum(case((flags.c.needs_attention, 1), else_=0)), func.sum(case((flags.c.progressing, 1), else_=0)))
        .join(flags, flags.c.topic_id == ResearchTopic.id).where(ResearchTopic.project_id.in_(project_ids)).group_by(ResearchTopic.project_id))
    return {project_id: dict(topic_count=total, attention_count=attention, progressing_count=progressing)
        for project_id, total, attention, progressing in rows}


def plan_budget(db, plan):
    from datetime import UTC, datetime, timedelta
    counts = dict(db.execute(select(ExperimentTrial.status, func.count()).join(ResearchStep, ResearchStep.experiment_id == ExperimentTrial.experiment_id)
        .where(ResearchStep.plan_id == plan.id).group_by(ExperimentTrial.status)).all())
    holdout = db.scalar(select(ResearchStep).where(ResearchStep.plan_id == plan.id, ResearchStep.step_type == 'holdout'))
    reserve = plan.snapshot['holdout_reserved'] if not (holdout and holdout.experiment_id) else 0
    duration = (plan.spec.get('stop_policy') or {}).get('maxDurationSeconds')
    approved = plan.approved_at
    if approved and approved.tzinfo is None: approved = approved.replace(tzinfo=UTC)
    deadline = approved + timedelta(seconds=duration) if approved and duration else None
    total = plan.spec['search_policy']['maxTrials']; allocated = sum(counts.values())
    return dict(limit=total, allocated=allocated, completed=counts.get('completed',0), failed=counts.get('failed',0),
        cancelled=counts.get('cancelled',0), holdout_reserved=reserve, remaining=max(0,total-allocated-reserve),
        deadline=deadline.isoformat() if deadline else None, expired=bool(deadline and datetime.now(UTC)>=deadline), approved=bool(approved))
