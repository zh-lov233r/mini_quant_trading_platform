from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from src.core.db import get_db
from src.codex.security import require_browser
from src.models.tables import (
    PaperTradingAccount,
    StrategyPortfolio,
)
from src.services.paper_account_service import (
    archive_strategy_portfolio,
    build_paper_account_workspace,
    build_paper_account_overview,
    delete_paper_account,
    delete_strategy_portfolio,
    list_paper_accounts,
    list_strategy_portfolios,
    normalize_alpaca_base_url,
    normalize_account_name,
    rename_strategy_portfolio,
    update_paper_account,
)
from src.services.paper_portfolio_activation_service import (
    PortfolioActivationResult,
    activate_portfolio_for_live_trading,
)


class PaperTradingAccountCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    broker: str = Field(default="alpaca")
    mode: str = Field(default="paper")
    api_key_env: str = Field(default="ALPACA_API_KEY", min_length=1, max_length=128)
    secret_key_env: str = Field(default="ALPACA_SECRET_KEY", min_length=1, max_length=128)
    base_url: str = Field(default="https://paper-api.alpaca.markets", min_length=1, max_length=255)
    timeout_seconds: float = Field(default=20, gt=0)
    notes: str | None = Field(default=None, max_length=500)
    status: str = Field(default="active")


class PaperTradingAccountOut(BaseModel):
    id: UUID
    name: str
    broker: str
    mode: str
    api_key_env: str
    secret_key_env: str
    base_url: str
    timeout_seconds: float
    notes: str | None = None
    status: str
    created_at: datetime | None = None
    updated_at: datetime | None = None


class PaperTradingAccountUpdate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    api_key_env: str = Field(..., min_length=1, max_length=128)
    secret_key_env: str = Field(..., min_length=1, max_length=128)
    base_url: str = Field(..., min_length=1, max_length=255)
    timeout_seconds: float = Field(default=20, gt=0)
    notes: str | None = Field(default=None, max_length=500)
    status: str = Field(default="active")


class StrategyPortfolioCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    paper_account_id: UUID
    project_id: UUID | None = None
    name: str = Field(..., min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=500)
    strategy_ids: list[UUID] = Field(default_factory=list)


class StrategyPortfolioProjectUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    previous_project_id: UUID | None
    project_id: UUID | None


class StrategyPortfolioRename(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)


class StrategyPortfolioOut(BaseModel):
    id: UUID
    paper_account_id: UUID
    paper_account_name: str | None = None
    project_id: str | None = None
    project_name: str | None = None
    name: str
    description: str | None = None
    status: str
    created_at: datetime | None = None
    updated_at: datetime | None = None


class StrategyPortfolioActivationExecutionOut(BaseModel):
    portfolio_name: str
    trade_date: date
    total_runs: int
    completed_runs: int
    failed_runs: int
    run_ids: list[str] = Field(default_factory=list)


class StrategyPortfolioActivationOut(BaseModel):
    portfolio: StrategyPortfolioOut
    execution: StrategyPortfolioActivationExecutionOut


class PortfolioStrategyOverviewOut(BaseModel):
    strategy_id: str
    strategy_name: str
    strategy_type: str
    strategy_status: str
    allocation_pct: float
    capital_base: float | None = None
    allow_fractional: bool
    auto_run_enabled: bool
    allocation_status: str
    notes: str | None = None
    latest_run_id: str | None = None
    latest_run_status: str | None = None
    latest_execution_status: str | None = None
    latest_execution_counts: dict[str, int] = Field(default_factory=dict)
    latest_execution_errors: list[str] = Field(default_factory=list)
    latest_run_requested_at: datetime | None = None
    latest_run_equity: float | None = None


class StrategyPortfolioOverviewOut(BaseModel):
    id: str
    paper_account_id: str
    project_id: str | None = None
    project_name: str | None = None
    name: str
    description: str | None = None
    status: str
    allocation_count: int
    active_allocation_count: int
    allocated_strategy_count: int
    active_allocation_pct_total: float
    latest_run_id: str | None = None
    latest_run_status: str | None = None
    latest_execution_status: str | None = None
    latest_execution_counts: dict[str, int] = Field(default_factory=dict)
    latest_execution_errors: list[str] = Field(default_factory=list)
    latest_run_requested_at: datetime | None = None
    latest_run_equity: float | None = None
    strategies: list[PortfolioStrategyOverviewOut]


