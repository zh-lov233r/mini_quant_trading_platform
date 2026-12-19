from uuid import UUID
from datetime import UTC, datetime
from fastapi import APIRouter, Depends, Header, Query
from typing import Literal
from sqlalchemy.orm import Session
from src.core.db import get_db
from src.codex.security import require_browser
from src.codex.scope import actor
from src.research.api import call, require_schema
from src.research import engineering_service as service
from src.research.engineering_schemas import EngineeringSpec, EngineeringRunOut, EngineeringControl, RuntimeArtifactOut, ArtifactTrialRetryOut
from src.research.artifact_runtime import require_artifact
from src.research.service import row, get
from src.research.engineering_models import RuntimeArtifact

router = APIRouter(prefix="/api/research", tags=["research-engineering"], dependencies=[Depends(require_browser), Depends(require_schema)])


@router.get("/topics/{topic_id}/engineering")
def list_runs(topic_id: UUID, db: Session = Depends(get_db)):
    return call(db, service.list_runs, str(topic_id))


@router.post("/topics/{topic_id}/engineering", response_model=EngineeringRunOut, status_code=201)
def save(topic_id: UUID, payload: EngineeringSpec, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    token = actor.set({"human": True})
    try:
        return call(db, service.save_spec, str(topic_id), payload, idempotency_key)
    finally:
        actor.reset(token)


@router.post("/topics/{topic_id}/engineering/{run_id}/approve", response_model=EngineeringRunOut)
def approve(topic_id: UUID, run_id: UUID, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    token = actor.set({"human": True})
    try:
        return call(db, service.approve, str(topic_id), str(run_id), idempotency_key)
    finally:
        actor.reset(token)


@router.post("/topics/{topic_id}/engineering/{run_id}/control", response_model=EngineeringRunOut)
def control(topic_id: UUID, run_id: UUID, payload: EngineeringControl, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    token = actor.set({"human": True})
    try:
        return call(db, service.control, str(topic_id), str(run_id), payload.action, idempotency_key)
    finally:
        actor.reset(token)


@router.get("/runtime-artifacts/{artifact_id}", response_model=RuntimeArtifactOut)
def artifact(artifact_id: UUID, db: Session = Depends(get_db)):
    artifact = get(db, RuntimeArtifact, str(artifact_id))
    values = row(artifact)
    expiry = artifact.expires_at
    if expiry and expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=UTC)
    if values["status"] == "ready" and expiry is not None and expiry <= datetime.now(UTC):
        values["status"] = "expired"
    return RuntimeArtifactOut.model_validate({key: values[key] for key in RuntimeArtifactOut.model_fields})


@router.post("/topics/{topic_id}/artifact-trials/{trial_id}/retry", response_model=ArtifactTrialRetryOut)
def retry_artifact_trial(topic_id: UUID, trial_id: UUID, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    from src.research.artifact_trial import retry_interrupted_trial
    token = actor.set({"human": True})
    try:
        return call(db, retry_interrupted_trial, str(topic_id), str(trial_id), idempotency_key)
    finally:
        actor.reset(token)


@router.get("/topics/{topic_id}/engineering/{run_id}/evidence")
def evidence(topic_id: UUID, run_id: UUID, kind: Literal["diff", "build_log"], offset: int = Query(0, ge=0),
        limit: int = Query(20000, ge=1, le=30000), db: Session = Depends(get_db)):
    return call(db, service.evidence, str(topic_id), str(run_id), kind, offset, limit)
