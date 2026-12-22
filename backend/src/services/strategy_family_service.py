"""Read-only family projections; fixed versions and following plans stay distinct."""
from collections import defaultdict
from types import SimpleNamespace
from uuid import UUID

from sqlalchemy import String, func, or_, select
from sqlalchemy.orm import defer, load_only, undefer

from src.models.tables import (BacktestJob, ExperimentCandidate, ExperimentTrial, ResearchExperiment, ResearchPlan, ResearchStep,
    ResearchProject, ResearchTaskDraft, ResearchTopic, SignalReport, SignalScanPlan, SignalScanRun, SignalScanStrategyRun,
    Strategy, StrategyAllocation, StrategyPortfolio, StrategyRun)
from src.research.engineering_models import ResearchOutcome
from src.schemas.strategy_families import StrategyOriginOut, StrategyOut
from src.services.research_read_service import sealed_experiment_ids, sealed_windows, window_sealed
from src.services.strategy_registry import extract_description, strategy_execution_issue


def strategy_output(row):
    return StrategyOut(id=row.id, strategy_key=row.strategy_key, display_name=row.name, name=row.name,
        description=extract_description(row.params), strategy_type=row.strategy_type, params=row.params,
        status=row.status, version=row.version, parent_strategy_id=row.parent_strategy_id,
        algorithm_revision=row.algorithm_revision, is_current=row.is_current,
        execution_unavailable_reason=strategy_execution_issue(row), created_at=row.created_at, updated_at=row.updated_at)


def _unknown(reason=None):
    return StrategyOriginOut(kind='unknown', visibility='unavailable' if reason else 'none', reason=reason).model_dump()


def _experiments(db, identities):
    # Frozen experiment specs contain large universes; visibility only needs these fields.
    return {row.id: SimpleNamespace(id=row.id, research_topic_id=row.research_topic_id,
        spec={'strategyId': row.strategy_id, 'inSample': row.in_sample, 'outOfSample': row.out_of_sample})
        for row in db.execute(select(ResearchExperiment.id, ResearchExperiment.research_topic_id,
            ResearchExperiment.spec['strategyId'].as_string().label('strategy_id'),
            ResearchExperiment.spec['inSample'].label('in_sample'),
            ResearchExperiment.spec['outOfSample'].label('out_of_sample'))
            .where(ResearchExperiment.id.in_(identities)))}


