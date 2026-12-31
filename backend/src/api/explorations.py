from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator
from sqlalchemy.orm import Session

from src.codex.security import require_browser
from src.core.db import get_db
from src.services.exploration_catalog import report_path, review, visible_rows
from src.models.tables import ResearchExperiment
from src.research.retention import retain_selection
from src.research.schemas import RetentionSelection
from src.research.service import ResearchError, get

router = APIRouter(prefix="/api/research/explorations", tags=["research"])


class ScreeningEvidence(BaseModel):
    decision: Literal["keep", "reject", "review", "missed", "baseline"]
    reason: str
    source: Literal["fixed", "pareto", "analysis", "baseline", "srlab"]
    evidence: str


class RetentionReason(BaseModel):
    source: Literal["rule", "manual", "ai", "system"]
    reason: str
    evidence: str


class Exploration(BaseModel):
    id: str
    key: str | None
    strategy: str
    source: str = Field(description="Platform origin or an offline source (native_sweep or srlab).")
    title: str
    status: str
    topic_id: str | None = None
    experiment_id: str | None = None
    candidate_id: UUID | None = None
    retention: list[RetentionReason] = Field(default_factory=list)
    run_id: str | None = None
    origins: list[dict[str, str]]
    params: dict[str, JsonValue]
    conditions: dict[str, JsonValue]
    metrics: dict[str, float | None]
    ledger: str | None = None
    audit: dict[str, JsonValue] | None = Field(None, description=(
        "Native sweeps have preliminary validation and record the kernel, parameter digest and elapsed time. "
        "SRLab validation may be excluded, "
        "unchecked, replay, prefix or walk_forward. Offline evidence cannot replace a platform trial."))
    decision: Literal["pending", "keep", "reject", "review", "missed", "baseline"]
    manual: bool
    screening: ScreeningEvidence | None
    stale: bool
    reason: str | None
    force_reason: str | None


class ExplorationReview(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal["pending", "keep", "reject", "review", "force", "unforce"]
    reason: str | None = Field(None, max_length=500)

    @model_validator(mode="after")
    def require_reason(self):
        if self.action in ("reject", "force", "review") and not self.reason:
            raise ValueError("A reason is required")
        return self


@router.get("", response_model=list[Exploration])
def explorations(db: Session = Depends(get_db)):
    return list(visible_rows(db))


@router.get("/{key}/report", response_class=FileResponse, responses={
    200: {"description": "Published SRLab report", "content": {
        "text/html": {"schema": {"type": "string"}}, "text/plain": {"schema": {"type": "string"}}}},
    404: {"description": "No visible report"},
})
def exploration_report(key: str, db: Session = Depends(get_db)):
    path = report_path(db, key)
    if path is None:
        raise HTTPException(404, "No visible report")
    return FileResponse(path, media_type="text/html" if path.suffix == ".html" else "text/plain",
                        headers={"Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'; "
                                 "img-src data:; base-uri 'none'; frame-ancestors 'none'",
                                 "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                                 "Cache-Control": "no-store"})


@router.post("/{experiment_id}/retention", dependencies=[Depends(require_browser)], response_model=bool)
def retain(experiment_id: UUID, body: RetentionSelection, db: Session = Depends(get_db)):
    try:
        experiment = get(db, ResearchExperiment, experiment_id, lock=True)
        retain_selection(db, experiment, body, 'manual')
        db.commit()
        return True
    except ResearchError as exc:
        db.rollback()
        raise HTTPException(exc.status, detail=exc.payload()) from exc


@router.post("/{key}/review", dependencies=[Depends(require_browser)], response_model=bool)
def decide(key: str, body: ExplorationReview, db: Session = Depends(get_db)):
    try:
        review(db, key, body.action, body.reason)
        return True
    except LookupError as exc:
        raise HTTPException(404, "Exploration not found") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
