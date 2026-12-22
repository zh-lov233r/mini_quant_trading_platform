from backend.tests.research_fixtures import create_project
import asyncio
from datetime import UTC, datetime
import os
import tempfile
from types import SimpleNamespace
from unittest import TestCase, IsolatedAsyncioTestCase
from unittest.mock import patch
from uuid import uuid4
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
from fastapi import FastAPI, Depends
from fastapi.testclient import TestClient
from src.models.tables import Base, CodexRuntime, CodexTurn, CodexConversation, CodexConfiguration, AITask, ResearchTopic
from src.research import service as r
from src.research.schemas import TopicCreate
from src.codex import service as s
from src.codex.schemas import ConfigurationInput, MessageInput, ControlInput
from src.codex.scope import actor, check_operation
from src.codex.mcp_scope import guard, PLATFORM_TOOLS, PROJECT_TOOLS
from src.codex.security import require_browser, open_session
from src.codex.app_server import AppServer, safe_environment, profile_config
from src.workers.codex_worker import check_thread, thread_parameters

MODELS=[{'id':'a','model':'a','displayName':'A','isDefault':True,'defaultReasoningEffort':'low','supportedReasoningEfforts':[{'reasoningEffort':'low','description':'Low'},{'reasoningEffort':'high','description':'High'}]}, {'id':'b','model':'b','displayName':'B','isDefault':False,'defaultReasoningEffort':'medium','supportedReasoningEfforts':[{'reasoningEffort':'medium','description':'Medium'}]}]


