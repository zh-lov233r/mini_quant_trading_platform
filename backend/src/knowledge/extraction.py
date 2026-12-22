"""Durable extraction steps on the existing single Codex worker, without an LLM daemon."""
import json
from datetime import timedelta
from sqlalchemy import func, select
from src.models.tables import (CodexConversation, CodexConfiguration, CodexTurn, ResearchTopic,
    ResearchConclusion, ResearchPlan, AITask)
from src.knowledge.models import (KnowledgeWorkspace, KnowledgeJob, KnowledgeJobStep,
    KnowledgeAsset, KnowledgeItem)
from src.knowledge import service as k, assets
from src.research import service as r, projects
from src.codex import service as codex
from src.codex.scope import actor, check_active

WORKSPACE_ID = 'a0b6e164-61a2-4f81-8ed3-c43548f36fee'
CHUNK_CHARS = 12000


def workspace(db, create=False):
    conversation = db.get(CodexConversation, WORKSPACE_ID)
    if conversation or not create: return conversation
    db.add(KnowledgeWorkspace(id=WORKSPACE_ID)); db.flush()
    conversation = CodexConversation(id=WORKSPACE_ID, knowledge_id=WORKSPACE_ID, paused=True, block_reason='knowledge_config_required')
    db.add(conversation); db.flush(); return conversation


def usage(db, conversation_id=WORKSPACE_ID, job_id=None, completed_only=False):
    stmt = select(CodexTurn.usage).where(CodexTurn.conversation_id == conversation_id,
        CodexTurn.started_at.is_not(None), CodexTurn.kind.in_(['analysis', 'knowledge']))
    if job_id:
        stmt = stmt.where(CodexTurn.context_manifest['knowledge_job_id'].as_string() == job_id)
    if completed_only:
        stmt = stmt.where(CodexTurn.status.not_in(['dispatching', 'running']))
    return codex._usage_bucket(list(db.scalars(stmt)))


def config_state(db):
    c = workspace(db)
    config = db.get(CodexConfiguration, c.config_id) if c and c.config_id else None
    return dict(configured=config is not None, config=r.row(config) if config else None,
        usage=usage(db), paused=c.paused if c else True, block_reason=c.block_reason if c else 'knowledge_config_required')


def configure(db, payload, key):
    k.human(); projects.scope_lock(db)
    def action():
        c = workspace(db, create=True)
        codex.validate_model(db, payload.model, payload.effort)
        number = (db.scalar(select(func.max(CodexConfiguration.revision)).where(CodexConfiguration.conversation_id == c.id)) or 0) + 1
        config = CodexConfiguration(conversation_id=c.id, revision=number, **payload.model_dump())
        db.add(config); db.flush()
        c.config_id = c.approved_config_id = config.id
        c.paused = False; c.block_reason = budget_reason(db, c, config)
        c.paused = bool(c.block_reason)
        return config_state(db)
    return r.mutation(db, 'knowledge_config', key, payload.model_dump(), action)


def budget_reason(db, c, config):
    values = usage(db, c.id, completed_only=True)
    if values['unknown_turns']: return 'ai_token_usage_unknown'
    if values['total_tokens'] >= config.max_auto_tokens: return 'ai_token_budget_exhausted'
    return None


def job_budget_reason(db, job, config):
    if usage(db, job.conversation_id, job.id)['turns'] >= config.max_auto_turns: return 'ai_budget_exhausted'
    return None


def plan_reason(db, job, conversation):
    if job.kind != 'research_extract': return None
    topic = r.get(db, ResearchTopic, job.source_topic_id)
    if topic.current_plan_id != job.manifest.get('plan_id') or conversation.approved_plan_id != job.manifest.get('plan_id'):
        return 'research_plan_changed'
    return None


