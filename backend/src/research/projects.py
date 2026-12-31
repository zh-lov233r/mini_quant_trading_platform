"""Project organization and cited synthesis; deterministic execution remains Topic-owned."""
from uuid import UUID
import re
from datetime import UTC
from sqlalchemy import func, select, text, union_all
from src.models.tables import (ResearchProject, ResearchProjectSummary, ResearchTaskDraft, ResearchTopic, ResearchConclusion,
    ResearchExperiment, ResearchStep, CodexConversation, CodexTurn, StrategyRun, Strategy, ExperimentTrial, ExperimentCandidate)
from src.research import service as r, workspace
from src.codex.scope import actor
from src.research.project_schemas import SummaryInput

BUSY = ('queued', 'dispatching', 'running', 'uncertain')


def scope_lock(db, *, wait=True):
    # ponytail: serialize local scope edits; per-project locks only if measured contention warrants it.
    if db.bind.dialect.name == 'postgresql':
        if not wait:
            return bool(db.scalar(text('SELECT pg_try_advisory_xact_lock(761840394)')))
        db.execute(text('SELECT pg_advisory_xact_lock(761840394)'))
    return True


def human_only():
    if actor.get() and not actor.get().get('human'):
        raise r.ResearchError('tool_disabled', 'Project management is a browser operation', 403)


def require_public(db, project_id, *, lock=False):
    project = r.get(db, ResearchProject, project_id, lock=lock)
    if project.is_independent:
        raise r.ResearchError('independent_project', 'Choose a regular research project', 403)
    return project


def require_active(db, project_id, *, public=False):
    project = require_public(db, project_id) if public else r.get(db, ResearchProject, project_id)
    if project.archived_at:
        raise r.ResearchError('project_archived', 'Restore the project before creating new work')
    return project


def visible_id(db, project_id):
    return None if r.get(db, ResearchProject, project_id).is_independent else project_id


def idle(db, identities):
    # A moved discussion keeps its intake conversation while it uses the target's background.
    assigned = select(ResearchTaskDraft.project_id).where(ResearchTaskDraft.assigned_project_id.in_(identities),
        ResearchTaskDraft.topic_id.is_(None))
    if db.scalar(select(CodexTurn.id).where(
            CodexTurn.conversation_id.in_(identities) | CodexTurn.conversation_id.in_(assigned),
            CodexTurn.status.in_(BUSY)).limit(1)):
        raise r.ResearchError('project_scope_busy', 'Resolve pending AI calls before changing project scope')


def background(db, project_id):
    p = r.get(db, ResearchProject, project_id)
    return {key: getattr(p, key) for key in ('id', 'name', 'goal', 'background', 'scope', 'revision')}


def project_row(project):
    return {key: value for key, value in r.row(project).items() if key != 'is_independent'}


def create(db, payload, key):
    human_only()
    def action():
        p = ResearchProject(**payload.model_dump()); db.add(p); db.flush()
        return project_row(p)
    return r.mutation(db, 'create_project', key, payload.model_dump(), action)


def update(db, project_id, payload, key):
    human_only(); scope_lock(db)
    def action():
        p = require_public(db, project_id, lock=True)
        if p.revision != payload.revision:
            raise r.ResearchError('project_changed', 'Reload the current project before saving')
        if payload.archived:
            from src.models.tables import StrategyPortfolio
            active = db.execute(select(StrategyPortfolio.id, StrategyPortfolio.name).where(
                StrategyPortfolio.project_id == project_id, StrategyPortfolio.status == 'active')
                .order_by(StrategyPortfolio.name, StrategyPortfolio.id)).all()
            if active:
                names = ', '.join(f'{name} ({identity})' for identity, name in active)
                raise r.ResearchError('project_paper_active', f'Archive active Paper portfolios before archiving the project: {names}')
        member_ids = list(db.scalars(select(ResearchTopic.id).where(ResearchTopic.project_id == project_id)))
        background_changed = any(getattr(p, field) != getattr(payload, field) for field in ('name', 'goal', 'background', 'scope'))
        idle(db, [project_id, *(member_ids if background_changed else [])])
        for field, value in payload.model_dump(exclude={'revision', 'archived'}).items():
            setattr(p, field, value)
        from src.codex.service import now
        p.archived_at = (p.archived_at or now()) if payload.archived else None
        p.revision += 1
        db.flush(); return project_row(p)
    return r.mutation(db, f'update_project:{project_id}', key, payload.model_dump(), action)