class ChatTests(TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://');Base.metadata.create_all(self.engine)
        self.db=Session(self.engine,expire_on_commit=False)
        self.db.add(CodexRuntime(id=1,updated_at=s.now(),snapshot={'models':MODELS,'authenticated':True}));self.db.commit()
        self.project_id = create_project(self.db)
        self.topic=r.create_topic(self.db,TopicCreate(project_id=self.project_id, research_kind='new_strategy',question='Test research'),'topic')['id'];self.db.commit()
        self.config=s.configure(self.db,self.topic,ConfigurationInput(model='a',effort='low'),'config');self.db.commit()
    def tearDown(self):self.db.close();self.engine.dispose()
    def message(self,text='Hello',key='message'):
        result=s.enqueue_message(self.db,self.topic,MessageInput(text=text,config_id=self.config['id']),key);self.db.commit();return self.db.get(CodexTurn,result['id'])
    def test_runtime_staleness_reports_time_without_changing_queued_identity(self):
        from datetime import timedelta
        from src.codex.schemas import RuntimeOut, ChatState
        turn = self.message()
        heartbeat = self.db.get(CodexRuntime, 1)
        heartbeat.updated_at = s.now() - timedelta(seconds=31); self.db.commit()
        status = RuntimeOut.model_validate(s.runtime(self.db))
        self.assertEqual(status.worker_state, 'offline'); self.assertFalse(status.available)
        self.assertIsNotNone(status.heartbeat_at)
        state = ChatState.model_validate(s.state(self.db, self.topic))
        self.assertEqual(state.current_turn.id, turn.id); self.assertEqual(turn.status, 'queued')
        heartbeat.updated_at = s.now(); heartbeat.snapshot = {**heartbeat.snapshot, 'app_server_running': False}; self.db.commit()
        self.assertEqual(s.runtime(self.db)['worker_state'], 'online')
    def test_model_and_effort_boundary(self):
        for model,effort in [('missing','low'),('a','medium')]:
            with self.assertRaises(r.ResearchError):s.validate_model(self.db,model,effort)
        self.assertEqual(s.validate_model(self.db,'b','medium')['model'],'b')
    def test_message_freezes_configuration_and_retries_are_idempotent(self):
        first=self.message();self.assertEqual(first.id,self.message().id)
        with self.assertRaises(r.ResearchError):self.message('different')
        updated=s.configure(self.db,self.topic,ConfigurationInput(model='b',effort='medium'),'config2');self.db.commit()
        self.assertNotEqual(first.config_id,updated['id'])
        self.assertEqual(self.db.get(CodexConfiguration,first.config_id).model,'a')
    def test_stale_browser_configuration_rejected(self):
        s.configure(self.db,self.topic,ConfigurationInput(model='a',effort='high'),'config2');self.db.commit()
        with self.assertRaisesRegex(r.ResearchError,'latest'):self.message()
    def test_claim_once_and_no_blind_recovery(self):
        first=self.message();self.assertEqual(s.claim(self.db).id,first.id);self.db.commit()
        self.message('second','second');self.assertIsNone(s.claim(self.db))
        s.finish(self.db,first.id,'uncertain','dispatch_unconfirmed');self.db.commit()
        self.assertIsNone(s.claim(self.db))
        with self.assertRaisesRegex(r.ResearchError,'Resolve'):
            s.control(self.db,self.topic,ControlInput(action='resume',config_id=self.config['id']),'resume')
    def test_busy_scope_defers_queue_and_claim_without_changing_turn(self):
        turn = self.message()
        with patch('src.research.projects.scope_lock', return_value=False) as scope:
            s.queue_analyses(self.db)
            self.assertIsNone(s.claim(self.db))
            self.assertEqual(scope.call_count, 2)
            self.assertTrue(all(call.kwargs == {'wait': False} for call in scope.call_args_list))
        self.db.commit()
        self.assertEqual(turn.status, 'queued'); self.assertIsNone(turn.started_at)
        self.assertEqual(s.claim(self.db).id, turn.id)
    def test_model_removed_after_queue_blocks_without_substitution(self):
        turn=self.message();runtime=self.db.get(CodexRuntime,1);runtime.snapshot={'models':[MODELS[1]]};self.db.commit()
        self.assertIsNone(s.claim(self.db));self.assertEqual(turn.status,'failed');self.assertEqual(turn.error_code,'model_unavailable')
    def test_ownership_invalidates_queued_and_old_results(self):
        turn=self.message();s.control(self.db,self.topic,ControlInput(action='external'),'switch');self.db.commit()
        self.assertEqual(turn.status,'cancelled')
        self.assertEqual(self.db.get(CodexConversation,self.topic).generation,2)
        task=self.db.scalar(select(AITask).where(AITask.topic_id==self.topic));self.assertEqual(task.executor_type,'external_codex')
    def test_external_client_cannot_save_platform_plan(self):
        with self.assertRaisesRegex(r.ResearchError,'platform'):
            check_operation(self.db,'save_plan:'+self.topic)
    def test_scoped_client_rejects_other_topic_and_manual_analysis(self):
        turn=self.message();s.claim(self.db);turn.status='running';self.db.commit()
        env={'QUANT_CODEX_CONVERSATION_ID':self.topic,'QUANT_CODEX_SCOPE_KIND':'topic','QUANT_CODEX_TURN_ID':turn.id,'QUANT_CODEX_GENERATION':'1'}
        token=actor.set(None)
        try:
            with patch.dict(os.environ,env):
                guard(self.db,'get_research_context',{'topic_id':self.topic})
                with self.assertRaises(r.ResearchError):guard(self.db,'get_research_context',{'topic_id':str(uuid4())})
                task=self.db.scalar(select(AITask).where(AITask.topic_id==self.topic))
                with self.assertRaises(r.ResearchError):guard(self.db,'submit_ai_task_result',{'task_id':task.id})
                with self.assertRaises(r.ResearchError):guard(self.db,'submit_backtest',{})
                turn.interrupt_requested=True
                with self.assertRaises(r.ResearchError):guard(self.db,'get_research_context',{'topic_id':self.topic})
        finally:actor.reset(token)
    def test_configuration_change_pauses_and_budget_change_requires_new_approval(self):
        conversation=self.db.get(CodexConversation,self.topic);conversation.approved_config_id=self.config['id'];conversation.paused=False;self.db.commit()
        updated=s.configure(self.db,self.topic,ConfigurationInput(model='a',effort='high',max_auto_turns=10),'config2');self.db.commit()
        self.assertTrue(conversation.paused)
        with self.assertRaisesRegex(r.ResearchError,'budget'):
            s.control(self.db,self.topic,ControlInput(action='resume',config_id=updated['id']),'resume')
    def test_history_has_stable_bounded_pages(self):
        self.message('first','1');self.message('second','2');page=s.history(self.db,self.topic,1,0)
        self.assertEqual(page['total'],2);self.assertEqual(page['items'][0]['user_text'],'second')
    def test_conversation_status_prefers_active_then_queued_then_latest_result(self):
        self.assertIsNone(s.state(self.db,self.topic)['current_turn'])
        first=self.message('first','1');first.status='running';self.db.commit()
        second=self.message('second','2')
        self.assertEqual(s.state(self.db,self.topic)['current_turn']['id'],first.id)
        # Paginated history can show another turn; the conversation status stays current.
        self.assertEqual(s.history(self.db,self.topic,1,0)['items'][0]['id'],second.id)
        first.status='completed';self.db.commit()
        self.assertEqual(s.state(self.db,self.topic)['current_turn']['status'],'queued')
        second.status='failed';second.error_code='codex_turn_failed';self.db.commit()
        self.assertEqual(s.state(self.db,self.topic)['current_turn'],
            {'id':second.id,'status':'failed','error_code':'codex_turn_failed','created_at':second.created_at.replace(tzinfo=UTC).isoformat()})
    def test_cancelled_topic_cannot_dispatch(self):
        turn=self.message();self.db.get(ResearchTopic,self.topic).status='cancelled';self.db.commit()
        self.assertIsNone(s.claim(self.db));self.assertEqual(turn.status,'cancelled')


class BrowserSecurityTests(TestCase):
    def test_thread_preapproves_only_its_scoped_mcp_allowlist(self):
        server = SimpleNamespace(cwd='/tmp/quant-test')
        turn = SimpleNamespace(conversation_id='conversation', id='turn', generation=1, context_manifest={'project': {'id': 'assigned'}})
        config = SimpleNamespace(model='a', effort='low')
        for kind, allowed in [('topic', PLATFORM_TOOLS), ('project', PROJECT_TOOLS)]:
            with self.subTest(kind=kind):
                with patch.dict(os.environ, {'QUANT_ENGINEERING_ROOT': '/tmp/quant-custom-engineering'}):
                    params = thread_parameters(server, turn, config, kind)
                quant = params['config']['mcp_servers']['quant']
                if kind == 'project':
                    self.assertIn('Bound project: assigned.', params['developerInstructions'])
                    self.assertEqual(quant['env']['QUANT_CODEX_CONVERSATION_ID'], 'conversation')
                self.assertEqual(quant['env']['QUANT_ENGINEERING_ROOT'], os.path.realpath('/tmp/quant-custom-engineering'))
                self.assertEqual(quant['enabled_tools'], sorted(allowed))
                self.assertEqual(quant['tools'], {name: {'approval_mode': 'approve'} for name in allowed})
                self.assertFalse(params['config']['features']['shell_tool'])
                self.assertEqual(params['approvalPolicy'], 'never')
                self.assertIn('at most one key clarification question directly in the chat message body', params['developerInstructions'])
                self.assertIn('Never invoke request_user_input or request_user_input_async', params['developerInstructions'])

    def test_origin_cookie_csrf_and_local_peer(self):
        app=FastAPI();app.post('/api/research/browser-session')(open_session)
        @app.post('/api/research/approve',dependencies=[Depends(require_browser)])
        def approve():return {'approved':True}
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'QUANT_CODEX_HOME':folder+'/codex'}):
            client=TestClient(app)
            self.assertEqual(client.post('/api/research/browser-session').status_code,403)
            headers={'Origin':'http://localhost:3000'}
            token=client.post('/api/research/browser-session',headers=headers).json()['csrf_token']
            self.assertEqual(client.post('/api/research/approve',headers=headers).status_code,403)
            headers['X-Research-CSRF']=token
            self.assertEqual(client.post('/api/research/approve',headers=headers).status_code,200)
            headers['Origin']='https://malicious.invalid'
            self.assertEqual(client.post('/api/research/approve',headers=headers).status_code,403)
    def test_environment_and_profile_exclude_external_credentials_and_execution(self):
        with patch.dict(os.environ,{'OPENAI_API_KEY':'secret','TUSHARE_TOKEN':'secret','ALPACA_API_KEY':'secret'}):
            env=safe_environment('/tmp/quant-test')
            self.assertNotIn('OPENAI_API_KEY',env);self.assertNotIn('TUSHARE_TOKEN',env);self.assertNotIn('ALPACA_API_KEY',env)
        profile=profile_config();self.assertEqual(profile['forced_login_method'],'chatgpt');self.assertFalse(profile['features']['shell_tool']);self.assertFalse(profile['features']['code_mode']['enabled'])


