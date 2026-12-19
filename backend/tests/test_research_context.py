"""Reference freeze, immutable revisions and exact cross-research grants."""
from copy import deepcopy
from contextlib import contextmanager
from uuid import uuid4
from unittest import TestCase
from unittest.mock import patch
from pydantic import ValidationError
from sqlalchemy import select, func
from backend.tests import test_codex_research as chat_fixtures
from src.models.tables import ResearchTaskDraft, ResearchTopic, ResearchProject
from src.research import context_service as c, service as r
from src.research.context_models import ResearchDocumentRevision, ResearchApprovedContext
from src.research.context_schemas import ContextReference, ContextItem, ContextUpdate, DocumentInput, DocumentUpdate, TableContent, ContextRead
from src.research.schemas import TopicCreate


class ResearchContextTests(TestCase):
    setUp = chat_fixtures.ChatTests.setUp
    tearDown = chat_fixtures.ChatTests.tearDown
    message = chat_fixtures.ChatTests.message

    def doc(self, key='doc', **kwargs):
        result = c.save_document(self.db, 'topic', self.topic, DocumentInput(kind='markdown', title='Findings', content='Original', **kwargs), key)
        self.db.commit(); return result

    def test_strategy_display_fields_survive_summary_truncation_without_changing_references(self):
        from datetime import date
        from src.models.tables import Strategy, StrategyRun
        description = '精确版本说明' * 80
        params = {'signal': {}, 'risk': {}, 'execution': {}, 'metadata': {'description': description, 'notes': 'x' * 90000}}
        strategy = Strategy(strategy_key='context-display', name='Exact configuration', strategy_type='trend', params=params, version=3)
        self.db.add(strategy); self.db.flush()
        run = StrategyRun(strategy_id=strategy.id, strategy_version=3, mode='backtest', status='completed',
            window_start=date(2020,1,1), window_end=date(2020,2,1), config_snapshot=params)
        self.db.add(run); self.db.flush()
        # A run's description comes from its recorded parameters, not the current strategy text.
        strategy.params = {**params, 'metadata': {**params['metadata'], 'description': 'Current strategy description'}}
        self.db.flush()
        for kind, identity, expected in [('strategy', strategy.id, 'Current strategy description'), ('backtest', run.id, description[:240])]:
            with self.subTest(kind=kind):
                ref = {'kind': kind, 'id': str(identity)}
                _, frozen = c._resolve(self.db, ref, None)
                self.assertEqual(c.reference(frozen), ref)
                page = c.search_objects(self.db, kind)
                found = next(value for value in page['items'] if value['reference'] == ref)
                self.assertEqual((found['strategy_type'], found['version'], found['description']), ('trend', 3, expected))
                self.assertTrue(found['summary']['read_more'])
                ContextItem.model_validate(found)
                self.assertEqual(c._resolve(self.db, frozen, None)[1], frozen)
        strategy_type = c.search_objects(self.db, 'strategy_type', 'trend')['items'][0]
        self.assertEqual(strategy_type['strategy_type'], 'trend')
        self.assertIsNone(strategy_type['version'])
        self.assertEqual(strategy_type['description'], r.catalog_entry('trend')['description'][:240])

    def test_documents_revision_cas_idempotent_and_historical_contents(self):
        first = self.doc()
        update = DocumentUpdate(base_revision=1, title='Revised', content='New evidence')
        second = c.save_document(self.db, 'topic', self.topic, update, 'save', first['id']); self.db.commit()
        self.assertEqual(second, c.save_document(self.db, 'topic', self.topic, update, 'save', first['id']))
        self.assertEqual(c.get_document(self.db, 'topic', self.topic, first['id'], 1)['content'], 'Original')
        self.assertEqual(second['revision'], 2)
        historical, _ = c._resolve(self.db, {'kind': 'document', 'id': first['id'], 'revision': 1}, None)
        self.assertEqual((historical['version'], historical['description']), (1, 'Original'))
        with self.assertRaisesRegex(r.ResearchError, 'newer revision'):
            c.save_document(self.db, 'topic', self.topic, update, 'stale', first['id'])
        self.db.rollback()
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ResearchDocumentRevision)), 2)

    def test_freeze_does_not_follow_later_changes_or_reattach_removed_document(self):
        doc = self.doc(); turn = self.message()
        frozen = deepcopy(turn.context_manifest['research_context'])
        c.save_document(self.db, 'topic', self.topic, DocumentUpdate(base_revision=1,title='Later',content='Later'), 'later', doc['id'])
        self.db.commit()
        self.assertEqual(c.freeze_turn(self.db, turn), frozen)
        self.assertEqual(c.references_for_turn(turn)[0]['revision'], 1)
        state = c.state(self.db,'topic',self.topic)
        c.set_references(self.db, 'topic', self.topic, [], state['revision']); self.db.commit()
        self.assertEqual(c.snapshot(self.db, c.resolve_scope(self.db,'topic',self.topic))['references'], [])
        self.assertEqual(c.get_document(self.db,'topic',self.topic,doc['id'],1)['content'],'Original')

    def test_context_revision_rejects_stale_send(self):
        state = c.state(self.db,'topic',self.topic)
        c.set_references(self.db,'topic',self.topic,[],state['revision']);self.db.commit()
        with self.assertRaisesRegex(r.ResearchError,'changed'):
            c.set_references(self.db,'topic',self.topic,[],state['revision'])

    def test_cross_research_document_exact_grant_read_only(self):
        doc = self.doc()
        other = r.create_topic(self.db, TopicCreate(project_id=self.project_id,research_kind='diagnosis',question='Other'),'other')['id']
        self.db.commit()
        with self.assertRaisesRegex(r.ResearchError,'Attach'):
            c.get_document(self.db,'topic',other,doc['id'],1)
        c.set_references(self.db,'topic',other,[{'kind':'document','id':doc['id'],'revision':1}],0); self.db.commit()
        self.assertFalse(c.get_document(self.db,'topic',other,doc['id'],1)['editable'])
        with self.assertRaisesRegex(r.ResearchError,'own research'):
            c.save_document(self.db,'topic',other,DocumentUpdate(base_revision=1,title='Forbidden',content='x'),'no',doc['id'])
        with self.assertRaisesRegex(r.ResearchError,'Attach'):
            c.get_document(self.db,'topic',other,doc['id'],2)

    def test_promoted_scope_and_project_transfer_keep_stable_context(self):
        draft = ResearchTaskDraft(project_id=self.project_id,initial_text='Idea',subjects=[])
        self.db.add(draft);self.db.flush()
        c.set_references(self.db,'draft',draft.id,[],0)
        topic = self.db.get(ResearchTopic,self.topic)
        topic.creation_context = {'task_draft_id':draft.id}
        self.db.flush()
        self.assertEqual(c.resolve_scope(self.db,'topic',topic.id)['context_id'],f'draft:{draft.id}')
        draft.topic_id=topic.id
        project=ResearchProject(name='Moved',goal='g');self.db.add(project);self.db.flush()
        topic.project_id=project.id;self.db.flush()
        self.assertEqual(c.resolve_scope(self.db,'draft',draft.id)['project_id'],project.id)

    def test_derived_documents_recheck_sources_even_after_unbinding(self):
        # A plan is sufficient to test source disappearance; no made-up formal evidence is inserted.
        from src.models.tables import ResearchPlan
        plan = ResearchPlan(topic_id=self.topic,revision=1,spec={'name':'Reference'},snapshot={})
        self.db.add(plan);self.db.flush()
        doc = self.doc(sources=[ContextReference(kind='plan',id=plan.id)])
        self.db.delete(plan);self.db.commit()
        with self.assertRaisesRegex(r.ResearchError,'not found'):
            c.get_document(self.db,'topic',self.topic,doc['id'],1)
        self.assertEqual(c.state(self.db,'topic',self.topic)['documents'][0]['status'],'unavailable')

    def test_bound_tool_cannot_read_unattached_reference(self):
        doc = self.doc(); turn = self.message()
        other = self.doc('other')
        with self.assertRaisesRegex(r.ResearchError,'not attached'):
            c.read_context(self.db,ContextRead(reference={'kind':'document','id':other['id'],'revision':1}),turn)
        data = c.read_context(self.db,ContextRead(reference={'kind':'document','id':doc['id'],'revision':1}),turn)
        self.assertEqual(data['content']['lines'],['Original'])
        self.assertEqual(turn.context_manifest['context_reads'][0]['reference']['revision'],1)

    def test_plain_project_turn_has_no_research_context(self):
        from types import SimpleNamespace
        from src.models.tables import CodexConversation
        self.db.add(CodexConversation(id=self.project_id,project_id=self.project_id));self.db.flush()
        turn=SimpleNamespace(conversation_id=self.project_id,context_manifest={})
        self.assertIsNone(c.freeze_turn(self.db,turn))
        self.assertEqual(c.context_for_turn(self.db,turn)['materials'],[])
        self.assertEqual(c.turn_artifacts(self.db,turn),[])

    def test_historical_cross_reference_remains_exact_after_removal(self):
        doc = self.doc()
        other = r.create_topic(self.db, TopicCreate(project_id=self.project_id,research_kind='diagnosis',question='Other'),'other')['id']
        from src.codex import service as chat
        from src.codex.schemas import ConfigurationInput, MessageInput
        config = chat.configure(self.db,other,ConfigurationInput(model='a',effort='low'),'other-config')
        c.set_references(self.db,'topic',other,[{'kind':'document','id':doc['id'],'revision':1}],0)
        chat.enqueue_message(self.db,other,MessageInput(config_id=config['id'],text='Read this'), 'history')
        c.set_references(self.db,'topic',other,[],1);self.db.commit()
        self.assertEqual(c.get_document(self.db,'topic',other,doc['id'],1)['content'],'Original')

    def test_backtest_lineage_seal_hides_derived_documents_and_replayed_writes(self):
        from datetime import date, datetime, UTC
        from src.models.tables import Strategy, StrategyRun, ResearchPlan
        strategy=Strategy(strategy_key='context',name='Exact configuration',strategy_type='ma_crossover',params={'signal':{},'risk':{},'execution':{}},version=1)
        self.db.add(strategy);self.db.flush()
        run=StrategyRun(strategy_id=strategy.id,strategy_version=1,mode='backtest',status='completed',window_start=date(2020,1,1),window_end=date(2020,2,1),config_snapshot=strategy.params)
        self.db.add(run);self.db.flush()
        source=ContextReference(kind='backtest',id=run.id)
        doc=self.doc(sources=[source])
        c.set_references(self.db,'topic',self.topic,[{'kind':'document','id':doc['id'],'revision':1}],1)
        turn=self.message()
        plan=ResearchPlan(topic_id=self.topic,revision=1,approved_at=datetime.now(UTC),spec={'sealed_holdout':{'startDate':'2020-01-15','endDate':'2020-02-15'}},snapshot={})
        self.db.add(plan);self.db.flush()
        self.db.get(ResearchTopic,self.topic).current_plan_id=plan.id
        self.db.commit()
        self.assertEqual(c.turn_visibility(self.db,turn),'sealed_holdout')
        with self.assertRaisesRegex(r.ResearchError,'sealed'):
            c.get_document(self.db,'topic',self.topic,doc['id'],1)
        with self.assertRaisesRegex(r.ResearchError,'sealed'):
            self.doc(sources=[source])
        hidden = c._safe_item(self.db, source.model_dump(mode='json', exclude_none=True), None)
        self.assertEqual(hidden['unavailable_reason'], 'sealed_holdout')
        self.assertEqual((hidden['strategy_type'], hidden['version'], hidden['description']), (None, None, None))

    def test_worker_rechecks_seal_after_thread_setup_before_sending_materials(self):
        import asyncio
        from types import SimpleNamespace
        from pathlib import Path
        from sqlalchemy.orm import Session
        from src.workers.codex_worker import Worker
        from src.codex.mcp_scope import PLATFORM_TOOLS
        doc=self.doc();turn=self.message();calls=[];sealed=False
        async def request(method,params,**kwargs):
            nonlocal sealed
            calls.append(method)
            if method == 'thread/start':
                sealed=True
                return {'thread':{'id':'thread'},'model':'a','reasoningEffort':'low'}
            if method == 'mcpServerStatus/list': return {'data':[{'name':'quant','tools':dict.fromkeys(PLATFORM_TOOLS,{})}]}
            self.fail('A sealed reference must never reach turn/start')
        server=SimpleNamespace(cwd=Path('/tmp/research-context-test'),request=request)
        with patch('src.workers.codex_worker.SessionLocal',lambda:Session(self.engine,expire_on_commit=False)), \
                patch('src.workers.codex_worker.thread_parameters',return_value={}), \
                patch('src.workers.codex_worker.check_thread'), \
                patch('src.research.projects.turn_visibility',side_effect=lambda db,value:'sealed_holdout' if sealed else None):
            asyncio.run(Worker(server).prepare(turn.id))
        self.db.refresh(turn)
        self.assertEqual(turn.status,'failed');self.assertEqual(turn.error_code,'sealed_holdout')
        self.assertNotIn('turn/start',calls)

    def test_bound_platform_reads_become_diagnostic_evidence_but_documents_do_not(self):
        from datetime import date
        from src.models.tables import Strategy, StrategyRun, ResearchPlan, ResearchStep
        from src.mcp.server import invoke
        from sqlalchemy.orm import Session
        topic=self.db.get(ResearchTopic,self.topic);topic.research_kind='diagnosis'
        strategy=Strategy(strategy_key='diagnostic-context',name='Rule set',strategy_type='ma_crossover',params={'signal':{},'risk':{},'execution':{}},version=1)
        self.db.add(strategy);self.db.flush()
        run=StrategyRun(strategy_id=strategy.id,strategy_version=1,mode='backtest',status='completed',window_start=date(2018,1,1),window_end=date(2018,2,1),config_snapshot=strategy.params)
        plan=ResearchPlan(topic_id=self.topic,revision=1,spec={'kind':'strategy_comparison','name':'Comparison'},snapshot={})
        self.db.add_all([run,plan]);self.db.flush()
        step=ResearchStep(topic_id=self.topic,plan_id=plan.id,sequence=1,step_type='comparison',executor_type='comparison',status='completed',output_manifest={'study_result':{'evidence_refs':[]}})
        self.db.add(step);self.db.flush()
        self.assertEqual(c.search_objects(self.db,'study')['items'][0]['title'],topic.title)
        doc=self.doc()
        from tempfile import TemporaryDirectory
        from src.research import context_files
        directory=TemporaryDirectory();self.addCleanup(directory.cleanup)
        storage=patch.dict(os.environ,{'RESEARCH_CONTEXT_FILES_DIR':directory.name});storage.start();self.addCleanup(storage.stop)
        uploaded=context_files.upload(self.db,'external-note.txt',b'User observations','owner','file')
        refs=[{'kind':'strategy','id':str(strategy.id)},{'kind':'backtest','id':str(run.id)},{'kind':'study','id':step.id},{'kind':'document','id':doc['id'],'revision':1},{'kind':'file','id':uploaded['id']}]
        c.set_references(self.db,'topic',self.topic,refs,1,owner_hash='owner');turn=self.message();turn.status='running';self.db.commit()
        env={'QUANT_CODEX_CONVERSATION_ID':self.topic,'QUANT_CODEX_SCOPE_KIND':'topic','QUANT_CODEX_TURN_ID':turn.id,'QUANT_CODEX_GENERATION':'1'}
        with patch.dict(os.environ,env),patch('src.mcp.server.SessionLocal',lambda:Session(self.engine,expire_on_commit=False)):
            for ref in refs:
                result,error=invoke('read_attached_context',{'reference':ref})
                self.assertFalse(error,result)
        self.db.refresh(topic)
        self.assertCountEqual(topic.creation_context['discovered_evidence'],[
            f'quant://strategy/{strategy.id}',f'quant://backtest/{run.id}/summary',f'quant://study/{step.id}/summary'])
        r.validate_evidence(self.db,self.topic,topic.creation_context['discovered_evidence'])

    def test_context_audit_uses_actual_topic_and_unpromoted_draft_has_none(self):
        from src.models.tables import ResearchAudit
        self.doc()
        c.update(self.db,'topic',self.topic,ContextUpdate(revision=1,references=[]),'clear')
        draft=ResearchTaskDraft(project_id=self.project_id,initial_text='Idea',subjects=[])
        self.db.add(draft);self.db.flush()
        c.save_document(self.db,'draft',draft.id,DocumentInput(kind='markdown',title='Intake note',content='Idea'),'draft-doc')
        c.update(self.db,'draft',draft.id,ContextUpdate(revision=1,references=[]),'draft-clear')
        self.db.commit()
        for tool in ('context_update','document_save'):
            owners=list(self.db.scalars(select(ResearchAudit.topic_id).where(ResearchAudit.tool==tool)))
            self.assertCountEqual(owners,[self.topic,None])

    def test_shared_lineage_is_checked_once_per_read_without_cross_request_cache(self):
        from src.models.tables import ResearchPlan
        plan=ResearchPlan(topic_id=self.topic,revision=1,spec={'name':'Source'},snapshot={})
        self.db.add(plan);self.db.flush()
        ancestor=self.doc('ancestor',sources=[{'kind':'plan','id':plan.id}])
        left=self.doc('left',sources=[{'kind':'document','id':ancestor['id'],'revision':1}])
        right=self.doc('right',sources=[{'kind':'document','id':ancestor['id'],'revision':1}])
        descendant=self.doc('descendant',sources=[{'kind':'document','id':item['id'],'revision':1} for item in (left,right)])
        with patch.object(c,'_formal_lineage',wraps=c._formal_lineage) as validate:
            c.get_document(self.db,'topic',self.topic,descendant['id'],1)
            self.assertEqual(validate.call_count,1)
            c.get_document(self.db,'topic',self.topic,descendant['id'],1)
            self.assertEqual(validate.call_count,2)

    def test_forty_large_chinese_summaries_keep_all_identities_under_response_limit(self):
        import json
        items=[{'reference':{'kind':'document','id':str(uuid4()),'revision':number+1},'title':'长研究名称'*30,
            'status':'ready','strategy_type':None,'version':number+1,'description':'中文简介'*60,
            'summary':{'body':'中文证据与说明"\\'*3000}} for number in range(40)]
        for field in ('items','materials'):
            with self.subTest(field=field):
                value=c.bounded_directory({field:items,'revision':9,'scope_kind':'topic','scope_id':self.topic})
                self.assertLess(len(json.dumps(value,ensure_ascii=False).encode()),r.MAX_RESPONSE_BYTES)
                self.assertEqual([item['reference'] for item in value[field]],[item['reference'] for item in items])
                self.assertTrue(all(item['description']=='中文简介'*60 for item in value[field]))
                self.assertTrue(all(item['summary']['read_more'] for item in value[field]))
                self.assertEqual(len(value[field]),40)

    def test_typed_table_rejects_formula_or_nonfinite_numbers(self):
        for value in ['=SUM(A1)',float('nan'),True,10**400]:
            with self.subTest(value=value),self.assertRaises(ValidationError):
                TableContent(columns=[{'key':'n','name':'N','type':'number'}],rows=[{'n':value}])
        with self.assertRaises(ValidationError):ContextReference(kind='document',id=uuid4())
        with self.assertRaises(ValidationError):ContextReference(kind='file',id=uuid4(),pages=[1,1])


