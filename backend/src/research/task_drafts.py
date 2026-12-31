"""Natural-language intake and one-way, scope-preserving AI topic handoff."""
from uuid import UUID
from sqlalchemy import func, select, or_
from src.models.tables import ResearchTaskDraft, ResearchProject, CodexConversation, CodexConfiguration, CodexTurn, Strategy, StrategyRun, ResearchTopic, ResearchConclusion
from src.research import service as r, projects
from src.research.task_draft_schemas import DraftUpdate, TaskProposal
from src.codex import service as chat
from src.codex.schemas import ConfigurationInput, MessageInput

UNAVAILABLE = {'sealed_holdout', 'not_found', 'source_changed', 'baseline_snapshot_unavailable', 'baseline_version_unavailable', 'unsupported_strategy', 'wrong_project', 'study_not_available', 'invalid_evidence'}


def get(db, project_id, draft_id, *, lock=False):
    draft = r.get(db, ResearchTaskDraft, draft_id, lock=lock)
    if draft.project_id != project_id:
        raise r.ResearchError('wrong_project', 'This research belongs to another project', 403)
    return draft


def current_project(db, draft):
    """The entry URL and intake conversation always retain draft.project_id."""
    if draft.topic_id:
        return r.get(db, ResearchTopic, draft.topic_id).project_id
    return draft.assigned_project_id or draft.project_id


def subject_reference(item):
    key = {'strategy': 'id', 'backtest': 'id', 'strategy_type': 'strategy_type', 'idea': 'description'}[item['kind']]
    return {'kind': item['kind'], key: item[key]}


def freeze_subject(db, subject):
    data = subject.model_dump(mode='json') if hasattr(subject, 'model_dump') else subject_reference(subject)
    if data['kind'] == 'idea':
        if not data['description'].strip(): raise r.ResearchError('invalid_subject', 'Describe the research idea', 422)
        return data
    if data['kind'] == 'strategy_type':
        entry = r.catalog_entry(data['strategy_type'])
        return {**data, 'name': entry.get('name') or entry.get('display_name') or data['strategy_type'], 'catalog': r.json_value(entry)}
    source = r.source_reference(db, data['kind'], UUID(data['id']))
    _, snapshot = r.selected_baseline(db, None, source)
    result = {**data, **{key: value for key, value in source.items() if key != 'type'}, 'strategy_snapshot': r.json_value(snapshot)}
    revision = snapshot.get('algorithm_revision')
    current = next((item for item in r.build_strategy_catalog() if item['strategy_type'] == snapshot['strategy_type']), None)
    result['execution_status'] = 'algorithm_unknown' if revision is None else 'ready' if current and revision == current.get('algorithm_revision') else 'algorithm_unavailable'
    if data['kind'] == 'backtest':
        from src.research.backtests import summary
        result['summary'] = summary(db, data['id'])
    return result


def validate_frozen_subject(db, subject):
    if subject.get('summary'):
        r.guard_window(db, subject['summary']['start_date'], subject['summary']['end_date'])
    current = freeze_subject(db, subject)
    if subject['kind'] in {'strategy', 'backtest'}:
        identity = lambda value: {key: item for key, item in value['strategy_snapshot'].items() if key != 'name'}
        changed = identity(current) != identity(subject)
    elif subject['kind'] == 'strategy_type':
        changed = current['catalog'] != subject['catalog']
    else: changed = False
    if changed: raise r.ResearchError('source_changed', 'The selected rules changed; revise the research objects')
    return current


