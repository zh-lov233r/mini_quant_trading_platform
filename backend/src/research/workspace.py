"""Read-only workspace projections; execution and MCP permissions stay in domain services."""
from datetime import UTC, date, datetime, timedelta
from uuid import UUID
from sqlalchemy import func, or_, select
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
    rounds = dict(db.execute(select(ResearchStep.plan_id, func.max(ExperimentRound.ordinal))
        .join(ExperimentRound, ExperimentRound.experiment_id == ResearchStep.experiment_id)
        .where(ResearchStep.plan_id.in_(plans)).group_by(ResearchStep.plan_id)).all())
    source_ids = [UUID(t.source['id']) for t in topics if t.source]
    strategies = {str(x.id): x for x in db.scalars(select(Strategy).where(Strategy.id.in_(source_ids)))}
    runs = {str(x.id): x for x in db.scalars(select(StrategyRun).where(StrategyRun.id.in_(source_ids)))}
    output = {}
    for topic in topics:
        plan = plans.get(topic.current_plan_id)
        own_steps = sorted((x for x in steps if x.plan_id == topic.current_plan_id), key=lambda x: x.sequence)
        step = next((x for x in own_steps if x.status in {'running','ready','waiting_external','blocked'}), None)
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
        output[topic.id] = {
            'phase': phase, 'next_action': {'planning':'copy_planning','approval':'review_plan','experiment':'view_experiment','analysis':'copy_analysis','completed':'view_evidence','cancelled':'view_evidence','blocked':'resolve_blocker','engineering':'review_engineering','revision':'request_revision'}[phase], 'source': source, 'plan_revision': plan.revision if plan else None,
            'step_id': step.id if step else None, 'experiment_id': str(step.experiment_id) if step and step.experiment_id else None,
            'current_round': rounds.get(plan.id, 0) if plan else 0,
            'task': {'id':pending_task.id, 'version':pending_task.version, 'type':pending_task.task_type} if pending_task else None,
            'block_reason': (pending_task.error or {}).get('message') if pending_task and pending_task.status == 'blocked' else step.error_detail if step and step.status == 'blocked' else None,
            'budget': {'limit':total,'allocated':allocated,'completed':status_counts.get('completed',0),
                'failed':status_counts.get('failed',0),'cancelled':status_counts.get('cancelled',0),
                'holdout_reserved':reserve,'remaining':max(0,total-allocated-reserve),
                'deadline':deadline.isoformat() if deadline else None,
                'expired':bool(deadline and datetime.now(UTC) >= deadline), 'approved':bool(approved)},
        }
    return output


def list_workspace_topics(db, limit=50, offset=0, status=None, view='all', q=None, source_type=None, source_id=None):
    stmt = select(ResearchTopic)
    if status:
        stmt = stmt.where(ResearchTopic.status == status)
    groups = {'attention':['waiting_ai','waiting_user','draft','planning'], 'running':['running'], 'completed':['completed']}
    if view in groups:
        stmt = stmt.where(ResearchTopic.status.in_(groups[view]))
    if q and q.strip():
        escaped = q.strip().replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
        stmt = stmt.where(or_(ResearchTopic.title.ilike(f'%{escaped}%',escape='\\'),ResearchTopic.question.ilike(f'%{escaped}%',escape='\\')))
    if source_type:
        stmt = stmt.where(ResearchTopic.source['type'].as_string() == source_type, ResearchTopic.source['id'].as_string() == str(source_id))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    topics = list(db.scalars(stmt.order_by(ResearchTopic.updated_at.desc(),ResearchTopic.id).limit(limit).offset(offset)))
    projection = summaries(db, topics)
    owner = None
    if source_type == 'backtest':
        linked = db.scalar(select(ResearchTopic).join(ResearchExperiment, ResearchExperiment.research_topic_id == ResearchTopic.id)
            .join(ExperimentTrial, ExperimentTrial.experiment_id == ResearchExperiment.id).where(ExperimentTrial.backtest_run_id == source_id).limit(1))
        if linked:
            owner = {'id':linked.id, 'title':linked.title}
    return s.bounded({'items':[{**s.row(t),'question':t.question[:240] + ('…' if len(t.question)>240 else ''),'hypothesis':None,'summary':projection[t.id]} for t in topics], 'limit':limit,'offset':offset,'total':total,'owner_topic':owner})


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
    data['source'] = data['summary']['source']
    data['events'] = activity_events(db, topic)
    if topic.current_plan_id:
        data['plan'] = plan_preview(s.get(db, ResearchPlan, topic.current_plan_id))
    refs = list(dict.fromkeys([x['uri'] for x in data['evidence']] + (data['conclusion']['evidence_refs'] if data['conclusion'] else [])))
    evidence = []
    for uri in refs:
        kind, identity = uri.split('/')[2:4]
        model = ResearchExperiment if kind == 'experiment' else StrategyRun if kind == 'backtest' else Strategy
        item = db.get(model, UUID(identity))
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
