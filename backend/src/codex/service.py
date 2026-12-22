"""Database transitions shared by local HTTP and the single Codex worker."""
from datetime import UTC, datetime, timedelta
from sqlalchemy import case, func, select
from src.models.tables import (CodexConversation, CodexConfiguration, CodexTurn, CodexEvent,
    CodexRuntime, CodexCommand, ResearchTopic, ResearchProject, ResearchPlan, AITask, ResearchStep)
from src.research import service as research
from src.codex.schemas import ConfigurationInput
from src.codex.scope import actor

ACTIVE = ("dispatching", "running", "uncertain")


def now():
    return datetime.now(UTC)


def event(db, topic_id, kind, payload, turn_id=None):
    db.add(CodexEvent(conversation_id=topic_id, turn_id=turn_id, kind=kind, payload=research.json_value(payload)))


def runtime(db):
    row = db.get(CodexRuntime, 1)
    checked = now()
    heartbeat = (row.updated_at if row.updated_at.tzinfo else row.updated_at.replace(tzinfo=UTC)) if row else None
    fresh = heartbeat is not None and heartbeat > checked - timedelta(seconds=30)
    return {**{key: value for key, value in (row.snapshot if row else {}).items()
        if key != "app_server_running"}, "available": fresh,
        "worker_state": "online" if fresh else "offline", "checked_at": checked.isoformat(),
        "heartbeat_at": heartbeat.isoformat() if heartbeat else None}


def validate_model(db, model, effort):
    state = runtime(db)
    if not state["available"]:
        raise research.ResearchError("codex_worker_unavailable", "Start the local Codex worker", 503)
    entry = next((m for m in state.get("models", []) if m["model"] == model), None)
    if not entry:
        raise research.ResearchError("model_unavailable", "Select an available model", 422)
    if effort not in [e["reasoningEffort"] for e in entry["supportedReasoningEfforts"]]:
        raise research.ResearchError("effort_unavailable", "Select a supported reasoning effort", 422)
    return entry


def owner(db, identity, kind='topic', lock=False):
    from src.research.projects import scope_lock
    if lock: scope_lock(db)
    return research.get(db, ResearchProject if kind == 'project' else ResearchTopic, identity, lock=lock)


def lock_conversation(db, topic_id):
    from src.research.projects import scope_lock
    scope_lock(db)
    conversation = research.get(db, CodexConversation, topic_id, lock=True)
    if conversation.knowledge_id:
        from src.knowledge.models import KnowledgeWorkspace
        research.get(db, KnowledgeWorkspace, topic_id, lock=True)
    else:
        owner(db, topic_id, 'project' if conversation.project_id else 'topic', lock=True)
    db.refresh(conversation)
    return conversation


def counts(db, topic_id, plan_id):
    automatic = db.scalar(select(func.count()).select_from(CodexTurn).where(
        CodexTurn.conversation_id == topic_id, CodexTurn.kind == "analysis", CodexTurn.plan_id == plan_id,
        CodexTurn.started_at.is_not(None))) or 0
    manual = db.scalar(select(func.count()).select_from(CodexTurn).where(
        CodexTurn.conversation_id == topic_id, CodexTurn.kind == "chat", CodexTurn.started_at.is_not(None))) or 0
    return automatic, manual


def _token_total(usage):
    total = usage.get('total') if isinstance(usage, dict) else None
    value = total.get('totalTokens') if isinstance(total, dict) else None
    return value if type(value) is int and 0 <= value <= 9007199254740991 else None


def _usage_bucket(usages):
    values = [_token_total(usage) for usage in usages]
    return {'turns': len(values), 'total_tokens': sum(value for value in values if value is not None),
        'unknown_turns': sum(value is None for value in values)}