def _origins(db, strategies):
    """Provenance requires saved owner links, never names or idempotency keys."""
    result = {row.id: _unknown() for row in strategies}
    if not strategies:
        return result
    ids = [row.id for row in strategies]
    carriers = {row.id: row.strategy_key.split(':')[1] for row in strategies
                if row.strategy_key.startswith('research:') and len(row.strategy_key.split(':')) >= 2}
    candidates = list(db.execute(select(ExperimentCandidate.id, ExperimentCandidate.experiment_id,
        ExperimentCandidate.promoted_strategy_id, ExperimentCandidate.aggregate_metrics['verification'].label('verification'))
        .where(ExperimentCandidate.promoted_strategy_id.in_(ids))))
    if not carriers and not candidates:
        return result
    outcomes = {row.strategy_id: row for row in db.scalars(select(ResearchOutcome).options(load_only(
        ResearchOutcome.id, ResearchOutcome.strategy_id, ResearchOutcome.candidate_id, ResearchOutcome.topic_id))
        .where(ResearchOutcome.strategy_id.in_([str(identity) for identity in ids]), ResearchOutcome.status == 'integrated'))}
    experiment_ids = {row.experiment_id for row in candidates}
    links = list(db.execute(select(ResearchStep.plan_id, ResearchStep.experiment_id, ResearchStep.sequence,
        ResearchPlan.revision, ResearchPlan.topic_id, ResearchTopic.title)
        .join(ResearchPlan, ResearchPlan.id == ResearchStep.plan_id)
        .join(ResearchTopic, ResearchTopic.id == ResearchPlan.topic_id)
        .where(or_(ResearchStep.plan_id.in_(set(carriers.values())), ResearchStep.experiment_id.in_(experiment_ids)))
        .order_by(ResearchStep.sequence, ResearchStep.id)))
    experiment_ids.update(link.experiment_id for link in links if link.experiment_id)
    experiments = _experiments(db, experiment_ids)
    windows = sealed_windows(db)
    hidden = sealed_experiment_ids(db, list(experiments.values()), windows)
    by_plan, by_experiment = defaultdict(list), {}
    for link in links:
        by_plan[link.plan_id].append(link)
        by_experiment[link.experiment_id] = link

    def project(kind, link, experiment, candidate=None, outcome=None):
        if experiment is None or link is None or link.topic_id != experiment.research_topic_id:
            return _unknown('source_unavailable')
        if experiment.id in hidden:
            return _unknown('sealed_holdout')
        verification_id = None
        if candidate is not None:
            verification = candidate.verification
            if verification is not None:
                if not isinstance(verification, dict):
                    return _unknown('invalid_research_evidence')
                raw = verification.get('runId')
                if raw is not None:
                    try:
                        identity = UUID(raw)
                    except (ValueError, TypeError, AttributeError):
                        return _unknown('invalid_research_evidence')
                    run = db.execute(select(StrategyRun.window_start, StrategyRun.window_end)
                        .where(StrategyRun.id == identity)).one_or_none()
                    if run is not None and not window_sealed(windows, run.window_start, run.window_end):
                        verification_id = identity
        return StrategyOriginOut(kind=kind, visibility='visible', topic_id=link.topic_id,
            topic_title=link.title, plan_id=link.plan_id, plan_revision=link.revision,
            experiment_id=experiment.id, candidate_id=candidate.id if candidate else None,
            outcome_id=outcome.id if outcome else None, verification_run_id=verification_id,
            href=f'/research/{link.topic_id}?tab=plan&plan_id={link.plan_id}').model_dump()

    for identity, plan_id in carriers.items():
        owned = [(link, experiments.get(link.experiment_id)) for link in by_plan[plan_id]
                 if link.experiment_id and experiments.get(link.experiment_id) is not None
                 and isinstance(experiments[link.experiment_id].spec, dict)
                 and experiments[link.experiment_id].spec.get('strategyId') == str(identity)]
        if owned:
            if any(experiment.id in hidden for _, experiment in owned):
                result[identity] = _unknown('sealed_holdout')
            else:
                result[identity] = project('research', *owned[0])
    for candidate in candidates:
        outcome = outcomes.get(str(candidate.promoted_strategy_id))
        if outcome is None or outcome.candidate_id != str(candidate.id):
            result[candidate.promoted_strategy_id] = _unknown('source_unavailable')
            continue
        experiment = experiments.get(candidate.experiment_id)
        if experiment is None or outcome.topic_id != experiment.research_topic_id:
            result[candidate.promoted_strategy_id] = _unknown('source_unavailable')
            continue
        result[candidate.promoted_strategy_id] = project('adopted', by_experiment.get(candidate.experiment_id),
            experiment, candidate, outcome)
    return result


