"""Project references never own or mutate independent strategy assets."""
from collections import defaultdict
from uuid import UUID

from sqlalchemy import func, select
from src.models.tables import (CodexConversation, CodexTurn, ResearchExperiment,
    ResearchPlan, ResearchProject, ResearchTaskDraft, ResearchTopic, Strategy, StrategyAllocation, StrategyPortfolio)
from src.research import projects, service as r
from src.research.engineering_models import ResearchOutcome
from src.research.project_asset_models import ProjectStrategyLink
from src.services.strategy_registry import strategy_execution_issue


def ensure_link(db, project_id, strategy_id, purpose='outcome', note=''):
    """Called inside the creating/adopting transaction, under the project scope lock."""
    projects.require_active(db, project_id)
    r.get(db, Strategy, strategy_id)
    link = db.get(ProjectStrategyLink, (project_id, strategy_id))
    if link is None:
        link = ProjectStrategyLink(project_id=project_id, strategy_id=strategy_id, purpose=purpose, note=note)
        db.add(link)
        db.flush()
    return link


def link_version(db, project_id, payload, key):
    projects.human_only(); projects.scope_lock(db)
    def action():
        existing = db.get(ProjectStrategyLink, (project_id, payload.strategy_id))
        if existing is not None and (existing.purpose, existing.note) != (payload.purpose, payload.note):
            raise r.ResearchError('project_strategy_exists', 'Edit the existing project reference')
        link = ensure_link(db, project_id, payload.strategy_id, payload.purpose, payload.note)
        return _membership(link)
    return r.mutation(db, f'project_strategy_add:{project_id}', key, payload.model_dump(mode='json'), action)


def edit_link(db, project_id, strategy_id, payload, key):
    projects.human_only(); projects.scope_lock(db)
    def action():
        projects.require_active(db, project_id)
        link = db.get(ProjectStrategyLink, (project_id, strategy_id), with_for_update=True)
        if link is None: raise r.ResearchError('not_found', 'Project reference not found', 404)
        if link.revision != payload.revision:
            raise r.ResearchError('project_strategy_changed', 'Reload the current project reference')
        link.purpose, link.note = payload.purpose, payload.note
        link.revision += 1
        db.flush()
        return _membership(link)
    return r.mutation(db, f'project_strategy_edit:{project_id}:{strategy_id}', key,
        payload.model_dump(mode='json'), action)


def remove_link(db, project_id, strategy_id, revision, key):
    projects.human_only(); projects.scope_lock(db)
    def action():
        projects.require_active(db, project_id)
        link = db.get(ProjectStrategyLink, (project_id, strategy_id), with_for_update=True)
        if link is None: raise r.ResearchError('not_found', 'Project reference not found', 404)
        if link.revision != revision:
            raise r.ResearchError('project_strategy_changed', 'Reload the current project reference')
        db.delete(link); db.flush()
        return {'strategy_id': str(strategy_id), 'removed': True}
    return r.mutation(db, f'project_strategy_remove:{project_id}:{strategy_id}', key,
        {'revision': revision}, action)


def _membership(link):
    return {'purpose': link.purpose, 'note': link.note, 'revision': link.revision}


def _subject_ids(subjects):
    for item in subjects:
        identity = item.get('strategy_snapshot', {}).get('id')
        if identity: yield UUID(identity)


def _plan_ids(plan):
    spec, snapshot = plan.spec, plan.snapshot
    if spec.get('strategy_id'): yield UUID(spec['strategy_id'])
    for item in [*spec.get('members', []), *spec.get('definitions', [])]:
        if item.get('strategy_id'): yield UUID(item['strategy_id'])
    for item in [snapshot.get('strategy'), snapshot.get('baseline'),
            *snapshot.get('members', []), *snapshot.get('definitions', [])]:
        if item:
            identity = item.get('id') or item.get('identity', {}).get('strategy_id')
            if identity: yield UUID(identity)


