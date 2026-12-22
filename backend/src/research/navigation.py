"""Conversation navigation. Promotion and project moves preserve the entry identity."""
from datetime import UTC, datetime, timedelta
from itertools import chain, groupby
from operator import itemgetter
from sqlalchemy import select, func, case, literal, union_all, and_, or_
from sqlalchemy.orm import load_only
from src.models.tables import ResearchProject, ResearchTopic, ResearchTaskDraft, ResearchStep, ResearchExperiment, CodexTurn, CodexRuntime
from src.research import service as s, workbench, workspace, task_drafts, projects, history


def navigation_query():
    d, t = ResearchTaskDraft, ResearchTopic
    own_turn = and_(CodexTurn.conversation_id == d.project_id, CodexTurn.context_manifest['task_draft_id'].as_string() == d.id)
    turn_status = select(CodexTurn.status).where(own_turn).order_by(case((CodexTurn.status.in_(['dispatching', 'running', 'uncertain']), 0), (CodexTurn.status == 'queued', 1), else_=2), CodexTurn.created_at.desc(), CodexTurn.id.desc()).limit(1).correlate(d).scalar_subquery()
    fresh = func.coalesce(select(CodexRuntime.updated_at > datetime.now(UTC) - timedelta(seconds=30)).where(CodexRuntime.id == 1).scalar_subquery(), False)
    running = func.coalesce(and_(turn_status.in_(['queued', 'dispatching', 'running']), fresh), False)
    ai = case((and_(turn_status.in_(['queued', 'dispatching', 'running']), ~fresh), 'worker_unavailable'), else_=func.coalesce(turn_status, 'idle'))
    # MAX over a union is portable to PostgreSQL and the deterministic SQLite fixtures.
    times = union_all(select(d.id.label('owner'), d.updated_at.label('at')),
        select(d.id, CodexTurn.created_at).select_from(d).join(CodexTurn, own_turn),
        select(d.id, CodexTurn.completed_at).select_from(d).join(CodexTurn, own_turn)).subquery()
    draft_times = select(times.c.owner, func.max(times.c.at).label('at')).group_by(times.c.owner).subquery()
    drafts = select((literal('draft:') + d.id).label('entry_id'), d.id.label('draft_id'), literal(None).label('topic_id'),
        func.coalesce(d.assigned_project_id, d.project_id).label('project_id'), d.project_id.label('intake_project_id'), d.initial_turn_id,
        d.proposal['title'].as_string().label('title'), d.proposal['question'].as_string().label('question'),
        d.initial_text, literal('draft').label('kind'),
        literal('planning').label('stage'), ai.label('ai_state'), (~running).label('needs_attention'), running.label('progressing'), literal(False).label('completed'), draft_times.c.at.label('last_activity_at'))\
        .join(draft_times, draft_times.c.owner == d.id).where(d.topic_id.is_(None))
    times = union_all(select(t.id.label('owner'), t.updated_at.label('at')),
        select(t.id, CodexTurn.created_at).select_from(t).join(CodexTurn, CodexTurn.conversation_id == t.id),
        select(t.id, CodexTurn.completed_at).select_from(t).join(CodexTurn, CodexTurn.conversation_id == t.id),
        select(ResearchStep.topic_id, ResearchStep.started_at), select(ResearchStep.topic_id, ResearchStep.completed_at),
        select(ResearchExperiment.research_topic_id, ResearchExperiment.updated_at)).subquery()
    topic_times = select(times.c.owner, func.max(times.c.at).label('at')).group_by(times.c.owner).subquery()
    flags = workbench.activity_query().subquery()
    topics = select(case((d.id.is_not(None), literal('draft:') + d.id), else_=literal('topic:') + t.id).label('entry_id'),
        d.id.label('draft_id'), t.id.label('topic_id'), t.project_id, d.project_id.label('intake_project_id'), d.initial_turn_id,
        t.title, t.question, d.initial_text, literal('topic').label('kind'),
        t.status.label('stage'), flags.c.ai_state, flags.c.needs_attention, flags.c.progressing,
        (t.status == 'completed').label('completed'), topic_times.c.at.label('last_activity_at'))\
        .outerjoin(d, d.topic_id == t.id).join(flags, flags.c.topic_id == t.id).join(topic_times, topic_times.c.owner == t.id)
    return union_all(drafts, topics).subquery()


def _snippet(text, query):
    start = max(0, text.lower().find(query.lower()) - min(50, 200 - len(query)))
    return ' '.join(text[start:start + 200].split())


def _visible_title(db, row):
    if row['topic_id'] or not row['title']:
        return row['title']
    # A draft proposal can become unavailable if any of its evidence is sealed.
    checked = task_drafts.detail(db, row['intake_project_id'], row['draft_id'])
    return (checked['proposal'] or {}).get('title')


