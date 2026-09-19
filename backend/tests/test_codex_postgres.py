"""Opt-in concurrency contracts restricted to the isolated local research test DB."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import os
import unittest
from sqlalchemy import create_engine, select, func
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from src.models.tables import CodexRuntime, CodexTurn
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
        if url.host not in {'localhost','127.0.0.1'} or (url.database!='quant_ai_research_test' and not url.database.startswith('quant_projects_upgrade_')):raise RuntimeError('Only dedicated local research test databases are allowed')
        cls.engine=create_engine(URL)
    @classmethod
    def tearDownClass(cls):cls.engine.dispose()
    def setUp(self):
        self.key=uuid4().hex
        with Session(self.engine) as db:
            db.merge(CodexRuntime(id=1,updated_at=service.now(),snapshot={'models':MODELS}))
            self.topic=research.create_topic(db,TopicCreate(question='Codex concurrency '+self.key),self.key)['id'];db.commit()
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
        with Session(self.engine) as db:self.assertEqual(db.scalar(select(func.count()).select_from(CodexTurn).where(CodexTurn.conversation_id==self.topic)),1)
    def test_concurrent_configuration_revisions(self):
        result=self.parallel(lambda db,i:service.configure(db,self.topic,ConfigurationInput(model='a',effort='high'),self.key+str(i)))
        self.assertEqual(sorted(item['revision'] for item in result),[2,3,4,5])