def token_usage(db, conversation_id, limit=None, scope=None):
    if scope is None:
        from src.models.tables import ResearchTaskDraft
        from src.research.task_chat import turn_scope
        draft = db.scalar(select(ResearchTaskDraft).where(ResearchTaskDraft.topic_id == conversation_id))
        scope = turn_scope(draft) if draft else CodexTurn.conversation_id == conversation_id
    rows = list(db.execute(select(CodexTurn.kind, CodexTurn.usage).where(scope, CodexTurn.started_at.is_not(None))))
    automatic = _usage_bucket(row.usage for row in rows if row.kind == 'analysis')
    manual = _usage_bucket(row.usage for row in rows if row.kind == 'chat')
    known = limit is not None and automatic['unknown_turns'] == 0
    return {'automatic': automatic, 'manual': manual, 'total': _usage_bucket(row.usage for row in rows),
        'max_auto_tokens': limit,
        'remaining_tokens': max(limit - automatic['total_tokens'], 0) if known else None,
        'overrun_tokens': max(automatic['total_tokens'] - limit, 0) if known else None}


def auto_token_budget_reason(db, conversation_id, config):
    if config.max_auto_tokens is None:
        return None
    # A running call may finish. Admission uses completed attempts, including failed retries.
    bucket = _usage_bucket(db.scalars(select(CodexTurn.usage).where(
        CodexTurn.conversation_id == conversation_id, CodexTurn.kind == 'analysis',
        CodexTurn.started_at.is_not(None), CodexTurn.status.not_in(['dispatching', 'running']))))
    if bucket['unknown_turns']:
        return 'ai_token_usage_unknown'
    if bucket['total_tokens'] >= config.max_auto_tokens:
        return 'ai_token_budget_exhausted'
    return None


def _pause_completed_budget(db, turn):
    if turn.kind != 'analysis' or turn.status != 'completed':
        return
    conversation = lock_conversation(db, turn.conversation_id)
    config = db.get(CodexConfiguration, conversation.approved_config_id) if conversation.approved_config_id else None
    if config is None:
        return
    reason = auto_token_budget_reason(db, turn.conversation_id, config)
    if reason:
        conversation.paused = True
        conversation.block_reason = reason


def record_usage(db, turn, usage):
    previous, current = _token_total(turn.usage), _token_total(usage)
    if previous is not None and current is not None and current < previous:
        return
    turn.usage = usage
    db.flush()
    _pause_completed_budget(db, turn)


def state(db, topic_id, kind="topic"):
    topic = owner(db, topic_id, kind)
    conversation = db.get(CodexConversation, topic_id)
    plan = db.get(ResearchPlan, topic.current_plan_id) if isinstance(topic, ResearchTopic) and topic.current_plan_id else None
    default_turns = (plan.spec.get("search_policy", {}).get("maxRounds", 3) if plan else 3) + 2
    automatic, manual = counts(db, topic_id, conversation.approved_plan_id if conversation else None)
    current = db.execute(select(CodexTurn.id, CodexTurn.status, CodexTurn.error_code, CodexTurn.created_at)
        .where(CodexTurn.conversation_id == topic_id)
        .order_by(case((CodexTurn.status.in_(ACTIVE), 0), (CodexTurn.status == 'queued', 1), else_=2),
            CodexTurn.created_at.desc(), CodexTurn.id.desc()).limit(1)).first()
    current_value = None
    if current:
        created = current.created_at if current.created_at.tzinfo else current.created_at.replace(tzinfo=UTC)
        current_value = {**dict(current._mapping), 'created_at': created.isoformat()}
    config_id = (conversation.approved_config_id or conversation.config_id) if conversation else None
    budget_config = db.get(CodexConfiguration, config_id) if config_id else None
    return {"current_turn": current_value,
        "connected": bool(conversation), "driver": conversation.driver if conversation else None,
        "paused": conversation.paused if conversation else True,
        "block_reason": conversation.block_reason if conversation else None,
        "config": research.row(db.get(CodexConfiguration, conversation.config_id)) if conversation and conversation.config_id else None,
        "approved_config": research.row(db.get(CodexConfiguration, conversation.approved_config_id)) if conversation and conversation.approved_config_id else None,
        "approved_plan_id": conversation.approved_plan_id if conversation else None,
        "auto_turns_used": automatic, "manual_turns_used": manual, "default_max_auto_turns": default_turns,
        "token_usage": token_usage(db, topic_id, budget_config.max_auto_tokens if budget_config else None)}


