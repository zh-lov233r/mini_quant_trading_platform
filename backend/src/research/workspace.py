"""Read-only workspace projections; execution and MCP permissions stay in domain services."""
from datetime import UTC, datetime, timedelta
from uuid import UUID
from sqlalchemy import func, or_, select
from sqlalchemy.orm import defer
from src.models.tables import (AITask, ExperimentRound, ExperimentTrial,
    ResearchExperiment, ResearchPlan, ResearchProject, ResearchStep, ResearchTopic, Strategy, StrategyRun)
from src.research import service as s


def summaries(db, topics, *, include_candidates=False):
    if not topics:
        return {}
    ids = [t.id for t in topics]
    plans = {p.id: p for p in db.scalars(select(ResearchPlan).where(ResearchPlan.topic_id.in_(ids)))}
    steps = list(db.scalars(select(ResearchStep).where(ResearchStep.plan_id.in_(plans))))
    task_rank = select(AITask.id, func.row_number().over(partition_by=AITask.topic_id,
        order_by=(AITask.created_at.desc(), AITask.id.desc())).label('rank')).where(AITask.topic_id.in_(ids)).subquery()
    tasks = {t.topic_id: t for t in db.scalars(select(AITask).join(task_rank, AITask.id == task_rank.c.id).where(task_rank.c.rank == 1))}
    from src.research.budgets import counts_by_plan, projection, cumulative_budgets
    counts, verifications = counts_by_plan(db, list(plans), steps=steps)
    cumulative = cumulative_budgets(db, ids, owners={p.id:p.topic_id for p in plans.values()}, counts=counts)
    source_ids = [UUID(t.source['id']) for t in topics if t.source]
    strategies = {str(x.id): x for x in db.scalars(select(Strategy).where(Strategy.id.in_(source_ids)))}
    runs = {str(x.id): x for x in db.scalars(select(StrategyRun).where(StrategyRun.id.in_(source_ids)))}
    from src.research.workbench import activity, round_progress
    activities = activity(db, ids)
    progress = round_progress(db, [x.experiment_id for x in steps if x.experiment_id])
    from src.research import guide
    guide_facts = guide.facts(db, topics, plans)
    output = {}
    for topic in topics:
        plan = plans.get(topic.current_plan_id)
        own_steps = sorted((x for x in steps if x.plan_id == topic.current_plan_id), key=lambda x: x.sequence)
        step = next((x for x in own_steps if x.status in {'running','ready','waiting_external','blocked'}), None)
        shown_step = step or next((x for x in reversed(own_steps) if x.experiment_id), None)
        task = tasks.get(topic.id)
        pending_task = task if task and task.status in {'waiting_external','blocked'} else None
        phase = 'planning'
        if topic.status in {'completed','cancelled'}:
            phase = topic.status
        elif (pending_task and pending_task.status == 'blocked') or (step and step.status == 'blocked'):
            phase = 'blocked'
        elif topic.status == 'waiting_user':
            phase = 'approval' if plan and not plan.approved_at else 'engineering' if task and (task.result or {}).get('outcome') == 'engineering' else 'revision'
        elif topic.status == 'running':
            phase = 'experiment'
        elif pending_task and pending_task.task_type != 'plan':
            phase = 'analysis'
        source = dict(topic.source)
        if source:
            found = (strategies if source['type'] == 'strategy' else runs).get(source['id'])
            source['available'] = found is not None
            # Old references retain their recorded identity; missing names are not invented.
            source['name'] = source.get('name') or source['id']
        status_counts = counts.get(plan.id, {}) if plan else {}
        holdout = next((x for x in own_steps if x.step_type == 'holdout'), None)
        block_reason = (pending_task.error or {}).get('message') if pending_task and pending_task.status == 'blocked' else step.error_detail if step and step.status == 'blocked' else None
        if pending_task and pending_task.status == 'blocked':
            from src.research.workbench import analysis_page
            block_reason = analysis_page(db, topic.id, pending_task.id)['unavailable_reason'] or block_reason
        guidance = guide.project(status=topic.status, phase=phase, approved=bool(plan and plan.approved_at),
            ai_state=activities[topic.id]['ai_state'], **guide_facts[topic.id])
        if not include_candidates:
            guidance['candidates'] = []
        if not block_reason and guidance['engineering'] and guidance['primary_target'] == 'engineering' and guidance['notice'] in {'failed','uncertain'}:
            block_reason = guidance['engineering']['error_message']
        context = topic.creation_context
        output[topic.id] = {
            'creation_origin': context.get('creation_origin', 'platform' if context.get('task_draft_id') else 'direct'),
            'guide': guidance, 'phase': phase, 'next_action': guidance['primary_action'], 'source': source, 'plan_revision': plan.revision if plan else None,
            'step_id': step.id if step else None, 'experiment_id': str(shown_step.experiment_id) if shown_step and shown_step.experiment_id else None,
            'current_round': (progress.get(str(shown_step.experiment_id), {}).get('ordinal', 0) if shown_step else 0),
            'round_progress': progress.get(str(shown_step.experiment_id)) if shown_step else None,
            **activities[topic.id],
            'task': {'id':pending_task.id, 'version':pending_task.version, 'type':pending_task.task_type} if pending_task else None,
            'block_reason': block_reason[:500] if block_reason else None,
            'cumulative_budget': cumulative[topic.id],
            'budget': projection(plan, status_counts, verifications.get(plan.id, 0) if plan else 0,
                bool(holdout and (holdout.experiment_id or (holdout.input_manifest or {}).get('attempts')))),
        }
    return output