def list_strategy_families(db, *, q='', strategy_type=None, status='all', origin='all', limit=20, offset=0):
    if not 1 <= limit <= 50 or offset < 0 or status not in {'all', 'draft', 'active', 'archived'} or origin not in {'all', 'research', 'adopted', 'unknown'}:
        raise ValueError('invalid family filters or pagination')
    filters = []
    keyword = q.strip().casefold()
    if keyword:
        filters.append(or_(func.lower(Strategy.name).contains(keyword, autoescape=True),
            func.lower(Strategy.strategy_key).contains(keyword, autoescape=True)))
    if strategy_type:
        filters.append(Strategy.strategy_type == strategy_type)
    if status != 'all':
        filters.append(Strategy.status == status)
    if origin != 'all':
        # Unknown versions need no provenance scan. Resolve only plausible saved source owners,
        # then apply their visible IDs before SQL grouping/counting/pagination.
        promoted = select(ExperimentCandidate.id).where(ExperimentCandidate.promoted_strategy_id == Strategy.id).exists()
        source_rows = list(db.execute(select(Strategy.id, Strategy.strategy_key).where(*filters,
            or_(Strategy.strategy_key.startswith('research:'), promoted))))
        visible = _origins(db, source_rows)
        if origin == 'unknown':
            identities = [identity for identity, value in visible.items() if value['kind'] != 'unknown']
        else:
            identities = [identity for identity, value in visible.items() if value['kind'] == origin]
        filters.append(Strategy.id.not_in(identities) if origin == 'unknown' else Strategy.id.in_(identities))
    matched = select(Strategy.strategy_key, func.count().label('matched_count'),
        func.max(Strategy.version).label('matched_version')).where(*filters).group_by(Strategy.strategy_key).subquery()
    grouped = select(Strategy.strategy_key, func.count().label('version_count'),
        func.max(Strategy.updated_at).label('updated_at')).group_by(Strategy.strategy_key).subquery()
    total = db.scalar(select(func.count()).select_from(matched))
    total_versions = db.scalar(select(func.count()).select_from(Strategy).join(matched,
        matched.c.strategy_key == Strategy.strategy_key))
    page = list(db.execute(select(grouped, matched.c.matched_count, matched.c.matched_version)
        .join(matched, matched.c.strategy_key == grouped.c.strategy_key)
        .order_by(grouped.c.updated_at.desc().nullslast(), grouped.c.strategy_key).limit(limit).offset(offset)))
    keys = [row.strategy_key for row in page]
    rows = list(db.scalars(select(Strategy).options(defer(Strategy.params), defer(Strategy.cur_position))
        .where(Strategy.strategy_key.in_(keys)).order_by(Strategy.version.desc(), Strategy.id)))
    origins = _origins(db, rows)
    families = defaultdict(list)
    for row in rows:
        families[row.strategy_key].append(row)
    current_ids = [row.id for row in rows if row.is_current]
    currents = {row.id: row for row in db.scalars(select(Strategy).options(undefer(Strategy.params), defer(Strategy.cur_position))
        .where(Strategy.id.in_(current_ids)))}
    items = []
    for summary in page:
        key, versions = summary.strategy_key, families[summary.strategy_key]
        current = next((row for row in versions if row.is_current), None)
        match = next(row for row in versions if row.version == summary.matched_version)
        items.append(dict(strategy_key=key, name=(current or versions[0]).name,
            strategy_types=sorted({row.strategy_type for row in versions}),
            current=strategy_output(currents[current.id]) if current else None,
            current_origin=origins[current.id]['kind'] if current else None, version_count=len(versions),
            matched_version_count=summary.matched_count, matched_version=dict(id=match.id, version=match.version,
                strategy_type=match.strategy_type, status=match.status, origin=origins[match.id]['kind']),
            latest_version=versions[0].version, origins=sorted({origins[row.id]['kind'] for row in versions}), updated_at=summary.updated_at))
    category_counts = dict(db.execute(select(Strategy.strategy_type, func.count(func.distinct(Strategy.strategy_key)))
        .where(Strategy.is_current.is_(True)).group_by(Strategy.strategy_type)).all())
    return dict(items=items, total=total, total_versions=total_versions,
                category_counts=category_counts, limit=limit, offset=offset)


def _references(items, limit, hidden=0):
    return dict(total=len(items) + hidden, unavailable_count=hidden, items=items[:limit], limit=limit)


def _selection(plan):
    if not isinstance(plan.strategies, list) or any(not isinstance(item, dict) for item in plan.strategies):
        raise ValueError('Invalid saved signal-plan strategy selection')
    return plan.strategies