# Opt-in isolated PostgreSQL acceptance. Each test owns a temporary schema, never public data.
import os
from unittest import skipUnless


@skipUnless(os.environ.get('RESEARCH_CONTEXT_TEST_DATABASE_URL'), 'Set an isolated PostgreSQL test database URL')
class ResearchContextPostgresTests(ResearchContextTests):
    def setUp(self):
        from sqlalchemy import create_engine, text
        from sqlalchemy.engine import make_url
        from sqlalchemy.orm import Session
        from src.models.tables import Base, CodexRuntime
        from src.codex import service as chat
        from src.codex.schemas import ConfigurationInput
        from backend.tests.research_fixtures import create_project
        from backend.utils.research_context_schema import apply
        url = os.environ['RESEARCH_CONTEXT_TEST_DATABASE_URL']
        if not any(word in (make_url(url).database or '') for word in ('test', 'upgrade')):
            self.fail('PostgreSQL acceptance requires a dedicated test/upgrade database')
        self.schema = 'context_test_' + uuid4().hex
        self.admin = create_engine(url)
        with self.admin.begin() as connection: connection.execute(text(f'CREATE SCHEMA {self.schema}'))
        self.engine = create_engine(url, connect_args={'options': f'-csearch_path={self.schema}'})
        Base.metadata.create_all(self.engine)
        with self.engine.begin() as connection: apply(connection)
        self.db = Session(self.engine, expire_on_commit=False)
        self.db.add(CodexRuntime(id=1, updated_at=chat.now(), snapshot={'models': chat_fixtures.MODELS, 'authenticated': True})); self.db.commit()
        self.project_id = create_project(self.db)
        self.topic = r.create_topic(self.db, TopicCreate(project_id=self.project_id, research_kind='new_strategy', question='Context acceptance'), 'topic')['id']; self.db.commit()
        self.config = chat.configure(self.db, self.topic, ConfigurationInput(model='a', effort='low'), 'config'); self.db.commit()

    def tearDown(self):
        from sqlalchemy import text
        self.db.close(); self.engine.dispose()
        with self.admin.begin() as connection: connection.execute(text(f'DROP SCHEMA {self.schema} CASCADE'))
        self.admin.dispose()

    def test_concurrent_revision_save_only_one_wins(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from sqlalchemy.orm import Session
        doc = self.doc(); barrier = Barrier(2)
        def save(index):
            with Session(self.engine) as db:
                barrier.wait()
                try:
                    value = c.save_document(db, 'topic', self.topic,
                        DocumentUpdate(base_revision=1, title='Concurrent', content=f'Writer {index}'), f'writer-{index}', doc['id'])
                    db.commit(); return value['revision']
                except r.ResearchError as exc:
                    db.rollback(); return exc.code
        with ThreadPoolExecutor(max_workers=2) as pool: values = list(pool.map(save, [1, 2]))
        self.assertCountEqual(values, [2, 'document_conflict'])
        self.db.expire_all()
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ResearchDocumentRevision)), 2)

    def test_sql_guards_immutable_revision_and_upgrade_repeat_preserves_rows(self):
        from sqlalchemy import text
        from sqlalchemy.exc import DBAPIError
        from backend.utils.research_context_schema import apply, ddl
        doc = self.doc()
        with self.assertRaises(DBAPIError):
            self.db.execute(text('UPDATE research_document_revisions SET title=:title WHERE document_id=:id'), {'title':'Forbidden','id':doc['id']})
            self.db.commit()
        self.db.rollback()
        self.assertEqual(c.get_document(self.db,'topic',self.topic,doc['id'],1)['title'],'Findings')
        self.db.rollback()
        with self.engine.begin() as connection:
            before = apply(connection); after = apply(connection)
        self.assertEqual(before['counts'], after['counts'])
        from pathlib import Path
        self.assertEqual(Path('backend/utils/research_context.sql').read_text(), ddl())

    def test_document_failed_link_rolls_back_entire_revision(self):
        doc = self.doc(); turn = self.message()
        with patch.object(c, 'link_artifact', side_effect=r.ResearchError('failure','Injected write failure')):
            with self.assertRaises(r.ResearchError):
                c.save_document(self.db,'topic',self.topic,DocumentUpdate(base_revision=1,title='No partial save',content='changed'),'failure',doc['id'],turn)
        self.db.rollback()
        self.assertEqual(c.get_document(self.db,'topic',self.topic,doc['id'])['current_revision'],1)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ResearchDocumentRevision)),1)
