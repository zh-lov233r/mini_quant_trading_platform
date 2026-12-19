"""Explicit global uploads, separate from private research attachments."""
import hashlib
import json
import mimetypes
import os
from pathlib import Path
from uuid import UUID
from sqlalchemy import select
from src.knowledge.models import KnowledgeAsset
from src.research import context_files as files, service as r


def root(create=False):
    path = Path(os.environ.get('KNOWLEDGE_FILES_DIR', Path(__file__).resolve().parents[3] / 'data' / 'knowledge'))
    if path.is_symlink(): raise r.ResearchError('unsafe_file_storage', 'Knowledge storage cannot be a symbolic link')
    path = path.resolve()
    if create: path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def folder(identity):
    path = root() / str(UUID(identity))
    if path.is_symlink(): raise r.ResearchError('unsafe_file_storage', 'Knowledge storage cannot be a symbolic link')
    return path


def path_for(item, name='original'):
    path = folder(item.id) / name
    if path.is_symlink() or not path.is_file(): raise r.ResearchError('knowledge_asset_missing', 'Knowledge original is missing or unsafe')
    return path


def verify(item):
    if item.status != 'ready': raise r.ResearchError('knowledge_asset_unavailable', 'The uploaded document is not ready')
    if hashlib.sha256(path_for(item).read_bytes()).hexdigest() != item.sha256:
        raise r.ResearchError('source_changed', 'Knowledge original changed; upload it again')


def serialize(item):
    return dict(id=item.id, filename=item.filename, kind=item.kind, media_type=item.media_type,
        size_bytes=item.size_bytes, sha256=item.sha256, status=item.status, metadata=item.file_metadata,
        page_count=item.file_metadata.get('page_count'), needs_selected_pages=not item.file_metadata.get('text_available', False),
        error_code=item.error_code, created_at=item.created_at)


def upload(db, filename, content, key):
    if not filename or len(filename) > 255 or '/' in filename or '\\' in filename or any(ord(x) < 32 for x in filename):
        raise r.ResearchError('invalid_filename', 'Use a plain filename', 422)
    suffix = Path(filename).suffix.lower()
    if suffix not in files.KINDS and suffix not in files.TEXT_SUFFIXES:
        raise r.ResearchError('unsupported_file_type', 'Upload text, PDF, images, CSV or XLSX', 422)
    if not content or len(content) > files.MAX_FILE_BYTES:
        raise r.ResearchError('file_size_limit', 'Files must contain 1 byte to 25 MiB', 413)
    digest = hashlib.sha256(content).hexdigest()
    files._lock(db, f'knowledge-upload:{key}')
    previous = db.scalar(select(KnowledgeAsset).where(KnowledgeAsset.idempotency_key == key))
    if previous:
        if previous.sha256 != digest or previous.filename != filename: raise r.ResearchError('idempotency_conflict', 'Upload key has different contents')
        return serialize(previous)
    item = KnowledgeAsset(idempotency_key=key, filename=filename, kind=files.KINDS.get(suffix, ('text', 'text/plain'))[0],
        media_type=mimetypes.guess_type(filename)[0] or 'application/octet-stream', size_bytes=len(content), sha256=digest, status='processing')
    db.add(item); db.flush()
    root(create=True); destination = folder(item.id); destination.mkdir(mode=0o700)
    with (destination / 'original').open('xb') as output:
        os.chmod(output.name, 0o600); output.write(content)
    try:
        parsed = files.decoder(destination, 'parse', suffix=suffix)
        item.kind = parsed['kind']; item.file_metadata = parsed['metadata']; item.status = 'ready'
    except r.ResearchError as exc:
        item.status = 'failed'; item.error_code = exc.code
    db.flush(); return serialize(item)


def parsed(item):
    verify(item)
    return json.loads(path_for(item, 'parsed.json').read_text())


def text_and_pages(item, selected_pages):
    data = parsed(item)
    count = item.file_metadata.get('page_count', 0)
    if any(x > count for x in selected_pages): raise r.ResearchError('invalid_page', 'Selected page is outside the document', 422)
    if item.kind == 'image' or (item.kind == 'pdf' and not item.file_metadata.get('text_available')):
        if not selected_pages: raise r.ResearchError('selected_pages_required', 'Select up to eight scanned pages for visual reading; no OCR is run', 422)
        return '', selected_pages
    if item.kind == 'pdf':
        return '\n\n'.join(f'[page {index}]\n{text}' for index, text in enumerate(data['pages'], 1)), selected_pages
    if selected_pages: raise r.ResearchError('unexpected_page_selection', 'Only PDF and image assets support selected image pages', 422)
    if item.kind == 'table':
        return '\n\n'.join(f"[sheet {sheet['name']}]\n" + '\n'.join(json.dumps(row, ensure_ascii=False) for row in sheet['rows']) for sheet in data['sheets']), []
    return data['text'], []


def preview(db, identity, page=1, sheet=None, offset=0, limit=100):
    item = r.get(db, KnowledgeAsset, identity); verify(item)
    return dict(file_id=item.id, **files.decoder(folder(item.id), 'read', selection=dict(page=page, sheet=sheet, offset=offset, limit=limit)))


def image_path(item, page):
    verify(item)
    if item.kind not in {'image', 'pdf'} or page < 1 or page > item.file_metadata['page_count']:
        raise r.ResearchError('invalid_page', 'Image page is outside the document', 422)
    path = folder(item.id) / f'page-{page}.png'
    if path.is_symlink(): raise r.ResearchError('unsafe_file_storage', 'Unsafe cached page')
    if not path.exists(): files.decoder(folder(item.id), 'render', suffix=Path(item.filename).suffix.lower(), page=page, destination=str(path))
    return path
