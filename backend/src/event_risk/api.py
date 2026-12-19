"""Local browser registry. No review or import capability is exposed through MCP."""
from datetime import date
from uuid import UUID
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy.orm import Session
from src.codex.scope import actor
from src.codex.security import require_browser
from src.core.db import get_db
from src.event_risk import schemas as s, service


def require_schema(db: Session = Depends(get_db)):
    try:
        service.require_schema(db)
    except service.EventRiskError as exc:
        raise HTTPException(exc.status, detail=exc.payload()) from exc


router = APIRouter(prefix='/api/event-risk', tags=['event-risk'], dependencies=[Depends(require_browser), Depends(require_schema)], responses={
    401: {'description': 'Local browser session required'},
    403: {'description': 'Local Origin, CSRF or human review requirement failed'},
    409: {'description': 'Revision, review state or idempotency conflict'},
    503: {'description': 'Explicit event-risk schema upgrade required'},
})


def call(db, fn, *args, human=False):
    token = actor.set({'human': True}) if human else None
    try:
        result = fn(db, *args)
        db.commit()
        return result
    except service.EventRiskError as exc:
        db.rollback()
        raise HTTPException(exc.status, detail=exc.payload()) from exc
    finally:
        if token is not None:
            actor.reset(token)


@router.get('/events', response_model=s.EventPage)
def events(db: Session = Depends(get_db), instrument_id: int | None = Query(None, gt=0), status: s.Status | None = None, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0), q: str = Query('', max_length=200), event_type: s.EventType | None = None):
    return call(db, service.list_events, instrument_id, status, limit, offset, q, event_type)


@router.post('/events', response_model=s.EventDetailOut, status_code=201)
def create(payload: s.EventCreate, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, service.create, payload, idempotency_key)


@router.post('/events/import', response_model=list[s.EventDetailOut], status_code=201)
def import_events(payload: s.EventImport, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, service.import_events, payload, idempotency_key)


@router.get('/events/{event_id}', response_model=s.EventDetailOut)
def detail(event_id: UUID, db: Session = Depends(get_db)):
    return call(db, service.detail, str(event_id))


@router.put('/events/{event_id}', response_model=s.EventDetailOut)
def edit(event_id: UUID, payload: s.EventEdit, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, service.edit, str(event_id), payload, idempotency_key)


@router.post('/events/{event_id}/revisions/{revision}/review', response_model=s.EventDetailOut)
def review(event_id: UUID, revision: int, payload: s.EventRiskReview, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, service.review_event, str(event_id), revision, payload, idempotency_key, human=True)


@router.get('/coverage', response_model=s.CoverageSummary)
def coverage(date_start: date, date_end: date, instrument_ids: list[int] = Query(..., min_length=1, max_length=10000), db: Session = Depends(get_db)):
    return call(db, service.coverage, instrument_ids, date_start, date_end)


@router.get('/coverage/attestations', response_model=s.CoveragePage)
def attestations(db: Session = Depends(get_db), instrument_id: int | None = Query(None, gt=0), status: s.Status | None = None, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    return call(db, service.list_coverage, instrument_id, status, limit, offset)


@router.post('/coverage/attestations', response_model=s.EventRiskCoverageOut, status_code=201)
def create_coverage(payload: s.CoverageCreate, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, service.create_coverage, payload, idempotency_key)


@router.post('/coverage/attestations/{attestation_id}/review', response_model=s.EventRiskCoverageOut)
def review_coverage(attestation_id: UUID, payload: s.EventRiskReview, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, service.review_coverage, str(attestation_id), payload, idempotency_key, human=True)