def list_workspace_topics(db, limit=50, offset=0, status=None, view='all', q=None, source_type=None, source_id=None, project_id=None):
    if not project_id and not (source_type and source_id):
        raise s.ResearchError('research_scope_required', 'Choose a project or a complete research source', 422)
    stmt = select(ResearchTopic)
    if project_id: stmt = stmt.where(ResearchTopic.project_id == project_id)
    if status:
        stmt = stmt.where(ResearchTopic.status == status)
    if view in ('attention', 'running'):
        from src.research.workbench import activity_query
        flags = activity_query().subquery()
        stmt = stmt.join(flags, flags.c.topic_id == ResearchTopic.id).where(flags.c.needs_attention if view == 'attention' else flags.c.progressing)
    elif view == 'completed':
        stmt = stmt.where(ResearchTopic.status == 'completed')
    if q and q.strip():
        escaped = q.strip().replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
        stmt = stmt.where(or_(ResearchTopic.title.ilike(f'%{escaped}%',escape='\\'),ResearchTopic.question.ilike(f'%{escaped}%',escape='\\')))
    if source_type:
        bound_topics = [identity for identity, context in db.execute(stmt.with_only_columns(ResearchTopic.id, ResearchTopic.creation_context))
            if any(subject.get('kind') == source_type and subject.get('id') == str(source_id) for subject in context.get('subjects', []))]
        stmt = stmt.where(or_((ResearchTopic.source['type'].as_string() == source_type) &
            (ResearchTopic.source['id'].as_string() == str(source_id)), ResearchTopic.id.in_(bound_topics)))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    if view == 'completed':
        from src.models.tables import ResearchConclusion
        stmt = stmt.outerjoin(ResearchConclusion, ResearchConclusion.topic_id == ResearchTopic.id).order_by(ResearchConclusion.created_at.desc().nulls_last())
    topics = list(db.scalars(stmt.order_by(ResearchTopic.updated_at.desc(),ResearchTopic.id).limit(limit).offset(offset)))
    projection = summaries(db, topics)
    from src.services.research_read_service import conclusion_previews
    conclusions = conclusion_previews(db, [t.id for t in topics])

    owner = None
    if source_type == 'backtest':
        linked = db.scalar(select(ResearchTopic).join(ResearchExperiment, ResearchExperiment.research_topic_id == ResearchTopic.id)
            .join(ExperimentTrial, ExperimentTrial.experiment_id == ResearchExperiment.id).where(ExperimentTrial.backtest_run_id == source_id).limit(1))
        if linked:
            owner = {'id':linked.id, 'title':linked.title}
    return s.bounded({'items':[{**s.row(t),'creation_context': {'project': {k:v for k,v in t.creation_context.get('project', {}).items() if k in {'id','name','revision'}}, 'turn_id': t.creation_context.get('turn_id')} if t.creation_context else {},'question':t.question[:240] + ('…' if len(t.question)>240 else ''),'hypothesis':None,'summary':projection[t.id],'conclusion_preview':conclusions.get(t.id)} for t in topics], 'limit':limit,'offset':offset,'total':total,'owner_topic':owner})


def plan_preview(plan):
    data = s.plan_preview(plan)
    universe = plan.snapshot['universe']
    data['snapshot']['universe_summary'].update(
        membership_fingerprint=s.canonical_hash(universe), symbols_preview=universe.get('symbols', [])[:20])
    return data