def _relationships(db, project_id):
    manual = {link.strategy_id: link for link in db.scalars(select(ProjectStrategyLink)
        .where(ProjectStrategyLink.project_id == project_id))}
    derived = defaultdict(list)
    topics = {topic.id: topic for topic in db.scalars(select(ResearchTopic).where(ResearchTopic.project_id == project_id))}
    inputs = defaultdict(set)
    for draft in db.scalars(select(ResearchTaskDraft).where(func.coalesce(ResearchTaskDraft.assigned_project_id, ResearchTaskDraft.project_id) == project_id,
            ResearchTaskDraft.topic_id.is_(None))):
        for identity in _subject_ids(draft.subjects):
            derived[identity].append({'kind': 'research', 'id': draft.id,
                'title': draft.initial_text[:160], 'href': f'/research/projects/{draft.project_id}?draft_id={draft.id}'})
    for topic in topics.values():
        if topic.baseline_strategy_id: inputs[topic.id].add(topic.baseline_strategy_id)
        if topic.source.get('type') == 'strategy': inputs[topic.id].add(UUID(topic.source['id']))
        if topic.source.get('type') == 'backtest' and topic.source.get('strategy_id'):
            inputs[topic.id].add(UUID(topic.source['strategy_id']))
        inputs[topic.id].update(_subject_ids(topic.creation_context.get('subjects', [])))
    for plan in db.scalars(select(ResearchPlan).where(ResearchPlan.topic_id.in_(topics))):
        inputs[plan.topic_id].update(_plan_ids(plan))
    for topic_id, strategy_id in db.execute(select(ResearchExperiment.research_topic_id,
            ResearchExperiment.spec['strategyId'].as_string()).where(ResearchExperiment.research_topic_id.in_(topics))):
        # Artifact-only experiments have a virtual identity until formal integration.
        if strategy_id and not strategy_id.startswith('research:'):
            inputs[topic_id].add(UUID(strategy_id))
    for topic_id, identities in inputs.items():
        for identity in identities:
            derived[identity].append({'kind': 'research', 'id': topic_id,
                'title': topics[topic_id].title, 'href': f'/research/{topic_id}'})
    for outcome in db.scalars(select(ResearchOutcome).where(ResearchOutcome.topic_id.in_(topics),
            ResearchOutcome.strategy_id.is_not(None))):
        try: r.validate_evidence(db, outcome.topic_id, outcome.evidence_refs)
        except r.ResearchError as exc:
            if exc.code in {'sealed_holdout', 'not_found', 'invalid_evidence'}: continue
            raise
        derived[UUID(outcome.strategy_id)].append({'kind': 'adopted', 'id': outcome.id,
            'title': topics[outcome.topic_id].title, 'href': f'/research/{outcome.topic_id}?tab=conclusion'})
    for allocation, portfolio in db.execute(select(StrategyAllocation, StrategyPortfolio)
            .join(StrategyPortfolio, StrategyPortfolio.name == StrategyAllocation.portfolio_name)
            .where(StrategyPortfolio.project_id == project_id)):
        derived[allocation.strategy_id].append({'kind': 'paper', 'id': str(portfolio.id),
            'title': portfolio.name, 'href': f'/paper-trading/portfolios/{portfolio.id}?accountId={portfolio.paper_account_id}'})
    return manual, derived


def strategy_page(db, project_id, limit=20, offset=0, q=''):
    r.get(db, ResearchProject, project_id)
    manual, derived = _relationships(db, project_id)
    stmt = select(Strategy).where(Strategy.id.in_(manual.keys() | derived.keys()))
    if q:
        term = '%' + q.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        stmt = stmt.where(Strategy.name.ilike(term, escape='\\') | Strategy.strategy_key.ilike(term, escape='\\'))
    rows = list(db.scalars(stmt.order_by(Strategy.name, Strategy.strategy_key, Strategy.version.desc())))
    from src.services.strategy_family_service import _research_references, _origins
    from src.services.research_read_service import sealed_windows
    windows = sealed_windows(db)
    origins = _origins(db, rows)
    families = {}
    for row in rows:
        references = derived[row.id]
        if any(item['kind'] == 'research' for item in references):
            safe, _ = _research_references(db, str(row.id), windows)
            origin = origins[row.id]
            references = [item for item in references if item['kind'] != 'research' or
                (origin['visibility'] == 'visible' and origin.get('topic_id') == item['id']) or any(
                    ref['id'] == item['id'] or ref['href'].split('?')[0] == item['href'] for ref in safe)]
        if row.id not in manual and not references: continue
        family = families.setdefault(row.strategy_key, {'strategy_key': row.strategy_key, 'name': row.name, 'versions': []})
        family['versions'].append({'strategy_id': row.id, 'strategy_type': row.strategy_type, 'version': row.version,
            'status': row.status, 'is_current': row.is_current, 'algorithm_revision': row.algorithm_revision,
            'execution_unavailable_reason': strategy_execution_issue(row),
            'manual_link': _membership(manual[row.id]) if row.id in manual else None,
            'derived': references})
    items = list(families.values())
    current = {key: (identity, version) for key, identity, version in db.execute(
        select(Strategy.strategy_key, Strategy.id, Strategy.version).where(Strategy.strategy_key.in_(families), Strategy.is_current.is_(True)))}
    for family in items:
        identity, version = current.get(family['strategy_key'], (None, None))
        family['current_strategy_id'], family['current_version'] = identity, version
    return {'items': items[offset:offset+limit], 'total': len(items),
        'version_count': sum(len(item['versions']) for item in items), 'limit': limit, 'offset': offset}