def followup_context(db, draft):
    if not draft.source_topic_id: return None
    topic = r.get(db, ResearchTopic, draft.source_topic_id)
    independent = r.get(db, ResearchProject, draft.project_id).is_independent
    if topic.status != 'completed':
        raise r.ResearchError('source_changed', 'The original research is no longer complete')
    if topic.project_id != current_project(db, draft):
        # The sole cross-project grant is the conclusion explicitly linked at independent intake.
        if not independent or not r.get(db, ResearchProject, topic.project_id).is_independent:
            raise r.ResearchError('wrong_project', 'The original conclusion is no longer in scope', 403)
    conclusion = db.scalar(select(ResearchConclusion).where(ResearchConclusion.topic_id == topic.id))
    if conclusion: r.validate_evidence(db, topic.id, conclusion.evidence_refs)
    if independent:
        if not conclusion:
            raise r.ResearchError('not_found', 'No saved conclusion for this research', 404)
        return {'topic_id': topic.id, 'conclusion': {'id': conclusion.id, 'text': conclusion.text}}
    return {'topic_id': topic.id, 'title': topic.title, 'question': topic.question,
        'research_kind': topic.research_kind, 'conclusion': r.row(conclusion) if conclusion else None}


def validate_source(db, draft):
    for subject in draft.subjects: validate_frozen_subject(db, subject)
    followup_context(db, draft)


def references_strategy(db, strategy_id):
    return any(subject.get('strategy_snapshot', {}).get('id') == str(strategy_id)
        for subjects in db.scalars(select(ResearchTaskDraft.subjects)) for subject in subjects)


def handoff(db, draft):
    if not draft.topic_id: return 'intake', None
    turn = r.get(db, CodexTurn, draft.initial_turn_id)
    if turn.started_at: return 'ready', None
    prerequisite = turn.context_manifest.get('handoff_source_turn_id')
    origin = db.get(CodexTurn, prerequisite) if prerequisite else None
    if turn.status in {'cancelled', 'failed', 'interrupted'}:
        return 'blocked', turn.error_code or turn.status
    if origin and origin.status != 'completed' and not turn.context_manifest.get('retry_of_turn_id'):
        if origin.status in {'failed', 'interrupted', 'cancelled', 'uncertain'}:
            return 'blocked', 'handoff_' + origin.status
        return 'waiting', None
    return 'ready', None


def out(db, draft):
    value = {key: item for key, item in r.row(draft).items()
        if key not in {'assigned_project_id', 'generated_by_turn_id', 'promoted_by_turn_id', 'config_id'}}
    value.update(current_project_id=projects.visible_id(db, current_project(db, draft)),
        codex_promoted=bool(draft.promoted_by_turn_id))
    if value['proposal'] and 'requires_new_computation' not in value['proposal']:
        # Describe the already-persisted capability without rewriting its historical intent.
        value['proposal'] = {**value['proposal'], 'requires_new_computation': draft.research_kind != 'diagnosis'}
    value['handoff_status'], value['handoff_error'] = handoff(db, draft)
    return value


def detail(db, project_id, draft_id):
    draft = get(db, project_id, draft_id)
    result = out(db, draft)
    visible = []
    for subject in draft.subjects:
        try: current = validate_frozen_subject(db, subject)
        except r.ResearchError as exc:
            if exc.code not in UNAVAILABLE: raise
            visible.append({**subject_reference(subject), 'name': subject.get('name'), 'version': subject.get('version'), 'unavailable_reason': exc.code})
            result['proposal'] = None
        else: visible.append({**subject, **({'execution_status': current['execution_status']} if 'execution_status' in current else {})})
    result['subjects'] = visible
    try: followup_context(db, draft)
    except r.ResearchError as exc:
        if exc.code not in UNAVAILABLE: raise
        result.update(proposal=None, handoff_status='blocked', handoff_error=exc.code)
    return result


def list_drafts(db, project_id, limit=20, offset=0):
    projects.require_public(db, project_id)
    query = select(ResearchTaskDraft).outerjoin(ResearchTopic, ResearchTopic.id == ResearchTaskDraft.topic_id).where(
        func.coalesce(ResearchTopic.project_id, ResearchTaskDraft.assigned_project_id, ResearchTaskDraft.project_id) == project_id)
    rows = db.scalars(query.order_by(ResearchTaskDraft.updated_at.desc(), ResearchTaskDraft.id).limit(limit).offset(offset))
    return {'items': [detail(db, item.project_id, item.id) for item in rows],
        'total': db.scalar(select(func.count()).select_from(query.subquery())), 'limit': limit, 'offset': offset}