class PaperTradingAccountOverviewOut(BaseModel):
    account: PaperTradingAccountOut
    portfolio_count: int
    active_portfolio_count: int
    active_allocation_count: int
    active_strategy_count: int
    portfolios: list[StrategyPortfolioOverviewOut]


class BrokerSyncOut(BaseModel):
    status: str
    fetched_at: datetime | None = None
    error: str | None = None


class BrokerAccountSummaryOut(BaseModel):
    broker_account_id: str | None = None
    account_number: str | None = None
    status: str | None = None
    currency: str | None = None
    cash: float | None = None
    equity: float | None = None
    buying_power: float | None = None
    portfolio_value: float | None = None
    long_market_value: float | None = None
    short_market_value: float | None = None
    last_equity: float | None = None
    daytrade_count: int | None = None
    pattern_day_trader: bool | None = None
    trading_blocked: bool | None = None
    transfers_blocked: bool | None = None
    account_blocked: bool | None = None


class BrokerClockOut(BaseModel):
    timestamp: str | None = None
    is_open: bool | None = None
    next_open: str | None = None
    next_close: str | None = None


class BrokerPortfolioHistoryPointOut(BaseModel):
    ts: datetime
    equity: float
    profit_loss: float | None = None
    profit_loss_pct: float | None = None


class BrokerPortfolioHistoryOut(BaseModel):
    range_label: str
    start_at: datetime
    end_at: datetime
    base_value: float | None = None
    start_value: float
    end_value: float
    absolute_change: float
    percent_change: float | None = None
    points: list[BrokerPortfolioHistoryPointOut]


class BrokerPositionOut(BaseModel):
    symbol: str
    side: str | None = None
    qty: float | None = None
    market_value: float | None = None
    cost_basis: float | None = None
    avg_entry_price: float | None = None
    unrealized_pl: float | None = None
    unrealized_plpc: float | None = None
    current_price: float | None = None
    change_today: float | None = None
    origin: str | None = None
    tracked_locally: bool | None = None
    local_qty: float | None = None
    qty_delta: float | None = None
    portfolio_names: list[str] = Field(default_factory=list)


class BrokerOrderOut(BaseModel):
    id: str | None = None
    client_order_id: str | None = None
    symbol: str | None = None
    side: str | None = None
    type: str | None = None
    time_in_force: str | None = None
    status: str | None = None
    qty: float | None = None
    filled_qty: float | None = None
    filled_avg_price: float | None = None
    limit_price: float | None = None
    stop_price: float | None = None
    submitted_at: str | None = None
    filled_at: str | None = None
    canceled_at: str | None = None
    origin: str | None = None
    tracked_locally: bool | None = None
    managed_by_system: bool | None = None
    portfolio_name: str | None = None
    is_open: bool | None = None


class BrokerIsolationOut(BaseModel):
    status: str
    checked_at: datetime | None = None
    has_external_activity: bool = False
    active_external_order_count: int = 0
    active_system_untracked_order_count: int = 0
    active_external_position_count: int = 0
    position_mismatch_count: int = 0
    recent_external_order_count: int = 0
    recent_system_untracked_order_count: int = 0
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None


class PaperAccountTransactionOut(BaseModel):
    id: str
    run_id: str | None = None
    ts: datetime | None = None
    portfolio_name: str | None = None
    strategy_id: str
    strategy_name: str | None = None
    symbol: str
    side: str
    qty: float
    price: float
    fee: float
    order_id: str | None = None
    source: str | None = None
    broker_status: str | None = None
    net_cash_flow: float
    setup_id: str | None = None
    stage_key: str | None = None
    stage_target_pct: float | None = None
    added_notional: float | None = None
    weighted_avg_cost: float | None = None


class StrategyPortfolioWorkspaceOut(StrategyPortfolioOverviewOut):
    transaction_count: int
    net_cash_flow: float
    latest_transaction_at: datetime | None = None
    latest_run_return_pct: float | None = None


class PaperTradingWorkspaceStatsOut(BaseModel):
    portfolio_count: int
    active_portfolio_count: int
    active_allocation_count: int
    active_strategy_count: int
    position_count: int
    order_count: int
    transaction_count: int