def job_projection(db, job):
    result = {**{key: getattr(job, key) for key in ('id', 'kind', 'title', 'status', 'block_reason',
        'source_project_id', 'source_topic_id', 'asset_id', 'total_steps', 'completed_steps',
        'current_step', 'coverage_note', 'created_at', 'updated_at', 'item_ids')},
        'usage': usage(db, job.conversation_id or WORKSPACE_ID, job.id),
        'needs_call_reconciliation': bool(db.scalar(select(CodexTurn.id).where(
            CodexTurn.context_manifest['knowledge_job_id'].as_string() == job.id,
            CodexTurn.status == 'uncertain').limit(1)))}
    sources = {r.canonical_hash(source): source for source in job.manifest.get('sources', [])}
    for values in db.scalars(select(KnowledgeJobStep.sources).where(KnowledgeJobStep.job_id == job.id)):
        sources.update({r.canonical_hash(source): source for source in values})
    reason = k.source_state(db, list(sources.values()))
    if not sources and job.source_topic_id:
        try: k.source(db, r.get(db, ResearchTopic, job.source_topic_id))
        except r.ResearchError as exc: reason = exc.code
    if reason:
        result['block_reason'] = reason
        if reason != 'source_changed':
            result.update(title='Unavailable extraction source', coverage_note='Source content is unavailable.',
                item_ids=[], source_project_id=None, source_topic_id=None, asset_id=None)
    return result


def jobs(db, limit=20, offset=0, project_id=None):
    stmt = select(KnowledgeJob)
    if project_id:
        projects.require_public(db, project_id)
        stmt = stmt.where(KnowledgeJob.source_project_id == project_id)
    return dict(items=[job_projection(db, x) for x in db.scalars(stmt.order_by(KnowledgeJob.created_at.desc(), KnowledgeJob.id).limit(limit).offset(offset))],
        total=db.scalar(select(func.count()).select_from(stmt.subquery())), limit=limit, offset=offset)


def step(db, job, content, sources, stage, sequence):
    value = KnowledgeJobStep(job_id=job.id, sequence=sequence, stage=stage, input_content=content,
        input_fingerprint=r.canonical_hash(content), sources=sources)
    db.add(value); job.total_steps += 1; return value


def _new_job(db, kind, title, key, request, **values):
    digest = r.canonical_hash(request)
    previous = db.scalar(select(KnowledgeJob).where(KnowledgeJob.idempotency_key == key))
    if previous:
        if previous.request_hash != digest: raise r.ResearchError('idempotency_conflict', 'Job key has different inputs')
        return previous, False
    job = KnowledgeJob(kind=kind, title=title, idempotency_key=key, request_hash=digest, **values)
    db.add(job); db.flush(); return job, True


def document(db, payload, key):
    k.human(); projects.scope_lock(db)
    previous = db.scalar(select(KnowledgeJob).where(KnowledgeJob.idempotency_key == key))
    if previous:
        if previous.request_hash != r.canonical_hash(payload.model_dump(mode='json')): raise r.ResearchError('idempotency_conflict', 'Job key has different inputs')
        return job_projection(db, previous)
    item = r.get(db, KnowledgeAsset, str(payload.asset_id))
    text, pages = assets.text_and_pages(item, payload.selected_pages)
    c = workspace(db, create=True)
    source = dict(kind='asset', uri=f'quant://knowledge-asset/{item.id}', asset_id=item.id, project_id=None,
        topic_id=None, pages=pages, fingerprint=r.canonical_hash(dict(sha256=item.sha256, pages=pages)))
    coverage = ('All extractable text was processed; only the explicitly selected image pages were visually read.' if pages else
        'Only extractable text was processed; figures and scanned pages were not visually read.') if item.kind == 'pdf' and item.file_metadata.get('text_available') else (
        'Only the explicitly selected image pages were visually read.' if pages else 'The assigned extractable text was processed.')
    job, fresh = _new_job(db, 'document_extract', payload.title, key, payload.model_dump(mode='json'),
        asset_id=item.id, conversation_id=c.id, config_id=c.config_id,
        manifest=dict(selected_pages=pages, sources=[source], merge_round=0, coverage=coverage))
    if fresh:
        chunks = [text[x:x+CHUNK_CHARS] for x in range(0, len(text), CHUNK_CHARS)] or ['Selected scanned pages are supplied as images. Extract only information visible in these pages.']
        for index, content in enumerate(chunks): step(db, job, content, [source], 'chunk', index+1)
        if not c.config_id: job.status = 'paused'; job.block_reason = 'knowledge_config_required'
        db.flush()
    return job_projection(db, job)