def require_ready(db, configuration):
    chat.validate_model(db, configuration.model, configuration.effort)
    if not chat.runtime(db).get('authenticated'):
        raise r.ResearchError('codex_auth_required', 'Sign in before starting research', 409)


def start(db, payload, key, owner_hash=None):
    projects.human_only(); projects.scope_lock(db)
    def action():
        require_ready(db, payload.configuration)
        subjects = [freeze_subject(db, subject) for subject in payload.subjects]
        if payload.project_id: project = projects.require_active(db, str(payload.project_id), public=True)
        else:
            project = ResearchProject(name=f'Research · {chat.now().date()}', goal=payload.text.strip(), background='', scope='', is_independent=True)
            db.add(project); db.flush()
        origin = None
        if payload.source_topic_id:
            origin = r.get(db, ResearchTopic, str(payload.source_topic_id))
            source_project = projects.require_active(db, origin.project_id)
            if origin.status != 'completed' or not (origin.project_id == project.id or project.is_independent and source_project.is_independent):
                raise r.ResearchError('invalid_followup', 'Choose a completed independent research or a topic in this project', 422)
            if not subjects and not project.is_independent:
                subjects = [validate_frozen_subject(db, item) for item in origin.creation_context.get('subjects', [])]
        draft = ResearchTaskDraft(project_id=project.id, source_topic_id=origin.id if origin else None, subjects=subjects, initial_text=payload.text.strip())
        db.add(draft); db.flush()
        followup_context(db, draft)
        if payload.context_references:
            from src.research.context_service import set_references
            set_references(db, 'draft', draft.id, payload.context_references, 0, owner_hash=owner_hash)
        config = chat.configure(db, project.id, payload.configuration, f'intake:{draft.id}', 'project')
        draft.config_id = config['id']
        turn = chat.enqueue_message(db, project.id, MessageInput(text=payload.text, config_id=config['id'], task_draft_id=draft.id), f'intake:{draft.id}')
        if not payload.project_id:
            initial = r.get(db, CodexTurn, turn['id'])
            initial.context_manifest = {**initial.context_manifest, 'provisional_project_name': project.name}
        return {'project_id': project.id, 'draft_id': draft.id, 'turn_id': turn['id']}
    return r.mutation(db, 'start_research', key, payload.model_dump(mode='json'), action)


def bound_turn(db, project_id, draft_id=None):
    turn = projects.active_turn(db, project_id)
    bound_id = turn.context_manifest.get('task_draft_id')
    if not bound_id or (draft_id and bound_id != draft_id):
        raise r.ResearchError('wrong_task_draft', 'This call is bound to one research', 403)
    get(db, turn.conversation_id, bound_id)
    return turn


def update(db, project_id, draft_id, payload, key, *, ai=False):
    projects.scope_lock(db)
    if not ai: projects.human_only()
    turn = bound_turn(db, project_id, draft_id) if ai else None
    intake_id = turn.conversation_id if ai else project_id
    def action():
        draft = get(db, intake_id, draft_id, lock=True)
        projects.require_active(db, current_project(db, draft))
        if draft.topic_id: raise r.ResearchError('task_already_promoted', 'Continue the topic conversation')
        if draft.revision != payload.revision: raise r.ResearchError('task_draft_changed', 'Reload the current research before saving')
        if draft.revision == 1 and not draft.assigned_project_id:
            initial = db.scalar(select(CodexTurn).where(CodexTurn.conversation_id == project_id,
                CodexTurn.context_manifest['task_draft_id'].as_string() == draft.id).order_by(CodexTurn.created_at, CodexTurn.id).limit(1))
            project = r.get(db, ResearchProject, project_id)
            if initial and project.name == initial.context_manifest.get('provisional_project_name'):
                project.name = payload.proposal.title
                project.updated_at = chat.now()
        draft.subjects = [freeze_subject(db, subject) for subject in payload.proposal.subjects]
        draft.proposal = payload.proposal.model_dump(mode='json')
        draft.research_kind = payload.proposal.research_kind
        draft.revision += 1
        draft.generated_by_turn_id = turn.id if turn else None
        draft.updated_at = chat.now(); db.flush()
        chat.event(db, intake_id, 'task_draft_saved', {'draft_id': draft.id, 'revision': draft.revision}, turn.id if turn else None)
        return out(db, draft)
    result = r.mutation(db, f'save_task_draft:{draft_id}', key, payload.model_dump(mode='json'), action)
    validate_source(db, get(db, intake_id, draft_id))
    return result


