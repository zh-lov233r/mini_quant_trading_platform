"""One read-only next-step projection from the existing research lifecycle."""
from sqlalchemy import select
from src.models.tables import ExperimentCandidate, ExperimentTrial, ResearchExperiment, ResearchStep
from src.research.engineering_models import EngineeringRun, ResearchOutcome


def facts(db, topics, plans):
    """Batch the small identities needed by both project rows and topic workspaces."""
    ids = [topic.id for topic in topics]
    result = {identity: {'engineering': None, 'candidates': [], 'candidate_count': 0, 'outcomes': {'total': 0, 'pending_integration': 0, 'integrated': 0}} for identity in ids}
    for run in db.execute(select(EngineeringRun.id, EngineeringRun.topic_id, EngineeringRun.status,
            EngineeringRun.revision, EngineeringRun.created_at, EngineeringRun.result['artifact_id'].as_string().label('artifact_id'),
            EngineeringRun.error_message).where(EngineeringRun.topic_id.in_(ids)).order_by(EngineeringRun.revision.desc())):
        own = next(topic for topic in topics if topic.id == run.topic_id)
        plan = plans.get(own.current_plan_id)
        if (plan and plan.created_at > run.created_at
            and plan.snapshot.get('approval_origin', {}).get('engineering_run_id') != run.id
            and (not plan.snapshot.get('runtime_artifact_id') or plan.snapshot['runtime_artifact_id'] != run.artifact_id)):
            continue
        if result[run.topic_id]['engineering'] is None:
            result[run.topic_id]['engineering'] = {'id': run.id, 'status': run.status, 'revision': run.revision,
                'error_message': run.error_message[:500] if run.error_message else None}
    outcomes = {}
    for outcome in db.scalars(select(ResearchOutcome).where(ResearchOutcome.topic_id.in_(ids))):
        counts = result[outcome.topic_id]['outcomes']
        counts['total'] += 1
        if outcome.status in {'pending_integration', 'integrated'}:
            counts[outcome.status] += 1
        outcomes[outcome.candidate_id] = outcome.status
    current = {topic.current_plan_id: topic.id for topic in topics if topic.current_plan_id and topic.status == 'completed'
        and topic.research_kind in {'new_strategy', 'improve_strategy'}}
    if not current:
        return result
    steps = list(db.scalars(select(ResearchStep).where(ResearchStep.plan_id.in_(current))))
    experiment_topics = {step.experiment_id: current[step.plan_id] for step in steps if step.experiment_id}
    from src.services.research_read_service import sealed_windows, sealed_experiment_ids
    experiments = db.execute(select(ResearchExperiment.id, ResearchExperiment.spec).where(ResearchExperiment.id.in_(experiment_topics))).all()
    hidden = sealed_experiment_ids(db, experiments, sealed_windows(db))
    experiment_topics = {identity: topic_id for identity, topic_id in experiment_topics.items() if identity not in hidden}
    holdouts = {current[step.plan_id]: step for step in steps if step.step_type == 'holdout'}
    completed = select(ExperimentTrial.id).where(ExperimentTrial.candidate_id == ExperimentCandidate.id,
        ExperimentTrial.status == 'completed', ExperimentTrial.sample_kind == 'out_of_sample',
        ExperimentTrial.cost_scenario == 'base').exists()
    for candidate in db.execute(select(ExperimentCandidate.id, ExperimentCandidate.experiment_id, ExperimentCandidate.params_hash,
            ExperimentCandidate.promoted_strategy_id, ExperimentCandidate.aggregate_metrics['verification'].label('verification')).where(ExperimentCandidate.experiment_id.in_(experiment_topics),
            ExperimentCandidate.is_baseline.is_(False), completed).order_by(ExperimentCandidate.created_at, ExperimentCandidate.id)):
        topic_id = experiment_topics[candidate.experiment_id]
        holdout = holdouts.get(topic_id)
        if holdout and (holdout.status != 'completed' or holdout.output_manifest.get('champion_hash') != candidate.params_hash):
            continue
        verification = candidate.verification or {}
        status = {'completed': 'verified', 'cancelled': 'failed'}.get(verification.get('status'), verification.get('status', 'not_verified'))
        if candidate.promoted_strategy_id:
            status = 'adopted'
        elif outcomes.get(str(candidate.id)) == 'pending_integration':
            status = 'adopted_pending_integration'
        result[topic_id]['candidates'].append({'id': str(candidate.id), 'experiment_id': str(candidate.experiment_id), 'status': status})
    priority = {'queued': 0, 'running': 0, 'verified': 1, 'failed': 2, 'not_verified': 3, 'adopted': 4, 'adopted_pending_integration': 4}
    for own in result.values():
        own['candidate_count'] = len(own['candidates'])
        own['candidates'] = sorted(own['candidates'], key=lambda item: (priority[item['status']], item['id']))[:20]
    return result


