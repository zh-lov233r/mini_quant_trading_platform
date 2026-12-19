from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel


class ProjectPaperAllocation(BaseModel):
    id: UUID
    strategy_id: UUID
    strategy_key: str
    strategy_name: str
    strategy_version: int
    strategy_type: str
    algorithm_revision: int | None
    execution_unavailable_reason: str | None
    status: str
    allocation_pct: float
    capital_base: float | None
    allow_fractional: bool
    auto_run_enabled: bool
    notes: str | None


class ProjectPaperRun(BaseModel):
    id: UUID
    strategy_id: UUID
    strategy_version: int
    status: str
    trade_date: date | None
    requested_at: datetime
    project_id: str | None
    portfolio_id: str | None
    execution_status: str | None
    execution_counts: dict[str, int]
    execution_errors: list[str]


class ProjectPaperReconciliation(BaseModel):
    status: str | None
    checked_at: datetime | None
    last_success_at: datetime | None
    isolation_status: str | None
    error: str | None


class ProjectPaperPortfolio(BaseModel):
    id: UUID
    project_id: str
    project_name: str
    paper_account_id: UUID
    paper_account_name: str
    paper_account_status: str
    name: str
    description: str | None
    status: Literal['draft', 'active', 'archived']
    created_at: datetime
    updated_at: datetime
    allocations: list[ProjectPaperAllocation]
    latest_run: ProjectPaperRun | None
    run_count: int
    project_run_count: int
    unattributed_run_count: int
    other_project_run_count: int
    reconciliation: ProjectPaperReconciliation


class ProjectPaperPage(BaseModel):
    project_id: str
    items: list[ProjectPaperPortfolio]
    total: int
    limit: int
    offset: int
