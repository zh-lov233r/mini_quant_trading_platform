"""Real bounded file decoding, immutable attachment ownership and browser boundary."""
from datetime import UTC, datetime, timedelta
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
from backend.tests.link_fixture import link_fixture
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4
import zipfile
from fastapi import FastAPI, Request, Response
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from PIL import Image
from openpyxl import Workbook
from reportlab.pdfgen import canvas
from src.models.tables import ResearchOperation, ResearchAudit
from src.research.context_file_models import ResearchContextFile
from src.research import context_files as f
from src.research.context_file_api import router
from src.codex import security
from src.core.db import get_db
from backend.utils.research_context_file_cleanup import preflight, apply


class ContextFileTests(TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {'RESEARCH_CONTEXT_FILES_DIR': str(Path(self.temp.name) / 'files')})
        self.env.start()
        self.engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        for table in (ResearchContextFile.__table__, ResearchOperation.__table__, ResearchAudit.__table__):
            table.create(self.engine)
        self.db = Session(self.engine, expire_on_commit=False)
        self.scope = {'scope_kind': 'draft', 'scope_id': str(uuid4())}

    def tearDown(self):
        self.db.close(); self.engine.dispose(); self.env.stop(); self.temp.cleanup()

    def upload(self, name, data, key=None):
        result = f.upload(self.db, name, data, 'browser', key or str(uuid4()))
        self.db.commit()
        return f.get_file(self.db, result['id'])

    def test_text_paging_search_unicode_and_upload_idempotency(self):
        item = self.upload('研究.md', '# Title\nHello 世界\nTarget'.encode(), 'same')
        self.assertEqual(item.status, 'ready')
        self.assertEqual(f.read_content(item, offset=1, limit=1)['text'], 'Hello 世界')
        self.assertEqual(f.read_content(item, q='target')['line_numbers'], [3])
        self.assertEqual(self.upload('研究.md', '# Title\nHello 世界\nTarget'.encode(), 'same').id, item.id)
        with self.assertRaisesRegex(f.ResearchError, 'different file'):
            self.upload('研究.md', b'changed', 'same')
        with self.assertRaisesRegex(f.ResearchError, 'plain filename'):
            self.upload('../secret.txt', b'secret')
        with self.assertRaisesRegex(f.ResearchError, '25 MiB'):
            self.upload('empty.txt', b'')

    def test_csv_preserves_rows_and_excel_does_not_compute_missing_formula(self):
        item = self.upload('数据.csv', 'symbol,return\nA,0.5\nB,'.encode())
        data = f.read_content(item)
        self.assertEqual(data['rows'], [['symbol', 'return'], ['A', '0.5'], ['B', '']])
        book = Workbook(); sheet = book.active; sheet.title = '策略'; sheet.append(['input', 'formula']); sheet.append([2, '=A2*4'])
        stream = BytesIO(); book.save(stream)
        item = self.upload('sheet.xlsx', stream.getvalue())
        self.assertEqual(item.status, 'ready', item.error_message)
        data = f.read_content(item, sheet='策略')
        self.assertEqual(data['rows'][1], [2, None])
        self.assertEqual(data['missing_formula_cells'], [{'row': 2, 'column': 2}])
        with self.assertRaisesRegex(f.ResearchError, 'does not exist'):
            f.read_content(item, sheet='unknown')

    def test_pdf_and_image_reading_render_only_selected_pages(self):
        stream = BytesIO(); document = canvas.Canvas(stream); document.drawString(20, 20, 'Text page'); document.showPage(); document.showPage(); document.save()
        item = self.upload('研究.pdf', stream.getvalue())
        self.assertEqual(item.status, 'ready', item.error_message)
        self.assertEqual(item.file_metadata['page_count'], 2)
        self.assertEqual(item.file_metadata['text_pages'], [1])
        self.assertIn('Text page', f.read_content(item, page=1)['text'])
        reference = f.resolve_file_reference(self.db, item.id, [2], self.scope, 'browser')
        images = f.image_paths(self.db, [reference], self.scope)
        self.assertEqual([img['page'] for img in images], [2])
        with Image.open(images[0]['path']) as image:
            self.assertLessEqual(max(image.size), 2048)
        self.assertFalse((f.file_folder(item.id) / 'page-1.png').exists())
        for kind in ('PNG', 'JPEG', 'WEBP'):
            with self.subTest(kind=kind):
                stream = BytesIO(); Image.new('RGB', (3000, 1000), 'white').save(stream, format=kind)
                item = self.upload('image.' + kind.lower(), stream.getvalue())
                self.assertEqual(item.status, 'ready', item.error_message)
                with Image.open(f.page_image(item, 1)) as image:
                    self.assertLessEqual(max(image.size), 2048)

    def test_file_claim_scope_and_transaction_rollback(self):
        item = self.upload('ref.txt', b'content')
        with self.assertRaisesRegex(f.ResearchError, 'another browser'):
            f.resolve_file_reference(self.db, item.id, [], self.scope, 'other')
        reference = f.resolve_file_reference(self.db, item.id, [], self.scope, 'browser')
        self.db.rollback()
        self.assertIsNone(self.db.get(ResearchContextFile, item.id).research_id)
        reference = f.resolve_file_reference(self.db, item.id, [], self.scope, 'browser'); self.db.commit()
        self.assertEqual(f.read_file_reference(self.db, reference, self.scope)['text'], 'content')
        with self.assertRaisesRegex(f.ResearchError, 'different research'):
            f.resolve_file_reference(self.db, item.id, [], {'scope_kind': 'topic', 'scope_id': str(uuid4())}, 'browser')
        with self.assertRaisesRegex(f.ResearchError, 'within its research'):
            f.authorize_file(self.db, item.id, 'browser')
        self.assertIsNone(item.expires_at)

    def test_research_quota_and_immutable_hash(self):
        one = self.upload('one.txt', b'aaa'); two = self.upload('two.txt', b'bbb')
        with patch.object(f, 'MAX_RESEARCH_BYTES', 5):
            ref = f.resolve_file_reference(self.db, one.id, [], self.scope, 'browser')
            with self.assertRaisesRegex(f.ResearchError, '200 MiB'):
                f.resolve_file_reference(self.db, two.id, [], self.scope, 'browser')
        (f.file_folder(one.id) / 'original').write_bytes(b'edited')
        with self.assertRaisesRegex(f.ResearchError, 'checksum'):
            f.validate_file_reference(self.db, ref, self.scope)

    def test_bad_files_retry_is_idempotent_and_symlinks_are_rejected(self):
        item = self.upload('broken.pdf', b'not a pdf')
        self.assertEqual(item.status, 'failed')
        with patch.object(f, 'process', wraps=f.process) as process:
            first = f.retry(self.db, item, 'retry'); self.db.commit()
            second = f.retry(self.db, item, 'retry'); self.db.commit()
            self.assertEqual(first, second); self.assertEqual(process.call_count, 1)
        original = f.file_folder(item.id) / 'original'; original.unlink(); link_fixture(original, Path(self.temp.name) / 'secret')
        with self.assertRaisesRegex(f.ResearchError, 'missing or unsafe'):
            f.check_integrity(item)

    def test_cleanup_dry_run_exact_scope_preserves_bound_file_and_backup_verifies(self):
        bound = self.upload('bound.md', b'evidence')
        f.resolve_file_reference(self.db, bound.id, [], self.scope, 'browser')
        temporary = self.upload('expired.md', b'expired'); temporary.expires_at = datetime.now(UTC) - timedelta(days=1); self.db.commit()
        orphan = f.storage_root() / str(uuid4()); orphan.mkdir(); (orphan / 'original').write_bytes(b'orphan')
        old = (datetime.now(UTC) - timedelta(days=2)).timestamp(); os.utime(orphan, (old, old))
        manifest = preflight(self.db)
        self.assertEqual([r['id'] for r in manifest['expired']], [temporary.id])
        self.assertEqual(manifest['orphan_ids'], [orphan.name])
        self.assertTrue(f.file_folder(temporary.id).exists())
        backup = f.backup_research_files(self.db.connection(), Path(self.temp.name) / 'backup.tar.gz')
        self.assertEqual(backup['files'], 2)
        apply(self.db, manifest)
        self.assertTrue(f.file_folder(bound.id).exists())
        self.assertFalse(f.file_folder(temporary.id).exists()); self.assertFalse(orphan.exists())
        self.assertEqual(preflight(self.db)['expired'], [])

    def test_resource_limits_and_large_content_fail_without_truncation(self):
        from src.research import context_file_parser as parser
        original = Path(self.temp.name) / 'limit-file'
        original.write_text('a,b,c\nx,y,z')
        with patch.object(parser, 'MAX_CELLS', 5):
            with self.assertRaisesRegex(ValueError, 'one million'):
                parser.parse(original, '.csv')
        stream = BytesIO(); document = canvas.Canvas(stream); document.showPage(); document.showPage(); document.save()
        original.write_bytes(stream.getvalue())
        with patch.object(parser, 'MAX_PAGES', 1):
            with self.assertRaisesRegex(ValueError, '300 pages'):
                parser.parse(original, '.pdf')
        Image.new('RGB', (2, 2)).save(original, format='PNG')
        with patch.object(parser, 'MAX_PIXELS', 3), patch.object(Image, 'MAX_IMAGE_PIXELS', 3):
            with self.assertRaisesRegex(ValueError, '40 million'):
                parser.parse(original, '.png')
        workbook = Workbook(); stream = BytesIO(); workbook.save(stream); original.write_bytes(stream.getvalue())
        with patch.object(parser, 'MAX_UNPACKED', 1):
            with self.assertRaisesRegex(ValueError, 'decompression'):
                parser.parse(original, '.xlsx')
        item = self.upload('large.txt', b'A' * 66000)
        self.assertEqual(item.status, 'ready')
        with self.assertRaisesRegex(f.ResearchError, '64 KiB'):
            f.read_content(item)
        item.expires_at = datetime.now(UTC) - timedelta(hours=1); self.db.commit()
        with self.assertRaisesRegex(f.ResearchError, 'expired'):
            f.authorize_file(self.db, item.id, 'browser')
        with self.assertRaisesRegex(f.ResearchError, 'expired'):
            f.resolve_file_reference(self.db, item.id, [], self.scope, 'browser')

    def test_cleanup_changed_scope_aborts_and_failed_backup_is_reported(self):
        item = self.upload('expired.txt', b'original')
        item.expires_at = datetime.now(UTC) - timedelta(hours=1); self.db.commit()
        manifest = preflight(self.db)
        item.expires_at = datetime.now(UTC) + timedelta(hours=1); self.db.commit()
        with self.assertRaisesRegex(ValueError, 'scope changed'):
            apply(self.db, manifest)
        self.db.rollback()
        self.assertTrue(f.file_folder(item.id).exists())
        (f.file_folder(item.id) / 'original').write_bytes(b'changed')
        with self.assertRaisesRegex(f.ResearchError, 'Cannot back up'):
            f.backup_research_files(self.db.connection(), Path(self.temp.name) / 'invalid-backup.tar.gz')

    def test_browser_upload_requires_csrf_and_session_refresh_preserves_owner(self):
        app = FastAPI(); app.include_router(router)
        @app.post('/api/research/test-session')
        def session(request: Request, response: Response):
            return security.open_session(request, response)
        app.dependency_overrides[get_db] = lambda: self.db
        with patch.object(security, 'profile_home', return_value=Path(self.temp.name) / 'profile'):
            with TestClient(app) as client:
                headers = {'origin': 'http://localhost:3000'}
                csrf = client.post('/api/research/test-session', headers=headers).json()['csrf_token']
                cookie = client.cookies.get('quant_research')
                self.assertEqual(client.post('/api/research/test-session', headers=headers).json()['csrf_token'], csrf)
                self.assertEqual(client.cookies.get('quant_research'), cookie)
                response = client.post('/api/research/context-files', files={'file': ('note.txt', b'material')}, headers={**headers, 'Idempotency-Key': 'upload'})
                self.assertEqual(response.status_code, 403)
                response = client.post('/api/research/context-files', files={'file': ('note.txt', b'material')}, headers={**headers, 'x-research-csrf': csrf, 'Idempotency-Key': 'upload'})
                self.assertEqual(response.status_code, 201, response.text)
                identity = response.json()['id']
                read = client.get(f'/api/research/context-files/{identity}/content', headers=headers)
                self.assertEqual(read.status_code, 200, read.text)
                self.assertEqual(read.json()['text'], 'material')
                self.assertEqual(client.get(f'/api/research/context-files/{identity}/download').status_code, 403)