def _transfer(db, previous, payload, owners):
    if previous != str(payload.previous_project_id):
        raise r.ResearchError('membership_changed', 'Reload the current research membership')
    target = str(payload.project_id)
    identities = {previous, target, *owners}
    idle(db, identities)
    require_active(db, target, public=True)
    for identity in identities:
        conversation = db.get(CodexConversation, identity)
        if conversation:
            conversation.thread_id = None
            conversation.context_fingerprint = None
            conversation.generation += 1
    return target


def assign_draft(db, project_id, draft_id, payload, key):
    from src.research import task_drafts
    from src.codex.service import now
    human_only(); scope_lock(db)
    def action():
        draft = task_drafts.get(db, project_id, draft_id, lock=True)
        if draft.topic_id:
            raise r.ResearchError('task_already_promoted', 'Reload the topic before changing its project')
        if not r.get(db, ResearchProject, project_id).is_independent or draft.assigned_project_id:
            raise r.ResearchError('membership_changed', 'Only an independent discussion can be moved into a project')
        draft.assigned_project_id = _transfer(db, project_id, payload, ())
        draft.updated_at = now()
        db.flush()
        return {'draft_id': draft_id}
    r.mutation(db, f'draft_membership:{draft_id}', key,
        {'origin': project_id, **payload.model_dump(mode='json')}, action)
    # A replay must apply current visibility, even if a source is now sealed.
    return task_drafts.detail(db, project_id, draft_id)


def assign(db, topic_id, payload, key):
    human_only(); scope_lock(db)
    def action():
        t = r.get(db, ResearchTopic, topic_id, lock=True)
        # Moving a source can also invalidate an explicit continuation's model context.
        owners = [topic_id, *db.scalars(select(func.coalesce(ResearchTaskDraft.topic_id, ResearchTaskDraft.project_id))
            .where(ResearchTaskDraft.source_topic_id == topic_id))]
        t.project_id = _transfer(db, t.project_id, payload, owners)
        from src.codex.service import now
        t.updated_at = now()
        db.flush()
        # Membership replays must not carry a snapshot of protected research material.
        return {'id': t.id, 'project_id': t.project_id}
    return r.mutation(db, f'project_membership:{topic_id}', key, payload.model_dump(mode='json'), action)


def list_projects(db, limit=20, offset=0, q='', archived=False):
    stmt = select(ResearchProject).where(ResearchProject.is_independent.is_(False),
        ResearchProject.archived_at.is_not(None) if archived else ResearchProject.archived_at.is_(None))
    if q.strip(): stmt = stmt.where(ResearchProject.name.icontains(q.strip(), autoescape=True))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    activity = project_activity_query()
    items = list(db.scalars(stmt.join(activity, activity.c.project_id == ResearchProject.id)
        .order_by(activity.c.last_activity_at.desc(), ResearchProject.id).limit(limit).offset(offset)))
    from src.research.workbench import project_counts
    counts = project_counts(db, [p.id for p in items])
    timestamps = dict(db.execute(select(activity).where(activity.c.project_id.in_([p.id for p in items]))).all())
    titles = navigation_projections(db, items)
    return {'items': [{**project_row(p), 'last_activity_at': timestamps[p.id], **titles[p.id],
        **counts.get(p.id, {'topic_count': 0, 'attention_count': 0, 'progressing_count': 0})} for p in items], 'total': total, 'limit': limit, 'offset': offset}


