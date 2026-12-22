"""Human review, immutable provenance, bounded cross-project discovery."""
import re
from sqlalchemy import func, select
from src.codex.scope import actor, check_active
from src.models.tables import ResearchTopic, ResearchConclusion, ResearchPlan, ResearchExperiment, ResearchStep, CodexTurn
from src.knowledge.models import KnowledgeItem, KnowledgeRevision, KnowledgeAsset, KnowledgeJob
from src.research import service as r, projects
from src.knowledge import assets


_COMMON_TERMS = set('the and for how with can please does from research strategy backtest test study quant analyze analysis help what'.split()) | {
    '研究', '策略', '回测', '如何', '什么', '可以', '当前', '结果', '数据', '进行', '分析', '需要', '我们', '使用', '平台', '一个', '这个', '是否', '提高', '优化', '帮助', '相关', '课题', '测试'}


def _terms(value):
    """Literal English words and Chinese bigrams, without a model or tokenizer."""
    text = value.casefold()
    words = {x for x in re.findall(r'[a-z0-9]+', text) if len(x) >= 2}
    for phrase in re.findall(r'[\u3400-\u9fff]+', text):
        words.update(phrase[index:index+2] for index in range(len(phrase)-1))
    return words - _COMMON_TERMS


def _text_score(rev, terms):
    score = 0
    for text, weight in ((rev.title, 4), (rev.summary, 2), (' '.join(rev.tags), 5)):
        words = _terms(text)
        score += sum(term in words or (term.isascii() and len(term) >= 3 and any(term in word for word in words))
            for term in terms) * weight
    return score


def _markets(value):
    text = value.casefold(); words = set(re.findall(r'[a-z0-9]+', text)); result = set()
    if words & {'us', 'usa', 'nyse', 'nasdaq', 'sp500'} or any(x in text for x in ('美股', '美国')): result.add('us')
    if words & {'cn', 'china', 'ashare'} or any(x in text for x in ('a股', 'a-share', 'a_share', '中国', '沪深', '上证')): result.add('cn')
    return result


def _strategy_types(value):
    text = value.casefold(); words = set(re.findall(r'[a-z0-9]+', text)); result = set()
    if words & {'sr', 'resistance'} or any(x in text for x in ('支撑', '压力')): result.add('support_resistance')
    if 'trend' in words or '趋势' in text: result.add('trend')
    return result


def human():
    projects.human_only()


def source_value(db, source):
    if source['kind'] == 'asset':
        item = r.get(db, KnowledgeAsset, source['asset_id']); assets.verify(item)
        return dict(sha256=item.sha256, pages=source.get('pages', []))
    # Global knowledge exposes only reviewed synthesis. It never grants the caller
    # membership in the source project or access to private research attachments.
    topic = r.get(db, ResearchTopic, source['topic_id'])
    return projects.read_evidence(db, topic.project_id, source['uri'], record=False)


def _source_uris(db, topic):
    if db.scalar(select(ResearchConclusion.id).where(ResearchConclusion.topic_id == topic.id)):
        uris = [f'quant://research/{topic.id}/conclusion']
    else:
        uris = [f'quant://experiment/{identity}/summary' for identity in db.scalars(select(ResearchExperiment.id)
            .where(ResearchExperiment.research_topic_id == topic.id, ResearchExperiment.status.in_(r.TERMINAL))
            .order_by(ResearchExperiment.finished_at.desc(), ResearchExperiment.id))]
        uris.extend(f'quant://study/{item.id}/summary' for item in db.scalars(select(ResearchStep)
            .where(ResearchStep.topic_id == topic.id, ResearchStep.status.in_(['completed', 'failed']))
            .order_by(ResearchStep.completed_at.desc(), ResearchStep.id)) if item.output_manifest.get('study_result'))
    return uris


def source(db, topic):
    errors = []
    project_id = projects.visible_id(db, topic.project_id)
    for uri in _source_uris(db, topic):
        value = dict(kind='research', uri=uri, project_id=project_id, topic_id=topic.id)
        try: current = source_value(db, value)
        except r.ResearchError as exc:
            if uri.endswith('/conclusion'): raise
            errors.append(exc)
            continue
        value['fingerprint'] = r.canonical_hash(r.json_value(current))
        return value
    if errors: raise next((error for error in errors if error.code == 'sealed_holdout'), errors[0])
    raise r.ResearchError('no_research_sources', 'No visible saved conclusion or terminal result is available', 404)


