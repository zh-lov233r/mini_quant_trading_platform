"""Bounded conversation reads and complete coverage of unapproved user revisions."""
from copy import deepcopy

from sqlalchemy import func, select

from src.models.tables import CodexTurn, ResearchPlan, ResearchTaskDraft
from src.research import service as r


def is_handoff(db, turn):
    """Retries used to retain only the link to the previous planning request."""
    seen = set()
    while not turn.context_manifest.get('handoff_source_turn_id'):
        previous = turn.context_manifest.get('retry_of_turn_id')
        if not previous:
            return False
        if previous in seen:
            raise r.ResearchError('wrong_history_scope', 'Invalid retry chain', 403)
        seen.add(previous)
        source = r.get(db, CodexTurn, previous)
        if source.conversation_id != turn.conversation_id:
            raise r.ResearchError('wrong_history_scope', 'Retry belongs to another conversation', 403)
        turn = source
    return True


def visible_kind(db, turn):
    return 'handoff' if turn.kind == 'chat' and is_handoff(db, turn) else turn.kind


def history_query(db, turn):
    from src.research.task_chat import turn_scope
    draft_id = turn.context_manifest.get('task_draft_id')
    draft = db.get(ResearchTaskDraft, draft_id) if draft_id else db.scalar(
        select(ResearchTaskDraft).where(ResearchTaskDraft.topic_id == turn.conversation_id))
    scope = turn_scope(draft) if draft else CodexTurn.conversation_id == turn.conversation_id
    return select(CodexTurn).where(scope, CodexTurn.id != turn.id,
        CodexTurn.created_at <= turn.created_at)


def _record_read(turn, source, field, start, end):
    manifest = deepcopy(turn.context_manifest)
    reads = manifest.setdefault('history_reads', {})
    key = f'{source.id}:{field}'
    ranges = sorted([*reads.get(key, []), [start, end]])
    merged = []
    for first, last in ranges:
        if merged and first <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], last)
        else:
            merged.append([first, last])
    reads[key] = merged
    turn.context_manifest = manifest


def _card(db, source):
    from src.research.context_service import references_for_turn, turn_artifact_directory
    from src.research.projects import turn_visibility
    reason = turn_visibility(db, source)
    kind = visible_kind(db, source)
    request = '' if kind == 'handoff' else source.user_text
    return dict(id=source.id, status=source.status, kind=kind, created_at=source.created_at,
        request_chars=len(request), reply_chars=0 if reason else len(source.assistant_text),
        request_preview=request[:240], reply_preview='' if reason else source.assistant_text[:240],
        context_references=[] if reason else references_for_turn(source),
        artifacts=[] if reason else turn_artifact_directory(db, source), unavailable_reason=reason)


def read_research_history(db, payload, turn=None):
    from src.research.context_service import active_turn
    from src.research.projects import turn_visibility
    turn = turn or active_turn(db)
    query = history_query(db, turn)
    if payload.turn_id:
        source = db.scalar(query.where(CodexTurn.id == str(payload.turn_id)))
        if source is None:
            raise r.ResearchError('wrong_history_scope', 'This message is outside the current research history', 403)
        if payload.field == 'user_text' and visible_kind(db, source) == 'handoff':
            raise r.ResearchError('wrong_history_scope', 'This step has no user request', 403)
        reason = turn_visibility(db, source)
        if reason and payload.field == 'assistant_text':
            raise r.ResearchError(reason, 'This historical answer contains unavailable references', 403)
        text = getattr(source, payload.field)
        start = min(payload.text_offset, len(text))
        end = min(start + payload.text_limit, len(text))
        _record_read(turn, source, payload.field, start, end)
        return r.bounded(dict(turn_id=source.id, field=payload.field, text=text[start:end],
            text_offset=start, total_chars=len(text), next_text_offset=end if end < len(text) else None,
            source='user_request' if payload.field == 'user_text' else 'historical_assistant_answer'))
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.scalars(query.order_by(CodexTurn.created_at.desc(), CodexTurn.id.desc())
        .limit(payload.limit).offset(payload.offset))
    return r.bounded(dict(items=[_card(db, source) for source in rows], total=total,
        offset=payload.offset, limit=payload.limit,
        next_offset=payload.offset + payload.limit if payload.offset + payload.limit < total else None))


def _pending_rows(db, turn, plan):
    if plan is None or plan.approved_at is None:
        return []
    rows = db.scalars(history_query(db, turn).where(CodexTurn.kind == 'chat',
        CodexTurn.status != 'cancelled', CodexTurn.created_at > plan.approved_at)
        .order_by(CodexTurn.created_at, CodexTurn.id))
    return [source for source in rows if not is_handoff(db, source)]


def pending_user_revisions(db, turn, plan):
    """Retain exact requests after approval, without interpreting them as new authorization."""
    remaining_bytes = 12000
    items = []
    for source in _pending_rows(db, turn, plan):
        size = len(source.user_text.encode())
        complete = size <= remaining_bytes
        item = dict(turn_id=source.id, created_at=source.created_at, total_chars=len(source.user_text),
            text=source.user_text if complete else source.user_text[:240], complete=complete)
        if complete:
            remaining_bytes -= size
            _record_read(turn, source, 'user_text', 0, len(source.user_text))
        items.append(item)
    return dict(items=items, total=len(items), read_tool='read_research_history',
        note='These user requests have not been incorporated into a later approved plan. Read every full request before submitting analysis; they do not expand approved computation.')


def ensure_pending_revisions_read(db, topic, task):
    from src.codex.scope import actor, check_active
    identity = actor.get()
    if not identity or identity.get('human'):
        return
    _, turn = check_active(db, identity)
    if turn.ai_task_id != task.id or turn.task_version != task.version:
        raise r.ResearchError('wrong_ai_task', 'Only the assigned analysis may be submitted', 403)
    plan = db.get(ResearchPlan, turn.plan_id) if turn.plan_id else None
    reads = turn.context_manifest.get('history_reads', {})
    unread = [source.id for source in _pending_rows(db, turn, plan)
        if reads.get(f'{source.id}:user_text') != [[0, len(source.user_text)]]]
    if unread:
        raise r.ResearchError('user_revisions_unread',
            'Read all pending user revisions with read_research_history before submitting analysis: ' + ', '.join(unread), 409)