def save_ai(db, payload):
    return update(db, str(payload.project_id), str(payload.draft_id), DraftUpdate(revision=payload.revision,
        proposal=payload.proposal), payload.idempotency_key, ai=True)


def context(db, project_id, draft_id):
    draft = get(db, project_id, draft_id); validate_source(db, draft)
    return {'task_draft': out(db, draft), 'followup_context': followup_context(db, draft), 'task_proposal_schema': TaskProposal.model_json_schema(),
        'task_instructions': 'Infer the research purpose from the original user request and later clarifications together. Explicitly record whether new computation is required. A request to backtest, compare newly computed results, or test effectiveness must use an executable kind, even if the discussion also asks for diagnosis. Diagnosis only reads existing evidence. Ask one chat question before promotion if execution intent is ambiguous. Resolve exact subjects with bounded discovery; unknown historical algorithm identity must stay unknown. Current registered rules can start a new strategy-category study, not relabel the historical version. Save a short readable task title and task card, then call promote_research_task_draft as soon as purpose and subjects are clear. Missing experiment details can be clarified in planning. Promotion never approves computation. After promotion finish this project reply; the platform queues a separate topic-scoped planning call.'}


def promote(db, payload):
    project_id, draft_id = str(payload.project_id), str(payload.draft_id)
    projects.scope_lock(db)
    origin = bound_turn(db, project_id, draft_id)
    def action():
        projects.require_active(db, project_id)
        draft = get(db, origin.conversation_id, draft_id, lock=True)
        if draft.topic_id:
            return {'project_id': project_id, 'draft_id': draft.id, 'topic_id': draft.topic_id, 'turn_id': draft.initial_turn_id}
        if draft.revision != payload.revision: raise r.ResearchError('task_draft_changed', 'Reload the latest research task before promotion')
        if not draft.proposal: raise r.ResearchError('task_proposal_missing', 'Save the structured research task first', 422)
        if db.scalar(select(CodexTurn.id).where(CodexTurn.conversation_id == draft.project_id, CodexTurn.status == 'queued',
                CodexTurn.context_manifest['task_draft_id'].as_string() == draft.id).limit(1)):
            raise r.ResearchError('newer_user_message', 'Read the queued user clarification before creating a topic')
        validate_source(db, draft)
        if draft.config_id != origin.config_id: raise r.ResearchError('configuration_changed', 'Use the latest user-selected configuration in the next research turn')
        old_config = r.get(db, CodexConfiguration, origin.config_id)
        configuration = ConfigurationInput.model_validate({key: getattr(old_config, key) for key in ConfigurationInput.model_fields})
        require_ready(db, configuration)
        proposal = TaskProposal.model_validate(draft.proposal)
        topic = r.create_topic_from_intake(db, project_id=project_id, proposal=proposal.model_dump(mode='json'), subjects=draft.subjects,
            creation_context={'source_topic_id': draft.source_topic_id, 'task_draft_id': draft.id, 'task_draft_revision': draft.revision, 'promoted_task': draft.proposal,
                'project_conversation_id': draft.project_id, 'generated_by_turn_id': draft.generated_by_turn_id, 'promoted_by_turn_id': origin.id})
        config = chat.configure(db, topic.id, configuration, f'task-draft:{draft.id}')
        text = '继续用户的研究。先读取 get_research_context 中的完整研究任务、对象和讨论摘要。诊断任务给出有依据的诊断；其它研究按研究目的拟定方案，必要时在聊天中澄清一个关键问题。研发使用工程规格草案。所有计算及研发仍待人工预算审批。\n' + proposal.question
        initial = chat.enqueue_message(db, topic.id, MessageInput(text=text, config_id=config['id']), f'task-draft:{draft.id}')
        first = r.get(db, CodexTurn, initial['id'])
        first.context_manifest = {**first.context_manifest, 'handoff_source_turn_id': origin.id,
            **({'research_context': origin.context_manifest['research_context']} if 'research_context' in origin.context_manifest else {})}
        draft.topic_id = topic.id; draft.initial_turn_id = first.id; draft.promoted_by_turn_id = origin.id; draft.updated_at = chat.now()
        db.flush(); chat.event(db, draft.project_id, 'task_promoted', {'draft_id': draft.id, 'topic_id': topic.id}, origin.id)
        return {'project_id': project_id, 'draft_id': draft.id, 'topic_id': topic.id, 'turn_id': first.id}
    return r.mutation(db, f'promote_task_draft:{draft_id}', payload.idempotency_key, {'revision': payload.revision}, action)