def overview(db, project_id):
    # Aggregate persisted facts only. No broker account calls and no first-page totals.
    from src.codex.service import _usage_bucket
    page = strategy_page(db, project_id, limit=2**31-1)
    versions = [version for family in page['items'] for version in family['versions']]
    portfolio_counts = dict(db.execute(select(StrategyPortfolio.status, func.count()).where(
        StrategyPortfolio.project_id == project_id).group_by(StrategyPortfolio.status)).all())
    from src.models.tables import PaperTradingAccount
    accounts = list(db.scalars(select(PaperTradingAccount).join(StrategyPortfolio,
        StrategyPortfolio.paper_account_id == PaperTradingAccount.id).where(StrategyPortfolio.project_id == project_id).distinct()))
    topic_ids = select(ResearchTopic.id).where(ResearchTopic.project_id == project_id)
    from src.research.budgets import cumulative_budgets
    budgets = list(cumulative_budgets(db, list(db.scalars(topic_ids))).values())
    conversation_ids = select(CodexConversation.id).where((CodexConversation.project_id == project_id) |
        CodexConversation.topic_id.in_(topic_ids))
    from src.knowledge.models import KnowledgeJob, KnowledgeJobStep
    knowledge_turns = select(KnowledgeJobStep.turn_id).join(KnowledgeJob,
        KnowledgeJob.id == KnowledgeJobStep.job_id).where((KnowledgeJob.source_project_id == project_id) |
            (KnowledgeJobStep.sources[0]['project_id'].as_string() == project_id))
    # An intake conversation may contain unrelated drafts. Attribute a bound
    # turn to its current draft/topic owner, never to the entire original project.
    draft = ResearchTaskDraft
    intake = (draft.project_id == CodexTurn.conversation_id) & (
        draft.id == CodexTurn.context_manifest['task_draft_id'].as_string())
    owned = (draft.topic_id.in_(topic_ids) | (draft.topic_id.is_(None) &
        (func.coalesce(draft.assigned_project_id, draft.project_id) == project_id)))
    turns = list(db.execute(select(CodexTurn.kind, CodexTurn.usage).outerjoin(draft, intake).where(
        (draft.id.is_(None) & CodexTurn.conversation_id.in_(conversation_ids)) | owned |
        CodexTurn.id.in_(knowledge_turns), CodexTurn.started_at.is_not(None))))
    from src.knowledge.service import project_counts
    return {'strategies': {'family_count': page['total'], 'version_count': page['version_count'],
            'manual_version_count': sum(v['manual_link'] is not None for v in versions),
            'unavailable_version_count': sum(v['execution_unavailable_reason'] is not None for v in versions)},
        'paper': {'total': sum(portfolio_counts.values()), **{key: portfolio_counts.get(key, 0) for key in ('draft','active','archived')},
            'attention_count': sum(account.reconciliation.get('isolation_status') == 'blocked' for account in accounts)},
        'computation': {'scheduled': sum(value['allocated'] for value in budgets),
            **{key: sum(value[key] for value in budgets) for key in ('completed','failed','cancelled')}},
        'tokens': {'automatic': _usage_bucket(turn.usage for turn in turns if turn.kind in {'analysis', 'knowledge'}),
            'manual': _usage_bucket(turn.usage for turn in turns if turn.kind == 'chat'),
            'total': _usage_bucket(turn.usage for turn in turns)}, 'knowledge': project_counts(db, project_id)}
