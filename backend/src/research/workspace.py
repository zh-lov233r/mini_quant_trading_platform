"""Read-only workspace projections; execution and MCP permissions stay in domain services."""
from datetime import UTC, date, datetime, timedelta
from uuid import UUID
from sqlalchemy import func, or_, select
from sqlalchemy.orm import defer
from src.models.tables import (AITask, ExperimentRound, ExperimentTrial,
    ResearchExperiment, ResearchPlan, ResearchStep, ResearchTopic, Strategy, StrategyRun)
from src.research import service as s


def summaries(db, topics):
    if not topics:
        return {}
    ids = [t.id for t in topics]
    plans = {p.id: p for p in db.scalars(select(ResearchPlan).where(ResearchPlan.id.in_([t.current_plan_id for t in topics if t.current_plan_id])))}
    steps = list(db.scalars(select(ResearchStep).where(ResearchStep.plan_id.in_(plans))))
    task_rank = select(AITask.id, func.row_number().over(partition_by=AITask.topic_id,
        order_by=(AITask.created_at.desc(), AITask.id.desc())).label('rank')).where(AITask.topic_id.in_(ids)).subquery()
    tasks = {t.topic_id: t for t in db.scalars(select(AITask).join(task_rank, AITask.id == task_rank.c.id).where(task_rank.c.rank == 1))}
    counts = {}
    for plan_id, status, count in db.execute(select(ResearchStep.plan_id, ExperimentTrial.status, func.count())
        .join(ExperimentTrial, ExperimentTrial.experiment_id == ResearchStep.experiment_id)
        .where(ResearchStep.plan_id.in_(plans)).group_by(ResearchStep.plan_id, ExperimentTrial.status)):
        counts.setdefault(plan_id, {})[status] = count
    source_ids = [UUID(t.source['id']) for t in topics if t.source]
    strategies = {str(x.id): x for x in db.scalars(select(Strategy).where(Strategy.id.in_(source_ids)))}
    runs = {str(x.id): x for x in db.scalars(select(StrategyRun).where(StrategyRun.id.in_(source_ids)))}
    from src.research.workbench import activity, round_progress
    activities = activity(db, ids)
    progress = round_progress(db, [x.experiment_id for x in steps if x.experiment_id])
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
        total = plan.spec['search_policy']['maxTrials'] if plan else 0
        allocated = sum(status_counts.values())
        holdout = next((x for x in own_steps if x.step_type == 'holdout'), None)
        reserve = plan.snapshot['holdout_reserved'] if plan and not (holdout and holdout.experiment_id) else 0
        duration = (plan.spec.get('stop_policy') or {}).get('maxDurationSeconds') if plan else None
        approved = plan.approved_at if plan else None
        if approved and approved.tzinfo is None:
            approved = approved.replace(tzinfo=UTC)
        deadline = approved + timedelta(seconds=duration) if approved and duration else None
        block_reason = (pending_task.error or {}).get('message') if pending_task and pending_task.status == 'blocked' else step.error_detail if step and step.status == 'blocked' else None
        if pending_task and pending_task.status == 'blocked':
            from src.research.workbench import analysis_page
            block_reason = analysis_page(db, topic.id, pending_task.id)['unavailable_reason'] or block_reason
        output[topic.id] = {
            'phase': phase, 'next_action': {'planning':'copy_planning','approval':'review_plan','experiment':'view_experiment','analysis':'copy_analysis','completed':'view_evidence','cancelled':'view_evidence','blocked':'resolve_blocker','engineering':'review_engineering','revision':'request_revision'}[phase], 'source': source, 'plan_revision': plan.revision if plan else None,
            'step_id': step.id if step else None, 'experiment_id': str(shown_step.experiment_id) if shown_step and shown_step.experiment_id else None,
            'current_round': (progress.get(str(shown_step.experiment_id), {}).get('ordinal', 0) if shown_step else 0),
            'round_progress': progress.get(str(shown_step.experiment_id)) if shown_step else None,
            **activities[topic.id],
            'task': {'id':pending_task.id, 'version':pending_task.version, 'type':pending_task.task_type} if pending_task else None,
            'block_reason': block_reason[:500] if block_reason else None,
            'budget': {'limit':total,'allocated':allocated,'completed':status_counts.get('completed',0),
                'failed':status_counts.get('failed',0),'cancelled':status_counts.get('cancelled',0),
                'holdout_reserved':reserve,'remaining':max(0,total-allocated-reserve),
                'deadline':deadline.isoformat() if deadline else None,
                'expired':bool(deadline and datetime.now(UTC) >= deadline), 'approved':bool(approved)},
        }
    return output


def list_workspace_topics(db, limit=50, offset=0, status=None, view='all', q=None, source_type=None, source_id=None, project_id=None, unassigned=False):
    stmt = select(ResearchTopic)
    if project_id: stmt = stmt.where(ResearchTopic.project_id == project_id)
    if unassigned: stmt = stmt.where(ResearchTopic.project_id.is_(None))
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
        stmt = stmt.where(ResearchTopic.source['type'].as_string() == source_type, ResearchTopic.source['id'].as_string() == str(source_id))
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