def source_state(db, sources):
    stale = False
    for item in sources:
        try:
            current = r.canonical_hash(r.json_value(source_value(db, item)))
        except r.ResearchError as exc:
            return exc.code
        stale = stale or current != item['fingerprint']
    return 'source_changed' if stale else None


def fingerprint(sources):
    return r.canonical_hash(sources)


def revision(db, item, number=None):
    result = db.scalar(select(KnowledgeRevision).where(KnowledgeRevision.item_id == item.id,
        KnowledgeRevision.revision == (number or item.current_revision)))
    if not result: raise r.ResearchError('not_found', 'Knowledge revision does not exist', 404)
    return result


def project(db, item, rev, full=False):
    reason = source_state(db, rev.sources)
    hidden = reason is not None and reason != 'source_changed'
    status = 'withdrawn' if item.withdrawn_at else ('unavailable' if hidden else 'stale' if reason else rev.status)
    result = dict(id=item.id, kind=item.kind, title='Unavailable knowledge' if hidden else rev.title,
        summary='' if hidden else rev.summary, status=status, current_revision=item.current_revision,
        published_revision=item.published_revision, revision=rev.revision,
        source_project_id=item.source_project_id, source_topic_id=item.source_topic_id, asset_id=item.asset_id,
        source_fingerprint=rev.source_fingerprint, unavailable_reason=reason,
        created_at=rev.created_at, updated_at=item.updated_at)
    if full:
        result.update(content=None if hidden else rev.content, applicability='' if hidden else rev.applicability,
            limitations='' if hidden else rev.limitations, strategy_types=[] if hidden else rev.strategy_types,
            coverage_note='' if hidden else rev.coverage_note,
            conflicts_with=[] if hidden else rev.conflicts_with,
            tags=[] if hidden else rev.tags, sources=[] if hidden else rev.sources,
            review_reason=rev.review_reason, withdrawal_reason=item.withdrawal_reason)
    return result


def list_items(db, q='', kind=None, status=None, source_project_id=None, strategy_type=None, limit=20, offset=0, published=False):
    stmt = select(KnowledgeItem, KnowledgeRevision).join(KnowledgeRevision,
        (KnowledgeRevision.item_id == KnowledgeItem.id) & (KnowledgeRevision.revision ==
        (KnowledgeItem.published_revision if published else KnowledgeItem.current_revision)))
    if published: stmt = stmt.where(KnowledgeItem.withdrawn_at.is_(None), KnowledgeRevision.status == 'published')
    if kind: stmt = stmt.where(KnowledgeItem.kind == kind)
    if source_project_id:
        projects.require_public(db, source_project_id)
        stmt = stmt.where(KnowledgeItem.source_project_id == source_project_id)
    rows = db.execute(stmt.order_by(KnowledgeItem.updated_at.desc(), KnowledgeItem.id)).all()
    # Visibility and effective status depend on live evidence. Filter before paging,
    # so sealed sources cannot leak through the count or leave sparse result pages.
    values = []
    terms = _terms(q)
    for item, rev in rows:
        if strategy_type and strategy_type not in rev.strategy_types: continue
        score = _text_score(rev, terms) if q else 0
        if q and score == 0: continue
        value = project(db, item, rev)
        if published and value['status'] != 'published': continue
        if status and value['status'] != status: continue
        values.append((score, value))
    values.sort(key=lambda pair: -pair[0])
    values = [value for _, value in values]
    return dict(items=values[offset:offset+limit], total=len(values), limit=limit, offset=offset)


def detail(db, identity, number=None):
    item = r.get(db, KnowledgeItem, identity)
    return project(db, item, revision(db, item, number), True)


def revisions(db, identity, limit=20, offset=0):
    item = r.get(db, KnowledgeItem, identity)
    stmt = select(KnowledgeRevision).where(KnowledgeRevision.item_id == identity)
    rows = db.scalars(stmt.order_by(KnowledgeRevision.revision.desc()).limit(limit).offset(offset))
    return dict(items=[project(db, item, x) for x in rows], total=db.scalar(select(func.count()).select_from(stmt.subquery())), limit=limit, offset=offset)


