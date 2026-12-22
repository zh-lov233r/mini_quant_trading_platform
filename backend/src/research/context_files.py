"""Private research attachments, immutable ownership and bounded decoder access."""
from datetime import UTC, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import UUID, uuid4
from sqlalchemy import select, func, text
from src.research.context_file_models import ResearchContextFile
from src.research.service import ResearchError

MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_RESEARCH_BYTES = 200 * 1024 * 1024
MAX_IMAGES = 8
KINDS = {'.csv': ('table', 'text/csv'), '.xlsx': ('table', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
    '.pdf': ('pdf', 'application/pdf'), '.png': ('image', 'image/png'), '.jpg': ('image', 'image/jpeg'),
    '.jpeg': ('image', 'image/jpeg'), '.webp': ('image', 'image/webp')}
TEXT_SUFFIXES = {'.txt', '.md', '.markdown', '.py', '.js', '.jsx', '.ts', '.tsx', '.json', '.yaml', '.yml', '.toml', '.ini',
    '.cfg', '.csv', '.cpp', '.cc', '.c', '.h', '.hpp', '.rs', '.go', '.java', '.sql', '.sh', '.r', '.html', '.css', '.xml', '.log'}
PARSER = Path(__file__).with_name('context_file_parser.py')


def storage_root(*, create=False):
    root = Path(os.environ.get('RESEARCH_CONTEXT_FILES_DIR', str(Path(__file__).resolve().parents[3] / 'data' / 'research-context'))).absolute()
    if root.is_symlink():
        raise ResearchError('unsafe_file_storage', 'Research file storage must not contain symbolic links', 503)
    root = root.resolve()
    if create:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


def file_folder(identity):
    try:
        identity = str(UUID(identity))
    except ValueError as exc:
        raise ResearchError('invalid_file_id', 'File ID must be a UUID', 422) from exc
    folder = storage_root() / identity
    if folder.is_symlink():
        raise ResearchError('unsafe_file_storage', 'Symbolic links are not permitted in research files', 409)
    return folder


def private_path(item, filename):
    path = file_folder(item.id) / filename
    if path.is_symlink() or not path.is_file():
        raise ResearchError('context_file_missing', 'The private research file is missing or unsafe', 409)
    return path


def serialize(item):
    return {'id': item.id, 'filename': item.filename, 'kind': item.kind, 'media_type': item.media_type,
        'size_bytes': item.size_bytes, 'sha256': item.sha256, 'status': item.status, 'metadata': item.file_metadata,
        'error_code': item.error_code, 'error_message': item.error_message, 'created_at': item.created_at,
        'expires_at': item.expires_at}


def _lock(db, key):
    if db.bind.dialect.name == 'postgresql':
        db.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': int(hashlib.sha256(key.encode()).hexdigest()[:16], 16) - 2**63})


def decoder(folder, action, **arguments):
    request = {'folder': str(folder), 'action': action, **arguments}
    started = time.monotonic()
    with subprocess.Popen([sys.executable, '-I', '-X', 'utf8', str(PARSER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding='utf-8', cwd=folder,
            env={'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS':'1', **({'SYSTEMROOT': os.environ['SYSTEMROOT']} if os.name == 'nt' else {}), 'PATH': os.defpath, 'LANG': 'C.UTF-8', 'PYTHONIOENCODING': 'utf-8'}) as child:
        pending = json.dumps(request)
        while True:
            try:
                stdout, _ = child.communicate(pending, timeout=0.05)
                break
            except subprocess.TimeoutExpired:
                pending = None
                if time.monotonic() - started >= 60:
                    child.kill(); child.communicate()
                    raise ResearchError('file_processing_timeout', 'File processing exceeded 60 seconds; split or reduce the file', 422, True)
                if sys.platform == 'darwin':
                    usage = subprocess.run(['/bin/ps', '-o', 'rss=', '-p', str(child.pid)], capture_output=True, text=True, timeout=2)
                    if usage.stdout.strip() and int(usage.stdout) * 1024 > 512 * 1024 * 1024:
                        child.kill(); child.communicate()
                        raise ResearchError('file_memory_limit', 'File processing exceeded 512 MiB of memory; split or reduce the file', 422, True)
        returncode = child.returncode
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise ResearchError('file_processing_failed', 'File is damaged, unsupported or exceeds processing resources', 422, True) from exc
    if returncode or not payload.get('ok'):
        detail = payload.get('error', 'File processing failed').replace(str(folder), '[file]')[:400]
        raise ResearchError('file_processing_failed', detail, 422, True)
    return payload['result']


def process(item):
    try:
        result = decoder(file_folder(item.id), 'parse', suffix=Path(item.filename).suffix.lower())
        item.status, item.file_metadata = 'ready', result['metadata']
        item.error_code = item.error_message = None
    except ResearchError as exc:
        item.status, item.file_metadata = 'failed', {}
        item.error_code, item.error_message = exc.code, str(exc)
    return serialize(item)


def upload(db, filename, content, owner_hash, idempotency_key):
    if not idempotency_key or len(idempotency_key) > 128:
        raise ResearchError('invalid_idempotency_key', 'Idempotency-Key requires 1 to 128 characters', 422)
    if not filename or len(filename) > 255 or '/' in filename or '\\' in filename or any(ord(c) < 32 for c in filename):
        raise ResearchError('invalid_filename', 'Use a plain filename without paths or control characters', 422)
    suffix = Path(filename).suffix.lower()
    if suffix not in KINDS and suffix not in TEXT_SUFFIXES:
        raise ResearchError('unsupported_file_type', 'Upload text, code, CSV, XLSX, PDF, PNG, JPEG or WebP', 422)
    if not content or len(content) > MAX_FILE_BYTES:
        raise ResearchError('file_size_limit', 'Files must contain 1 byte to 25 MiB', 413)
    digest = hashlib.sha256(content).hexdigest()
    _lock(db, f'file-upload:{owner_hash}:{idempotency_key}')
    existing = db.scalar(select(ResearchContextFile).where(ResearchContextFile.owner_hash == owner_hash, ResearchContextFile.idempotency_key == idempotency_key))
    if existing:
        if existing.sha256 != digest or existing.filename != filename:
            raise ResearchError('idempotency_conflict', 'Upload key already refers to a different file', 409)
        return serialize(existing)
    identity = str(uuid4())
    storage_root(create=True)
    folder = file_folder(identity)
    folder.mkdir(mode=0o700)
    original = folder / 'original'
    with original.open('xb') as stream:
        os.chmod(original, 0o600)
        stream.write(content)
    kind, media = KINDS.get(suffix, ('text', 'text/plain'))
    item = ResearchContextFile(id=identity, owner_hash=owner_hash, idempotency_key=idempotency_key, filename=filename,
        kind=kind, media_type=media, size_bytes=len(content), sha256=digest, status='failed',
        created_at=datetime.now(UTC), expires_at=datetime.now(UTC) + timedelta(hours=24))
    db.add(item)
    process(item)
    db.flush()
    return serialize(item)


def get_file(db, file_id):
    item = db.get(ResearchContextFile, file_id)
    if item is None:
        raise ResearchError('context_file_not_found', 'Research file not found', 404)
    return item


def research_identity(scope):
    return scope.get('context_id') or f"{scope['scope_kind']}:{scope['scope_id']}"


def claim_file(db, file_id, owner_hash, research_id):
    # Serializing the research total protects the 200 MiB quota against concurrent attachments.
    _lock(db, f'file-claim:{research_id}')
    item = db.scalar(select(ResearchContextFile).where(ResearchContextFile.id == file_id).with_for_update())
    if item is None:
        raise ResearchError('context_file_not_found', 'Research file not found', 404)
    if item.research_id:
        if item.research_id != research_id:
            raise ResearchError('context_file_scope_mismatch', 'File belongs to a different research discussion', 403)
        return item
    if not owner_hash or item.owner_hash != owner_hash:
        raise ResearchError('context_file_owner_mismatch', 'Temporary upload belongs to another browser session', 403)
    expires = item.expires_at.replace(tzinfo=UTC) if item.expires_at.tzinfo is None else item.expires_at
    if expires <= datetime.now(UTC):
        raise ResearchError('context_file_expired', 'Temporary upload expired; upload it again', 410)
    db.flush()
    used = db.scalar(select(func.coalesce(func.sum(ResearchContextFile.size_bytes), 0)).where(ResearchContextFile.research_id == research_id))
    if used + item.size_bytes > MAX_RESEARCH_BYTES:
        raise ResearchError('research_file_quota', 'Research files exceed the 200 MiB limit', 413)
    item.research_id, item.expires_at = research_id, None
    db.flush()
    return item


def authorize_file(db, file_id, owner_hash, scope=None):
    item = get_file(db, file_id)
    if item.research_id:
        if scope is None or research_identity(scope) != item.research_id:
            raise ResearchError('context_file_scope_required', 'Read the file within its research discussion', 403)
    elif item.owner_hash != owner_hash:
        raise ResearchError('context_file_owner_mismatch', 'Temporary upload belongs to another browser session', 403)
    elif item.expires_at.replace(tzinfo=UTC) <= datetime.now(UTC):
        raise ResearchError('context_file_expired', 'Temporary upload expired; upload it again', 410)
    return item


def check_integrity(item):
    if hashlib.sha256(private_path(item, 'original').read_bytes()).hexdigest() != item.sha256:
        raise ResearchError('context_file_integrity', 'File no longer matches its immutable checksum', 409)


def selected_pages(item, pages):
    pages = pages or []
    if any(type(page) is not int or page < 1 or page > item.file_metadata.get('page_count', 0) for page in pages) or len(set(pages)) != len(pages):
        raise ResearchError('invalid_file_pages', 'Choose unique pages within this file', 422)
    if pages and item.kind not in {'image', 'pdf'}:
        raise ResearchError('invalid_file_pages', 'Page images are only available for PDFs and images', 422)
    if len(pages) > MAX_IMAGES:
        raise ResearchError('image_limit', 'Choose at most 8 images or PDF pages per message', 422)
    return pages


def resolve_file_reference(db, file_id, pages, scope, owner_hash=None):
    item = claim_file(db, file_id, owner_hash, research_identity(scope))
    if item.status != 'ready':
        raise ResearchError('context_file_not_ready', item.error_message or 'File processing has not completed', 409)
    check_integrity(item)
    pages = selected_pages(item, pages)
    return {'kind': 'file', 'type': 'file', 'id': item.id, 'sha256': item.sha256, 'filename': item.filename,
        'title': item.filename, 'file_kind': item.kind, 'pages': pages, 'size_bytes': item.size_bytes,
        'summary': {'metadata': item.file_metadata, 'source': 'user_provided', 'visual_pages': pages}}


def validate_file_reference(db, reference, scope):
    item = get_file(db, reference['id'])
    if item.research_id != research_identity(scope) or item.sha256 != reference.get('sha256'):
        raise ResearchError('context_file_scope_mismatch', 'File reference does not match this research or its frozen checksum', 403)
    if item.status != 'ready':
        raise ResearchError('context_file_not_ready', 'File processing is not complete', 409)
    selected_pages(item, reference.get('pages'))
    check_integrity(item)
    return item


def read_content(item, *, page=1, sheet=None, offset=0, limit=100, q=''):
    if type(offset) is not int or type(limit) is not int or offset < 0 or not 1 <= limit <= 100 or len(q) > 200:
        raise ResearchError('invalid_file_range', 'Use a non-negative offset and 1 to 100 rows or lines', 422)
    if item.status != 'ready':
        raise ResearchError('context_file_not_ready', item.error_message or 'File processing is not complete', 409)
    check_integrity(item)
    private_path(item, 'parsed.json')
    return {'file_id': item.id, **decoder(file_folder(item.id), 'read', selection={'page': page, 'sheet': sheet, 'offset': offset, 'limit': limit, 'q': q})}


def read_file_reference(db, reference, scope, **selection):
    return read_content(validate_file_reference(db, reference, scope), **selection)


def page_image(item, page):
    if item.status != 'ready' or item.kind not in {'image', 'pdf'}:
        raise ResearchError('file_image_unavailable', 'A processed PDF or image is required', 422)
    selected_pages(item, [page])
    check_integrity(item)
    folder = file_folder(item.id)
    destination = folder / f'page-{page}.png'
    if destination.is_symlink():
        raise ResearchError('unsafe_file_storage', 'Symbolic links are not permitted in research files', 409)
    if not destination.exists():
        temporary = folder / f'{uuid4()}.png'
        try:
            decoder(folder, 'render', suffix=Path(item.filename).suffix.lower(), page=page, destination=str(temporary))
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)
    return str(destination)


def image_paths(db, references, scope):
    choices = [(ref, page) for ref in references if ref.get('kind') == 'file' for page in ref.get('pages', [])]
    if len(choices) > MAX_IMAGES:
        raise ResearchError('image_limit', 'Choose at most 8 images or PDF pages per message', 422)
    return [{'file_id': ref['id'], 'page': page, 'path': page_image(validate_file_reference(db, ref, scope), page)} for ref, page in choices]


def retry(db, item, idempotency_key):
    if not idempotency_key or len(idempotency_key) > 128:
        raise ResearchError('invalid_idempotency_key', 'Idempotency-Key requires 1 to 128 characters', 422)
    from src.research.service import mutation
    def action():
        _lock(db, f'file-retry:{item.id}')
        db.refresh(item)
        if item.status != 'ready':
            check_integrity(item)
            process(item)
        return serialize(item)
    return mutation(db, f'context_file_retry_{item.id}', idempotency_key, {'file_id': item.id, 'sha256': item.sha256}, action)


def backup_research_files(connection, destination):
    """Back up exactly the recorded private files, verifying original bytes twice."""
    import io
    import re
    import tarfile
    from sqlalchemy import inspect
    rows = list(connection.execute(select(ResearchContextFile.id, ResearchContextFile.sha256, ResearchContextFile.size_bytes)).mappings()) if inspect(connection).has_table('research_context_files') else []
    destination = Path(destination)
    manifest = [dict(row) for row in rows]
    with destination.open('xb') as output:
        os.chmod(destination, 0o600)
        with tarfile.open(fileobj=output, mode='w:gz') as archive:
            payload = json.dumps(manifest, sort_keys=True).encode()
            entry = tarfile.TarInfo('manifest.json')
            entry.size, entry.mode = len(payload), 0o600
            archive.addfile(entry, io.BytesIO(payload))
            for row in rows:
                folder = file_folder(row['id'])
                original = folder / 'original'
                if original.is_symlink() or not original.is_file() or original.stat().st_size != row['size_bytes'] or hashlib.sha256(original.read_bytes()).hexdigest() != row['sha256']:
                    raise ResearchError('context_file_integrity', 'Cannot back up a missing or changed private file', 409)
                for path in sorted(folder.iterdir()):
                    if path.name not in {'original', 'parsed.json'} and not re.fullmatch(r'page-\d+\.png', path.name):
                        continue
                    if path.is_symlink() or not path.is_file():
                        raise ResearchError('unsafe_file_storage', 'Cannot back up symbolic links or non-file content', 409)
                    archive.add(path, arcname=f"{row['id']}/{path.name}", recursive=False)
    with tarfile.open(destination, 'r:gz') as archive:
        for row in rows:
            with archive.extractfile(f"{row['id']}/original") as stream:
                original = stream.read(MAX_FILE_BYTES + 1)
            if len(original) != row['size_bytes'] or hashlib.sha256(original).hexdigest() != row['sha256']:
                raise ResearchError('context_file_integrity', 'Research file backup verification failed', 409)
    digest = hashlib.sha256()
    with destination.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return {'path': str(destination), 'sha256': digest.hexdigest(), 'files': len(rows), 'bytes': sum(row['size_bytes'] for row in rows)}