class ProtocolTests(IsolatedAsyncioTestCase):
    async def test_model_pagination(self):
        server=AppServer('/tmp/not-started');calls=[]
        async def request(method,params):
            calls.append(params)
            return {'data':[MODELS[0]],'nextCursor':'next'} if len(calls)==1 else {'data':[MODELS[1]],'nextCursor':None}
        server.request=request
        self.assertEqual(len(await server.models()),2);self.assertEqual(calls[1]['cursor'],'next')
    async def test_unknown_server_requests_are_denied(self):
        server=AppServer('/tmp/not-started');reader=asyncio.StreamReader();reader.feed_data(b'{"id":8,"method":"item/commandExecution/requestApproval","params":{}}\n');reader.feed_eof()
        server.process=SimpleNamespace(stdout=reader);sent=[]
        async def send(value):sent.append(value)
        server.send=send;await server._read()
        self.assertEqual(sent[0]['error']['code'],-32601)

class TimeAndQuotaTests(TestCase):
    def test_heartbeat_respects_non_utc_database_timezone(self):
        from datetime import timedelta, timezone
        row=SimpleNamespace(updated_at=datetime.now(timezone(timedelta(hours=-7))),snapshot={})
        db=SimpleNamespace(get=lambda *args:row)
        self.assertTrue(s.runtime(db)['available'])
    def test_allowance_blocks_only_until_the_reported_reset(self):
        from src.workers.codex_worker import allowance_blocked
        limit={'usedPercent':100,'resetsAt':s.now().timestamp()+60}
        self.assertTrue(allowance_blocked({'rate_limits':{'rateLimits':{'primary':limit}}}))
        limit['resetsAt']=s.now().timestamp()-1
        self.assertFalse(allowance_blocked({'rate_limits':{'rateLimits':{'primary':limit}}}))