def discover(db, payload):
    bound_turn(db, str(payload.project_id))
    if payload.kind == 'strategy_type':
        from src.services.strategy_registry import build_strategy_catalog
        entries = [{'kind': 'strategy_type', 'strategy_type': item['strategy_type'], 'name': item.get('name') or item['strategy_type'],
            'algorithm_revision': item.get('algorithm_revision')} for item in build_strategy_catalog()
            if payload.query.casefold() in str(item.get('name', '') + ' ' + item['strategy_type']).casefold()]
        return {'items': entries[payload.offset:payload.offset + payload.limit], 'total': len(entries), 'limit': payload.limit, 'offset': payload.offset}
    if payload.kind == 'strategy':
        query = select(Strategy)
        if payload.query: query = query.where(or_(Strategy.name.icontains(payload.query, autoescape=True), Strategy.strategy_key.icontains(payload.query, autoescape=True)))
        rows = db.scalars(query.order_by(Strategy.name, Strategy.version.desc(), Strategy.id).limit(payload.limit).offset(payload.offset))
        items = [{'kind': 'strategy', 'id': str(item.id), 'name': item.name, 'version': item.version, 'strategy_type': item.strategy_type,
            'algorithm_revision': item.algorithm_revision, 'is_current': item.is_current} for item in rows]
    else:
        from src.services.research_read_service import sealed_backtests, sealed_windows
        query = select(StrategyRun, Strategy.name).join(Strategy, Strategy.id == StrategyRun.strategy_id).where(StrategyRun.mode == 'backtest')
        if payload.query: query = query.where(Strategy.name.icontains(payload.query, autoescape=True))
        hidden_runs, _ = sealed_backtests(db, sealed_windows(db))
        if hidden_runs:
            query = query.where(StrategyRun.id.not_in(hidden_runs))
        rows = db.execute(query.order_by(StrategyRun.created_at.desc(), StrategyRun.id).limit(payload.limit).offset(payload.offset))
        items = [r.backtest_reference(item, name) | {'kind': 'backtest', 'status': item.status} for item, name in rows]
    return {'items': items, 'total': db.scalar(select(func.count()).select_from(query.subquery())), 'limit': payload.limit, 'offset': payload.offset}


def read_source(db, payload):
    turn = bound_turn(db, str(payload.project_id))
    subject = freeze_subject(db, payload.subject)
    manifest = dict(turn.context_manifest)
    references = manifest.get('discovered_subjects', [])
    if subject_reference(subject) not in [subject_reference(item) for item in references]:
        if len(references) >= 20: raise r.ResearchError('context_limit', 'Read at most 20 sources in one call', 422)
        turn.context_manifest = {**manifest, 'discovered_subjects': [*references, subject]}
    return r.bounded(subject)