from unittest import skipUnless


@skipUnless(os.environ.get('RESEARCH_CONTEXT_TEST_DATABASE_URL'), 'Set an isolated PostgreSQL context test database URL')
class ContextFilePostgresTests(TestCase):
    def setUp(self):
        from backend.tests.test_research_context import ResearchContextPostgresTests
        ResearchContextPostgresTests.setUp(self)
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {'RESEARCH_CONTEXT_FILES_DIR': str(Path(self.temp.name) / 'files')})
        self.env.start()

    def tearDown(self):
        from backend.tests.test_research_context import ResearchContextPostgresTests
        self.env.stop(); self.temp.cleanup()
        ResearchContextPostgresTests.tearDown(self)

    def test_concurrent_claim_serializes_total_quota(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from src.research.context_service import resolve_scope
        ids = [f.upload(self.db, f'{index}.txt', b'abc', 'browser', str(index))['id'] for index in range(2)]
        self.db.commit()
        scope = resolve_scope(self.db, 'topic', self.topic)
        self.db.commit()
        barrier = Barrier(2)
        def claim(identity):
            with Session(self.engine) as db:
                barrier.wait()
                try:
                    f.resolve_file_reference(db, identity, [], scope, 'browser')
                    db.commit(); return 'claimed'
                except f.ResearchError as exc:
                    db.rollback(); return exc.code
        with patch.object(f, 'MAX_RESEARCH_BYTES', 5), ThreadPoolExecutor(max_workers=2) as pool:
            result = list(pool.map(claim, ids))
        self.assertCountEqual(result, ['claimed', 'research_file_quota'])
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ResearchContextFile).where(ResearchContextFile.research_id.is_not(None))), 1)

    def test_concurrent_upload_same_key_keeps_one_file(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        barrier = Barrier(2)
        def upload(_):
            with Session(self.engine) as db:
                barrier.wait()
                result = f.upload(db, 'same.txt', b'exact bytes', 'browser', 'same-key')
                db.commit(); return result['id']
        with ThreadPoolExecutor(max_workers=2) as pool:
            result = list(pool.map(upload, range(2)))
        self.assertEqual(result[0], result[1])
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ResearchContextFile)), 1)
        self.assertEqual(len(list(f.storage_root().iterdir())), 1)