class AutomaticAnalysisTests(TestCase):
    from backend.tests.test_research_controller import ResearchControllerTests as Helper
    setUp=Helper.setUp
    tearDown=Helper.tearDown
    save=Helper.save
    start=Helper.start
    finish_round=Helper.finish_round
    def prepare_automatic(self,limit=4):
        from src.codex.schemas import ConfigurationInput
        step=self.start();task=self.finish_round(step)
        self.db.add(CodexRuntime(id=1,updated_at=s.now(),snapshot={'models':MODELS}));self.db.commit()
        config=s.configure(self.db,self.topic['id'],ConfigurationInput(model='a',effort='low',max_auto_turns=limit),'platform');self.db.commit()
        conversation=self.db.get(CodexConversation,self.topic['id']);conversation.approved_plan_id=step.plan_id;conversation.approved_config_id=config['id'];conversation.paused=False;self.db.commit()
        return task,conversation
    def test_automatic_task_is_durable_and_single_attempt(self):
        task,conversation=self.prepare_automatic()
        s.queue_analyses(self.db);self.db.commit();s.queue_analyses(self.db);self.db.commit()
        turns=list(self.db.scalars(select(CodexTurn).where(CodexTurn.ai_task_id==task.id)))
        self.assertEqual(len(turns),1);self.assertEqual(turns[0].task_version,task.version)
        turn=s.claim(self.db);self.db.commit();s.finish(self.db,turn.id,'failed','codex_unavailable');self.db.commit()
        conversation.paused=False;self.db.commit();s.queue_analyses(self.db);self.db.commit()
        self.assertEqual(self.db.scalar(select(func.count()).select_from(CodexTurn)),1)
    def test_idle_worker_detects_approved_analysis_without_browser(self):
        from src.workers.codex_worker import Worker
        task,_=self.prepare_automatic()
        worker=Worker(SimpleNamespace());worker.snapshot={'authenticated':True}
        with patch('src.workers.codex_worker.SessionLocal',lambda:Session(self.engine)):
            self.assertTrue(worker.pending_work())
        self.assertIsNotNone(self.db.scalar(select(CodexTurn.id).where(CodexTurn.ai_task_id==task.id)))
    def test_budget_exhaustion_prevents_another_ai_task(self):
        task,conversation=self.prepare_automatic(limit=1)
        s.queue_analyses(self.db);self.db.commit();turn=s.claim(self.db);self.db.commit();s.finish(self.db,turn.id,'completed');task.version+=1;self.db.commit()
        s.queue_analyses(self.db);self.db.commit()
        self.assertTrue(conversation.paused);self.assertEqual(conversation.block_reason,'ai_budget_exhausted')
        self.assertEqual(self.db.scalar(select(func.count()).select_from(CodexTurn)),1)
    def test_only_assigned_active_turn_can_submit_once(self):
        from src.research.schemas import AIResult
        task,conversation=self.prepare_automatic();s.queue_analyses(self.db);self.db.commit();turn=s.claim(self.db);turn.status='running';self.db.commit()
        token=actor.set({'topic_id':self.topic['id'],'turn_id':turn.id,'generation':conversation.generation})
        try:
            result=AIResult(version=task.version,outcome='continue',analysis='Try the allowed candidate',candidates=[{'overrides':{'signal.zscore_entry':1.5}}])
            r.submit_result(self.db,task.id,result,'one');self.db.commit()
            with self.assertRaises(r.ResearchError):r.submit_result(self.db,task.id,result,'different-key')
        finally:actor.reset(token)

