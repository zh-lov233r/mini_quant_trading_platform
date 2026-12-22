"""Project deployment organization and local-only Paper projections."""
from uuid import UUID

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import joinedload

from src.models.tables import PaperTradingAccount, Strategy, StrategyAllocation, StrategyPortfolio, StrategyRun
from src.research import projects, service as r
from src.services.paper_execution_service import account_lock, assert_paper_records_removable
from src.services.strategy_registry import strategy_execution_issue


def create_portfolio(db, payload, idempotency_key=None):
    projects.human_only(); projects.scope_lock(db)
    def action():
        if payload.project_id is not None:
            projects.require_active(db, str(payload.project_id), public=True)
        account = r.get(db, PaperTradingAccount, payload.paper_account_id)
        name = payload.name.strip()
        if db.scalar(select(StrategyPortfolio.id).where(StrategyPortfolio.name == name).limit(1)):
            raise r.ResearchError('portfolio_name_exists', 'Strategy portfolio name already exists')
        identities = list(dict.fromkeys(payload.strategy_ids))
        found = set(db.scalars(select(Strategy.id).where(Strategy.id.in_(identities))))
        missing = [str(identity) for identity in identities if identity not in found]
        if missing:
            raise r.ResearchError('not_found', f"Strategies not found: {', '.join(missing)}", 404)
        portfolio = StrategyPortfolio(paper_account_id=account.id,
            project_id=str(payload.project_id) if payload.project_id is not None else None,
            name=name, description=(payload.description or '').strip() or None, status='draft')
        db.add(portfolio); db.flush()
        for identity in identities:
            db.add(StrategyAllocation(strategy_id=identity, portfolio_name=portfolio.name,
                allocation_pct=1.0 / len(identities), capital_base=None, allow_fractional=1,
                auto_run_enabled=False, status='draft',
                notes='Auto-created when strategy portfolio was initialized'))
        db.flush()
        return {'portfolio_id': str(portfolio.id)}
    result = (r.mutation(db, 'paper_portfolio_create', idempotency_key,
        payload.model_dump(mode='json'), action) if idempotency_key is not None else action())
    return r.get(db, StrategyPortfolio, UUID(result['portfolio_id']))


def assign_portfolio(db, portfolio_id, previous_project_id, project_id, idempotency_key=None):
    projects.human_only(); projects.scope_lock(db)
    portfolio = db.scalar(select(StrategyPortfolio).where(StrategyPortfolio.id == portfolio_id)
        .with_for_update().execution_options(populate_existing=True))
    if portfolio is None:
        raise r.ResearchError('not_found', 'Strategy portfolio not found', 404)
    previous = str(previous_project_id) if previous_project_id is not None else None
    target = str(project_id) if project_id is not None else None
    def action():
        if portfolio.project_id != previous:
            raise r.ResearchError('membership_changed', 'Reload the current portfolio membership')
        if target is not None:
            projects.require_active(db, target, public=True)
        if target != previous:
            # First assignment only organizes existing deployments.
            if previous is not None:
                if portfolio.status == 'active':
                    raise r.ResearchError('portfolio_active', 'Archive the portfolio before transferring or removing its project')
                cfg = StrategyRun.config_snapshot['paper_trading']
                pending = db.scalar(select(StrategyRun.id).where(StrategyRun.mode == 'paper',
                    StrategyRun.status.in_(('queued', 'running')),
                    or_(cfg['portfolio_id'].as_string() == str(portfolio.id),
                        and_(cfg['portfolio_id'].as_string().is_(None), cfg['portfolio_name'].as_string() == portfolio.name))).limit(1))
                if pending:
                    raise r.ResearchError('portfolio_busy', 'Resolve queued or running Paper work before changing its project')
                try:
                    assert_paper_records_removable(db, portfolio_names={portfolio.name})
                except ValueError as exc:
                    raise r.ResearchError('paper_execution_protected', str(exc)) from exc
            portfolio.project_id = target
            db.flush(); db.expire(portfolio, ['project'])
        return {'portfolio_id': str(portfolio.id)}
    account = db.get(PaperTradingAccount, portfolio.paper_account_id)
    with account_lock(db, account.broker_account_id or f'local:{account.id}'):
        if idempotency_key is not None:
            r.mutation(db, f'paper_portfolio_project:{portfolio.id}', idempotency_key,
                {'previous_project_id': previous, 'project_id': target}, action)
        else:
            action()
        # Keep the account lock through the atomic membership and operation commit.
        db.commit()
        return portfolio