def add_revision(db, item, content, sources, job_id=None, turn_id=None, coverage_note=''):
    for identity in content.conflicts_with:
        other = r.get(db, KnowledgeItem, str(identity))
        if other.id == item.id or not other.published_revision or other.withdrawn_at:
            raise r.ResearchError('invalid_knowledge_conflict', 'A conflict must reference another published knowledge item', 422)
    value = KnowledgeRevision(item_id=item.id, revision=item.current_revision, **content.model_dump(mode='json'),
        sources=sources, source_fingerprint=fingerprint(sources), job_id=job_id, turn_id=turn_id, coverage_note=coverage_note)
    db.add(value); db.flush(); return value


def create(db, payload, key):
    human()
    def action():
        item = KnowledgeItem(kind=payload.kind); db.add(item); db.flush()
        from src.knowledge.schemas import KnowledgeContent
        add_revision(db, item, KnowledgeContent.model_validate(payload.model_dump(exclude={'kind'})), [])
        return detail(db, item.id)
    return r.mutation(db, 'knowledge_create', key, payload.model_dump(mode='json'), action)


def edit(db, identity, payload, key):
    human(); projects.scope_lock(db)
    def action():
        item = r.get(db, KnowledgeItem, identity, lock=True)
        if payload.base_revision != item.current_revision: raise r.ResearchError('knowledge_changed', 'Reload the latest revision')
        previous = revision(db, item)
        reason = source_state(db, previous.sources)
        if reason: raise r.ResearchError(reason, 'Re-extract changed or unavailable sources before editing')
        item.current_revision += 1
        from src.knowledge.schemas import KnowledgeContent
        add_revision(db, item, KnowledgeContent.model_validate(payload.model_dump(exclude={'base_revision'})), previous.sources, coverage_note=previous.coverage_note)
        return detail(db, identity)
    return r.mutation(db, f'knowledge_edit:{identity}', key, payload.model_dump(mode='json'), action)


def review(db, identity, number, payload, key):
    human(); projects.scope_lock(db)
    def action():
        item = r.get(db, KnowledgeItem, identity, lock=True); rev = revision(db, item, number)
        if rev.status != 'pending_review' or number != item.current_revision:
            raise r.ResearchError('knowledge_changed', 'Review only the latest pending revision')
        if rev.source_fingerprint != payload.expected_source_fingerprint:
            raise r.ResearchError('source_changed', 'Reload the source fingerprint before reviewing')
        reason = source_state(db, rev.sources)
        if reason: raise r.ResearchError(reason, 'Sources are changed or unavailable; extract a fresh draft')
        from src.codex.service import now
        rev.reviewed_at = now(); rev.review_reason = payload.reason
        rev.status = 'published' if payload.decision == 'approve' else 'rejected'
        if payload.decision == 'approve':
            if item.published_revision:
                previous = revision(db, item, item.published_revision)
                if previous.id != rev.id: previous.status = 'superseded'
            item.published_revision = rev.revision; item.withdrawn_at = None; item.withdrawal_reason = None
        db.flush(); return detail(db, identity, number)
    return r.mutation(db, f'knowledge_review:{identity}:{number}', key, payload.model_dump(), action)


def withdraw(db, identity, payload, key):
    human(); projects.scope_lock(db)
    def action():
        item = r.get(db, KnowledgeItem, identity, lock=True)
        if item.current_revision != payload.revision: raise r.ResearchError('knowledge_changed', 'Reload before withdrawal')
        from src.codex.service import now
        item.withdrawn_at = now(); item.withdrawal_reason = payload.reason
        return detail(db, identity)
    return r.mutation(db, f'knowledge_withdraw:{identity}', key, payload.model_dump(), action)


