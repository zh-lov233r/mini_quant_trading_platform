"""Project organization and cited synthesis; deterministic execution remains Topic-owned."""
from uuid import UUID
from sqlalchemy import func, select, text
from src.models.tables import (ResearchProject, ResearchProjectSummary, ResearchTopic, ResearchConclusion,
    ResearchExperiment, CodexConversation, CodexTurn, StrategyRun, Strategy, ExperimentTrial, ExperimentCandidate)
from src.research import service as r, workspace
from src.codex.scope import actor
from src.research.project_schemas import SummaryInput

BUSY = ('queued', 'dispatching', 'running', 'uncertain')


def scope_lock(db):
    # ponytail: serialize local scope edits; per-project locks only if measured contention warrants it.
    if db.bind.dialect.name == 'postgresql':
        db.execute(text('SELECT pg_advisory_xact_lock(761840394)'))


def human_only():
    if actor.get() and not actor.get().get('human'):
        raise r.ResearchError('tool_disabled', 'Project management is a browser operation', 403)


def require_active(db, project_id):
    project = r.get(db, ResearchProject, project_id)
    if project.archived_at:
        raise r.ResearchError('project_archived', 'Restore the project before creating new work')
    return project


def idle(db, identities):
    if db.scalar(select(CodexTurn.id).where(CodexTurn.conversation_id.in_([x for x in identities if x]), CodexTurn.status.in_(BUSY)).limit(1)):
        raise r.ResearchError('project_scope_busy', 'Resolve pending AI calls before changing project scope')


def background(db, project_id):
    if not project_id:
        return None
    p = r.get(db, ResearchProject, project_id)
    return {key: getattr(p, key) for key in ('id', 'name', 'goal', 'background', 'scope', 'revision')}


def create(db, payload, key):
    human_only()
    def action():
        p = ResearchProject(**payload.model_dump()); db.add(p); db.flush()
        return r.row(p)
    return r.mutation(db, 'create_project', key, payload.model_dump(), action)


def update(db, project_id, payload, key):
    human_only(); scope_lock(db)
    def action():
        p = r.get(db, ResearchProject, project_id, lock=True)
        if p.revision != payload.revision:
            raise r.ResearchError('project_changed', 'Reload the current project before saving')
        member_ids = list(db.scalars(select(ResearchTopic.id).where(ResearchTopic.project_id == project_id)))
        background_changed = any(getattr(p, field) != getattr(payload, field) for field in ('name', 'goal', 'background', 'scope'))
        idle(db, [project_id, *(member_ids if background_changed else [])])
        for field, value in payload.model_dump(exclude={'revision', 'archived'}).items():
            setattr(p, field, value)
        from src.codex.service import now
        p.archived_at = (p.archived_at or now()) if payload.archived else None
        p.revision += 1
        db.flush(); return r.row(p)
    return r.mutation(db, f'update_project:{project_id}', key, payload.model_dump(), action)


def assign(db, topic_id, payload, key):
    human_only(); scope_lock(db)
    def action():
        t = r.get(db, ResearchTopic, topic_id, lock=True)
        previous = str(payload.previous_project_id) if payload.previous_project_id else None
        target = str(payload.project_id) if payload.project_id else None
        if t.project_id != previous:
            raise r.ResearchError('membership_changed', 'Reload the current topic membership')
        idle(db, [topic_id, previous, target])
        if target: require_active(db, target)
        t.project_id = target
        from src.codex.service import now
        t.updated_at = now()
        # New remote context must not include a previous project's evidence or background.
        for identity in {topic_id, previous, target} - {None}:
            c = db.get(CodexConversation, identity)
            if c:
                c.thread_id = None; c.context_fingerprint = None; c.generation += 1
        db.flush(); return r.row(t)
    return r.mutation(db, f'project_membership:{topic_id}', key, payload.model_dump(mode='json'), action)


def list_projects(db, limit=20, offset=0, q='', archived=False):
    stmt = select(ResearchProject).where(ResearchProject.archived_at.is_not(None) if archived else ResearchProject.archived_at.is_(None))
    if q.strip(): stmt = stmt.where(ResearchProject.name.icontains(q.strip(), autoescape=True))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    items = list(db.scalars(stmt.order_by(ResearchProject.updated_at.desc(), ResearchProject.id).limit(limit).offset(offset)))
    from src.research.workbench import project_counts
    counts = project_counts(db, [p.id for p in items])
    return {'items': [{**r.row(p), **counts.get(p.id, {'topic_count': 0, 'attention_count': 0, 'progressing_count': 0})} for p in items], 'total': total, 'limit': limit, 'offset': offset}