def plan_history(db, topic_id, limit=10, offset=0):
    topic = s.get(db, ResearchTopic, topic_id)
    stmt = select(ResearchPlan).where(ResearchPlan.topic_id == topic_id)
    current = s.get(db, ResearchPlan, topic.current_plan_id) if topic.current_plan_id else None
    previous = db.scalar(stmt.where(ResearchPlan.approved_at.is_not(None),ResearchPlan.revision < current.revision).order_by(ResearchPlan.revision.desc()).limit(1)) if current else None
    return s.bounded({'items':[plan_preview(p) for p in db.scalars(stmt.order_by(ResearchPlan.revision.desc()).limit(limit).offset(offset))],
        'total':db.scalar(select(func.count()).select_from(stmt.subquery())), 'limit':limit,'offset':offset,
        'previous_approved':plan_preview(previous) if previous else None})


def activity_events(db, topic):
    events = []
    for plan in db.scalars(select(ResearchPlan).where(ResearchPlan.topic_id == topic.id).order_by(ResearchPlan.revision.desc()).limit(20)):
        events.append({'id':f'plan:{plan.id}', 'kind':'plan_saved', 'at':plan.created_at, 'revision':plan.revision})
        if plan.approved_at:
            events.append({'id':f'approval:{plan.id}', 'kind':'plan_approved', 'at':plan.approved_at, 'revision':plan.revision})
    for round in db.scalars(select(ExperimentRound).join(ResearchExperiment,ResearchExperiment.id == ExperimentRound.experiment_id)
            .where(ResearchExperiment.research_topic_id == topic.id,ExperimentRound.finished_at.is_not(None))
            .order_by(ExperimentRound.finished_at.desc()).limit(20)):
        events.append({'id':str(round.id), 'kind':'round_finished', 'at':round.finished_at, 'round':round.ordinal, 'status':round.status})
    for task in db.scalars(select(AITask).where(AITask.topic_id == topic.id).order_by(AITask.created_at.desc()).limit(20)):
        events.append({'id':f'task:{task.id}', 'kind':'planning' if task.task_type == 'plan' else 'waiting_analysis', 'at':task.created_at})
        if task.completed_at:
            events.append({'id':f'result:{task.id}', 'kind':'ai_result', 'at':task.completed_at, 'status':task.status})
    if topic.closed_at:
        events.append({'id':f'closed:{topic.id}', 'kind':topic.status, 'at':topic.closed_at})
    return sorted(events,key=lambda event:event['at'].replace(tzinfo=UTC) if event['at'].tzinfo is None else event['at'],reverse=True)[:40]


def detail(db, topic_id):
    data = s.topic_detail(db, topic_id)
    topic = s.get(db, ResearchTopic, topic_id)
    data['summary'] = summaries(db, [topic])[topic_id]
    from src.research.workbench import latest_analysis, analysis_page, read_experiment
    data['latest_analysis'] = latest_analysis(db, topic_id)
    data['conclusion_unavailable_reason'] = None
    conclusion_refs = data['conclusion']['evidence_refs'] if data['conclusion'] else []
    if data['conclusion']:
        try:
            s.validate_evidence(db, topic_id, data['conclusion']['evidence_refs'])
            from src.services.research_read_service import ensure_experiments_visible
            for uri in data['conclusion']['evidence_refs']:
                if uri.startswith('quant://experiment/'):
                    ensure_experiments_visible(db, [read_experiment(db, UUID(uri.split('/')[3]))])
        except s.ResearchError as exc:
            data['conclusion'] = None
            data['conclusion_unavailable_reason'] = exc.code
    for index, task in enumerate(data['ai_tasks']):
        if task.get('result') or task.get('error'):
            limit = 12000 if index == 0 and topic.status == 'waiting_user' and (task.get('result') or {}).get('outcome') == 'engineering' else 1000
            checked = analysis_page(db, topic_id, task['id'], limit=limit)
            if task.get('result'):
                task['result']['analysis'] = checked['text']
                task['result']['unavailable_reason'] = checked['unavailable_reason']
            if task.get('error') and checked['unavailable_reason']:
                task['error'] = {'error_code': checked['unavailable_reason'], 'message': checked['unavailable_reason']}
    data['source'] = data['summary']['source']
    data['events'] = activity_events(db, topic)
    if topic.current_plan_id:
        data['plan'] = plan_preview(s.get(db, ResearchPlan, topic.current_plan_id))
    refs = list(dict.fromkeys([x['uri'] for x in data['evidence']] + conclusion_refs))
    evidence = []
    for uri in refs:
        kind, identity = uri.split('/')[2:4]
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
                try:
                    for key in ('inSample','outOfSample'):
                        if item.spec.get(key):
                            s.guard_window(db, date.fromisoformat(item.spec[key]['startDate']),date.fromisoformat(item.spec[key]['endDate']))
                except s.ResearchError as exc:
                    if exc.code != 'sealed_holdout': raise
                    card['status']='sealed'
                else:
                    card['sample_size'] = db.scalar(select(func.count()).select_from(ExperimentTrial).where(ExperimentTrial.experiment_id==item.id,ExperimentTrial.status=='completed'))
            elif kind == 'backtest':
                card.update(name=f'{identity[:8]} · {item.window_start} — {item.window_end}',start_date=item.window_start,end_date=item.window_end)
                try:
                    s.guard_window(db,item.window_start,item.window_end)
                except s.ResearchError as exc:
                    if exc.code != 'sealed_holdout': raise
                    card['status']='sealed'
                else:
                    card['metrics']={k:(item.summary_metrics or {}).get(k) for k in ('total_return','max_drawdown','sharpe')}
                    card['sample_size']=(item.summary_metrics or {}).get('trade_count')
            else:
                card['name']=item.name
        evidence.append(card)
    data['evidence'] = evidence
    return s.bounded(data)