def paper_page(db, project_id, limit=20, offset=0):
    project = projects.require_public(db, project_id)
    stmt = select(StrategyPortfolio).where(StrategyPortfolio.project_id == project_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    portfolios = list(db.scalars(stmt.options(joinedload(StrategyPortfolio.paper_account))
        .order_by(StrategyPortfolio.created_at.desc(), StrategyPortfolio.id).limit(limit).offset(offset)))
    names = [p.name for p in portfolios]
    allocations = db.execute(select(StrategyAllocation, Strategy).join(Strategy, Strategy.id == StrategyAllocation.strategy_id)
        .where(StrategyAllocation.portfolio_name.in_(names))
        .order_by(StrategyAllocation.created_at, StrategyAllocation.id)).all() if portfolios else []
    by_name = {name: [] for name in names}
    for allocation, strategy in allocations:
        by_name[allocation.portfolio_name].append({
            'id': str(allocation.id), 'strategy_id': str(strategy.id), 'strategy_key': strategy.strategy_key,
            'strategy_name': strategy.name, 'strategy_version': strategy.version, 'strategy_type': strategy.strategy_type,
            'algorithm_revision': strategy.algorithm_revision, 'execution_unavailable_reason': strategy_execution_issue(strategy),
            'status': allocation.status, 'allocation_pct': float(allocation.allocation_pct),
            'capital_base': float(allocation.capital_base) if allocation.capital_base is not None else None,
            'allow_fractional': bool(allocation.allow_fractional), 'auto_run_enabled': bool(allocation.auto_run_enabled),
            'notes': allocation.notes})

    counts, latest = {}, {}
    if portfolios:
        cfg = StrategyRun.config_snapshot['paper_trading']
        joined = and_(StrategyRun.mode == 'paper', or_(*[
            and_(StrategyPortfolio.id == p.id, or_(cfg['portfolio_id'].as_string() == str(p.id),
                and_(cfg['portfolio_id'].as_string().is_(None), cfg['portfolio_name'].as_string() == p.name)))
            for p in portfolios]))
        counts = {str(row.id): {'run_count': row.run_count, 'project_run_count': row.project_count,
            'unattributed_run_count': row.unknown_count, 'other_project_run_count': row.run_count - row.project_count - row.unknown_count}
            for row in db.execute(select(StrategyPortfolio.id, func.count(StrategyRun.id).label('run_count'),
                func.sum(case((cfg['project_id'].as_string() == project_id, 1), else_=0)).label('project_count'),
                func.sum(case((cfg['project_id'].as_string().is_(None), 1), else_=0)).label('unknown_count'))
                .join(StrategyRun, joined).where(StrategyPortfolio.id.in_([p.id for p in portfolios])).group_by(StrategyPortfolio.id))}
        ranked = select(StrategyPortfolio.id.label('portfolio_id'), StrategyRun.id.label('run_id'),
            func.row_number().over(partition_by=StrategyPortfolio.id,
                order_by=(StrategyRun.requested_at.desc(), StrategyRun.id.desc())).label('rank'))
        ranked = ranked.join(StrategyRun, joined).where(StrategyPortfolio.id.in_([p.id for p in portfolios])).subquery()
        for portfolio_id, run in db.execute(select(ranked.c.portfolio_id, StrategyRun)
                .join(StrategyRun, StrategyRun.id == ranked.c.run_id).where(ranked.c.rank == 1)):
            frozen = (run.config_snapshot or {}).get('paper_trading', {})
            metrics = run.summary_metrics or {}
            latest[str(portfolio_id)] = {'id': str(run.id), 'strategy_id': str(run.strategy_id),
                'strategy_version': run.strategy_version, 'status': run.status, 'trade_date': run.window_start,
                'requested_at': run.requested_at, 'project_id': frozen.get('project_id'),
                'portfolio_id': frozen.get('portfolio_id'), 'execution_status': metrics.get('execution_status'),
                'execution_counts': metrics.get('execution_counts', {}),
                'execution_errors': metrics.get('execution_errors', []) + ([run.error_message] if run.error_message else [])}
    return {'project_id': project.id, 'total': total, 'limit': limit, 'offset': offset, 'items': [{
        'id': str(p.id), 'project_id': p.project_id, 'project_name': project.name, 'paper_account_id': str(p.paper_account_id),
        'paper_account_name': p.paper_account.name, 'paper_account_status': p.paper_account.status,
        'name': p.name, 'description': p.description, 'status': p.status, 'created_at': p.created_at, 'updated_at': p.updated_at,
        'allocations': by_name[p.name], 'latest_run': latest.get(str(p.id)),
        **counts.get(str(p.id), {'run_count': 0, 'project_run_count': 0, 'unattributed_run_count': 0, 'other_project_run_count': 0}),
        'reconciliation': {key: (p.paper_account.reconciliation or {}).get(key)
            for key in ('status', 'checked_at', 'last_success_at', 'isolation_status', 'error')}} for p in portfolios]}