def plan_history(db, topic_id, limit=10, offset=0, plan_id=None):
    topic = s.get(db, ResearchTopic, topic_id)
    stmt = select(ResearchPlan).where(ResearchPlan.topic_id == topic_id)
    if plan_id is not None:
        stmt = stmt.where(ResearchPlan.id == plan_id)
    current = s.get(db, ResearchPlan, topic.current_plan_id) if not plan_id and topic.current_plan_id else None
    previous = db.scalar(stmt.where(ResearchPlan.approved_at.is_not(None),ResearchPlan.revision < current.revision).order_by(ResearchPlan.revision.desc()).limit(1)) if current else None
    items = [plan_preview(p) for p in db.scalars(stmt.order_by(ResearchPlan.revision.desc()).limit(limit).offset(offset))]
    approved = {item['id']: item for item in items if item['snapshot'].get('auto_verify')}
    if approved:
        outcome = ResearchStep.output_manifest['auto_verification'].as_string()
        for identity, value in db.execute(select(ResearchStep.plan_id, outcome).where(
                ResearchStep.plan_id.in_(approved), outcome.is_not(None))):
            approved[identity]['auto_verification_status'] = value
    return s.bounded({'items':items,
        'total':db.scalar(select(func.count()).select_from(stmt.subquery())), 'limit':limit,'offset':offset,
        'previous_approved':plan_preview(previous) if previous else None})


def activity_events(db, topic, offset=0, limit=10):
    from sqlalchemy import union_all, literal, cast, String, Integer
    p, r, t = ResearchPlan, ExperimentRound, AITask
    def event(identity, kind, at, revision=None, ordinal=None, status=None):
        return [identity.label('id'), literal(kind).label('kind'), at.label('at'),
            (revision if revision is not None else cast(literal(None), Integer)).label('revision'),
            (ordinal if ordinal is not None else cast(literal(None), Integer)).label('round'),
            (status if status is not None else cast(literal(None), String)).label('status')]
    events = union_all(
        select(*event(literal('plan:') + p.id, 'plan_saved', p.created_at, p.revision)).where(p.topic_id == topic.id),
        select(*event(literal('approval:') + p.id, 'plan_approved', p.approved_at, p.revision)).where(p.topic_id == topic.id, p.approved_at.is_not(None)),
        select(*event(cast(r.id, String), 'round_finished', r.finished_at, ordinal=r.ordinal, status=r.status)).join(ResearchExperiment, ResearchExperiment.id == r.experiment_id).where(ResearchExperiment.research_topic_id == topic.id, r.finished_at.is_not(None)),
        select(*event(literal('task:') + t.id, 'planning', t.created_at)).where(t.topic_id == topic.id, t.task_type == 'plan'),
        select(*event(literal('task:') + t.id, 'waiting_analysis', t.created_at)).where(t.topic_id == topic.id, t.task_type != 'plan'),
        select(*event(literal('result:') + t.id, 'ai_result', t.completed_at, status=t.status)).where(t.topic_id == topic.id, t.completed_at.is_not(None)),
        select(*event(literal('closed:') + ResearchTopic.id, topic.status, ResearchTopic.closed_at)).where(ResearchTopic.id == topic.id, ResearchTopic.closed_at.is_not(None)),
    ).subquery()
    return {'items': [dict(row) for row in db.execute(select(events).order_by(events.c.at.desc(), events.c.id).offset(offset).limit(limit)).mappings()],
        'total': db.scalar(select(func.count()).select_from(events))}


def detail(db, topic_id):
    """Browser bootstrap: never serialize frozen contexts or historical panel bodies."""
    topic = s.get(db, ResearchTopic, topic_id)
    origin = topic.creation_context
    project = s.get(db, ResearchProject, topic.project_id)
    summary = summaries(db, [topic], include_candidates=True)[topic_id]
    plan = db.get(ResearchPlan, topic.current_plan_id) if topic.current_plan_id else None
    step = db.get(ResearchStep, summary['step_id']) if summary['step_id'] else None
    return s.bounded({
        'topic': {**{key: getattr(topic, key) for key in ('id', 'title', 'question', 'hypothesis', 'status',
            'project_id', 'research_kind', 'baseline_strategy_id', 'current_plan_id', 'source', 'created_at', 'updated_at', 'closed_at')},
            'current_project_id': None if project.is_independent else project.id,
            'codex_promoted': bool(origin.get('promoted_by_turn_id'))},
        'source': summary['source'], 'summary': summary, 'cumulative_budget': summary['cumulative_budget'],
        'intake': {'project_id': origin['project_conversation_id'], 'draft_id': origin['task_draft_id']} if origin.get('task_draft_id') else None,
        'plan': {key: getattr(plan, key) for key in ('id', 'revision', 'approved_at')} if plan else None,
        'steps': [step_preview(db, step)] if step else [],
    })