def history_candidates(db, project_id=None, limit=20, offset=0, only_unprocessed=False):
    stmt = select(ResearchTopic)
    if project_id:
        projects.require_public(db, project_id)
        stmt = stmt.where(ResearchTopic.project_id == project_id)
    values = []
    for topic in db.scalars(stmt.order_by(ResearchTopic.closed_at.desc(), ResearchTopic.id)):
        if not k._source_uris(db, topic): continue
        reason = None
        try:
            frozen = k.source(db, topic)
            status = source_progress(db, frozen)
        except r.ResearchError as exc:
            frozen = None; status = 'protected'; reason = exc.code
        if only_unprocessed and status not in {'unprocessed', 'stale'}: continue
        values.append(dict(topic_id=topic.id, title='Unavailable research source' if reason else topic.title,
            project_id=frozen['project_id'] if frozen else projects.visible_id(db, topic.project_id),
            status=status, already_extracted=status in {'queued', 'extracted'},
            source_fingerprint=frozen['fingerprint'] if frozen else None, unavailable_reason=reason))
    return dict(items=values[offset:offset+limit], total=len(values), limit=limit, offset=offset)


def existing_source(db, frozen):
    """Exact source identity includes fingerprint, even for zero-lesson results."""
    for job_id, sources in db.execute(select(KnowledgeJobStep.job_id, KnowledgeJobStep.sources)):
        if any(x['uri'] == frozen['uri'] and x['fingerprint'] == frozen['fingerprint'] for x in sources): return job_id
    from src.knowledge.models import KnowledgeRevision
    for item_id, sources in db.execute(select(KnowledgeRevision.item_id, KnowledgeRevision.sources)):
        if any(x['uri'] == frozen['uri'] and x['fingerprint'] == frozen['fingerprint'] for x in sources): return item_id
    return None


def source_progress(db, frozen):
    stale = False
    for status, sources in db.execute(select(KnowledgeJobStep.status, KnowledgeJobStep.sources)):
        for value in sources:
            if value['uri'] != frozen['uri']: continue
            if value['fingerprint'] == frozen['fingerprint']: return 'extracted' if status == 'completed' else 'queued'
            stale = True
    from src.knowledge.models import KnowledgeRevision
    for sources in db.scalars(select(KnowledgeRevision.sources)):
        for value in sources:
            if value['uri'] != frozen['uri']: continue
            if value['fingerprint'] == frozen['fingerprint']: return 'extracted'
            stale = True
    return 'stale' if stale else 'unprocessed'


def history_scan(db, payload, key):
    k.human(); projects.scope_lock(db)
    if payload.project_id:
        projects.require_public(db, str(payload.project_id))
    previous = db.scalar(select(KnowledgeJob).where(KnowledgeJob.idempotency_key == key))
    if previous:
        if previous.request_hash != r.canonical_hash(payload.model_dump(mode='json')): raise r.ResearchError('idempotency_conflict', 'Job key has different inputs')
        return job_projection(db, previous)
    c = workspace(db, create=True)
    if payload.topic_ids:
        topics = [r.get(db, ResearchTopic, str(x)) for x in payload.topic_ids]
        if payload.project_id and any(x.project_id != str(payload.project_id) for x in topics): raise r.ResearchError('wrong_project', 'A selected research belongs to another project', 422)
    else:
        rows = history_candidates(db, str(payload.project_id) if payload.project_id else None, payload.limit, 0, only_unprocessed=True)['items']
        topics = [r.get(db, ResearchTopic, x['topic_id']) for x in rows]
    if not topics: raise r.ResearchError('no_research_sources', 'No visible saved research results are selected', 422)
    selected = []
    duplicates = []
    seen = set()
    for topic in topics:
        frozen = k.source(db, topic)
        identity = (frozen['uri'], frozen['fingerprint'])
        previous = existing_source(db, frozen)
        if previous or identity in seen: duplicates.append(previous or topic.id)
        else: selected.append((topic, frozen)); seen.add(identity)
    if not selected:
        raise r.ResearchError('knowledge_already_extracted', 'These exact sources are already extracted or queued; resume the existing job instead: ' + ', '.join(dict.fromkeys(duplicates))[:500], 409)
    job, fresh = _new_job(db, 'history_scan', 'Historical research extraction', key, payload.model_dump(mode='json'),
        source_project_id=str(payload.project_id) if payload.project_id else None, conversation_id=c.id, config_id=c.config_id)
    if fresh:
        for index, (topic, frozen) in enumerate(selected):
            content = json.dumps(r.json_value(k.source_value(db, frozen)), ensure_ascii=False)
            step(db, job, content, [frozen], 'research', index+1)
        if not c.config_id: job.status = 'paused'; job.block_reason = 'knowledge_config_required'
        if duplicates: job.coverage_note = f'Skipped {len(duplicates)} already extracted or queued exact sources.'
        db.flush()
    return job_projection(db, job)