def project_activity_query():
    """Persistent user and execution events; reads and worker leases do not count."""
    from src.models.tables import CodexEvent
    # Only independent intakes can be assigned. Each has its own conversation.
    assigned = select(ResearchTaskDraft.project_id, ResearchTaskDraft.assigned_project_id).where(
        ResearchTaskDraft.assigned_project_id.is_not(None), ResearchTaskDraft.topic_id.is_(None)).subquery()
    def chat_activity(model):
        return select(func.coalesce(assigned.c.assigned_project_id, CodexConversation.project_id, ResearchTopic.project_id),
            model.created_at).select_from(model).join(CodexConversation).outerjoin(
            assigned, assigned.c.project_id == CodexConversation.project_id).outerjoin(
            ResearchTopic, ResearchTopic.id == CodexConversation.topic_id)
    events = union_all(
        select(ResearchProject.id.label('project_id'), ResearchProject.updated_at.label('at')),
        select(ResearchTopic.project_id, ResearchTopic.updated_at),
        select(func.coalesce(ResearchTaskDraft.assigned_project_id, ResearchTaskDraft.project_id),
            ResearchTaskDraft.updated_at).where(ResearchTaskDraft.topic_id.is_(None)),
        chat_activity(CodexTurn),
        chat_activity(CodexEvent),
        select(ResearchTopic.project_id, ResearchExperiment.updated_at).select_from(ResearchExperiment)
            .join(ResearchTopic, ResearchTopic.id == ResearchExperiment.research_topic_id),
        select(ResearchProjectSummary.project_id, ResearchProjectSummary.created_at),
    ).subquery()
    return select(events.c.project_id, func.max(events.c.at).label('last_activity_at'))\
        .where(events.c.project_id.is_not(None)).group_by(events.c.project_id).subquery()


def navigation_sentence(value):
    # Strip presentation markup, not evidence content; reject enum-only headings.
    text_value = re.sub(r'```[\s\S]*?```', '', value or '')
    text_value = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', text_value)
    text_value = re.sub(r'(?m)^\s*(?:[#>*-]+\s*|\d+[.)]\s+)', '', text_value)
    text_value = re.sub(r'[*_`]', '', text_value)
    placeholders = {'conclude', 'concluded', 'completed', 'cancelled', 'failed', 'pending', 'analysis',
        'engineering', 'continue', 'n/a', 'none', 'null', 'tbd', '待定', '暂无', '无', '已完成', '结论', '总结', 'summary', 'conclusion'}
    for sentence in re.split(r'(?<=[。！？!?])|(?<=\.)\s+|[\r\n]+', text_value):
        sentence = re.sub(r'\s+', ' ', sentence).strip()
        meaningful = re.sub(r'^(结论|总结|状态|结果|conclusion|summary|status|result)\s*[:：]\s*', '', sentence, flags=re.I).strip(' 。.!！?？:：').lower()
        if meaningful and meaningful not in placeholders:
            return sentence[:80] + ('…' if len(sentence) > 80 else '')
    return ''