def configure(db, topic_id, payload: ConfigurationInput, key, kind="topic"):
    def action():
        topic = owner(db, topic_id, kind, lock=True)
        if kind == "project":
            from src.research.projects import require_active
            require_active(db, topic_id)
        validate_model(db, payload.model, payload.effort)
        conversation = db.get(CodexConversation, topic_id)
        if not conversation:
            conversation = CodexConversation(id=topic_id, **{f"{kind}_id": topic_id})
            db.add(conversation); db.flush()
            for task in db.scalars(select(AITask).where(AITask.topic_id == topic_id, AITask.status.in_(["waiting_external", "blocked"]))):
                task.executor_type = "platform_codex"; task.version += 1
        if conversation.driver != "platform_codex":
            raise research.ResearchError("external_owned", "Switch research ownership to platform first")
        revision = (db.scalar(select(func.max(CodexConfiguration.revision)).where(CodexConfiguration.conversation_id == topic_id)) or 0) + 1
        config = CodexConfiguration(conversation_id=topic_id, revision=revision, **payload.model_dump())
        db.add(config); db.flush(); conversation.config_id = config.id
        if conversation.approved_config_id:
            conversation.paused = True; conversation.block_reason = "configuration_confirmation_required"
        event(db, topic_id, "configuration", {"config_id": config.id, "revision": revision})
        return research.row(config)
    return research.mutation(db, f"codex_configuration:{topic_id}", key, payload.model_dump(), action)


def enqueue_message(db, topic_id, payload, key, owner_hash=None):
    def action():
        conversation = lock_conversation(db, topic_id)
        if conversation.project_id:
            from src.research.projects import require_active
            require_active(db, conversation.project_id)
        draft_id = str(payload.task_draft_id) if payload.task_draft_id else None
        draft = None
        if draft_id:
            if not conversation.project_id:
                raise research.ResearchError('wrong_task_draft', 'Task drafts belong to project discussions', 422)
            from src.research import task_drafts
            draft = task_drafts.get(db, conversation.project_id, draft_id)
            if draft.topic_id:
                raise research.ResearchError('task_already_promoted', 'Continue the existing research workspace')
            require_active(db, task_drafts.current_project(db, draft))
            task_drafts.validate_source(db, draft)
        if conversation.driver != "platform_codex":
            raise research.ResearchError("external_owned", "Switch to platform Codex before sending")
        if (draft.config_id if draft else conversation.config_id) != payload.config_id:
            raise research.ResearchError("configuration_changed", "Review the latest model configuration")
        topic = db.get(ResearchTopic, conversation.topic_id) if conversation.topic_id else None
        if topic and topic.status in {'completed', 'cancelled'}:
            raise research.ResearchError('research_closed', 'Start a linked follow-up research for new questions')
        config = research.get(db, CodexConfiguration, payload.config_id)
        validate_model(db, config.model, config.effort)
        queued = db.scalar(select(func.count()).select_from(CodexTurn).where(CodexTurn.conversation_id == topic_id, CodexTurn.status == "queued"))
        if queued >= 20:
            raise research.ResearchError("queue_full", "Wait for pending messages", 429)
        turn = CodexTurn(conversation_id=topic_id, config_id=config.id, generation=conversation.generation,
            user_text=payload.text.strip(), kind="chat", context_manifest={"task_draft_id": draft_id} if draft_id else {})
        from src.research import context_service as context
        if payload.context_references is not None:
            if not draft_id and not conversation.topic_id:
                raise research.ResearchError('research_context_required', 'Select a research before attaching materials', 422)
            context.set_references(db, 'draft' if draft_id else 'topic', draft_id or conversation.topic_id,
                payload.context_references, payload.context_revision, owner_hash=owner_hash)
        db.add(turn); db.flush()
        context.freeze_turn(db, turn)
        if any(ref.get('pages') for ref in context.references_for_turn(turn)):
            entry = validate_model(db, config.model, config.effort)
            if entry.get('inputModalities') is not None and 'image' not in entry['inputModalities']:
                raise research.ResearchError('model_image_unsupported', 'The selected model does not accept images; change the model or selected pages', 422)
        event(db, topic_id, "queued", {"id": turn.id}, turn.id)
        return {"id": turn.id, "status": turn.status}
    return research.mutation(db, f"codex_message:{topic_id}", key, payload.model_dump(), action)


