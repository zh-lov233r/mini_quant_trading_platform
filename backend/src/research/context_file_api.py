"""Local browser endpoints for bounded, private reference-file uploads."""
from datetime import datetime
from io import BytesIO
from typing import Any, Literal
from uuid import UUID
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool
from python_multipart import parse_form
from python_multipart.exceptions import MultipartParseError
from pydantic import BaseModel
from sqlalchemy import inspect
from sqlalchemy.orm import Session
from src.core.db import get_db
from src.codex.security import require_browser, browser_owner
from src.research.api import call
from src.research import context_files as service


class ContextFileOut(BaseModel):
    id: UUID
    filename: str
    kind: Literal['text', 'table', 'pdf', 'image']
    media_type: str
    size_bytes: int
    sha256: str
    status: Literal['ready', 'failed']
    metadata: dict[str, Any]
    error_code: str | None
    error_message: str | None
    created_at: datetime
    expires_at: datetime | None


class ContextFileContent(BaseModel):
    file_id: UUID
    kind: Literal['text', 'table', 'pdf', 'image']
    offset: int
    total: int
    page: int | None = None
    sheet: str | None = None
    text: str | None = None
    columns: list[str] | None = None
    rows: list[list[Any]] | None = None
    row_numbers: list[int] | None = None
    line_numbers: list[int] | None = None
    missing_formula_cells: list[dict[str, int]] | None = None
    next_offset: int | None = None
    text_available: bool | None = None


def schema(db: Session = Depends(get_db)):
    if not inspect(db.bind).has_table('research_context_files'):
        raise HTTPException(503, detail={'error_code': 'research_context_schema_missing', 'message': 'Run the reviewed explicit research context upgrade first', 'retryable': False})


router = APIRouter(prefix='/api/research/context-files', tags=['research-context-files'], dependencies=[Depends(require_browser), Depends(schema)])


def owned(db, request, identity, scope_kind, scope_id):
    scope = None
    if bool(scope_kind) != bool(scope_id):
        raise service.ResearchError('invalid_file_scope', 'Provide both scope_kind and scope_id', 422)
    if scope_kind:
        from src.research.context_service import resolve_scope, check_file_access
        scope = resolve_scope(db, scope_kind, str(scope_id))
        check_file_access(db, str(identity), scope)
    return service.authorize_file(db, str(identity), browser_owner(request), scope)


def parse_upload(body, content_type):
    values, parts = [], []
    def field(_):
        raise ValueError('Only a file field is accepted')
    def file(part):
        parts.append(part)
        if part.field_name != b'file' or values:
            raise ValueError('Upload exactly one file using the file field')
        part.file_object.seek(0)
        values.append((part.file_name.decode('utf-8'), part.file_object.read(service.MAX_FILE_BYTES + 1)))
    try:
        parse_form({'Content-Type': content_type.encode(), 'Content-Length': str(len(body)).encode()}, BytesIO(body), field, file)
    except (ValueError, UnicodeDecodeError, MultipartParseError) as exc:
        raise HTTPException(422, detail={'error_code': 'invalid_upload', 'message': 'Use multipart/form-data with exactly one named file', 'retryable': False}) from exc
    finally:
        for part in parts:
            part.close()
    if len(values) != 1:
        raise HTTPException(422, detail='A file field is required')
    return values[0]


@router.post('', response_model=ContextFileOut, status_code=201, openapi_extra={'requestBody': {'required': True, 'content': {'multipart/form-data': {'schema': {'type': 'object', 'required': ['file'], 'properties': {'file': {'type': 'string', 'format': 'binary'}}}}}}})
async def upload(request: Request, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    # Bound the entire request before multipart can spool an unlimited file to disk.
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > service.MAX_FILE_BYTES + 65536:
            raise HTTPException(413, detail={'error_code': 'file_size_limit', 'message': 'Files must not exceed 25 MiB', 'retryable': False})
    filename, content = parse_upload(bytes(body), request.headers.get('content-type', ''))
    return await run_in_threadpool(call, db, service.upload, filename, content, browser_owner(request), idempotency_key)


@router.get('/{file_id}', response_model=ContextFileOut)
def detail(file_id: UUID, request: Request, scope_kind: Literal['draft', 'topic'] | None = None, scope_id: UUID | None = None, db: Session = Depends(get_db)):
    return call(db, lambda db: service.serialize(owned(db, request, file_id, scope_kind, scope_id)))


@router.get('/{file_id}/content', response_model=ContextFileContent, response_model_exclude_none=True)
def content(file_id: UUID, request: Request, scope_kind: Literal['draft', 'topic'] | None = None, scope_id: UUID | None = None,
    page: int = Query(1, ge=1, le=300), sheet: str | None = Query(None, max_length=200), offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=100), q: str = Query('', max_length=200), db: Session = Depends(get_db)):
    return call(db, lambda db: service.read_content(owned(db, request, file_id, scope_kind, scope_id), page=page, sheet=sheet, offset=offset, limit=limit, q=q))


@router.get('/{file_id}/pages/{page}', responses={200: {'content': {'image/png': {'schema': {'type': 'string', 'format': 'binary'}}}}})
def image(file_id: UUID, page: int, request: Request, scope_kind: Literal['draft', 'topic'] | None = None, scope_id: UUID | None = None, db: Session = Depends(get_db)):
    path = call(db, lambda db: service.page_image(owned(db, request, file_id, scope_kind, scope_id), page))
    return FileResponse(path, media_type='image/png', headers={'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})


@router.get('/{file_id}/download', responses={200: {'content': {'application/octet-stream': {'schema': {'type': 'string', 'format': 'binary'}}}}})
def download(file_id: UUID, request: Request, scope_kind: Literal['draft', 'topic'] | None = None, scope_id: UUID | None = None, db: Session = Depends(get_db)):
    def resolve(db):
        item = owned(db, request, file_id, scope_kind, scope_id)
        service.check_integrity(item)
        return item
    item = call(db, resolve)
    return FileResponse(service.private_path(item, 'original'), filename=item.filename, media_type='application/octet-stream', headers={'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})


@router.post('/{file_id}/retry', response_model=ContextFileOut)
def retry(file_id: UUID, request: Request, scope_kind: Literal['draft', 'topic'] | None = None, scope_id: UUID | None = None,
    db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, lambda db: service.retry(db, owned(db, request, file_id, scope_kind, scope_id), idempotency_key))
