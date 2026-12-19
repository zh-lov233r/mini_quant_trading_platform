"""Local browser research references and document editing."""
from uuid import UUID
from datetime import datetime
from typing import Literal
import json
from pydantic import ValidationError
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from sqlalchemy import inspect
from sqlalchemy.orm import Session
from src.core.db import get_db
from src.codex.security import require_browser
from src.research.api import call, require_schema
from src.research import context_service as service
from src.research.context_schemas import (ScopeKind, ReferenceKind, ContextState, ContextUpdate, ContextPage,
    ContextRead, ContextSearchFilters, DocumentInput, DocumentUpdate, DocumentOut)


def require_context_schema(db: Session = Depends(get_db)):
    required = {'research_contexts', 'research_documents', 'research_document_revisions', 'research_turn_artifacts', 'research_approved_contexts', 'research_context_files'}
    if not required.issubset(inspect(db.bind).get_table_names()):
        raise HTTPException(503, detail={'error_code': 'research_context_schema_missing',
            'message': 'Run the reviewed explicit research-context-schema upgrade.', 'retryable': False})


router = APIRouter(prefix='/api/research/context', tags=['research-context'],
    dependencies=[Depends(require_schema), Depends(require_context_schema), Depends(require_browser)])


@router.get('/objects', response_model=ContextPage)
def search(kind: ReferenceKind, q: str = Query('', max_length=200), limit: int = Query(20, ge=1, le=50),
        offset: int = Query(0, ge=0), strategy_type: str | None = Query(None, max_length=64),
        selection: Literal['all', 'added', 'unadded'] = 'all', version: int | None = Query(None, ge=1),
        created_from: datetime | None = None, created_before: datetime | None = None,
        selected: str = Query('[]', max_length=12000), db: Session = Depends(get_db)):
    try:
        filters = ContextSearchFilters(strategy_type=strategy_type, selection=selection, version=version,
            created_from=created_from, created_before=created_before, selected=json.loads(selected))
    except (ValidationError, ValueError) as exc:
        raise HTTPException(422, detail={'error_code': 'invalid_context_filters', 'message': str(exc)}) from exc
    return call(db, service.search_objects, kind, q, limit, offset, filters)


@router.get('/{scope_kind}/{scope_id}', response_model=ContextState)
def state(scope_kind: ScopeKind, scope_id: UUID, db: Session = Depends(get_db)):
    return call(db, service.state, scope_kind, str(scope_id))


@router.put('/{scope_kind}/{scope_id}', response_model=ContextState)
def update(scope_kind: ScopeKind, scope_id: UUID, payload: ContextUpdate, request: Request,
        idempotency_key: str = Header(..., min_length=1, max_length=128), db: Session = Depends(get_db)):
    from src.codex.security import browser_owner
    return call(db, service.update, scope_kind, str(scope_id), payload, idempotency_key, browser_owner(request))


@router.post('/{scope_kind}/{scope_id}/read')
def read(scope_kind: ScopeKind, scope_id: UUID, payload: ContextRead, db: Session = Depends(get_db)):
    return call(db, service.read_browser, scope_kind, str(scope_id), payload)


@router.post('/{scope_kind}/{scope_id}/documents', response_model=DocumentOut, status_code=201)
def create_document(scope_kind: ScopeKind, scope_id: UUID, payload: DocumentInput,
        idempotency_key: str = Header(..., min_length=1, max_length=128), db: Session = Depends(get_db)):
    return call(db, service.save_document, scope_kind, str(scope_id), payload, idempotency_key)


@router.get('/{scope_kind}/{scope_id}/documents/{document_id}', response_model=DocumentOut)
def document(scope_kind: ScopeKind, scope_id: UUID, document_id: UUID,
        revision: int | None = Query(None, ge=1), db: Session = Depends(get_db)):
    return call(db, service.get_document, scope_kind, str(scope_id), str(document_id), revision)


@router.put('/{scope_kind}/{scope_id}/documents/{document_id}', response_model=DocumentOut)
def edit_document(scope_kind: ScopeKind, scope_id: UUID, document_id: UUID, payload: DocumentUpdate,
        idempotency_key: str = Header(..., min_length=1, max_length=128), db: Session = Depends(get_db)):
    return call(db, service.save_document, scope_kind, str(scope_id), payload, idempotency_key, str(document_id))