def navigation_projections(db, project_rows):
    """One latest candidate per source/project, never an unbounded per-project history scan."""
    if not project_rows: return {}
    ids = [p.id for p in project_rows]
    candidates = {identity: [] for identity in ids}
    previews = {identity: None for identity in ids}
    def add(project_id, at, identity, value):
        if value and value.strip():
            candidates[project_id].append((at.replace(tzinfo=UTC) if at.tzinfo is None else at, identity, value))
    summary_ids = [p.current_summary_id for p in project_rows if p.current_summary_id]
    for item in db.scalars(select(ResearchProjectSummary).where(ResearchProjectSummary.id.in_(summary_ids))):
        visible = summary_projection(db, item)
        content = visible['content']
        if content:
            findings = content.get('findings', [])
            value = findings[0]['text'] if findings else content.get('coverage_note', '')
            previews[item.project_id] = value[:240] or None
            if not visible['stale']: add(item.project_id, item.created_at, item.id, value)
    ranked = select(ResearchConclusion.id.label('id'), ResearchTopic.project_id.label('project_id'),
        func.row_number().over(partition_by=ResearchTopic.project_id,
            order_by=(ResearchConclusion.created_at.desc(), ResearchConclusion.id)).label('rank'))        .join(ResearchTopic, ResearchTopic.id == ResearchConclusion.topic_id).where(ResearchTopic.project_id.in_(ids)).subquery()
    conclusions = list(db.execute(select(ResearchConclusion, ranked.c.project_id).join(ranked, ranked.c.id == ResearchConclusion.id).where(ranked.c.rank == 1)))
    from src.services.research_read_service import conclusion_previews
    visible = conclusion_previews(db, [item.topic_id for item, _ in conclusions]) if conclusions else {}
    for item, project_id in conclusions:
        if item.topic_id in visible: add(project_id, item.created_at, item.id, item.text)
    # A transferred topic's original draft must not leak its proposal into the old project.
    membership = func.coalesce(ResearchTopic.project_id, ResearchTaskDraft.assigned_project_id, ResearchTaskDraft.project_id)
    ranked = select(ResearchTaskDraft.id.label('id'), membership.label('project_id'), func.row_number().over(partition_by=membership,
        order_by=(ResearchTaskDraft.updated_at.desc(), ResearchTaskDraft.id)).label('rank')).outerjoin(ResearchTopic, ResearchTopic.id == ResearchTaskDraft.topic_id).where(
            membership.in_(ids), ResearchTaskDraft.proposal['title'].as_string().is_not(None)).subquery()
    from src.research.task_drafts import validate_source, UNAVAILABLE
    for draft, project_id in db.execute(select(ResearchTaskDraft, ranked.c.project_id).join(ranked, ranked.c.id == ResearchTaskDraft.id).where(ranked.c.rank == 1)):
        try: validate_source(db, draft)
        except r.ResearchError as exc:
            if exc.code not in UNAVAILABLE | {'invalid_evidence'}: raise
            continue
        add(project_id, draft.updated_at, draft.id, (draft.proposal or {}).get('title'))
    return {p.id: {'summary_preview': previews[p.id], 'navigation_title': navigation_sentence(
        next((text for _, _, value in sorted(candidates[p.id], reverse=True) if (text := navigation_sentence(value))), '') or navigation_sentence(p.goal) or p.name)} for p in project_rows}


def fingerprint(db, project_id):
    from src.services.research_read_service import sealed_windows
    topics = list(db.execute(select(ResearchTopic.id, ResearchTopic.updated_at, ResearchTopic.current_plan_id)
        .where(ResearchTopic.project_id == project_id).order_by(ResearchTopic.id)))
    conclusions = list(db.execute(select(ResearchConclusion.id, ResearchConclusion.text, ResearchConclusion.evidence_refs)
        .join(ResearchTopic, ResearchTopic.id == ResearchConclusion.topic_id).where(ResearchTopic.project_id == project_id).order_by(ResearchConclusion.id)))
    from src.research.engineering_models import ResearchOutcome
    outcomes = list(db.execute(select(ResearchOutcome.id, ResearchOutcome.status, ResearchOutcome.strategy_id)
        .join(ResearchTopic, ResearchTopic.id == ResearchOutcome.topic_id).where(ResearchTopic.project_id == project_id).order_by(ResearchOutcome.id)))
    return r.canonical_hash(r.json_value([background(db, project_id), [list(x) for x in topics], [list(x) for x in conclusions],
        [list(x) for x in outcomes], sealed_windows(db)]))


def member(db, project_id, topic_id):
    if not topic_id:
        raise r.ResearchError('wrong_project', 'Evidence does not belong to this project', 403)
    t = r.get(db, ResearchTopic, topic_id)
    if t.project_id != project_id:
        raise r.ResearchError('wrong_project', 'Evidence no longer belongs to this project', 403)
    return t


def project_for_turn(db, conversation, turn):
    """Resolve capability scope from stored membership, never from tool arguments."""
    draft_id = turn.context_manifest.get('task_draft_id')
    if draft_id:
        from src.research import task_drafts
        draft = task_drafts.get(db, conversation.project_id, draft_id)
        return task_drafts.current_project(db, draft)
    return conversation.project_id


def active_turn(db, project_id):
    from src.codex.scope import check_active
    identity = actor.get()
    if not identity or identity.get('human'):
        raise r.ResearchError('project_turn_required', 'An active project AI turn is required', 403)
    c, turn = check_active(db, identity)
    if project_for_turn(db, c, turn) != project_id:
        raise r.ResearchError('wrong_project', 'This AI session belongs to another project', 403)
    return turn