def project(*, status, phase, approved, ai_state, engineering, candidates, candidate_count, outcomes):
    """Pauses and failures annotate a stage; they never become a separate stage."""
    engineering_status = engineering['status'] if engineering else None
    stage, notice, action, target = 'planning', 'needs_input', 'copy_planning', 'discussion'
    if status == 'cancelled':
        stage, notice, action, target = 'conclusion', 'cancelled', 'view_conclusion', 'conclusion'
    elif status == 'completed':
        stage, notice, action, target = 'conclusion', 'concluded', 'view_conclusion', 'conclusion'
        states = {candidate['status'] for candidate in candidates}
        if states & {'queued', 'running'}:
            stage, notice, action = 'adoption', 'verifying', 'review_candidates'
        elif outcomes['total']:
            stage, notice, action = 'adoption', 'pending_integration' if outcomes['pending_integration'] else 'adopted', 'view_outcomes'
        elif states & {'queued', 'running', 'verified', 'failed'}:
            stage, notice, action = 'adoption', 'verifying' if states & {'queued', 'running'} else 'ready_to_adopt' if 'verified' in states else 'verification_failed', 'review_candidates'
        elif candidates:
            notice, action = 'review_candidates', 'review_candidates'
    elif engineering_status == 'draft':
        stage, notice, action, target = 'approval', 'awaiting_approval', 'review_engineering', 'engineering'
    elif engineering_status in {'queued', 'developing', 'validating', 'ready'}:
        stage, notice, action, target = 'execution', 'executing', 'view_progress', 'engineering'
    elif phase == 'approval':
        stage, notice, action, target = 'approval', 'awaiting_approval', 'review_plan', 'plan'
    elif phase == 'revision':
        notice, action = 'revision', 'request_revision'
    elif engineering_status in {'failed', 'uncertain', 'cancelled'}:
        stage, notice, action, target = 'execution', ('uncertain' if engineering_status == 'uncertain' else 'failed'), 'resolve_blocker', 'engineering'
    elif phase in {'experiment', 'analysis'} or (phase == 'blocked' and approved) or engineering_status in {'researching', 'awaiting_adoption'}:
        stage, notice, action, target = 'execution', 'analyzing' if phase == 'analysis' else 'executing', 'view_progress', 'progress'
        if phase == 'blocked':
            notice, action, target = 'failed', 'resolve_blocker', 'discussion'
    elif phase == 'engineering':
        stage, notice, action, target = 'planning', 'engineering_required', 'review_engineering', 'engineering'
    if status not in {'completed', 'cancelled'} and engineering_status not in {'draft', 'queued', 'developing', 'validating', 'ready', 'failed', 'uncertain', 'cancelled'}:
        if ai_state == 'paused':
            notice, action, target = 'paused', 'resume_ai', 'discussion'
        elif ai_state == 'uncertain':
            notice, action, target = 'uncertain', 'reconcile_ai', 'discussion'
        elif ai_state == 'worker_unavailable':
            notice, action, target = 'service_offline', 'resolve_blocker', 'discussion'
        elif ai_state in {'unconfigured', 'waiting_external', 'blocked'}:
            notice, action, target = ('needs_configuration' if ai_state == 'unconfigured' else 'failed' if ai_state == 'blocked' else 'needs_input'), 'resolve_blocker', 'discussion'
        elif stage == 'planning' and ai_state in {'queued', 'dispatching', 'running', 'pending'}:
            notice = 'ai_working'
    return dict(stage=stage, notice=notice, primary_action=action, primary_target=target,
        engineering=engineering, candidates=candidates, candidate_count=candidate_count, outcomes=outcomes)