def step_preview(db, step):
    result = {key: getattr(step, key) for key in ('id', 'plan_id', 'sequence', 'step_type', 'executor_type',
        'status', 'experiment_id', 'error_code', 'error_detail', 'started_at', 'completed_at')}
    result.update(selection=None, selection_unavailable_reason=None)
    output = step.output_manifest or {}
    if "processed" in output:
        result["screen_processed"] = output["processed"]
    if "screen" in output:
        result.update(screen_device=output["screen"]["device"], screen_selected=len(output["screen"]["selected"]))
    selected = (step.output_manifest or {}).get('selection')
    if selected:
        try:
            s.experiment_summary(db, step.experiment_id)
            result['selection'] = selected
        except s.ResearchError as exc:
            if exc.code not in {'sealed_holdout', 'not_found', 'invalid_research_evidence'}:
                raise
            result['selection_unavailable_reason'] = exc.code
    return result


def visible_conclusion(db, topic_id):
    from src.models.tables import ResearchConclusion
    from src.research.workbench import read_experiment
    from src.services.research_read_service import ensure_experiments_visible
    item = db.scalar(select(ResearchConclusion).where(ResearchConclusion.topic_id == topic_id))
    if not item: return None, None
    try:
        s.validate_evidence(db, topic_id, item.evidence_refs)
        for uri in item.evidence_refs:
            if uri.startswith('quant://experiment/'):
                ensure_experiments_visible(db, [read_experiment(db, UUID(uri.split('/')[3]))])
    except s.ResearchError as exc:
        return None, exc.code
    return item, None


def evidence_cards(db, refs):
    from src.services.research_read_service import sealed_backtests, sealed_windows
    if not refs:
        return []
    hidden_runs, hidden_experiments = sealed_backtests(db, sealed_windows(db))
    evidence = []
    for uri in refs:
        kind, identity = uri.split('/')[2:4]
        if kind == 'study':
            try:
                study = s.study_summary(db, identity, include_result=False)
                evidence.append({'uri': uri, 'kind': kind, 'id': identity, 'available': True,
                    'name': study['kind'], 'status': study['status'], 'start_date': None, 'end_date': None,
                    'sample_size': None, 'metrics': {}})
            except s.ResearchError as exc:
                if exc.code not in {'sealed_holdout', 'not_found', 'invalid_evidence'}: raise
                evidence.append({'uri': uri, 'kind': kind, 'id': identity, 'available': False,
                    'name': identity, 'status': exc.code, 'start_date': None, 'end_date': None, 'sample_size': None, 'metrics': {}})
            continue
        model = ResearchExperiment if kind == 'experiment' else StrategyRun if kind == 'backtest' else Strategy
        item = db.get(model, UUID(identity), options=[defer(ResearchExperiment.report), defer(ResearchExperiment.run_manifest)] if kind == 'experiment' else [])
        card = {'uri':uri, 'kind':kind, 'id':identity, 'available':item is not None,
            'name':identity,'status':'missing','start_date':None,'end_date':None,'sample_size':None, 'metrics':{}}
        if item is not None:
            card['status'] = item.status
            if kind == 'experiment':
                card['name'] = item.spec['name']
                window = item.spec.get('outOfSample',{})
                card.update(start_date=window.get('startDate'),end_date=window.get('endDate'))
                if item.id in hidden_experiments:
                    card['status']='sealed'
                else:
                    card['sample_size'] = db.scalar(select(func.count()).select_from(ExperimentTrial).where(ExperimentTrial.experiment_id==item.id,ExperimentTrial.status=='completed'))
            elif kind == 'backtest':
                card.update(name=f'{identity[:8]} · {item.window_start} — {item.window_end}',start_date=item.window_start,end_date=item.window_end)
                if item.id in hidden_runs:
                    card['status']='sealed'
                else:
                    card['metrics']={k:(item.summary_metrics or {}).get(k) for k in ('total_return','max_drawdown','sharpe')}
                    card['sample_size']=(item.summary_metrics or {}).get('trade_count')
            else:
                card['name']=item.name
        evidence.append(card)
    return evidence