class PaperReconcileRequest(BaseModel):
    apply: bool = False


class PaperOrderChangeOut(BaseModel):
    order_id: str
    symbol: str
    before: str | None
    after: str
    filled_qty: float


class PaperPositionDifferenceOut(BaseModel):
    symbol: str
    broker_qty: float
    local_qty: float
    qty_delta: float


class PaperLedgerSyncOut(BaseModel):
    status: str = "unknown"
    checked_at: datetime | None = None
    last_success_at: datetime | None = None
    error: str | None = None
    pending_order_count: int = 0
    unresolved_intent_count: int = 0
    isolation_status: str = "unknown"
    warnings: list[str] = Field(default_factory=list)
    changed_orders: list[PaperOrderChangeOut] = Field(default_factory=list)
    position_differences: list[PaperPositionDifferenceOut] = Field(default_factory=list)


class PaperReconcileOut(PaperLedgerSyncOut):
    applied: bool


class PaperTradingWorkspaceOut(BaseModel):
    ledger_sync: PaperLedgerSyncOut
    account: PaperTradingAccountOut
    broker_sync: BrokerSyncOut
    broker_account: BrokerAccountSummaryOut | None = None
    broker_clock: BrokerClockOut | None = None
    portfolio_history: BrokerPortfolioHistoryOut | None = None
    broker_isolation: BrokerIsolationOut
    positions: list[BrokerPositionOut]
    recent_orders: list[BrokerOrderOut]
    recent_transactions: list[PaperAccountTransactionOut]
    portfolios: list[StrategyPortfolioWorkspaceOut]
    stats: PaperTradingWorkspaceStatsOut


class DeleteResultOut(BaseModel):
    id: str
    deleted: bool = True


router = APIRouter(prefix="/api", tags=["paper-accounts"])


def _to_account_out(account: PaperTradingAccount) -> PaperTradingAccountOut:
    return PaperTradingAccountOut(
        id=account.id,
        name=account.name,
        broker=account.broker,
        mode=account.mode,
        api_key_env=account.api_key_env,
        secret_key_env=account.secret_key_env,
        base_url=account.base_url,
        timeout_seconds=float(account.timeout_seconds or 20),
        notes=account.notes,
        status=account.status,
        created_at=account.created_at,
        updated_at=account.updated_at,
    )


def _to_portfolio_out(
    portfolio: StrategyPortfolio,
    *,
    paper_account_name: str | None = None,
) -> StrategyPortfolioOut:
    return StrategyPortfolioOut(
        id=portfolio.id,
        paper_account_id=portfolio.paper_account_id,
        paper_account_name=paper_account_name,
        project_id=portfolio.project_id,
        project_name=portfolio.project.name if portfolio.project else None,
        name=portfolio.name,
        description=portfolio.description,
        status=portfolio.status,
        created_at=portfolio.created_at,
        updated_at=portfolio.updated_at,
    )


def _to_portfolio_activation_out(
    result: PortfolioActivationResult,
    *,
    paper_account_name: str | None = None,
) -> StrategyPortfolioActivationOut:
    return StrategyPortfolioActivationOut(
        portfolio=_to_portfolio_out(result.portfolio, paper_account_name=paper_account_name),
        execution=StrategyPortfolioActivationExecutionOut(
            portfolio_name=result.execution.portfolio_name,
            trade_date=result.execution.trade_date,
            total_runs=result.execution.total_runs,
            completed_runs=result.execution.completed_runs,
            failed_runs=result.execution.failed_runs,
            run_ids=[item.run_id for item in result.execution.results],
        ),
    )


def _portfolio_activation_status_code(message: str) -> int:
    if message == "strategy portfolio not found":
        return 404
    if message in {
        "paper account not found",
        "paper account must be active before live paper trading can run",
        "strategy portfolio already active",
    }:
        return 409
    return 422


@router.get("/paper-accounts", response_model=list[PaperTradingAccountOut])
def get_paper_accounts(
    db: Session = Depends(get_db),
    status_filter: Optional[str] = Query(default=None, alias="status"),
):
    return [_to_account_out(item) for item in list_paper_accounts(db, status=status_filter)]


