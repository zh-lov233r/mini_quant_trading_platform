"""One browser conversation across project intake and topic-owned execution."""
import asyncio
import json
from datetime import UTC
from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import case, func, or_, select, and_
from src.core.db import SessionLocal
from src.models.tables import CodexConversation, CodexConfiguration, CodexTurn, CodexEvent, AITask, ResearchTopic
from src.codex import service as chat
from src.codex.schemas import ConfigurationInput, ControlInput, MessageInput
from src.research import projects, service as r, task_drafts as drafts


def owner(draft):
    return (draft.topic_id, 'topic') if draft.topic_id else (draft.project_id, 'project')


def require_active_project(db, draft):
    projects.require_active(db, drafts.current_project(db, draft))


def turn_scope(draft):
    intake = and_(CodexTurn.conversation_id == draft.project_id, CodexTurn.context_manifest['task_draft_id'].as_string() == draft.id)
    return or_(intake, CodexTurn.conversation_id == draft.topic_id) if draft.topic_id else intake


def state(db, project_id, draft_id):
    draft = drafts.get(db, project_id, draft_id)
    identity, kind = owner(draft)
    value = chat.state(db, identity, kind)
    if kind == 'project': value['config'] = r.row(r.get(db, CodexConfiguration, draft.config_id))
    value['token_usage'] = chat.token_usage(db, identity,
        value['config']['max_auto_tokens'] if kind == 'project' else value['token_usage']['max_auto_tokens'], turn_scope(draft))
    query = select(CodexTurn).where(turn_scope(draft))
    current = db.scalar(query.order_by(case((CodexTurn.status.in_(chat.ACTIVE), 0), (CodexTurn.status == 'queued', 1), else_=2),
        CodexTurn.created_at.desc(), CodexTurn.id.desc()).limit(1))
    value['current_turn'] = {'id': current.id, 'status': current.status, 'error_code': current.error_code,
        'created_at': (current.created_at if current.created_at.tzinfo else current.created_at.replace(tzinfo=UTC)).isoformat()} if current else None
    value['manual_turns_used'] = db.scalar(select(func.count()).select_from(query.where(CodexTurn.kind == 'chat', CodexTurn.started_at.is_not(None)).subquery()))
    if kind == 'project': value['block_reason'] = current.error_code if current and current.status in {'failed', 'uncertain', 'interrupted'} else None
    return {'draft': drafts.detail(db, project_id, draft_id), 'conversation_id': identity, 'conversation_kind': kind, 'chat': value}


def history(db, project_id, draft_id, limit=20, offset=0):
    draft = drafts.get(db, project_id, draft_id)
    return chat.history_query(db, select(CodexTurn).where(turn_scope(draft)), limit, offset)


def configuration(db, project_id, draft_id, payload, key):
    projects.human_only(); projects.scope_lock(db)
    draft = drafts.get(db, project_id, draft_id)
    identity, kind = owner(draft)
    def action():
        if kind == 'project' and draft.assigned_project_id:
            require_active_project(db, draft)
        result = chat.configure(db, identity, payload, f'draft-config:{draft.id}:{r.canonical_hash(key)[:32]}', kind)
        if kind == 'project': draft.config_id = result['id']
        chat.event(db, project_id, 'research_configuration', {'draft_id': draft.id, 'config_id': result['id']})
        return result
    return r.mutation(db, f'research_configuration:{draft.id}', key, payload.model_dump(mode='json'), action)


def selected_config(db, draft, requested_id):
    identity, _ = owner(draft)
    conversation = r.get(db, CodexConversation, identity)
    current = r.get(db, CodexConfiguration, draft.config_id if not draft.topic_id else conversation.config_id)
    requested = r.get(db, CodexConfiguration, requested_id)
    if requested.conversation_id not in {draft.project_id, draft.topic_id}:
        raise r.ResearchError('configuration_changed', 'This configuration belongs to another research')
    if requested.id != current.id:
        # A request in flight during promotion can use the exactly copied intake configuration.
        initial = db.get(CodexTurn, draft.promoted_by_turn_id) if draft.promoted_by_turn_id else None
        if not initial or requested.id != initial.config_id or any(getattr(requested, key) != getattr(current, key) for key in ConfigurationInput.model_fields):
            raise r.ResearchError('configuration_changed', 'Review the latest research model configuration')
    return current


def message(db, project_id, draft_id, payload, key, owner_hash=None):
    projects.human_only(); projects.scope_lock(db)
    def action():
        draft = drafts.get(db, project_id, draft_id, lock=True)
        require_active_project(db, draft)
        drafts.validate_source(db, draft)
        config = selected_config(db, draft, payload.config_id)
        identity, kind = owner(draft)
        return chat.enqueue_message(db, identity, MessageInput(text=payload.text, config_id=config.id,
            context_references=payload.context_references, context_revision=payload.context_revision,
            task_draft_id=draft.id if kind == 'project' else None), f'research:{draft.id}:{r.canonical_hash(key)[:32]}', owner_hash=owner_hash)
    return r.mutation(db, f'research_message:{draft_id}', key, payload.model_dump(mode='json'), action)