def bound_evidence_owner(db, project_id, uri):
    for identity, source, context in db.execute(select(ResearchTopic.id, ResearchTopic.source, ResearchTopic.creation_context)
            .where(ResearchTopic.project_id == project_id).order_by(ResearchTopic.id)):
        if source.get('uri') == uri or uri in context.get('discovered_evidence', []) or any(
                item.get('uri') == uri for item in context.get('subjects', [])):
            return identity
    return None


def read_evidence(db, project_id, uri, record=True):
    from urllib.parse import urlparse
    parsed = urlparse(uri); parts = parsed.path.strip('/').split('/')
    if parsed.scheme != 'quant' or parsed.query or parsed.fragment or len(parts) > 2:
        raise r.ResearchError('invalid_evidence', 'Unsupported evidence URI', 422)
    identity = str(UUID(parts[0])); tail = parts[1] if len(parts) == 2 else ''
    topic_id = None
    if parsed.netloc == 'research' and tail == 'conclusion':
        t = member(db, project_id, identity); topic_id = t.id
        c = db.scalar(select(ResearchConclusion).where(ResearchConclusion.topic_id == t.id))
        if not c: raise r.ResearchError('not_found', 'No saved topic conclusion', 404)
        r.validate_evidence(db, t.id, c.evidence_refs)
        for ref in c.evidence_refs:
            read_evidence(db, project_id, ref, record=False)
        from src.research import adoption
        value = {**r.row(c), 'research_kind': t.research_kind, 'outcomes': adoption.outcomes(db, t.id)}
    elif parsed.netloc == 'experiment' and tail == 'summary':
        e = r.get(db, ResearchExperiment, UUID(identity)); topic_id = e.research_topic_id
        member(db, project_id, topic_id)
        from src.services.research_read_service import ensure_experiments_visible
        ensure_experiments_visible(db, [e])
        value = r.experiment_summary(db, identity)
    elif parsed.netloc == 'study' and tail == 'summary':
        step = r.get(db, ResearchStep, identity); topic_id = step.topic_id
        member(db, project_id, topic_id)
        value = r.study_summary(db, identity)
    elif parsed.netloc == 'research-step' and tail == 'signals':
        step = r.get(db, ResearchStep, identity); topic_id = step.topic_id
        member(db, project_id, topic_id)
        from src.research.signal_execution import read_evidence as signal_evidence
        value = signal_evidence(db, topic_id, identity, 0, 1)
    elif parsed.netloc == 'backtest' and tail == 'summary':
        from src.services.research_read_service import backtest_research_context
        context = backtest_research_context(db, UUID(identity))
        topic_id = bound_evidence_owner(db, project_id, uri) or (context['topic_id'] if context else db.scalar(select(ResearchTopic.id).where(ResearchTopic.project_id == project_id,
            ResearchTopic.source['type'].as_string() == 'backtest', ResearchTopic.source['id'].as_string() == identity)))
        member(db, project_id, topic_id)
        from src.research import backtests
        value = backtests.summary(db, identity)
    elif parsed.netloc == 'strategy' and not tail:
        topic_id = bound_evidence_owner(db, project_id, uri) or db.scalar(select(ResearchTopic.id).where(ResearchTopic.project_id == project_id,
            ResearchTopic.source['type'].as_string() == 'strategy', ResearchTopic.source['id'].as_string() == identity))
        if not topic_id:
            e = db.scalar(select(ResearchExperiment).join(ExperimentCandidate, ExperimentCandidate.experiment_id == ResearchExperiment.id)
                .join(ResearchTopic, ResearchTopic.id == ResearchExperiment.research_topic_id)
                .where(ResearchTopic.project_id == project_id, ExperimentCandidate.promoted_strategy_id == UUID(identity)).order_by(ResearchExperiment.id).limit(1))
            if e:
                from src.services.research_read_service import ensure_experiments_visible
                ensure_experiments_visible(db, [e]); topic_id = e.research_topic_id
        member(db, project_id, topic_id)
        s = r.get(db, Strategy, UUID(identity)); value = {'id': identity, 'name': s.name, 'version': s.version, 'params': s.params}
    else:
        raise r.ResearchError('invalid_evidence', 'Use a project conclusion or linked evidence summary', 422)
    value = r.bounded(value)
    if record and actor.get() and not actor.get().get('human'):
        turn = active_turn(db, project_id)
        manifest = dict(turn.context_manifest)
        sources = dict(manifest.get('sources', {}))
        sources[uri] = {'uri': uri, 'topic_id': topic_id, 'fingerprint': r.canonical_hash(value)}
        if len(sources) > 100: raise r.ResearchError('context_limit', 'Use at most 100 evidence sources per summary', 422)
        turn.context_manifest = {**manifest, 'sources': sources}
    return value