def _research_references(db, identity, windows):
    """Read fixed identity fragments, excluding frozen universes and runtime payloads."""
    topics = list(db.execute(select(ResearchTopic.id, ResearchTopic.title, ResearchTopic.status,
        ResearchTopic.baseline_strategy_id, ResearchTopic.source['id'].as_string().label('source_id'),
        ResearchTopic.source['type'].as_string().label('source_type'),
        ResearchTopic.source['strategy_id'].as_string().label('source_strategy_id'),
        ResearchTopic.creation_context['subjects'].label('subjects')).order_by(ResearchTopic.updated_at.desc(), ResearchTopic.id)))
    topic_refs = [row for row in topics if str(row.baseline_strategy_id) == identity or row.source_id == identity
        or row.source_type == 'backtest' and row.source_strategy_id == identity
        or any(item.get('strategy_snapshot', {}).get('id') == identity for item in row.subjects or [])]
    plans = []
    for row in db.execute(select(ResearchPlan.id, ResearchPlan.topic_id, ResearchPlan.revision, ResearchPlan.approved_at,
            ResearchPlan.spec['strategy_id'].as_string().label('strategy_id'),
            ResearchPlan.spec['members'].label('members'), ResearchPlan.spec['definitions'].label('definitions'),
            ResearchPlan.spec['in_sample'].label('in_sample'), ResearchPlan.spec['out_of_sample'].label('out_of_sample'),
            ResearchPlan.spec['window'].label('window'), ResearchPlan.snapshot['strategy'].label('strategy'),
            ResearchPlan.snapshot['baseline'].label('baseline'), ResearchPlan.snapshot['members'].label('saved_members'),
            ResearchPlan.snapshot['definitions'].label('saved_definitions')).order_by(ResearchPlan.created_at.desc(), ResearchPlan.id)):
        inputs = [*(row.members or []), *(row.definitions or [])]
        saved = [row.strategy, row.baseline, *(row.saved_members or []), *(row.saved_definitions or [])]
        if row.strategy_id == identity or any(item.get('strategy_id') == identity for item in inputs) or any(
                isinstance(item, dict) and (item.get('id') == identity or item.get('identity', {}).get('strategy_id') == identity) for item in saved):
            plans.append(row)
    drafts = [row for row in db.execute(select(ResearchTaskDraft.id, ResearchTaskDraft.project_id,
        ResearchTaskDraft.source_topic_id, ResearchTaskDraft.topic_id, ResearchTaskDraft.initial_text,
        ResearchTaskDraft.subjects).order_by(ResearchTaskDraft.updated_at.desc(), ResearchTaskDraft.id))
        if any(item.get('strategy_snapshot', {}).get('id') == identity for item in row.subjects)]
    topic_ids = {row.id for row in topic_refs} | {row.topic_id for row in plans} | {
        row.source_topic_id for row in drafts if row.source_topic_id} | {row.topic_id for row in drafts if row.topic_id}
    experiment_topics = dict(db.execute(select(ResearchExperiment.id, ResearchExperiment.research_topic_id)
        .where(ResearchExperiment.research_topic_id.in_(topic_ids))).all())
    experiments = _experiments(db, experiment_topics)
    hidden_topics = {experiment_topics[identity] for identity in sealed_experiment_ids(db, list(experiments.values()), windows)}
    hidden_plans = {row.id for row in plans if row.topic_id in hidden_topics or any(
        isinstance(value, dict) and window_sealed(windows, value.get('startDate'), value.get('endDate'))
        for value in (row.in_sample, row.out_of_sample, row.window))}
    hidden_topics.update(row.topic_id for row in plans if row.id in hidden_plans)
    source_ids = {UUID(row.source_id) for row in topic_refs if row.source_type == 'backtest'}
    source_runs = list(db.scalars(select(StrategyRun).options(load_only(StrategyRun.id,
        StrategyRun.window_start, StrategyRun.window_end)).where(StrategyRun.id.in_(source_ids))))
    hidden_sources = _hidden_backtests(db, source_runs, windows)
    available_source_ids = {row.id for row in source_runs} - hidden_sources
    hidden_topics.update(row.id for row in topic_refs if row.source_type == 'backtest'
        and UUID(row.source_id) not in available_source_ids)
    titles = {row.id: row.title for row in topics}
    refs, unavailable = [], 0
    for row in topic_refs:
        if row.id in hidden_topics:
            unavailable += 1
        else:
            refs.append(dict(id=row.id, title=row.title, status=row.status, href=f'/research/{row.id}'))
    for row in plans:
        if row.id in hidden_plans:
            unavailable += 1
        else:
            refs.append(dict(id=row.id, title=f'{titles[row.topic_id]} · v{row.revision}',
                status='approved' if row.approved_at else 'draft',
                href=f'/research/{row.topic_id}?tab=plan&plan_id={row.id}'))
    for row in drafts:
        if row.source_topic_id in hidden_topics or row.topic_id in hidden_topics:
            unavailable += 1
        else:
            refs.append(dict(id=row.id, title=row.initial_text[:160], status='promoted' if row.topic_id else 'draft',
                href=f'/research/{row.topic_id}' if row.topic_id else f'/research/projects/{row.project_id}?draft_id={row.id}'))
    return refs, unavailable


