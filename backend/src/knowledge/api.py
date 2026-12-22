"""Browser management of shared knowledge; research MCP has no review capability."""
from uuid import UUID
from fastapi import APIRouter, Depends, Header, HTTPException, Query, UploadFile, File
from fastapi.responses import FileResponse
from sqlalchemy import inspect
from sqlalchemy.orm import Session
from src.core.db import get_db
from src.codex.security import require_browser
from src.knowledge import schemas as s, service, assets, extraction
from src.knowledge.models import KnowledgeAsset, KnowledgeJob
from src.research import service as r
from src.research.context_file_api import ContextFileContent


def require_schema(db: Session = Depends(get_db)):
    inspector = inspect(db.bind)
    tables = set(inspector.get_table_names())
    installed = {'knowledge_items', 'knowledge_revisions', 'knowledge_assets', 'knowledge_jobs', 'knowledge_job_steps', 'knowledge_workspaces', 'codex_conversations'}.issubset(tables)
    if not installed or 'knowledge_id' not in {c['name'] for c in inspector.get_columns('codex_conversations')}:
        raise HTTPException(503, detail=dict(error_code='knowledge_schema_missing', message='Run the reviewed explicit project-center-schema before using knowledge.', retryable=False))
    if 'research_projects' not in tables or 'is_independent' not in {c['name'] for c in inspector.get_columns('research_projects')}:
        raise HTTPException(503, detail=dict(error_code='research_schema_missing', message='Review the project schema upgrade before using knowledge.', retryable=False))


router = APIRouter(prefix='/api/knowledge', tags=['knowledge'], dependencies=[Depends(require_schema), Depends(require_browser)])


def call(db, fn, *args, **kwargs):
    try:
        result = fn(db, *args, **kwargs); db.commit(); return result
    except r.ResearchError as exc:
        db.rollback(); raise HTTPException(exc.status, detail=exc.payload()) from exc
    except ValueError as exc:
        db.rollback(); raise HTTPException(422, detail=dict(error_code='invalid_request', message=str(exc), retryable=False)) from exc


@router.get('/items', response_model=s.ItemPage)
def list_items(db: Session = Depends(get_db), q: str = Query('', max_length=200), kind: s.Kind | None = None,
    status: s.Status | None = None, source_project_id: UUID | None = None, strategy_type: str | None = Query(None, max_length=64),
    limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    return call(db, service.list_items, q, kind, status, str(source_project_id) if source_project_id else None, strategy_type, limit, offset)


@router.post('/items', status_code=201, response_model=s.DetailOut)
def create(payload: s.CreateItem, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, service.create, payload, idempotency_key)


@router.get('/items/{item_id}', response_model=s.DetailOut)
def detail(item_id: UUID, revision: int | None = Query(None, ge=1), db: Session = Depends(get_db)):
    return call(db, service.detail, str(item_id), revision)


@router.put('/items/{item_id}', response_model=s.DetailOut)
def edit(item_id: UUID, payload: s.EditItem, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, service.edit, str(item_id), payload, idempotency_key)


@router.get('/items/{item_id}/revisions', response_model=s.ItemPage)
def revisions(item_id: UUID, db: Session = Depends(get_db), limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    return call(db, service.revisions, str(item_id), limit, offset)


@router.post('/items/{item_id}/revisions/{revision}/review', response_model=s.DetailOut)
def review(item_id: UUID, revision: int, payload: s.Review, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, service.review, str(item_id), revision, payload, idempotency_key)


@router.post('/items/{item_id}/withdraw', response_model=s.DetailOut)
def withdraw(item_id: UUID, payload: s.Withdraw, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, service.withdraw, str(item_id), payload, idempotency_key)


@router.post('/assets', status_code=201, response_model=s.AssetOut)
async def upload(file: UploadFile = File(...), db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    content = await file.read(25*1024*1024+1)
    return call(db, assets.upload, file.filename, content, idempotency_key)


@router.get('/assets/{asset_id}', response_model=s.AssetOut)
def asset(asset_id: UUID, db: Session = Depends(get_db)):
    return call(db, lambda session: assets.serialize(r.get(session, KnowledgeAsset, str(asset_id))))


@router.get('/assets/{asset_id}/preview', response_model=ContextFileContent)
def preview(asset_id: UUID, db: Session = Depends(get_db), page: int = Query(1, ge=1), sheet: str | None = None,
    offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=100)):
    return call(db, assets.preview, str(asset_id), page, sheet, offset, limit)


@router.get('/assets/{asset_id}/pages/{page}', response_class=FileResponse, responses={200: {'content': {'image/png': {'schema': {'type': 'string', 'format': 'binary'}}}}})
def image(asset_id: UUID, page: int, db: Session = Depends(get_db)):
    try: return FileResponse(assets.image_path(r.get(db, KnowledgeAsset, str(asset_id)), page), media_type='image/png')
    except r.ResearchError as exc: raise HTTPException(exc.status, detail=exc.payload()) from exc


@router.post('/documents', status_code=201, response_model=s.JobOut)
def document(payload: s.DocumentCreate, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, extraction.document, payload, idempotency_key)


@router.get('/config', response_model=s.ConfigOut)
def configuration(db: Session = Depends(get_db)):
    return call(db, extraction.config_state)


@router.put('/config', response_model=s.ConfigOut)
def configure(payload: s.ExtractionConfig, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, extraction.configure, payload, idempotency_key)


@router.get('/jobs', response_model=s.JobPage)
def jobs(db: Session = Depends(get_db), limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0), project_id: UUID | None = None):
    return call(db, extraction.jobs, limit, offset, str(project_id) if project_id else None)


@router.get('/jobs/{job_id}', response_model=s.JobOut)
def job(job_id: UUID, db: Session = Depends(get_db)):
    return call(db, lambda session: extraction.job_projection(session, r.get(session, KnowledgeJob, str(job_id))))


@router.post('/jobs/{job_id}/control', response_model=s.JobOut)
def control(job_id: UUID, payload: s.JobControl, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, extraction.control, str(job_id), payload, idempotency_key)


@router.get('/history-candidates', response_model=s.HistoryPage)
def candidates(db: Session = Depends(get_db), project_id: UUID | None = None, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    return call(db, extraction.history_candidates, str(project_id) if project_id else None, limit, offset)


@router.post('/history-scans', status_code=201, response_model=s.JobOut)
def scan(payload: s.HistoryScan, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, extraction.history_scan, payload, idempotency_key)