def approve(db, topic_id, plan_id, config_id, key):
    research.get(db, ResearchTopic, topic_id)
    def action():
        conversation = lock_conversation(db, topic_id)
        if conversation.driver != "platform_codex" or conversation.config_id != config_id:
            raise research.ResearchError("configuration_changed", "Review the current platform configuration")
        config = research.get(db, CodexConfiguration, config_id)
        validate_model(db, config.model, config.effort)
        result = research.approve_plan(db, topic_id, plan_id, f"codex:{key}")
        plan = research.get(db, ResearchPlan, plan_id)
        plan.snapshot = {**plan.snapshot, 'analysis_budget': {
            field: getattr(config, field) for field in ('max_auto_turns', 'max_auto_tokens', 'timeout_seconds')}}
        conversation.approved_config_id = config_id; conversation.approved_plan_id = plan_id
        conversation.paused = False; conversation.block_reason = None
        event(db, topic_id, "approved", {"plan_id": plan_id, "config_id": config_id})
        return result
    return research.mutation(db, f"codex_approve:{topic_id}", key, {"plan_id": plan_id, "config_id": config_id}, action)


def control(db, topic_id, payload, key):
    def action():
        conversation = lock_conversation(db, topic_id)
        action = payload.action
        if conversation.project_id and action != 'stop':
            raise research.ResearchError('tool_disabled', 'Project chat only supports stopping replies', 403)
        active = list(db.scalars(select(CodexTurn).where(CodexTurn.conversation_id == topic_id, CodexTurn.status.in_(ACTIVE))))
        if action == "pause":
            conversation.paused = True
        elif action == "stop":
            for queued in db.scalars(select(CodexTurn).where(CodexTurn.conversation_id == topic_id, CodexTurn.status == 'queued')):
                queued.status = 'cancelled'
            for turn in active:
                turn.interrupt_requested = True
            conversation.paused = True
        elif action == "resume":
            if conversation.driver != "platform_codex" or payload.config_id != conversation.config_id:
                raise research.ResearchError("configuration_changed", "Confirm the current configuration")
            if any(turn.status == "uncertain" for turn in active):
                raise research.ResearchError("execution_uncertain", "Resolve the recorded turn before resuming; automatic resubmission is disabled")
            config = research.get(db, CodexConfiguration, payload.config_id)
            validate_model(db, config.model, config.effort)
            previous = db.get(CodexConfiguration, conversation.approved_config_id) if conversation.approved_config_id else None
            if previous and any(getattr(config, field) != getattr(previous, field)
                    for field in ('max_auto_turns', 'max_auto_tokens', 'timeout_seconds')):
                raise research.ResearchError("budget_reapproval_required", "AI budget changes require a new research plan approval")
            conversation.approved_config_id = config.id if previous else None
            reason = auto_token_budget_reason(db, topic_id, config)
            if reason:
                raise research.ResearchError(reason, 'Review the cumulative automatic analysis token budget')
            conversation.paused = False; conversation.block_reason = None
        else:
            driver = "external_codex" if action == "external" else "platform_codex"
            if conversation.driver != driver:
                conversation.driver = driver; conversation.generation += 1; conversation.paused = True
                for turn in db.scalars(select(CodexTurn).where(CodexTurn.conversation_id == topic_id, CodexTurn.status.in_(["queued", *ACTIVE]))):
                    if turn.status == "queued": turn.status = "cancelled"
                    else: turn.interrupt_requested = True
                for task in db.scalars(select(AITask).where(AITask.topic_id == topic_id, AITask.status.in_(["waiting_external", "blocked"]))):
                    task.executor_type = driver; task.version += 1
        event(db, topic_id, "control", payload.model_dump())
        return {"id": topic_id, "status": "paused" if conversation.paused else "ready"}
    return research.mutation(db, f"codex_control:{topic_id}", key, payload.model_dump(), action)