def _hidden_backtests(db, runs, windows):
    if not runs:
        return set()
    identities = [row.id for row in runs]
    owners = defaultdict(set)
    for run_id, experiment_id in db.execute(select(ExperimentTrial.backtest_run_id, ExperimentTrial.experiment_id)
            .where(ExperimentTrial.backtest_run_id.in_(identities))):
        owners[run_id].add(experiment_id)
    for run_id, experiment_id in db.execute(select(ExperimentCandidate.aggregate_metrics['verification']['runId'].as_string(),
            ExperimentCandidate.experiment_id).where(ExperimentCandidate.aggregate_metrics['verification']['runId'].as_string()
                .in_([str(identity) for identity in identities]))):
        owners[UUID(run_id)].add(experiment_id)
    experiments = _experiments(db, {identity for values in owners.values() for identity in values})
    hidden = sealed_experiment_ids(db, list(experiments.values()), windows)
    nonmanual = set(db.scalars(select(BacktestJob.run_id).where(BacktestJob.run_id.in_(identities), BacktestJob.source != 'manual')))
    return {row.id for row in runs if window_sealed(windows, row.window_start, row.window_end)
        or bool(owners[row.id] & hidden) or row.id in nonmanual and not owners[row.id]}


def strategy_usage(db, strategy_id, *, limit=20):
    if not 1 <= limit <= 50:
        raise ValueError('invalid reference limit')
    strategy = db.scalar(select(Strategy).options(load_only(Strategy.id, Strategy.strategy_key, Strategy.version))
        .where(Strategy.id == strategy_id))
    if strategy is None:
        raise LookupError('strategy not found')
    windows = sealed_windows(db)
    following, fixed_plans = [], []
    for plan in db.scalars(select(SignalScanPlan).order_by(SignalScanPlan.name, SignalScanPlan.id)):
        selection = _selection(plan)
        if plan.version_policy == 'current' and any(item.get('strategy_key') == strategy.strategy_key for item in selection):
            following.append(dict(id=plan.id, name=plan.name, enabled=plan.enabled))
        if plan.version_policy == 'fixed' and any(item.get('strategy_id') == str(strategy.id) for item in selection):
            fixed_plans.append(dict(id=str(plan.id), title=plan.name,
                status='enabled' if plan.enabled else 'paused', href='/signals'))
    backtests, hidden_backtests = [], 0
    runs = list(db.scalars(select(StrategyRun).options(load_only(StrategyRun.id, StrategyRun.status,
            StrategyRun.window_start, StrategyRun.window_end)).where(StrategyRun.strategy_id == strategy.id,
                StrategyRun.mode == 'backtest').order_by(StrategyRun.created_at.desc(), StrategyRun.id)))
    hidden_runs = _hidden_backtests(db, runs, windows)
    for run in runs:
        if run.id in hidden_runs:
            hidden_backtests += 1
        else:
            backtests.append(dict(id=str(run.id), title=f'{run.window_start} — {run.window_end}',
                status=run.status, href=f'/backtests/{run.id}'))
    allocations = [dict(id=str(row.id), title=row.portfolio_name + (f' · {project_name}' if project_name else ''), status=row.status,
        href=f'/paper-trading/portfolios/{portfolio_id}?accountId={account_id}' if portfolio_id else '/strategy-allocations')
        for row, portfolio_id, account_id, project_name in db.execute(select(StrategyAllocation, StrategyPortfolio.id, StrategyPortfolio.paper_account_id, ResearchProject.name)
            .outerjoin(StrategyPortfolio, StrategyPortfolio.name == StrategyAllocation.portfolio_name)
            .outerjoin(ResearchProject, ResearchProject.id == StrategyPortfolio.project_id)
            .where(StrategyAllocation.strategy_id == strategy.id).order_by(StrategyAllocation.portfolio_name, StrategyAllocation.id))]
    scans, hidden_scans = [], 0
    reports = select(SignalReport.scan_id, func.min(SignalReport.id.cast(String)).label('id'))\
        .where(SignalReport.published_at.is_not(None), SignalReport.expired_at.is_(None)).group_by(SignalReport.scan_id).subquery()
    for child, scan, report_id in db.execute(select(SignalScanStrategyRun, SignalScanRun, reports.c.id)
            .join(SignalScanRun, SignalScanRun.id == SignalScanStrategyRun.scan_id)
            .outerjoin(reports, reports.c.scan_id == SignalScanRun.id)
            .where(SignalScanStrategyRun.strategy_id == strategy.id)
            .order_by(SignalScanRun.created_at.desc(), SignalScanRun.id)):
        if window_sealed(windows, scan.session_date, scan.session_date):
            hidden_scans += 1
        else:
            scans.append(dict(id=str(child.id), title=scan.name, status=child.status,
                href=f'/signals/reports/{UUID(report_id)}' if report_id else '/signals'))
    research, hidden_research = _research_references(db, str(strategy.id), windows)
    from src.research.project_asset_models import ProjectStrategyLink
    linked_projects = [dict(id=project_id, title=name, status='archived' if archived_at else 'active',
        href=f'/research/projects/{project_id}?project_tab=strategies')
        for project_id, name, archived_at in db.execute(select(ResearchProject.id, ResearchProject.name, ResearchProject.archived_at)
            .join(ProjectStrategyLink, ProjectStrategyLink.project_id == ResearchProject.id)
            .where(ProjectStrategyLink.strategy_id == strategy.id).order_by(ResearchProject.name, ResearchProject.id))]
    project_ids = {item['id'] for item in linked_projects}
    topic_projects = dict(db.execute(select(ResearchTopic.id, ResearchTopic.project_id)).all())
    origin = _origins(db, [strategy])[strategy.id]
    if origin['visibility'] == 'visible' and origin.get('topic_id') in topic_projects:
        project_ids.add(topic_projects[origin['topic_id']])
    draft_projects = dict(db.execute(select(ResearchTaskDraft.id, func.coalesce(ResearchTaskDraft.assigned_project_id, ResearchTaskDraft.project_id))
        .where(ResearchTaskDraft.topic_id.is_(None))).all())
    for ref in research:
        if ref['id'] in draft_projects: project_ids.add(draft_projects[ref['id']])
        if ref['href'].startswith('/research/'):
            identity = ref['href'].split('?')[0].rsplit('/', 1)[-1]
            if identity in topic_projects: project_ids.add(topic_projects[identity])
    project_ids.update(db.scalars(select(StrategyPortfolio.project_id).join(StrategyAllocation,
        StrategyAllocation.portfolio_name == StrategyPortfolio.name).where(StrategyAllocation.strategy_id == strategy.id,
            StrategyPortfolio.project_id.is_not(None))))
    for outcome in db.scalars(select(ResearchOutcome).where(ResearchOutcome.strategy_id == str(strategy.id))):
        from src.research import service as research_service
        try: research_service.validate_evidence(db, outcome.topic_id, outcome.evidence_refs)
        except research_service.ResearchError as exc:
            if exc.code in {'sealed_holdout', 'not_found', 'invalid_evidence'}: continue
            raise
        if outcome.topic_id in topic_projects: project_ids.add(topic_projects[outcome.topic_id])
    linked_projects = [dict(id=row.id, title=row.name, status='archived' if row.archived_at else 'active',
        href=f'/research/projects/{row.id}?project_tab=strategies') for row in db.scalars(select(ResearchProject)
            .where(ResearchProject.id.in_(project_ids), ResearchProject.is_independent.is_(False)).order_by(ResearchProject.name, ResearchProject.id))]
    current_id = db.scalar(select(Strategy.id).where(Strategy.strategy_key == strategy.strategy_key, Strategy.is_current.is_(True)))
    return dict(strategy_id=strategy.id, strategy_key=strategy.strategy_key, version=strategy.version,
        is_current=strategy.id == current_id, current_strategy_id=current_id, origin=origin,
        following_signal_plans=dict(total=len(following), enabled_count=sum(item['enabled'] for item in following),
            paused_count=sum(not item['enabled'] for item in following), items=following, limit=None),
        projects=_references(linked_projects, limit),
        fixed_references=dict(backtests=_references(backtests, limit, hidden_backtests),
            research=_references(research, limit, hidden_research), paper_allocations=_references(allocations, limit),
            signal_plans=_references(fixed_plans, limit), signal_scans=_references(scans, limit, hidden_scans)))