def _search(db, stmt, entry, query, limit, offset):
    # Mirror task_chat.turn_scope and CodexChat: intake stays at the original
    # address, and analysis/handoff prompts are never displayed as user text.
    turn = CodexTurn
    scope = or_(turn.conversation_id == entry.topic_id,
        and_(turn.conversation_id == entry.intake_project_id,
             turn.context_manifest['task_draft_id'].as_string() == entry.draft_id))
    user_match = and_(turn.kind == 'chat', turn.id.is_distinct_from(entry.initial_turn_id),
                      turn.context_manifest['handoff_source_turn_id'].as_string().is_(None),
                      turn.user_text.icontains(query, autoescape=True))
    assistant_match = turn.assistant_text.icontains(query, autoescape=True)
    metadata = or_(entry.initial_text.icontains(query, autoescape=True),
        and_(~ResearchProject.is_independent, ResearchProject.name.icontains(query, autoescape=True)))
    title_or_question = or_(entry.title.icontains(query, autoescape=True), entry.question.icontains(query, autoescape=True))
    stmt = (stmt.outerjoin(turn, and_(scope, or_(user_match, assistant_match)))
        .add_columns(turn, user_match.label('user_match'), assistant_match.label('assistant_match'),
                     metadata.label('metadata'), title_or_question.label('title_or_question'))
        .options(load_only(turn.conversation_id, turn.context_manifest, turn.ai_task_id, turn.user_text, turn.assistant_text))
        .where(or_(metadata, title_or_question, turn.id.is_not(None)))
        .order_by(turn.created_at.desc(), turn.id))
    # Visibility depends on current evidence. Stream only SQL candidates and
    # count an entry once, after checking visibility and before applying offset.
    rows, total = [], 0
    candidates = db.execute(stmt.execution_options(yield_per=32)).mappings()
    for _, matches in groupby(candidates, itemgetter('entry_id')):
        row = next(matches)
        in_page = offset <= total < offset + limit
        title = _visible_title(db, row) if in_page or row['title_or_question'] else None
        visible = row['metadata'] or (row['title_or_question'] and title is not None)
        snippet = None
        for match in chain([row], matches):
            message = match[turn]
            if message is None or (visible and not in_page):
                break
            from_user = match['user_match'] and not history.is_handoff(db, message)
            if not from_user and (not match['assistant_match'] or projects.turn_visibility(db, message)):
                continue
            visible = True
            if in_page:
                snippet = _snippet(message.user_text if from_user else message.assistant_text, query)
            break
        if visible:
            if in_page:
                rows.append((row, title, snippet))
            total += 1
    return rows, total


def research(db, project_id=None, q='', view='all', limit=20, offset=0, entry_ids=None,
             independent_only=False, include_archived=False):
    if project_id is not None:
        projects.require_public(db, project_id)
    entries, p = navigation_query(), ResearchProject
    entry = entries.c
    columns = [col for col in entry if col.key not in ('question', 'initial_text', 'initial_turn_id', 'completed')]
    stmt = select(*columns, func.substr(entry.initial_text, 1, 160).label('fallback_title'),
        case((~p.is_independent, p.id)).label('current_project_id'),
        case((~p.is_independent, p.name)).label('project_name'), p.archived_at.is_not(None).label('archived')
        ).join(p, p.id == entry.project_id)
    if project_id is not None:
        stmt = stmt.where(entry.project_id == project_id)
    if independent_only:
        stmt = stmt.where(p.is_independent)
    if not include_archived:
        stmt = stmt.where(p.archived_at.is_(None))
    if entry_ids is not None:
        stmt = stmt.where(entry.entry_id.in_(entry_ids))
    if view != 'all':
        stmt = stmt.where({'attention': entry.needs_attention, 'running': entry.progressing, 'completed': entry.completed}[view])
    order = (entry.last_activity_at.desc(), entry.entry_id)
    if q.strip():
        rows, total = _search(db, stmt.order_by(*order), entry, q.strip(), limit, offset)
    else:
        # A refresh fits on a single page. Avoid counting all activity again.
        page = db.execute(stmt.order_by(*order).offset(offset).limit(limit + 1)).mappings().all()
        total = offset + len(page)
        if len(page) > limit or (offset and not page):
            total = db.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = [(row, _visible_title(db, row), None) for row in page[:limit]]
    topic_ids = [row['topic_id'] for row, _, _ in rows if row['topic_id']]
    topics = list(db.scalars(select(ResearchTopic).where(ResearchTopic.id.in_(topic_ids)))) if topic_ids else []
    summaries = workspace.summaries(db, topics)
    items = []
    for row, title, snippet in rows:
        value = {key: row[key] for key in ('entry_id', 'draft_id', 'topic_id', 'project_id', 'current_project_id',
            'project_name', 'intake_project_id', 'archived', 'kind', 'stage', 'ai_state', 'needs_attention', 'progressing', 'last_activity_at')}
        value.update(title=title or row['fallback_title'], snippet=snippet)
        value['creation_origin'] = summaries[row['topic_id']]['creation_origin'] if row['topic_id'] else 'platform'
        if row['topic_id']:
            guide = summaries[row['topic_id']]['guide']
            value.update(stage=guide['stage'], notice=guide['notice'])
        else:
            value['notice'] = ('service_offline' if row['ai_state'] == 'worker_unavailable' else 'ai_working' if row['progressing'] else 'uncertain' if row['ai_state'] == 'uncertain' else 'failed' if row['ai_state'] in ('failed', 'interrupted') else 'needs_input')
        items.append(value)
    return s.bounded({'items': items, 'total': total, 'limit': limit, 'offset': offset})