def history(db, topic_id, limit=20, offset=0, kind="topic", task_draft_id=None):
    owner(db, topic_id, kind)
    query = select(CodexTurn).where(CodexTurn.conversation_id == topic_id)
    if task_draft_id:
        if kind != 'project':
            raise research.ResearchError('wrong_task_draft', 'Task drafts belong to project discussions', 422)
        from src.research.task_drafts import get
        get(db, topic_id, task_draft_id)
        query = query.where(CodexTurn.context_manifest['task_draft_id'].as_string() == task_draft_id)
    return history_query(db, query, limit, offset)


def history_query(db, query, limit=20, offset=0):
    rows = list(db.scalars(query.order_by(CodexTurn.created_at.desc(), CodexTurn.id).limit(limit).offset(offset)))
    from src.research.projects import turn_visibility
    from src.research.history import visible_kind
    items = []
    for turn in reversed(rows):
        item = {key: value for key, value in research.row(turn).items() if key != 'context_manifest'}
        item['kind'] = visible_kind(db, turn)
        if item['kind'] == 'handoff':
            item['user_text'] = ''
        item["task_draft_id"] = turn.context_manifest.get("task_draft_id")
        from src.research import context_service as context
        item['context_references'] = context.references_for_turn(turn)
        item['artifacts'] = context.turn_artifacts(db, turn)
        reason = turn_visibility(db, turn)
        if reason:
            item['assistant_text'] = ''; item['error_code'] = reason
            item['context_references'] = []; item['artifacts'] = []
        items.append(item)
    return {"items": items, "total": db.scalar(select(func.count()).select_from(query.subquery())), "limit": limit, "offset": offset}


def queue_analyses(db):
    from src.research.projects import scope_lock
    if not scope_lock(db, wait=False):
        return
    from src.knowledge.extraction import queue as queue_knowledge
    queue_knowledge(db)
    for conversation in db.scalars(select(CodexConversation).where(CodexConversation.topic_id.is_not(None), CodexConversation.driver == "platform_codex", CodexConversation.paused.is_(False))
            .with_for_update(skip_locked=True)):
        topic = db.scalar(select(ResearchTopic).where(ResearchTopic.id == conversation.id)
            .with_for_update(skip_locked=True).execution_options(populate_existing=True))
        if topic is None:
            continue
        db.refresh(conversation)
        if conversation.paused or conversation.driver != "platform_codex": continue
        if not conversation.approved_config_id or topic.current_plan_id != conversation.approved_plan_id or topic.status != "waiting_ai":
            continue
        config = research.get(db, CodexConfiguration, conversation.approved_config_id)
        task = db.scalar(select(AITask).where(AITask.topic_id == topic.id, AITask.status == "waiting_external", AITask.task_type.in_(["analyze", "final_review"])).order_by(AITask.created_at.desc()))
        if not task or (task.result or {}).get("outcome") == "engineering":
            continue
        if db.scalar(select(CodexTurn.id).where(CodexTurn.ai_task_id == task.id, CodexTurn.task_version == task.version)):
            continue
        used, _ = counts(db, topic.id, conversation.approved_plan_id)
        if used >= config.max_auto_turns:
            conversation.paused = True; conversation.block_reason = "ai_budget_exhausted"; continue
        reason = auto_token_budget_reason(db, topic.id, config)
        if reason:
            conversation.paused = True; conversation.block_reason = reason; continue
        task.executor_type = "platform_codex"
        turn = CodexTurn(conversation_id=topic.id, config_id=config.id, generation=conversation.generation,
            plan_id=topic.current_plan_id, ai_task_id=task.id, task_version=task.version, kind="analysis",
            user_text="Analyze the completed research round. Read the assigned task context and submit one structured result with Quant evidence references. Respect frozen scope and budget.")
        from src.research import context_service as context
        turn.context_manifest = {'research_context': context.approved_context(db, topic.current_plan_id)}
        db.add(turn); db.flush(); event(db, topic.id, "queued", {"id": turn.id}, turn.id)