def summary_projection(db, item):
    reason = None
    for source in item.sources:
        try:
            current = read_evidence(db, item.project_id, source['uri'], record=False)
            if r.canonical_hash(current) != source['fingerprint']: reason = reason or 'source_changed'
        except r.ResearchError as exc:
            reason = exc.code
            if reason == 'sealed_holdout': break
    hidden = reason in {'sealed_holdout', 'wrong_project', 'not_found', 'invalid_evidence'}
    return {**r.row(item), 'content': None if hidden else item.content,
            'sources': [] if hidden else item.sources, 'unavailable_reason': reason,
            'stale': bool(reason) or item.evidence_fingerprint != fingerprint(db, item.project_id)}


def detail(db, project_id):
    p = require_public(db, project_id)
    counts = dict(db.execute(select(ResearchTopic.status, func.count()).where(ResearchTopic.project_id == project_id).group_by(ResearchTopic.status)).all())
    current = db.get(ResearchProjectSummary, p.current_summary_id) if p.current_summary_id else None
    from src.research.workbench import project_counts
    from src.research.workspace import list_workspace_topics
    previews = {key: list_workspace_topics(db, limit=3, view=view, project_id=project_id)['items'] for key, view in [('attention', 'attention'), ('progressing', 'running'), ('conclusions', 'completed')]}
    previews['conclusions'] = [item for item in previews['conclusions'] if item['conclusion_preview']]
    activity = project_activity_query()
    from src.research.project_assets import overview
    return {'project': {**project_row(p), 'last_activity_at': db.scalar(select(activity.c.last_activity_at).where(activity.c.project_id == project_id)),
            **navigation_projections(db, [p])[p.id], **project_counts(db, [project_id]).get(project_id, {'topic_count': 0, 'attention_count': 0, 'progressing_count': 0})}, 'counts': counts, 'previews': previews,
            'current_summary': summary_projection(db, current) if current else None,
            'overview': overview(db, project_id)}


def summaries(db, project_id, limit=10, offset=0):
    r.get(db, ResearchProject, project_id)
    stmt = select(ResearchProjectSummary).where(ResearchProjectSummary.project_id == project_id)
    items = db.scalars(stmt.order_by(ResearchProjectSummary.revision.desc()).limit(limit).offset(offset))
    return r.bounded({'items': [summary_projection(db, item) for item in items], 'total': db.scalar(select(func.count()).select_from(stmt.subquery())), 'limit': limit, 'offset': offset})


def select_summary(db, project_id, summary_id, key):
    human_only(); scope_lock(db)
    def action():
        p = r.get(db, ResearchProject, project_id, lock=True)
        item = r.get(db, ResearchProjectSummary, summary_id)
        if item.project_id != project_id: raise r.ResearchError('wrong_project', 'Summary belongs to another project', 403)
        projection = summary_projection(db, item)
        if projection['content'] is None: raise r.ResearchError('summary_unavailable', 'This summary no longer has visible project evidence')
        p.current_summary_id = item.id
        return projection
    return r.mutation(db, f'select_project_summary:{project_id}', key, {'summary_id': summary_id}, action)


def remember_context(db, project_id, uris):
    """Track derived previews for visibility, without treating originals as explicitly read citations."""
    identity = actor.get()
    if not identity or identity.get('human'): return
    turn = active_turn(db, project_id)
    manifest = dict(turn.context_manifest)
    refs = sorted(set(manifest.get('context_sources', [])) | set(uris))
    if len(refs) > 100:
        raise r.ResearchError('context_limit', 'Use at most 100 context sources in one turn', 422)
    turn.context_manifest = {**manifest, 'context_sources': refs}