@router.post("/paper-accounts", response_model=PaperTradingAccountOut, status_code=status.HTTP_201_CREATED)
def create_paper_account(payload: PaperTradingAccountCreate, db: Session = Depends(get_db)):
    normalized_name = normalize_account_name(payload.name)
    existing = db.execute(
        select(PaperTradingAccount).where(PaperTradingAccount.name == normalized_name)
    ).scalars().first()
    if existing is not None:
        raise HTTPException(status_code=409, detail="paper account name already exists")

    account = PaperTradingAccount(
        name=normalized_name,
        broker=payload.broker,
        mode=payload.mode,
        api_key_env=payload.api_key_env.strip(),
        secret_key_env=payload.secret_key_env.strip(),
        base_url=normalize_alpaca_base_url(payload.base_url),
        timeout_seconds=payload.timeout_seconds,
        notes=(payload.notes or "").strip() or None,
        status=payload.status,
    )
    db.add(account)
    db.commit()
    db.refresh(account)
    return _to_account_out(account)


@router.patch("/paper-accounts/{account_id}", response_model=PaperTradingAccountOut)
def patch_paper_account(
    account_id: UUID,
    payload: PaperTradingAccountUpdate,
    db: Session = Depends(get_db),
):
    try:
        account = update_paper_account(
            db,
            account_id,
            name=payload.name,
            api_key_env=payload.api_key_env,
            secret_key_env=payload.secret_key_env,
            base_url=payload.base_url,
            timeout_seconds=payload.timeout_seconds,
            notes=(payload.notes or "").strip() or None,
            status=payload.status,
        )
    except ValueError as exc:
        detail = str(exc)
        raise HTTPException(
            status_code=409 if "already exists" in detail else 404,
            detail=detail,
        ) from exc
    return _to_account_out(account)