def fingerprint(db, project_id):
    from src.services.research_read_service import sealed_windows
    topics = list(db.execute(select(ResearchTopic.id, ResearchTopic.updated_at, ResearchTopic.current_plan_id)
        .where(ResearchTopic.project_id == project_id).order_by(ResearchTopic.id)))
    conclusions = list(db.execute(select(ResearchConclusion.id, ResearchConclusion.text, ResearchConclusion.evidence_refs)
        .join(ResearchTopic, ResearchTopic.id == ResearchConclusion.topic_id).where(ResearchTopic.project_id == project_id).order_by(ResearchConclusion.id)))
    return r.canonical_hash(r.json_value([background(db, project_id), [list(x) for x in topics], [list(x) for x in conclusions], sealed_windows(db)]))


def member(db, project_id, topic_id):
    t = r.get(db, ResearchTopic, topic_id)
    if t.project_id != project_id:
        raise r.ResearchError('wrong_project', 'Evidence no longer belongs to this project', 403)
    return t


def active_turn(db, project_id):
    from src.codex.scope import check_active
    identity = actor.get()
    if not identity or identity.get('human'):
        raise r.ResearchError('project_turn_required', 'An active project AI turn is required', 403)
    c, turn = check_active(db, identity)
    if c.project_id != project_id:
        raise r.ResearchError('wrong_project', 'This AI session belongs to another project', 403)
    return turn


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
        value = r.row(c)
    elif parsed.netloc == 'experiment' and tail == 'summary':
        e = r.get(db, ResearchExperiment, UUID(identity)); topic_id = e.research_topic_id
        member(db, project_id, topic_id)
        from src.services.research_read_service import ensure_experiments_visible
        ensure_experiments_visible(db, [e])
        value = r.experiment_summary(db, identity)
    elif parsed.netloc == 'backtest' and tail == 'summary':
        from src.services.research_read_service import backtest_research_context
        context = backtest_research_context(db, UUID(identity))
        topic_id = context['topic_id'] if context else db.scalar(select(ResearchTopic.id).where(ResearchTopic.project_id == project_id,
            ResearchTopic.source['type'].as_string() == 'backtest', ResearchTopic.source['id'].as_string() == identity))
        member(db, project_id, topic_id)
        from src.research import backtests
        value = backtests.summary(db, identity)
    elif parsed.netloc == 'strategy' and not tail:
        topic_id = db.scalar(select(ResearchTopic.id).where(ResearchTopic.project_id == project_id,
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
    p = r.get(db, ResearchProject, project_id)
    counts = dict(db.execute(select(ResearchTopic.status, func.count()).where(ResearchTopic.project_id == project_id).group_by(ResearchTopic.status)).all())
    current = db.get(ResearchProjectSummary, p.current_summary_id) if p.current_summary_id else None
    from src.research.workbench import project_counts
    from src.research.workspace import list_workspace_topics
    previews = {key: list_workspace_topics(db, limit=3, view=view, project_id=project_id)['items'] for key, view in [('attention', 'attention'), ('progressing', 'running'), ('conclusions', 'completed')]}
    previews['conclusions'] = [item for item in previews['conclusions'] if item['conclusion_preview']]
    return {'project': {**r.row(p), **project_counts(db, [project_id]).get(project_id, {'topic_count': 0, 'attention_count': 0, 'progressing_count': 0})}, 'counts': counts, 'previews': previews,
            'current_summary': summary_projection(db, current) if current else None}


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
    return r.bounded({'project': background(db, project_id), 'current_summary': preview, 'topic_count': db.scalar(select(func.count()).select_from(ResearchTopic).where(ResearchTopic.project_id == project_id)),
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
        d = workspace.detail(db, t['id'])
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
    require_active(db, project_id)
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
        revision = (db.scalar(select(func.max(ResearchProjectSummary.revision)).where(ResearchProjectSummary.project_id == project_id)) or 0) + 1
        item = ResearchProjectSummary(project_id=project_id, revision=revision, project_revision=p.revision, turn_id=turn.id,
            content=payload.model_dump(), sources=sources, evidence_fingerprint=fingerprint(db, project_id))
        db.add(item); db.flush(); p.current_summary_id = item.id
        from src.codex.service import event
        event(db, project_id, 'project_summary_saved', {'summary_id': item.id}, turn.id)
        return summary_projection(db, item)
    return r.mutation(db, f'save_project_summary:{project_id}', key, payload.model_dump(), action)


def turn_visibility(db, turn):
    conversation = db.get(CodexConversation, turn.conversation_id)
    if not conversation or not conversation.project_id:
        return None
    refs = set(turn.context_manifest.get('sources', {})) | set(turn.context_manifest.get('context_sources', []))
    for uri in refs:
        try: read_evidence(db, conversation.project_id, uri, record=False)
        except r.ResearchError as exc: return exc.code
    return None
