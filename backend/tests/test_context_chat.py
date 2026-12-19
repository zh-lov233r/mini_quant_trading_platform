"""Reference ownership through first send, handoff, retry and multimodal transport."""
import asyncio
import base64
from copy import deepcopy
from io import BytesIO
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from PIL import Image
from backend.tests import test_research_task_drafts as fixtures
from src.codex import service as chat
from src.codex.schemas import MessageInput
from src.models.tables import CodexTurn, CodexRuntime
from src.research import context_files as files, context_service as context, task_chat, task_drafts, service
from src.research.context_schemas import ContextRead, DocumentInput, DocumentUpdate
from src.research.task_draft_schemas import StartResearch, SaveTaskDraft, PromoteTaskDraft, DraftControl


class ContextChatTests(TestCase):
    setUp = fixtures.TaskDraftTests.setUp
    tearDown = fixtures.TaskDraftTests.tearDown

    def test_upload_first_send_handoff_and_retry_keep_exact_file(self):
        with TemporaryDirectory() as directory, patch.dict('os.environ', {'RESEARCH_CONTEXT_FILES_DIR': directory}):
            uploaded = files.upload(self.db, '研究笔记.md', '# Private note\nUse conservative costs'.encode(), 'owner', 'upload')
            self.db.commit()
            payload = StartResearch(text='Research transaction costs', configuration=fixtures.CONFIG,
                context_references=[{'kind':'file','id':uploaded['id']}])
            started = task_drafts.start(self.db, payload, 'first', 'owner'); self.db.commit()
            self.assertEqual(task_drafts.start(self.db,payload,'first','owner'), started)
            origin = chat.claim(self.db); origin.status='running';self.db.commit()
            frozen = deepcopy(origin.context_manifest['research_context'])
            with fixtures.acting(origin):
                saved = task_drafts.save_ai(self.db, SaveTaskDraft(project_id=started['project_id'], draft_id=started['draft_id'],
                    revision=1,proposal=fixtures.PROPOSAL,idempotency_key='card'))
                promoted = task_drafts.promote(self.db, PromoteTaskDraft(project_id=started['project_id'], draft_id=started['draft_id'],
                    revision=saved['revision'],idempotency_key='promote'))
            self.db.commit()
            initial = self.db.get(CodexTurn,promoted['turn_id'])
            self.assertEqual(initial.context_manifest['research_context'],frozen)
            origin.status='completed';initial.status='failed';self.db.commit()
            retried = task_chat.control(self.db, started['project_id'], started['draft_id'],
                DraftControl(action='retry',turn_id=initial.id), 'retry');self.db.commit()
            self.assertEqual(self.db.get(CodexTurn,retried['id']).context_manifest['research_context'], frozen)

    def test_claim_keeps_old_revision_after_manual_save(self):
        doc = context.save_document(self.db,'topic',self.topic,DocumentInput(kind='markdown',title='Original',content='v1'),'new')
        first = chat.enqueue_message(self.db,self.topic,MessageInput(text='Read this',config_id=self.config['id']),'send');self.db.commit()
        context.save_document(self.db,'topic',self.topic,DocumentUpdate(base_revision=1,title='Changed',content='v2'),'edit',doc['id']);self.db.commit()
        turn = chat.claim(self.db)
        self.assertEqual(turn.id,first['id'])
        self.assertEqual(context.references_for_turn(turn)[0]['revision'],1)
        material = context.context_for_turn(self.db,turn)['materials'][0]
        self.assertNotIn('summary', material)
        self.assertEqual(material['read_tool'], 'read_attached_context')
        content = context.read_context(self.db, ContextRead(reference=material['reference']), turn)
        self.assertEqual(content['content']['lines'], ['v1'])
        self.assertTrue({'strategy_type','version','description'}.isdisjoint(material))

    def test_text_only_model_rejects_images_without_enqueuing(self):
        with TemporaryDirectory() as directory, patch.dict('os.environ', {'RESEARCH_CONTEXT_FILES_DIR': directory}):
            image=Image.new('RGB',(12,12),'red');buffer=BytesIO();image.save(buffer,format='PNG')
            file=files.upload(self.db,'chart.png',buffer.getvalue(),'owner','image');self.db.commit()
            runtime=self.db.get(CodexRuntime,1)
            runtime.snapshot={**runtime.snapshot,'models':[{**model,'inputModalities':['text']} for model in runtime.snapshot['models']]};self.db.commit()
            with self.assertRaisesRegex(service.ResearchError,'does not accept images'):
                task_drafts.start(self.db,StartResearch(text='Read chart',configuration=fixtures.CONFIG,
                    context_references=[{'kind':'file','id':file['id'],'pages':[1]}]),'image-start','owner')
            self.db.rollback()
            self.assertIsNone(files.get_file(self.db,file['id']).research_id)

    def test_selected_image_checks_frozen_hash_and_reaches_real_mcp_content(self):
        from contextlib import nullcontext
        from pathlib import Path
        from reportlab.pdfgen import canvas
        from src.mcp import server
        from src.research import context_tools
        with TemporaryDirectory() as directory, patch.dict('os.environ', {'RESEARCH_CONTEXT_FILES_DIR': directory}):
            buffer = BytesIO(); pdf = canvas.Canvas(buffer)
            pdf.drawString(20, 20, 'Unselected page'); pdf.showPage()
            pdf.drawString(20, 20, 'Selected page'); pdf.save()
            uploaded = files.upload(self.db, 'selected.pdf', buffer.getvalue(), 'owner', 'pdf'); self.db.commit()
            ref = {'kind': 'file', 'id': uploaded['id'], 'pages': [2]}
            started = task_drafts.start(self.db, StartResearch(text='Read selected page', configuration=fixtures.CONFIG,
                context_references=[ref]), 'start-pdf', 'owner'); self.db.commit()
            turn = chat.claim(self.db); turn.status = 'running'; self.db.commit()
            original_manifest = deepcopy(turn.context_manifest)
            frozen = turn.context_manifest['research_context']['references'][0]
            self.assertEqual(frozen['sha256'], uploaded['sha256'])
            with fixtures.acting(turn):
                with self.assertRaisesRegex(service.ResearchError, 'user-selected'):
                    context_tools.image(self.db, context_tools.ContextImage(reference=ref, page=1))
                altered = deepcopy(original_manifest)
                altered['research_context']['references'][0]['sha256'] = '0' * 64
                turn.context_manifest = altered; self.db.flush()
                with self.assertRaisesRegex(service.ResearchError, 'checksum'):
                    context_tools.image(self.db, context_tools.ContextImage(reference=ref, page=2))
                turn.context_manifest = deepcopy(original_manifest); self.db.flush()
                inputs = context_tools.input_images(self.db, turn, {'inputModalities': ['text', 'image']})
                self.assertEqual(inputs[0]['type'], 'localImage')
                self.assertTrue(Path(inputs[0]['path']).is_file())
            self.db.commit()
            with patch.dict('os.environ', {'QUANT_CODEX_CONVERSATION_ID': started['project_id'],
                'QUANT_CODEX_SCOPE_KIND': 'project', 'QUANT_CODEX_TURN_ID': turn.id,
                'QUANT_CODEX_GENERATION': str(turn.generation)}), patch.object(server, 'SessionLocal', side_effect=lambda: nullcontext(self.db)):
                result, error = server.invoke('read_attached_image', {'reference': ref, 'page': 2})
            self.assertFalse(error, result)
            with patch.object(server, 'invoke', return_value=(result, False)):
                response = asyncio.run(server.call_tool('read_attached_image', {'reference': ref, 'page': 2}))
            self.assertEqual(response.content[1].type, 'image')
            self.assertEqual(response.content[1].mimeType, 'image/png')
            with Image.open(BytesIO(base64.b64decode(response.content[1].data))) as image:
                self.assertLessEqual(max(image.size), 2048)
            self.assertNotIn('_research_image', response.structuredContent)
            self.assertEqual(turn.context_manifest['context_image_reads'], [{'file_id': uploaded['id'], 'page': 2}])

    def test_mcp_images_remain_image_content(self):
        from src.mcp.server import call_tool
        encoded=base64.b64encode(b'test-png').decode()
        with patch('src.mcp.server.invoke',return_value=({'page':1,'_research_image':{'data':encoded,'mimeType':'image/png'}},False)):
            result=asyncio.run(call_tool('read_attached_image',{}))
        self.assertEqual(result.content[1].type,'image')
        self.assertEqual(result.content[1].data,encoded)
        self.assertNotIn('_research_image',result.structuredContent)