class RecoveryTests(IsolatedAsyncioTestCase):
    async def test_completed_turn_is_reconciled_without_another_model_call(self):
        from src.workers.codex_worker import Worker
        engine=create_engine('sqlite://');Base.metadata.create_all(engine)
        with Session(engine) as db:
            topic=r.create_topic(db,TopicCreate(project_id=create_project(db), research_kind='new_strategy',question='Recover'),'recover')['id'];db.commit()
            db.add(CodexConversation(id=topic,topic_id=topic,thread_id='thread-1',config_id='config'))
            db.add(CodexConfiguration(id='config',conversation_id=topic,revision=1,model='a',effort='low',max_auto_turns=3))
            turn=CodexTurn(conversation_id=topic,config_id='config',generation=1,user_text='Question',status='running',remote_turn_id='remote-1')
            db.add(turn);db.commit();identity=turn.id
        calls=[]
        async def request(method,params):
            calls.append(method)
            return {'thread':{'turns':[{'id':'remote-1','status':'completed','items':[{'type':'agentMessage','text':'Saved answer'}]}]}}
        worker=Worker(SimpleNamespace(request=request))
        with patch('src.workers.codex_worker.SessionLocal',lambda:Session(engine)):
            await worker.recover()
        with Session(engine) as db:
            turn=db.get(CodexTurn,identity);self.assertEqual(turn.status,'completed');self.assertEqual(turn.assistant_text,'Saved answer')
        self.assertEqual(calls,['thread/read']);engine.dispose()
    async def test_unconfirmed_dispatch_is_never_replayed(self):
        from src.workers.codex_worker import Worker
        engine=create_engine('sqlite://');Base.metadata.create_all(engine)
        with Session(engine) as db:
            topic=r.create_topic(db,TopicCreate(project_id=create_project(db), research_kind='new_strategy',question='Unknown'),'unknown')['id'];db.commit()
            db.add(CodexConversation(id=topic,topic_id=topic,config_id='config'))
            db.add(CodexConfiguration(id='config',conversation_id=topic,revision=1,model='a',effort='low',max_auto_turns=3))
            turn=CodexTurn(conversation_id=topic,config_id='config',generation=1,user_text='Question',status='dispatching')
            db.add(turn);db.commit();identity=turn.id
        with patch('src.workers.codex_worker.SessionLocal',lambda:Session(engine)):
            await Worker(SimpleNamespace()).recover()
        with Session(engine) as db:
            self.assertEqual(db.get(CodexTurn,identity).status,'uncertain');self.assertTrue(db.get(CodexConversation,topic).paused)
        engine.dispose()

    async def test_explicit_stop_releases_unknown_turn_without_resubmission(self):
        from unittest.mock import AsyncMock
        from src.workers.codex_worker import Worker
        engine=create_engine('sqlite://');Base.metadata.create_all(engine)
        with Session(engine) as db:
            topic=r.create_topic(db,TopicCreate(project_id=create_project(db), research_kind='new_strategy',question='Stop unknown'),'stop-unknown')['id'];db.commit()
            db.add(CodexConversation(id=topic,topic_id=topic,config_id='config'))
            db.add(CodexConfiguration(id='config',conversation_id=topic,revision=1,model='a',effort='low',max_auto_turns=3))
            turn=CodexTurn(conversation_id=topic,config_id='config',generation=1,user_text='Question',status='uncertain',interrupt_requested=True)
            queued=CodexTurn(conversation_id=topic,config_id='config',generation=1,user_text='Next',status='queued')
            db.add_all([turn,queued]);db.commit();identity=turn.id;next_id=queued.id
        server=SimpleNamespace(close=AsyncMock(),start=AsyncMock(),events=asyncio.Queue())
        worker=Worker(server);worker.refresh=AsyncMock()
        with patch('src.workers.codex_worker.SessionLocal',lambda:Session(engine)):
            await worker.resolve_stopped_unknown()
        server.close.assert_awaited_once();server.start.assert_awaited_once()
        with Session(engine) as db:
            self.assertEqual(db.get(CodexTurn,identity).status,'interrupted')
            self.assertEqual(db.get(CodexTurn,next_id).generation,2)
            self.assertEqual(db.scalar(select(func.count()).select_from(CodexTurn)),2)
        engine.dispose()