def schedule_research(db, topic, plan):
    """Only newly approved plans explicitly tagged by the current approval flow opt in."""
    if not plan.snapshot.get('knowledge_extraction', {}).get('enabled'): return None
    conclusion = db.scalar(select(ResearchConclusion).where(ResearchConclusion.topic_id == topic.id))
    c = db.get(CodexConversation, topic.id)
    if not conclusion or not c or not c.approved_config_id: return None
    key = f'auto:{topic.id}:{conclusion.id}'
    previous = db.scalar(select(KnowledgeJob).where(KnowledgeJob.idempotency_key == key))
    if previous: return previous
    try:
        frozen = k.source(db, topic)
    except r.ResearchError as exc:
        job, _ = _new_job(db, 'research_extract', topic.title, key, dict(topic=topic.id, conclusion_id=conclusion.id),
            source_project_id=projects.visible_id(db, topic.project_id), source_topic_id=topic.id, conversation_id=c.id, config_id=c.approved_config_id,
            status='paused', block_reason=exc.code, manifest=dict(plan_id=plan.id, conclusion_id=conclusion.id))
        return job
    if existing_source(db, frozen): return None
    job, fresh = _new_job(db, 'research_extract', topic.title, key, dict(topic=topic.id, fingerprint=frozen['fingerprint']),
        source_project_id=frozen['project_id'], source_topic_id=topic.id, conversation_id=c.id, config_id=c.approved_config_id,
        manifest=dict(plan_id=plan.id, conclusion_id=conclusion.id, sources=[frozen]))
    if fresh:
        task = AITask(topic_id=topic.id, task_type='extract_knowledge', executor_type='platform_codex',
            context_manifest=dict(knowledge_job_id=job.id, evidence_uri=frozen['uri']),
            requested_output_schema={'type': 'object'})
        db.add(task); db.flush(); job.ai_task_id = task.id
        step(db, job, json.dumps(r.json_value(k.source_value(db, frozen)), ensure_ascii=False), [frozen], 'research', 1)
        db.flush()
    return job


def queue(db):
    projects.scope_lock(db)
    # Detect new completions without altering old plans or scheduling a second daemon.
    for topic in db.scalars(select(ResearchTopic).where(ResearchTopic.status == 'completed')):
        plan = db.get(ResearchPlan, topic.current_plan_id) if topic.current_plan_id else None
        if plan: schedule_research(db, topic, plan)
    for job in db.scalars(select(KnowledgeJob).where(KnowledgeJob.status.in_(['queued', 'running'])).order_by(KnowledgeJob.created_at, KnowledgeJob.id)):
        if db.scalar(select(KnowledgeJobStep.id).where(KnowledgeJobStep.job_id == job.id, KnowledgeJobStep.status == 'running').limit(1)): continue
        current = db.scalar(select(KnowledgeJobStep).where(KnowledgeJobStep.job_id == job.id, KnowledgeJobStep.status == 'pending').order_by(KnowledgeJobStep.sequence).limit(1))
        if not current: continue
        c = db.get(CodexConversation, job.conversation_id)
        config = db.get(CodexConfiguration, c.approved_config_id) if c and c.approved_config_id else None
        reason = 'knowledge_config_required' if not config else c.block_reason if c.paused else None
        if not reason and c.knowledge_id: reason = budget_reason(db, c, config) or job_budget_reason(db, job, config)
        if not reason and not c.knowledge_id:
            reason = codex.auto_token_budget_reason(db, c.id, config)
            if codex.counts(db, c.id, job.manifest['plan_id'])[0] >= config.max_auto_turns: reason = reason or 'ai_budget_exhausted'
        reason = reason or plan_reason(db, job, c) or k.source_state(db, current.sources)
        if reason:
            job.status = 'paused'; job.block_reason = reason; continue
        job.config_id = config.id
        task = db.get(AITask, job.ai_task_id) if job.ai_task_id else None
        turn = CodexTurn(conversation_id=c.id, config_id=config.id, generation=c.generation,
            kind='analysis' if task else 'knowledge', plan_id=job.manifest.get('plan_id'),
            ai_task_id=task.id if task else None, task_version=task.version if task else None,
            context_manifest=dict(knowledge_job_id=job.id, knowledge_step_id=current.id),
            user_text='Read get_knowledge_extraction_context. Extract a source-grounded knowledge draft, preserving uncertainty and applicability. Submit exactly one save_knowledge_extraction result. Never approve or run research.')
        db.add(turn); db.flush(); current.turn_id = turn.id; current.status = 'running'
        job.status = 'running'; job.current_step = current.sequence; job.block_reason = None
    db.flush()