def search(db, payload):
    identity = actor.get()
    turn = check_active(db, identity)[1] if identity and not identity.get('human') else None
    plan = db.get(ResearchPlan, turn.plan_id) if turn and turn.plan_id else None
    if plan and plan.approved_at:
        rows = []
        for ref in plan.snapshot.get('knowledge_refs', []):
            item = r.get(db, KnowledgeItem, ref['id']); rev = revision(db, item, ref['revision'])
            if validate_refs(db, [ref]): continue
            if payload.kind and item.kind != payload.kind: continue
            if payload.strategy_type and payload.strategy_type not in rev.strategy_types: continue
            if payload.q and not _text_score(rev, _terms(payload.q)): continue
            rows.append(project(db, item, rev))
        return dict(items=rows[payload.offset:payload.offset+payload.limit], total=len(rows), limit=payload.limit, offset=payload.offset)
    values = list_items(db, payload.q, payload.kind, source_project_id=None,
        strategy_type=payload.strategy_type, limit=payload.limit, offset=payload.offset, published=True)
    if identity and not identity.get('human'):
        frozen = turn.context_manifest.get('knowledge_refs')
        manifest = dict(turn.context_manifest)
        refs = {(x['id'], x['revision']): x for x in frozen or []}
        refs.update({(x['id'], x['revision']): {key: x[key] for key in ('id', 'revision', 'source_fingerprint')} for x in values['items']})
        if len(refs) > 40: raise r.ResearchError('knowledge_limit', 'Use at most forty knowledge references per turn', 422)
        turn.context_manifest = {**manifest, 'knowledge_refs': list(refs.values())}
        db.flush()
    return values


def read(db, payload):
    item = r.get(db, KnowledgeItem, str(payload.item_id)); rev = revision(db, item, payload.revision)
    if item.withdrawn_at or rev.status not in {'published', 'superseded'}:
        raise r.ResearchError('knowledge_unpublished', 'Only human-published knowledge is available to research', 403)
    reason = source_state(db, rev.sources)
    if reason: raise r.ResearchError(reason, 'Knowledge sources changed or became unavailable', 403)
    identity = actor.get()
    if identity and not identity.get('human'):
        _, turn = check_active(db, identity)
        refs = turn.context_manifest.get('knowledge_refs', [])
        if not any(x['id'] == item.id and x['revision'] == rev.revision and x['source_fingerprint'] == rev.source_fingerprint for x in refs):
            raise r.ResearchError('knowledge_not_frozen', 'Search for knowledge before reading; approved research uses its frozen revisions', 403)
        reads = list(turn.context_manifest.get('knowledge_reads', []))
        record = next((entry for entry in reads if entry['id'] == item.id and entry['revision'] == rev.revision), None)
        start, end = min(payload.offset, len(rev.content)), min(payload.offset+payload.limit, len(rev.content))
        if start < end:
            ranges = sorted([*(record.get('read_ranges', []) if record else []), [start, end]])
            merged = []
            for first, last in ranges:
                if merged and first <= merged[-1][1]: merged[-1][1] = max(merged[-1][1], last)
                else: merged.append([first, last])
            updated = dict(id=item.id, revision=rev.revision, source_fingerprint=rev.source_fingerprint, read_ranges=merged)
            reads = [updated if entry is record else entry for entry in reads] if record else [*reads, updated]
        turn.context_manifest = {**turn.context_manifest, 'knowledge_reads': reads}
        db.flush()
    output = project(db, item, rev, True)
    output.update(content=rev.content[payload.offset:payload.offset+payload.limit], offset=payload.offset,
        total_chars=len(rev.content), next_offset=payload.offset+payload.limit if payload.offset+payload.limit < len(rev.content) else None,
        uri=f'quant://knowledge/{item.id}/{rev.revision}')
    return output


def validate_refs(db, refs):
    for entry in refs:
        item = r.get(db, KnowledgeItem, entry['id']); rev = revision(db, item, entry['revision'])
        if item.withdrawn_at or rev.status not in {'published', 'superseded'}: return 'knowledge_unpublished'
        if rev.source_fingerprint != entry['source_fingerprint']: return 'source_changed'
        reason = source_state(db, rev.sources)
        if reason: return reason
    return None


def freeze_plan(db, plan_id, turn):
    plan = r.get(db, ResearchPlan, plan_id)
    refs = turn.context_manifest.get('knowledge_reads', [])
    reason = validate_refs(db, refs)
    if reason: raise r.ResearchError(reason, 'Knowledge changed before the plan was saved')
    plan.snapshot = {**plan.snapshot, 'knowledge_refs': refs}