def context(db, project_id):
    p = r.get(db, ResearchProject, project_id)
    current = db.get(ResearchProjectSummary, p.current_summary_id) if p.current_summary_id else None
    preview = summary_projection(db, current) if current else None
    if preview and preview['content']:
        remember_context(db, project_id, [s['uri'] for s in preview['sources']])
        content = preview['content']
        preview = {'id': preview['id'], 'revision': preview['revision'], 'stale': preview['stale'],
            'content': {key: value[:3] if isinstance(value, list) else value for key,value in content.items()},
            'note': 'Previous synthesis is context; re-read original sources before citing findings.'}
    draft_context = {}
    knowledge = []
    identity = actor.get()
    if identity and not identity.get('human'):
        turn = active_turn(db, project_id)
        from src.knowledge.service import context_directory
        knowledge = context_directory(db, turn)
        if turn.context_manifest.get('task_draft_id'):
            from src.research import task_drafts
            draft_context = task_drafts.context(db, turn.conversation_id, turn.context_manifest['task_draft_id'])
    return r.bounded({**draft_context, 'project': background(db, project_id), 'current_summary': preview, 'knowledge': knowledge, 'topic_count': db.scalar(select(func.count()).select_from(ResearchTopic).where(ResearchTopic.project_id == project_id)),
        'archived': p.archived_at is not None, 'summary_schema': SummaryInput.model_json_schema(),
        'instructions': 'Page through project topics, then explicitly read evidence. Cite only sources actually read this turn. State partial coverage. No computation or approvals.'})


def topics(db, project_id, limit=10, offset=0):
    r.get(db, ResearchProject, project_id)
    page = workspace.list_workspace_topics(db, limit, offset, project_id=project_id)
    # Conclusions themselves must be read explicitly so saved synthesis can record their sources.
    from src.services.research_read_service import sealed_experiment_ids, sealed_windows
    experiments = list(db.scalars(select(ResearchExperiment).where(ResearchExperiment.research_topic_id.in_([i['id'] for i in page['items']]))))
    hidden = sealed_experiment_ids(db, experiments, sealed_windows(db))
    for item in page['items']:
        item['evidence'] = [{'uri': f'quant://experiment/{e.id}/summary', 'status': e.status} for e in experiments if e.research_topic_id == item['id'] and e.id not in hidden]
        item['conclusion_uri'] = f"quant://research/{item['id']}/conclusion" if item['conclusion_preview'] else None
    remember_context(db, project_id, [item['conclusion_uri'] for item in page['items'] if item['conclusion_uri']])
    return page


def evidence_page(db, project_id, limit=10, offset=0):
    page = topics(db, project_id, limit, offset)
    items = []
    for t in page['items']:
        d = {'evidence': workspace.evidence_cards(db, workspace.evidence_references(db, t['id'])), 'source': t['source']}
        # topic_detail's original conclusion is not a substitute for evidence visibility validation.
        conclusion = None
        if t['conclusion_uri']:
            try: conclusion = read_evidence(db, project_id, t['conclusion_uri'], record=False)
            except r.ResearchError as exc:
                if exc.code not in {'sealed_holdout', 'not_found', 'invalid_evidence'}: raise
        visible = []
        for card in d['evidence']:
            try: read_evidence(db, project_id, card['uri'], record=False)
            except r.ResearchError as exc:
                if exc.code not in {'sealed_holdout', 'not_found', 'invalid_evidence', 'wrong_project'}: raise
                continue
            visible.append(card)
        source = d['source']
        if source.get('uri'):
            try: read_evidence(db, project_id, source['uri'], record=False)
            except r.ResearchError as exc:
                if exc.code == 'sealed_holdout': source = {}
                elif exc.code not in {'not_found', 'wrong_project', 'invalid_evidence'}: raise
        items.append({'topic_id': t['id'], 'title': t['title'], 'source': source, 'conclusion': conclusion, 'evidence': visible})
    return r.bounded({'items': items, 'total': page['total'], 'limit': limit, 'offset': offset})