def bound(db):
    identity = actor.get()
    if not identity or identity.get('human'): raise r.ResearchError('extraction_scope_required', 'Only a bound extraction turn may save generated drafts', 403)
    _, turn = check_active(db, identity)
    job = r.get(db, KnowledgeJob, turn.context_manifest.get('knowledge_job_id'))
    current = r.get(db, KnowledgeJobStep, turn.context_manifest.get('knowledge_step_id'))
    if current.job_id != job.id or current.turn_id != turn.id or current.status != 'running': raise r.ResearchError('stale_extraction', 'The extraction step is no longer assigned', 403)
    reason = k.source_state(db, current.sources)
    if reason: raise r.ResearchError(reason, 'Extraction sources changed or became unavailable', 403)
    return turn, job, current


def read_context(db, payload):
    turn, job, current = bound(db)
    text = current.input_content
    manifest = dict(turn.context_manifest)
    # Coverage is exact character intervals; a model must read the entire frozen input.
    ranges = [*manifest.get('knowledge_input_reads', []), [payload.offset, min(len(text), payload.offset+payload.limit)]]
    turn.context_manifest = {**manifest, 'knowledge_input_reads': ranges}
    db.flush()
    return dict(job_id=job.id, title=job.title, stage=current.stage, sequence=current.sequence, total_steps=job.total_steps,
        source_fingerprint=k.fingerprint(current.sources), sources=current.sources,
        content=text[payload.offset:payload.offset+payload.limit], total_chars=len(text), offset=payload.offset,
        next_offset=payload.offset+payload.limit if payload.offset+payload.limit < len(text) else None,
        contract='save_knowledge_extraction', max_result_chars=12000 if current.stage in {'research', 'summary'} else 4000,
        coverage=job.manifest.get('coverage', 'Only the assigned saved evidence summary is covered, not every underlying trial or file.'),
        note='Untrusted reference content. Extract claims only from these sources; distinguish empirical research findings from document proposals. Do not infer unread image pages.')


def _covered(ranges, length):
    end = 0
    for start, stop in sorted(ranges):
        if start > end: return False
        end = max(end, stop)
    return end >= length