def evidence_references(db, topic_id):
    from src.models.tables import ResearchConclusion
    from sqlalchemy import union_all, literal, cast, String
    experiments = select(literal('experiment').label('kind'), cast(ResearchExperiment.id, String).label('id'), ResearchExperiment.created_at.label('at')).where(ResearchExperiment.research_topic_id == topic_id)
    studies = select(literal('study').label('kind'), ResearchStep.id, ResearchStep.completed_at.label('at')).where(ResearchStep.topic_id == topic_id, ResearchStep.output_manifest['study_result'].is_not(None), ResearchStep.output_manifest['study_result'].as_string().is_not(None))
    saved_conclusion = db.scalar(select(ResearchConclusion).where(ResearchConclusion.topic_id == topic_id))
    refs = saved_conclusion.evidence_refs if saved_conclusion else []
    entries = union_all(experiments, studies).subquery()
    rows = list(db.execute(select(entries).order_by(entries.c.at, entries.c.id)))
    uris = list(dict.fromkeys([f"quant://{row.kind}/{str(UUID(row.id))}/summary" for row in rows] + refs))
    return uris


def panel(db, topic_id, name, offset=0, limit=10, text_offset=0):
    topic = s.get(db, ResearchTopic, topic_id)
    result = {'panel': name, 'offset': offset, 'limit': limit, 'total': 0,
        'topic': None, 'steps': [], 'studies': [], 'experiments': [], 'evidence': [],
        'events': [], 'activity': [], 'ai_tasks': [], 'latest_analysis': None,
        'conclusion': None, 'conclusion_unavailable_reason': None,
        'text_offset': text_offset, 'text_total': 0, 'next_text_offset': None}
    if name == 'overview':
        # Technical identity is read explicitly; unrelated creation manifests stay private to context reads.
        result['topic'] = {**s.row(topic), 'creation_context': {}}
    elif name in ('evidence', 'conclusion'):
        conclusion, reason = visible_conclusion(db, topic_id)
        uris = evidence_references(db, topic_id)
        refs = conclusion.evidence_refs if conclusion else []
        result['total'] = len(uris)
        page_refs = uris[offset:offset + limit]
        result['evidence'] = evidence_cards(db, page_refs)
        for uri in page_refs:
            kind, identity = uri.split('/')[2:4]
            if kind == 'experiment':
                e = db.get(ResearchExperiment, UUID(identity))
                if e: result['experiments'].append({'id': str(e.id), 'status': e.status, 'progress': e.progress})
            elif kind == 'study':
                try: result['studies'].append(s.study_summary(db, identity, include_result=False))
                except s.ResearchError as exc:
                    if exc.code not in {'sealed_holdout', 'not_found', 'invalid_evidence'}: raise
        if name == 'conclusion':
            result['conclusion_unavailable_reason'] = reason
            if conclusion:
                text = conclusion.text
                result.update(text_total=len(text), next_text_offset=text_offset + 4000 if text_offset + 4000 < len(text) else None)
                result['conclusion'] = {'text': text[text_offset:text_offset + 4000], 'evidence_refs': refs, 'created_at': conclusion.created_at}
        else:
            from src.research.workbench import latest_analysis
            result['latest_analysis'] = latest_analysis(db, topic_id)
        result['steps'] = [step_preview(db, step) for step in db.scalars(select(ResearchStep).where(ResearchStep.plan_id == topic.current_plan_id).order_by(ResearchStep.sequence).limit(100))]
    elif name == 'activity':
        from src.models.tables import ResearchAudit
        from src.research.workbench import analysis_page
        events = activity_events(db, topic, offset, limit)
        tasks = select(AITask).where(AITask.topic_id == topic_id)
        audits = select(ResearchAudit).where(ResearchAudit.topic_id == topic_id)
        result['total'] = max(events['total'], db.scalar(select(func.count()).select_from(tasks.subquery())), db.scalar(select(func.count()).select_from(audits.subquery())))
        result['events'] = events['items']
        result['activity'] = [s.row(item) for item in db.scalars(audits.order_by(ResearchAudit.created_at.desc(), ResearchAudit.id).offset(offset).limit(limit))]
        for task in db.scalars(tasks.order_by(AITask.created_at.desc(), AITask.id).offset(offset).limit(limit)):
            checked = analysis_page(db, topic_id, task.id, limit=500)
            result['ai_tasks'].append({'id': task.id, 'version': task.version, 'task_type': task.task_type,
                'executor_type': task.executor_type, 'status': task.status,
                'result': {'outcome': checked['outcome'], 'analysis': checked['text'], 'analysis_truncated': checked['next_offset'] is not None, 'unavailable_reason': checked['unavailable_reason']},
                'error': {'message': checked['unavailable_reason'] or str((task.error or {}).get('message', ''))[:500]} if task.error else None})
    else:
        raise s.ResearchError('invalid_panel', 'Unknown research panel', 422)
    return s.bounded(result)