@router.get("/paper-accounts/{account_id}/overview", response_model=PaperTradingAccountOverviewOut)
def get_paper_account_overview(account_id: UUID, db: Session = Depends(get_db)):
    try:
        payload = build_paper_account_overview(db, account_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return PaperTradingAccountOverviewOut.model_validate(payload)


@router.post("/paper-accounts/{account_id}/reconcile", response_model=PaperReconcileOut)
def reconcile_paper_account(account_id: UUID, payload: PaperReconcileRequest, db: Session = Depends(get_db)):
    from src.services.paper_execution_service import reconcile_account
    from src.services.alpaca_services import AlpacaClientError
    try:
        return reconcile_account(db, account_id, apply=payload.apply)
    except ValueError as exc:
        raise HTTPException(status_code=404 if str(exc) == "paper account not found" else 409, detail=str(exc)) from exc
    except AlpacaClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/paper-accounts/{account_id}/workspace", response_model=PaperTradingWorkspaceOut)
def get_paper_account_workspace(account_id: UUID, db: Session = Depends(get_db)):
    try:
        payload = build_paper_account_workspace(db, account_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return PaperTradingWorkspaceOut.model_validate(payload)


@router.delete("/paper-accounts/{account_id}", response_model=DeleteResultOut)
def remove_paper_account(account_id: UUID, db: Session = Depends(get_db)):
    try:
        account = delete_paper_account(db, account_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return DeleteResultOut(id=str(account.id), deleted=True)


@router.get("/strategy-portfolios", response_model=list[StrategyPortfolioOut])
def get_strategy_portfolios(
    db: Session = Depends(get_db),
    paper_account_id: UUID | None = Query(default=None),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    project_id: UUID | None = Query(default=None),
    unassigned: bool = Query(default=False),
):
    if project_id is not None and unassigned:
        raise HTTPException(422, detail="project_id and unassigned cannot be combined")
    stmt = (select(StrategyPortfolio, PaperTradingAccount.name)
        .join(PaperTradingAccount, PaperTradingAccount.id == StrategyPortfolio.paper_account_id)
        .options(joinedload(StrategyPortfolio.project))
        .order_by(StrategyPortfolio.created_at.asc(), StrategyPortfolio.name.asc()))
    if paper_account_id is not None:
        stmt = stmt.where(StrategyPortfolio.paper_account_id == paper_account_id)
    if status_filter is not None:
        stmt = stmt.where(StrategyPortfolio.status == status_filter)
    if project_id is not None:
        stmt = stmt.where(StrategyPortfolio.project_id == str(project_id))
    if unassigned:
        stmt = stmt.where(StrategyPortfolio.project_id.is_(None))
    return [_to_portfolio_out(portfolio, paper_account_name=account_name)
        for portfolio, account_name in db.execute(stmt).all()]


def require_project_creation_browser(payload: StrategyPortfolioCreate, request: Request):
    if payload.project_id is not None:
        require_browser(request)


@router.post("/strategy-portfolios", response_model=StrategyPortfolioOut, status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_project_creation_browser)])
def create_strategy_portfolio(payload: StrategyPortfolioCreate, db: Session = Depends(get_db),
        idempotency_key: Annotated[str | None, Header(alias='Idempotency-Key', min_length=1, max_length=128)] = None):
    from src.services.project_paper_service import create_portfolio
    from src.research.api import call
    portfolio = call(db, create_portfolio, payload, idempotency_key)
    return _to_portfolio_out(portfolio, paper_account_name=portfolio.paper_account.name)


@router.patch("/strategy-portfolios/{portfolio_id}/project", response_model=StrategyPortfolioOut,
    dependencies=[Depends(require_browser)])
def assign_strategy_portfolio_project(portfolio_id: UUID, payload: StrategyPortfolioProjectUpdate,
        db: Session = Depends(get_db),
        idempotency_key: Annotated[str | None, Header(alias='Idempotency-Key', min_length=1, max_length=128)] = None):
    from src.services.project_paper_service import assign_portfolio
    from src.research.api import call
    portfolio = call(db, assign_portfolio, portfolio_id, payload.previous_project_id, payload.project_id, idempotency_key)
    return _to_portfolio_out(portfolio, paper_account_name=portfolio.paper_account.name)


@router.patch("/strategy-portfolios/{portfolio_id}", response_model=StrategyPortfolioOut)
def update_strategy_portfolio(
    portfolio_id: UUID,
    payload: StrategyPortfolioRename,
    db: Session = Depends(get_db),
):
    try:
        portfolio = rename_strategy_portfolio(db, portfolio_id, name=payload.name)
    except ValueError as exc:
        message = str(exc)
        if message == "strategy portfolio not found":
            raise HTTPException(status_code=404, detail=message) from exc
        raise HTTPException(status_code=409, detail=message) from exc

    account = db.get(PaperTradingAccount, portfolio.paper_account_id)
    return _to_portfolio_out(
        portfolio,
        paper_account_name=account.name if account is not None else None,
    )


@router.patch("/strategy-portfolios/{portfolio_id}/archive", response_model=StrategyPortfolioOut)
def archive_portfolio(
    portfolio_id: UUID,
    db: Session = Depends(get_db),
):
    try:
        portfolio = archive_strategy_portfolio(db, portfolio_id)
    except ValueError as exc:
        message = str(exc)
        if message == "strategy portfolio not found":
            raise HTTPException(status_code=404, detail=message) from exc
        raise HTTPException(status_code=409, detail=message) from exc

    account = db.get(PaperTradingAccount, portfolio.paper_account_id)
    return _to_portfolio_out(
        portfolio,
        paper_account_name=account.name if account is not None else None,
    )


@router.patch("/strategy-portfolios/{portfolio_id}/activate", response_model=StrategyPortfolioActivationOut)
def activate_portfolio(
    portfolio_id: UUID,
    db: Session = Depends(get_db),
):
    try:
        result = activate_portfolio_for_live_trading(db, str(portfolio_id))
    except ValueError as exc:
        detail = str(exc)
        raise HTTPException(status_code=_portfolio_activation_status_code(detail), detail=detail) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"portfolio activation failed: {exc}") from exc

    account = db.get(PaperTradingAccount, result.portfolio.paper_account_id)
    return _to_portfolio_activation_out(
        result,
        paper_account_name=account.name if account is not None else None,
    )


@router.delete("/strategy-portfolios/{portfolio_id}", response_model=DeleteResultOut)
def remove_strategy_portfolio(
    portfolio_id: UUID,
    db: Session = Depends(get_db),
):
    try:
        portfolio = delete_strategy_portfolio(db, portfolio_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return DeleteResultOut(id=str(portfolio.id), deleted=True)
