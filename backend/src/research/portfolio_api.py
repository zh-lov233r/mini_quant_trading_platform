"""Research-only portfolio backtests. No account or broker operations."""
from datetime import date
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy.orm import Session

from src.codex.security import require_browser
from src.core.db import get_db
from src.research import portfolio_inputs, portfolio_jobs
from src.research.api import call
from src.research.portfolio_schemas import (
    PortfolioDetail, PortfolioPlan, PortfolioReview, PortfolioRows, PortfolioRunOut, PortfolioSubmit,
)

router = APIRouter(
    prefix="/api/research/portfolios",
    tags=["research-portfolios"],
    dependencies=[Depends(require_browser)],
    responses={
        403: {"description": "Sealed research period or invalid CSRF token."},
        409: {"description": "The plan, frozen inputs or queue status changed."},
    },
)


@router.post("/preview", response_model=PortfolioReview)
def preview(payload: PortfolioPlan, db: Session = Depends(get_db)):
    return call(db, portfolio_inputs.review, payload)


@router.get("", response_model=list[PortfolioRunOut])
def runs(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), db: Session = Depends(get_db)):
    return call(db, portfolio_jobs.list_runs, limit, offset)


@router.post("", response_model=PortfolioRunOut, status_code=202)
def submit(payload: PortfolioSubmit, idempotency_key: str = Header(..., min_length=1, max_length=128),
           db: Session = Depends(get_db)):
    return call(db, portfolio_jobs.enqueue, payload.plan, payload.review, idempotency_key)


@router.get("/{run_id}", response_model=PortfolioDetail)
def detail(run_id: UUID, db: Session = Depends(get_db)):
    return call(db, portfolio_jobs.detail, run_id)


@router.post("/{run_id}/cancel", response_model=PortfolioRunOut)
def cancel(run_id: UUID, db: Session = Depends(get_db)):
    return call(db, portfolio_jobs.cancel, run_id)


@router.post("/{run_id}/replay", response_model=PortfolioRunOut, status_code=202)
def replay(run_id: UUID, candidate: int | None = Query(None, ge=0), rolling: bool = False, idempotency_key: str = Header(..., min_length=1, max_length=128),
           db: Session = Depends(get_db)):
    return call(db, portfolio_jobs.replay, run_id, idempotency_key, candidate, rolling)


@router.get("/{run_id}/rows/{section}", response_model=PortfolioRows)
def rows(run_id: UUID, section: Literal["daily","fills","positions","signals","allocations","rejections"],
         offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=1000),
         day: date | None = None, member: str | None = Query(None, max_length=40),
         instrument: int | None = Query(None, gt=0), db: Session = Depends(get_db)):
    return call(db, portfolio_jobs.records, run_id, section, offset, limit, day, member, instrument)
