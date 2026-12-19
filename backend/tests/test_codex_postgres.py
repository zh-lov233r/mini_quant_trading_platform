from backend.tests.research_fixtures import create_project
"""Opt-in concurrency contracts restricted to the isolated local research test DB."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import os
import unittest
from sqlalchemy import create_engine, select, func, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from src.models.tables import CodexRuntime, CodexTurn, CodexConversation, ResearchTopic
from src.research import service as research
from src.research.schemas import TopicCreate
from src.codex import service
from src.codex.schemas import ConfigurationInput, MessageInput
from backend.tests.test_codex_research import MODELS

URL=os.environ.get('RESEARCH_TEST_DATABASE_URL','')
@unittest.skipUnless(URL,'set RESEARCH_TEST_DATABASE_URL for isolated Codex concurrency tests')
class CodexPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        url=make_url(URL)
        if url.host not in {'localhost','127.0.0.1'} or (url.database!='quant_ai_research_test' and not url.database.startswith(('quant_projects_upgrade_', 'quant_ai_research_upgrade_'))):raise RuntimeError('Only dedicated local research test databases are allowed')
        cls.engine=create_engine(URL)
    @classmethod
    def tearDownClass(cls):cls.engine.dispose()
    def setUp(self):
        self.key=uuid4().hex
        with Session(self.engine) as db:
            db.merge(CodexRuntime(id=1,updated_at=service.now(),snapshot={'models':MODELS}))
            self.project_id = create_project(db)
            self.topic=research.create_topic(db,TopicCreate(project_id=self.project_id, research_kind='new_strategy',question='Codex concurrency '+self.key),self.key)['id'];db.commit()
            self.config=service.configure(db,self.topic,ConfigurationInput(model='a',effort='low'),self.key);db.commit()
    def parallel(self,fn):
        def run(i):
            with Session(self.engine,expire_on_commit=False) as db:
                try:result=fn(db,i);db.commit();return result
                except research.ResearchError as exc:db.rollback();return exc.code
        with ThreadPoolExecutor(max_workers=4) as pool:return list(pool.map(run,range(4)))
    def test_concurrent_message_idempotency(self):
        result=self.parallel(lambda db,i:service.enqueue_message(db,self.topic,MessageInput(text='One model call',config_id=self.config['id']),self.key))
        self.assertEqual(len({item['id'] for item in result}),1)
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(CodexTurn).where(CodexTurn.conversation_id==self.topic)),1)
            # The claim tests exercise the shared worker queue. Retire this fixture's pending turn.
            service.finish(db, result[0]["id"], "cancelled")
            db.commit()
    def test_concurrent_configuration_revisions(self):
        result=self.parallel(lambda db,i:service.configure(db,self.topic,ConfigurationInput(model='a',effort='high'),self.key+str(i)))
        self.assertEqual(sorted(item['revision'] for item in result),[2,3,4,5])
    def test_polling_skips_real_scope_contention_and_heartbeat_remains_writable(self):
        from src.research.projects import scope_lock
        with Session(self.engine) as holder, Session(self.engine) as polling:
            scope_lock(holder)
            polling.execute(text("SET LOCAL lock_timeout = '250ms'"))
            service.queue_analyses(polling)
            self.assertIsNone(service.claim(polling))
            polling.merge(CodexRuntime(id=1, updated_at=service.now(), snapshot={'models':MODELS}))
            polling.commit()
            self.assertTrue(service.runtime(polling)['available'])
            holder.rollback()
            self.assertTrue(scope_lock(polling, wait=False))
    def test_polling_skips_controller_topic_and_conversation_row_locks(self):
        with Session(self.engine) as db:
            queued = service.enqueue_message(db, self.topic,
                MessageInput(text='Wait for controller', config_id=self.config['id']), self.key)
            db.get(CodexConversation, self.topic).paused = False
            db.commit()
        for model in (ResearchTopic, CodexConversation):
            with self.subTest(locked=model.__tablename__), Session(self.engine) as holder, Session(self.engine) as polling:
                holder.scalar(select(model).where(model.id == self.topic).with_for_update())
                polling.execute(text("SET LOCAL lock_timeout = '250ms'"))
                service.queue_analyses(polling)
                self.assertIsNone(service.claim(polling))
                polling.merge(CodexRuntime(id=1, updated_at=service.now(), snapshot={'models':MODELS}))
                polling.commit()
                self.assertTrue(service.runtime(polling)['available'])
                self.assertEqual(polling.get(CodexTurn, queued['id']).status, 'queued')
        with Session(self.engine) as db:
            turn = service.claim(db)
            self.assertEqual(turn.id, queued['id'])
            service.finish(db, turn.id, 'cancelled'); db.commit()
