"""Project-scoped navigation; draft promotion changes the target, never the entry identity."""
from datetime import UTC, datetime, timedelta
from sqlalchemy import select, func, case, literal, union_all, and_, or_
from src.models.tables import ResearchProject, ResearchTopic, ResearchTaskDraft, ResearchStep, ResearchExperiment, CodexTurn, CodexRuntime
from src.research import service as s, workbench, workspace, task_drafts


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
    drafts = select((literal('draft:') + d.id).label('entry_id'), d.id.label('draft_id'), literal(None).label('topic_id'), d.project_id,
        func.coalesce(d.proposal['title'].as_string(), d.initial_text).label('title'), d.initial_text.label('question'), literal('draft').label('kind'),
        literal('planning').label('stage'), ai.label('ai_state'), (~running).label('needs_attention'), running.label('progressing'), literal(False).label('completed'), draft_times.c.at.label('last_activity_at'))\
        .join(draft_times, draft_times.c.owner == d.id).where(d.topic_id.is_(None))
    times = union_all(select(t.id.label('owner'), t.updated_at.label('at')),
        select(t.id, CodexTurn.created_at).select_from(t).join(CodexTurn, CodexTurn.conversation_id == t.id),
        select(t.id, CodexTurn.completed_at).select_from(t).join(CodexTurn, CodexTurn.conversation_id == t.id),
        select(ResearchStep.topic_id, ResearchStep.started_at), select(ResearchStep.topic_id, ResearchStep.completed_at),
        select(ResearchExperiment.research_topic_id, ResearchExperiment.updated_at)).subquery()
    topic_times = select(times.c.owner, func.max(times.c.at).label('at')).group_by(times.c.owner).subquery()
    flags = workbench.activity_query().subquery()
    draft_id = select(d.id).where(d.topic_id == t.id).order_by(d.id).limit(1).correlate(t).scalar_subquery()
    topics = select(case((draft_id.is_not(None), literal('draft:') + draft_id), else_=literal('topic:') + t.id).label('entry_id'),
        draft_id.label('draft_id'), t.id.label('topic_id'), t.project_id, t.title, t.question, literal('topic').label('kind'),
        t.status.label('stage'), flags.c.ai_state, flags.c.needs_attention, flags.c.progressing,
        (t.status == 'completed').label('completed'), topic_times.c.at.label('last_activity_at'))\
        .join(flags, flags.c.topic_id == t.id).join(topic_times, topic_times.c.owner == t.id)
    return union_all(drafts, topics).subquery()


def research(db, project_id, q='', view='all', limit=20, offset=0, entry_ids=None):
    s.get(db, ResearchProject, project_id)
    entries = navigation_query()
    stmt = select(entries).where(entries.c.project_id == project_id)
    if entry_ids is not None:
        stmt = stmt.where(entries.c.entry_id.in_(entry_ids))
    else:
        if q.strip(): stmt = stmt.where(or_(entries.c.title.icontains(q.strip(), autoescape=True), entries.c.question.icontains(q.strip(), autoescape=True)))
        if view != 'all': stmt = stmt.where({'attention': entries.c.needs_attention, 'running': entries.c.progressing, 'completed': entries.c.completed}[view])
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = list(db.execute(stmt.order_by(entries.c.last_activity_at.desc(), entries.c.entry_id).offset(offset).limit(limit)).mappings())
    topics = list(db.scalars(select(ResearchTopic).where(ResearchTopic.id.in_([row['topic_id'] for row in rows if row['topic_id']]))))
    summaries = workspace.summaries(db, topics)
    items = []
    for row in rows:
        value = {key: row[key] for key in ('entry_id', 'draft_id', 'topic_id', 'project_id', 'kind', 'title', 'stage', 'ai_state', 'needs_attention', 'progressing', 'last_activity_at')}
        if row['topic_id']:
            guide = summaries[row['topic_id']]['guide']
            value.update(stage=guide['stage'], notice=guide['notice'])
        else:
            draft = db.get(ResearchTaskDraft, row['draft_id'])
            checked = task_drafts.detail(db, project_id, draft.id)
            value['title'] = (checked['proposal'] or {}).get('title') or draft.initial_text[:160]
            value['notice'] = ('service_offline' if row['ai_state'] == 'worker_unavailable' else 'ai_working' if row['progressing'] else 'uncertain' if row['ai_state'] == 'uncertain' else 'failed' if row['ai_state'] in ('failed', 'interrupted') else 'needs_input')
        items.append(value)
    return s.bounded({'items': items, 'total': total, 'limit': limit, 'offset': offset})