def save_summary(db, project_id, payload, key):
    scope_lock(db); turn = active_turn(db, project_id)
    require_active(db, project_id, public=True)
    def action():
        p = r.get(db, ResearchProject, project_id, lock=True)
        sources = list(turn.context_manifest.get('sources', {}).values())
        refs = {ref for finding in payload.findings for ref in finding.evidence_refs}
        if not refs.issubset({s['uri'] for s in sources}):
            raise r.ResearchError('unread_evidence', 'Read each cited source in this turn before saving', 422)
        for source in sources:
            value = read_evidence(db, project_id, source['uri'], record=False)
            if r.canonical_hash(value) != source['fingerprint']:
                raise r.ResearchError('source_changed', 'Evidence changed; start a new summary request')
        existing = db.scalar(select(ResearchProjectSummary).where(ResearchProjectSummary.turn_id == turn.id))
        if existing:
            if existing.content != payload.model_dump(): raise r.ResearchError('summary_already_saved', 'This turn already saved a different summary')
            return summary_projection(db, existing)
        from src.research.retention import retain_references
        retain_references(db, refs)
        revision = (db.scalar(select(func.max(ResearchProjectSummary.revision)).where(ResearchProjectSummary.project_id == project_id)) or 0) + 1
        item = ResearchProjectSummary(project_id=project_id, revision=revision, project_revision=p.revision, turn_id=turn.id,
            content=payload.model_dump(), sources=sources, evidence_fingerprint=fingerprint(db, project_id))
        db.add(item); db.flush(); p.current_summary_id = item.id
        from src.codex.service import event
        event(db, project_id, 'project_summary_saved', {'summary_id': item.id}, turn.id)
        return summary_projection(db, item)
    return r.mutation(db, f'save_project_summary:{project_id}', key, payload.model_dump(), action)


def turn_visibility(db, turn):
    from src.research.context_service import turn_visibility as context_visibility
    context_reason = context_visibility(db, turn)
    if context_reason: return context_reason
    if turn.ai_task_id:
        from src.models.tables import AITask
        from src.research.workbench import analysis_page
        try:
            task = r.get(db, AITask, turn.ai_task_id)
            if task.result:
                reason = analysis_page(db, task.topic_id, task.id, 0, 1)['unavailable_reason']
                if reason: return reason
        except r.ResearchError as exc:
            return exc.code
    from src.research import task_drafts
    for uri in turn.context_manifest.get('diagnostic_evidence', []):
        if uri.startswith('quant://backtest/'):
            from src.research import backtests
            try: backtests.summary(db, uri.split('/')[3])
            except r.ResearchError as exc: return exc.code
    for subject in [*turn.context_manifest.get('task_subjects', []), *turn.context_manifest.get('discovered_subjects', [])]:
        try: task_drafts.validate_frozen_subject(db, subject)
        except r.ResearchError as exc: return exc.code
    conversation = db.get(CodexConversation, turn.conversation_id)
    if not conversation:
        return None
    if conversation.topic_id:
        topic = db.get(ResearchTopic, conversation.topic_id)
        origin = topic.creation_context if topic else {}
        if origin.get('task_draft_id'):
            from src.research import task_drafts
            try: task_drafts.validate_source(db, task_drafts.get(db, origin['project_conversation_id'], origin['task_draft_id']))
            except r.ResearchError as exc: return exc.code
        return None
    project_id = conversation.project_id
    if turn.context_manifest.get('task_draft_id'):
        try:
            draft = task_drafts.get(db, conversation.project_id, turn.context_manifest['task_draft_id'])
            task_drafts.validate_source(db, draft)
            project_id = task_drafts.current_project(db, draft)
        except r.ResearchError as exc: return exc.code
    refs = set(turn.context_manifest.get('sources', {})) | set(turn.context_manifest.get('context_sources', []))
    for uri in refs:
        try: read_evidence(db, project_id, uri, record=False)
        except r.ResearchError as exc: return exc.code
    return None