def claim(db):
    # ponytail: one global owner; use per-account queues only if local throughput requires it.
    from src.research.projects import scope_lock
    if not scope_lock(db, wait=False):
        return None
    if db.scalar(select(CodexTurn.id).where(CodexTurn.status.in_(ACTIVE)).limit(1)):
        return None
    for turn in db.scalars(select(CodexTurn).where(CodexTurn.status == "queued").order_by(CodexTurn.created_at, CodexTurn.id).limit(50)):
        conversation = db.scalar(select(CodexConversation).where(CodexConversation.id == turn.conversation_id)
            .with_for_update(skip_locked=True).execution_options(populate_existing=True))
        if conversation is None:
            continue
        from src.knowledge.models import KnowledgeWorkspace
        model = KnowledgeWorkspace if conversation.knowledge_id else ResearchProject if conversation.project_id else ResearchTopic
        if db.scalar(select(model).where(model.id == conversation.id)
                .with_for_update(skip_locked=True).execution_options(populate_existing=True)) is None:
            continue
        db.refresh(turn)
        if turn.status != "queued": continue
        if turn.context_manifest.get('knowledge_job_id'):
            from src.knowledge.extraction import claim_turn
            try:
                if claim_turn(db, turn, conversation): return turn
            except research.ResearchError as exc:
                turn.status = 'failed'; turn.error_code = exc.code
                conversation.paused = True; conversation.block_reason = exc.code
                from src.knowledge.extraction import finish as finish_knowledge
                finish_knowledge(db, turn)
            continue
        from src.models.tables import ResearchTaskDraft
        intake = db.scalar(select(ResearchTaskDraft).where(ResearchTaskDraft.topic_id == conversation.topic_id)) if conversation.topic_id else None
        first = db.get(CodexTurn, intake.initial_turn_id) if intake else None
        if first and first.id != turn.id and not first.started_at:
            continue
        prerequisite = turn.context_manifest.get('handoff_source_turn_id')
        if prerequisite and not turn.context_manifest.get('retry_of_turn_id'):
            origin = research.get(db, CodexTurn, prerequisite)
            if origin.status != 'completed':
                continue
        topic = db.get(ResearchTopic, conversation.topic_id) if conversation.topic_id else None
        project = db.get(ResearchProject, conversation.project_id) if conversation.project_id else None
        if turn.generation != conversation.generation or conversation.driver != "platform_codex" or (topic and topic.status == "cancelled") or (project and project.archived_at):
            turn.status = "cancelled"; continue
        if turn.kind == "analysis" and conversation.paused:
            continue
        if turn.kind == "analysis" and conversation.approved_config_id != turn.config_id:
            # Unstarted automatic work follows the explicitly re-confirmed configuration.
            turn.config_id = conversation.approved_config_id
        config = research.get(db, CodexConfiguration, turn.config_id)
        try:
            from src.research.context_service import turn_visibility
            context_reason = turn_visibility(db, turn)
            if context_reason:
                raise research.ResearchError(context_reason, 'Review unavailable research reference materials')
            validate_model(db, config.model, config.effort)
            if turn.kind == "analysis":
                if counts(db, turn.conversation_id, turn.plan_id)[0] >= config.max_auto_turns:
                    raise research.ResearchError("ai_budget_exhausted", "Automatic AI budget exhausted")
                reason = auto_token_budget_reason(db, turn.conversation_id, config)
                if reason:
                    raise research.ResearchError(reason, 'Review the cumulative automatic analysis token budget')
                task = research.get(db, AITask, turn.ai_task_id)
                if task.version != turn.task_version or task.status != "waiting_external" or turn.plan_id != topic.current_plan_id:
                    turn.status = "cancelled"; continue
        except research.ResearchError as exc:
            turn.status = "failed"; turn.error_code = exc.code
            conversation.paused = True; conversation.block_reason = exc.code; continue
        from src.research.projects import background, fingerprint, require_active
        from src.services.research_read_service import sealed_windows
        project_id = conversation.project_id or (topic.project_id if topic else None)
        draft_id = turn.context_manifest.get('task_draft_id')
        manifest = {key: value for key, value in turn.context_manifest.items() if key in {'handoff_source_turn_id', 'retry_of_turn_id', 'research_context', 'knowledge_refs'}}
        if turn.plan_id:
            bound_plan = db.get(ResearchPlan, turn.plan_id)
            if bound_plan and bound_plan.approved_at:
                manifest['knowledge_refs'] = bound_plan.snapshot.get('knowledge_refs', [])
        if draft_id:
            from src.research import task_drafts
            try:
                draft = task_drafts.get(db, project_id, draft_id)
                if draft.topic_id:
                    turn.status = 'cancelled'; continue
                project_id = task_drafts.current_project(db, draft)
                require_active(db, project_id)
                task_drafts.validate_source(db, draft)
            except research.ResearchError as exc:
                turn.status = 'failed'; turn.error_code = exc.code; continue
            manifest['task_draft_id'] = draft_id
            manifest['task_subjects'] = draft.subjects
        manifest.update(project=background(db, project_id), sources={})
        fingerprint_value = research.canonical_hash(research.json_value([
            fingerprint(db, project_id), draft_id, manifest.get('task_subjects'), manifest.get('research_context')])) if conversation.project_id else research.canonical_hash(research.json_value([manifest['project'], sealed_windows(db), manifest.get('research_context')]))
        if conversation.context_fingerprint != fingerprint_value:
            conversation.thread_id = None
            conversation.context_fingerprint = fingerprint_value
        if topic and topic.research_kind == 'diagnosis' and turn.kind == 'chat':
            task = db.scalar(select(AITask).where(AITask.topic_id == topic.id, AITask.task_type == 'diagnose', AITask.status.in_(['waiting_external', 'blocked'])))
            if task:
                if db.scalar(select(CodexTurn.id).where(CodexTurn.ai_task_id == task.id, CodexTurn.task_version == task.version)):
                    task.version += 1
                task.status = 'waiting_external'; task.executor_type = 'platform_codex'
                turn.ai_task_id = task.id; turn.task_version = task.version
        turn.context_manifest = manifest
        from src.knowledge.service import prefetch
        prefetch(db, turn)
        turn.status = "dispatching"; turn.started_at = now(); turn.lease_until = now() + timedelta(seconds=120)
        return turn
    return None


def finish(db, turn_id, status, error_code=None):
    turn = research.get(db, CodexTurn, turn_id)
    conversation = lock_conversation(db, turn.conversation_id)
    turn.status = status; turn.error_code = error_code; turn.completed_at = now(); turn.lease_until = None
    if status in ("failed", "uncertain", "interrupted"):
        conversation.paused = True; conversation.block_reason = error_code or status
    db.flush()
    _pause_completed_budget(db, turn)
    from src.knowledge.extraction import finish as finish_knowledge
    finish_knowledge(db, turn)
    event(db, turn.conversation_id, "finished", {"status": status, "error_code": error_code}, turn.id)


def enqueue_command(db, action, key):
    def create():
        if not runtime(db)["available"]:
            raise research.ResearchError("codex_worker_unavailable", "Start the local Codex worker", 503)
        pending = db.scalar(select(CodexCommand).where(CodexCommand.status.in_(["queued", "running"])))
        if pending:
            return {"id": pending.id, "status": pending.status}
        command = CodexCommand(method=action); db.add(command); db.flush()
        return {"id": command.id, "status": command.status}
    return research.mutation(db, "codex_command", key, {"action": action}, create)