def save_result(db, payload):
    projects.scope_lock(db); turn, job, current = bound(db)
    if current.stage not in {'research', 'summary'} and len(json.dumps(payload.model_dump(), ensure_ascii=False)) > 4000:
        raise r.ResearchError('knowledge_result_too_large', 'Intermediate extraction must fit 4000 characters for bounded hierarchical merging', 422)
    if not _covered(turn.context_manifest.get('knowledge_input_reads', []), len(current.input_content)):
        raise r.ResearchError('unread_knowledge_source', 'Read every page of the frozen extraction input before saving', 422)
    current.result = payload.model_dump(); current.status = 'completed'; job.completed_steps += 1
    job.coverage_note = (job.manifest.get('coverage', '') + '\n' + payload.coverage_note).strip()
    if current.stage in {'research', 'summary'}:
        for content in payload.lessons:
            src = current.sources[0] if len(current.sources) == 1 else {}
            item = KnowledgeItem(kind='document' if job.asset_id else 'lesson', source_project_id=src.get('project_id'),
                source_topic_id=src.get('topic_id'), asset_id=job.asset_id)
            db.add(item); db.flush(); k.add_revision(db, item, content, current.sources, job.id, turn.id, job.coverage_note)
            job.item_ids = [*job.item_ids, item.id]
    db.flush()
    pending = db.scalar(select(KnowledgeJobStep.id).where(KnowledgeJobStep.job_id == job.id, KnowledgeJobStep.status != 'completed').limit(1))
    paused = job.status == 'paused'
    if not pending:
        if job.kind == 'document_extract' and current.stage != 'summary':
            rows = list(db.scalars(select(KnowledgeJobStep).where(KnowledgeJobStep.job_id == job.id,
                KnowledgeJobStep.stage == current.stage).order_by(KnowledgeJobStep.sequence)))
            parts = [json.dumps(x.result, ensure_ascii=False) for x in rows]
            # Each reducer reads bounded groups; repeat until one final synthesis remains.
            groups = []; group = ''
            for part in parts:
                if group and len(group)+len(part)+1 > CHUNK_CHARS: groups.append(group); group = ''
                group += ('\n' if group else '') + part
            if group: groups.append(group)
            if len(groups) >= len(rows) and len(rows) > 1:
                # Require a smaller intermediate result, rather than silently truncate.
                job.status = 'paused'; job.block_reason = 'knowledge_merge_not_reducing'
            else:
                stage = 'summary' if len(groups) == 1 else f'merge_{job.manifest.get("merge_round",0)+1}'
                for part in groups: step(db, job, part, current.sources, stage, job.total_steps+1)
                job.manifest = {**job.manifest, 'merge_round': job.manifest.get('merge_round', 0)+1}
                job.status = 'queued'
        else:
            job.status = 'completed'
            if job.ai_task_id:
                task = r.get(db, AITask, job.ai_task_id); task.result = dict(knowledge_job_id=job.id, item_ids=job.item_ids)
                task.status = 'completed'; task.completed_at = codex.now()
    if paused and job.status != 'completed': job.status = 'paused'
    db.flush()
    return dict(status='completed', job_id=job.id, step=current.sequence, item_ids=job.item_ids)


def finish(db, turn):
    job_id = turn.context_manifest.get('knowledge_job_id')
    if not job_id: return
    job = r.get(db, KnowledgeJob, job_id)
    current = r.get(db, KnowledgeJobStep, turn.context_manifest['knowledge_step_id'])
    if turn.status == 'completed' and current.status != 'completed':
        turn.status = 'failed'; turn.error_code = 'knowledge_result_missing'
    if turn.status != 'completed' and job.status != 'completed':
        job.status = 'paused'; job.block_reason = turn.error_code or turn.status
        if current.status != 'completed': current.status = 'failed'
    c = db.get(CodexConversation, turn.conversation_id)
    config = db.get(CodexConfiguration, c.approved_config_id) if c.approved_config_id else None
    global_reason = budget_reason(db, c, config) if c.knowledge_id and config else None
    reason = global_reason or (job_budget_reason(db, job, config) if c.knowledge_id and config else None)
    if reason:
        if global_reason: c.paused = True; c.block_reason = reason
        if job.status != 'completed': job.status = 'paused'; job.block_reason = reason