def control(db, project_id, draft_id, payload, key):
    projects.human_only(); projects.scope_lock(db)
    def action():
        draft = drafts.get(db, project_id, draft_id, lock=True)
        identity, kind = owner(draft)
        if payload.action == 'stop':
            for turn in db.scalars(select(CodexTurn).where(turn_scope(draft), CodexTurn.status.in_(['queued', *chat.ACTIVE]))):
                if turn.status == 'queued': turn.status = 'cancelled'; turn.completed_at = chat.now()
                else: turn.interrupt_requested = True
            if draft.topic_id:
                conversation = r.get(db, CodexConversation, draft.topic_id)
                conversation.paused = True
            chat.event(db, project_id, 'research_stopped', {'draft_id': draft.id})
            return {'id': draft.id, 'status': 'paused'}
        if payload.action == 'retry':
            require_active_project(db, draft)
            if not payload.turn_id: raise r.ResearchError('turn_required', 'Choose the failed research call to retry', 422)
            old = db.scalar(select(CodexTurn).where(turn_scope(draft), CodexTurn.id == str(payload.turn_id)))
            if not old: raise r.ResearchError('wrong_research_turn', 'This call belongs to another research', 403)
            existing = db.scalar(select(CodexTurn).where(turn_scope(draft), CodexTurn.context_manifest['retry_of_turn_id'].as_string() == old.id))
            if existing: return {'id': existing.id, 'status': existing.status}
            prerequisite = old.context_manifest.get('handoff_source_turn_id')
            origin = db.get(CodexTurn, prerequisite) if prerequisite else None
            if old.status in chat.ACTIVE or (origin and origin.status in ['queued', *chat.ACTIVE]):
                raise r.ResearchError('execution_uncertain', 'Reconcile or stop the recorded call before retrying')
            if old.status not in {'failed', 'interrupted', 'cancelled'} and not (old.id == draft.initial_turn_id and old.status == 'queued' and origin and origin.status != 'completed'):
                raise r.ResearchError('turn_not_retryable', 'Only failed, interrupted or blocked calls can be retried')
            if old.conversation_id == draft.project_id and draft.topic_id:
                raise r.ResearchError('task_already_promoted', 'Continue the existing topic planning call')
            drafts.validate_source(db, draft)
            current = selected_config(db, draft, payload.config_id or old.config_id)
            drafts.require_ready(db, ConfigurationInput.model_validate({name: getattr(current, name) for name in ConfigurationInput.model_fields}))
            conversation = r.get(db, CodexConversation, old.conversation_id)
            task_version = old.task_version
            if old.ai_task_id and old.kind == 'analysis':
                task = r.get(db, AITask, old.ai_task_id, lock=True)
                if task.version != old.task_version or task.status not in {'waiting_external', 'blocked'}:
                    raise r.ResearchError('stale_ai_task', 'The assigned analysis has changed')
                if conversation.approved_config_id != current.id:
                    raise r.ResearchError('configuration_changed', 'Confirm the approved analysis configuration first')
                if chat.counts(db, old.conversation_id, old.plan_id)[0] >= current.max_auto_turns:
                    raise r.ResearchError('ai_budget_exhausted', 'Automatic AI budget exhausted')
                reason = chat.auto_token_budget_reason(db, old.conversation_id, current)
                if reason:
                    raise r.ResearchError(reason, 'Review the cumulative automatic analysis token budget')
                task.version += 1; task.status = 'waiting_external'; task_version = task.version
            if old.status == 'queued': old.status = 'cancelled'
            new = CodexTurn(conversation_id=old.conversation_id, config_id=current.id, generation=conversation.generation,
                kind=old.kind, plan_id=old.plan_id, ai_task_id=old.ai_task_id if old.kind == 'analysis' else None, task_version=task_version if old.kind == 'analysis' else None, user_text=old.user_text,
                context_manifest={**({'task_draft_id': draft.id} if kind == 'project' else {}), 'retry_of_turn_id': old.id,
                    **({'handoff_source_turn_id': draft.promoted_by_turn_id} if old.id == draft.initial_turn_id else {}),
                    **({'research_context': old.context_manifest['research_context']} if 'research_context' in old.context_manifest else {})})
            db.add(new); db.flush()
            if old.id == draft.initial_turn_id: draft.initial_turn_id = new.id
            conversation.block_reason = None
            if old.kind == 'analysis': conversation.paused = False
            chat.event(db, old.conversation_id, 'queued', {'id': new.id}, new.id)
            return {'id': new.id, 'status': new.status}
        if kind != 'topic': raise r.ResearchError('tool_disabled', 'Only stop and retry apply before topic creation', 422)
        return chat.control(db, identity, ControlInput(action=payload.action, config_id=payload.config_id), f'research:{draft.id}:{r.canonical_hash(key)[:32]}')
    return r.mutation(db, f'research_control:{draft_id}', key, payload.model_dump(mode='json'), action)


def events(project_id, draft_id, request, after=0, last_event_id=None):
    try: cursor = max(after, int(last_event_id or 0))
    except ValueError as exc: raise HTTPException(422, detail='Invalid event cursor') from exc
    async def stream():
        nonlocal cursor
        for _ in range(20):
            if await request.is_disconnected(): return
            with SessionLocal() as db:
                draft = drafts.get(db, project_id, draft_id)
                scope = or_(turn_scope(draft), CodexEvent.conversation_id == draft.topic_id if draft.topic_id else False, and_(CodexEvent.conversation_id == project_id,
                    CodexEvent.payload['draft_id'].as_string() == draft_id))
                rows = list(db.scalars(select(CodexEvent).outerjoin(CodexTurn, CodexTurn.id == CodexEvent.turn_id)
                    .where(scope, CodexEvent.id > cursor).order_by(CodexEvent.id).limit(100)))
                for item in rows:
                    cursor = item.id
                    turn = db.get(CodexTurn, item.turn_id) if item.turn_id else None
                    hidden = projects.turn_visibility(db, turn) if turn else None
                    payload = {} if hidden else item.payload
                    yield f'id: {item.id}\ndata: {json.dumps({"kind": item.kind, "turn_id": item.turn_id, "payload": payload}, ensure_ascii=False)}\n\n'
            if not rows: yield ': heartbeat\n\n'
            await asyncio.sleep(1)
    return StreamingResponse(stream(), media_type='text/event-stream', headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})
