"""Preflight expired temporary uploads; apply only an exact reviewed manifest.

Example: python -m backend.utils.research_context_file_cleanup > /tmp/files.json
Then: python -m backend.utils.research_context_file_cleanup --apply --manifest /tmp/files.json --expected-database hzy
"""
import argparse
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import shutil
from uuid import UUID
from sqlalchemy import select, text
from src.core.db import SessionLocal
from src.research.context_files import storage_root, file_folder, _lock
from src.research.context_file_models import ResearchContextFile


def preflight(db, *, now=None):
    now = now or datetime.now(UTC)
    rows = list(db.scalars(select(ResearchContextFile).where(ResearchContextFile.research_id.is_(None), ResearchContextFile.expires_at <= now).order_by(ResearchContextFile.id)))
    expired = [{'id': item.id, 'sha256': item.sha256, 'bytes': item.size_bytes} for item in rows]
    present = set(db.scalars(select(ResearchContextFile.id)))
    root = storage_root()
    orphans = []
    for folder in root.iterdir() if root.exists() else []:
        try:
            identity = str(UUID(folder.name))
        except ValueError:
            continue
        if identity in present or folder.is_symlink() or not folder.is_dir() or datetime.fromtimestamp(folder.stat().st_mtime, UTC) > now - timedelta(hours=24):
            continue
        orphans.append(identity)
    target = {'database': db.bind.url.database, 'schema': db.scalar(text('SELECT current_schema()')) if db.bind.dialect.name == 'postgresql' else 'main',
        'host': db.bind.url.host, 'port': db.bind.url.port, 'storage_root': str(root)}
    return {'target': target, 'expired': expired, 'orphan_ids': sorted(orphans)}


def apply(db, manifest):
    _lock(db, 'research-file-cleanup')
    rows = list(db.scalars(select(ResearchContextFile).where(ResearchContextFile.id.in_([row['id'] for row in manifest['expired']])).with_for_update()))
    if preflight(db) != manifest:
        raise ValueError('Upload cleanup scope changed; review a new preflight')
    for row in rows:
        db.delete(row)
    db.flush()
    # Physical removal follows commit: a filesystem failure never breaks a live database reference.
    db.commit()
    for identity in [row['id'] for row in manifest['expired']] + manifest['orphan_ids']:
        folder = file_folder(identity)
        if folder.exists():
            shutil.rmtree(folder)
    return {'removed_files': len(manifest['expired']) + len(manifest['orphan_ids'])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--manifest', type=Path)
    parser.add_argument('--expected-database')
    args = parser.parse_args()
    with SessionLocal() as db:
        snapshot = preflight(db)
        if not args.apply:
            print(json.dumps(snapshot, ensure_ascii=False, indent=2))
            return
        if not args.manifest or args.expected_database != snapshot['target']['database']:
            parser.error('--apply requires the reviewed --manifest and exact --expected-database')
        manifest = json.loads(args.manifest.read_text())
        if manifest != snapshot:
            raise ValueError('Upload cleanup target or contents changed')
        print(json.dumps(apply(db, manifest)))


if __name__ == '__main__':
    main()