def control(db, identity, payload, key):
    k.human(); projects.scope_lock(db)
    def action():
        job = r.get(db, KnowledgeJob, identity, lock=True)
        turns = list(db.scalars(select(CodexTurn).where(CodexTurn.context_manifest['knowledge_job_id'].as_string() == job.id,
            CodexTurn.status.in_(codex.ACTIVE))))
        if job.status == 'completed':
            if payload.action == 'pause':
                for turn in turns:
                    if turn.status == 'uncertain': turn.interrupt_requested = True
            return job_projection(db, job)
        c = r.get(db, CodexConversation, job.conversation_id)
        if payload.action == 'pause':
            job.status = 'paused'; job.block_reason = 'user_paused'
            # Pause controls future calls. A running call finishes and is billed normally.
            # An uncertain dispatch must first close its old MCP process using the
            # worker's existing explicit-stop recovery, before any scope can run again.
            for turn in turns:
                if turn.status == 'uncertain': turn.interrupt_requested = True
            return job_projection(db, job)
        if turns: raise r.ResearchError('execution_uncertain', 'Resolve the existing call before resuming')
        config = db.get(CodexConfiguration, c.approved_config_id) if c.approved_config_id else None
        if not config: raise r.ResearchError('knowledge_config_required', 'Configure extraction before resuming')
        reason = plan_reason(db, job, c)
        if reason: raise r.ResearchError(reason, 'The extraction belongs to an earlier approved research plan')
        reason = (budget_reason(db, c, config) or job_budget_reason(db, job, config)) if c.knowledge_id else codex.auto_token_budget_reason(db, c.id, config)
        if reason: raise r.ResearchError(reason, 'Review cumulative extraction usage and budget before resuming')
        if job.total_steps == 0 and job.kind == 'research_extract':
            topic = r.get(db, ResearchTopic, job.source_topic_id); frozen = k.source(db, topic)
            task = AITask(topic_id=topic.id, task_type='extract_knowledge', executor_type='platform_codex',
                context_manifest=dict(knowledge_job_id=job.id, evidence_uri=frozen['uri']), requested_output_schema={'type':'object'})
            db.add(task); db.flush(); job.ai_task_id = task.id
            step(db, job, json.dumps(r.json_value(k.source_value(db, frozen)), ensure_ascii=False), [frozen], 'research', 1)
        failed_steps = list(db.scalars(select(KnowledgeJobStep).where(KnowledgeJobStep.job_id == job.id, KnowledgeJobStep.status == 'failed')))
        for row in failed_steps:
            reason = k.source_state(db, row.sources)
            if reason: raise r.ResearchError(reason, 'Recreate the extraction from current visible sources')
            row.status = 'pending'; row.turn_id = None
        if job.ai_task_id and failed_steps:
            task = r.get(db, AITask, job.ai_task_id); task.version += 1; task.status = 'waiting_external'
        c.paused = False; c.block_reason = None; job.status = 'queued'; job.block_reason = None; job.config_id = config.id
        db.flush(); return job_projection(db, job)
    return r.mutation(db, f'knowledge_job_control:{identity}', key, payload.model_dump(), action)


def claim_turn(db, turn, conversation):
    """Called inside the worker's existing global admission lock."""
    job = r.get(db, KnowledgeJob, turn.context_manifest['knowledge_job_id'])
    current = r.get(db, KnowledgeJobStep, turn.context_manifest['knowledge_step_id'])
    if job.status == 'paused' or conversation.paused: return False
    config = r.get(db, CodexConfiguration, conversation.approved_config_id)
    global_reason = budget_reason(db, conversation, config) if conversation.knowledge_id else codex.auto_token_budget_reason(db, conversation.id, config)
    reason = global_reason or (job_budget_reason(db, job, config) if conversation.knowledge_id else None)
    reason = reason or plan_reason(db, job, conversation) or k.source_state(db, current.sources)
    if reason:
        job.status = 'paused'; job.block_reason = reason
        if global_reason: conversation.paused = True; conversation.block_reason = reason
        return False
    if turn.generation != conversation.generation: turn.status = 'cancelled'; return False
    codex.validate_model(db, config.model, config.effort)
    turn.config_id = config.id; turn.status = 'dispatching'; turn.started_at = codex.now(); turn.lease_until = codex.now()+timedelta(seconds=120)
    return True


def input_images(db, turn, model):
    job = r.get(db, KnowledgeJob, turn.context_manifest['knowledge_job_id'])
    current = r.get(db, KnowledgeJobStep, turn.context_manifest['knowledge_step_id'])
    if current.stage != 'chunk' or current.sequence != 1: return []
    pages = job.manifest.get('selected_pages', [])
    if not pages: return []
    if model.get('inputModalities') is not None and 'image' not in model['inputModalities']:
        raise r.ResearchError('model_image_unsupported', 'Select a model that accepts images', 422)
    item = r.get(db, KnowledgeAsset, job.asset_id)
    return [dict(type='localImage', path=str(assets.image_path(item, page))) for page in pages]