def context_directory(db, turn):
    refs = turn.context_manifest.get('knowledge_refs', [])
    result = []
    for ref in refs:
        item = r.get(db, KnowledgeItem, ref['id']); rev = revision(db, item, ref['revision'])
        reason = validate_refs(db, [ref])
        result.append(dict(**ref, title='' if reason else rev.title, summary='' if reason else rev.summary[:240],
            unavailable_reason=reason, read_tool='read_knowledge'))
    return result


def prefetch(db, turn):
    """A small shared directory; full content is read only on demand."""
    plan = db.get(ResearchPlan, turn.plan_id) if turn.plan_id else None
    if plan and plan.approved_at: return
    if 'knowledge_refs' in turn.context_manifest: return
    from src.models.tables import CodexConversation
    c = r.get(db, CodexConversation, turn.conversation_id)
    topic = db.get(ResearchTopic, c.topic_id) if c.topic_id else None
    current_plan = db.get(ResearchPlan, topic.current_plan_id) if topic and topic.current_plan_id else None
    from src.models.tables import ResearchProject
    from src.research.projects import project_for_turn
    owner = db.get(ResearchProject, topic.project_id if topic else project_for_turn(db, c, turn))
    from src.research.history import visible_kind
    request = '' if visible_kind(db, turn) == 'handoff' else turn.user_text
    query = ' '.join(value for value in (request, topic.question if topic else '',
        owner.goal if owner else '', owner.scope if owner else '') if value)
    types = _strategy_types(query)
    if current_plan and current_plan.spec.get('strategy_type'): types.add(current_plan.spec['strategy_type'])
    if topic and (topic.baseline_snapshot or {}).get('strategy_type'): types.add(topic.baseline_snapshot['strategy_type'])
    if topic:
        if topic.source.get('strategy_type'): types.add(topic.source['strategy_type'])
        for subject in topic.creation_context.get('subjects', []):
            strategy_type = subject.get('strategy_type') or subject.get('strategy_snapshot', {}).get('strategy_type')
            if strategy_type: types.add(strategy_type)
    terms = _terms(query) - {'us', 'usa', 'market', 'cn', 'china', 'nyse', 'nasdaq', 'sp500', '美国', '美股', '中国', '沪深', '上证', '全球'}
    markets = _markets(query)
    stmt = select(KnowledgeItem, KnowledgeRevision).join(KnowledgeRevision,
        (KnowledgeRevision.item_id == KnowledgeItem.id) & (KnowledgeRevision.revision == KnowledgeItem.published_revision))
    rows = db.execute(stmt.where(KnowledgeItem.withdrawn_at.is_(None), KnowledgeRevision.status == 'published')
        .order_by(KnowledgeItem.updated_at.desc(), KnowledgeItem.id)).all()
    candidates = []
    for item, rev in rows:
        tagged_markets = _markets(' '.join(rev.tags))
        if markets and tagged_markets and not markets & tagged_markets: continue
        score = _text_score(rev, terms) + 6 * bool(types & set(rev.strategy_types))
        if score > 0:
            if markets & tagged_markets: score += 4
            candidates.append((score, item, rev))
    candidates.sort(key=lambda entry: -entry[0])
    values = []
    for _, item, rev in candidates:
        value = project(db, item, rev)
        if value['status'] == 'published': values.append(value)
        if len(values) == 5: break
    turn.context_manifest = {**turn.context_manifest, 'knowledge_refs': [
        {key: value[key] for key in ('id', 'revision', 'source_fingerprint')} for value in values]}


def project_counts(db, project_id):
    counts = dict(pending_review=0, published=0, stale=0, unprocessed_sources=0)
    # limit=0 is a count request; no arbitrary first-page ceiling.
    rows = db.scalars(select(KnowledgeItem).where(KnowledgeItem.source_project_id == project_id))
    for item in rows:
        status = project(db, item, revision(db, item))['status']
        if status == 'pending_review': counts['pending_review'] += 1
        stale = status == 'stale'
        if item.published_revision:
            published = project(db, item, revision(db, item, item.published_revision))['status']
            if published == 'published': counts['published'] += 1
            stale = stale or published == 'stale'
        if stale: counts['stale'] += 1
    from src.knowledge.extraction import history_candidates
    counts['unprocessed_sources'] = history_candidates(db, project_id, 0, 0, only_unprocessed=True)['total']
    return counts
