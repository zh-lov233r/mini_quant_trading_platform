"""Opt-in project concurrency checks in a dedicated restored upgrade-test database."""
import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
from unittest import TestCase, skipUnless
from sqlalchemy import create_engine, select, func, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from src.models.tables import ResearchProjectSummary, CodexRuntime, CodexTurn, ResearchTopic
from src.research import projects as p, service as r
from src.research.project_schemas import ProjectInput, MembershipInput
from src.research.schemas import TopicCreate
from src.codex import service as chat
from src.codex.schemas import ConfigurationInput, MessageInput
from backend.tests.test_codex_research import MODELS

URL=os.environ.get('PROJECT_TEST_DATABASE_URL','')
@skipUnless(URL,'set PROJECT_TEST_DATABASE_URL to a local quant_projects_upgrade_* database')
class ProjectPostgresTests(TestCase):
    @classmethod
    def setUpClass(cls):
        url=make_url(URL)
        if url.host not in {'localhost','127.0.0.1'} or not url.database.startswith('quant_projects_upgrade_'):
            raise RuntimeError('Only an isolated project upgrade-test database is allowed')
        cls.engine=create_engine(URL)
    @classmethod
    def tearDownClass(cls):cls.engine.dispose()
    def setUp(self):
        self.key=uuid4().hex
        with Session(self.engine,expire_on_commit=False) as db:
            self.project=p.create(db,ProjectInput(name='Concurrency '+self.key,goal='Fixture'),self.key)['id']
            self.other=p.create(db,ProjectInput(name='Target '+self.key,goal='Fixture'),'other'+self.key)['id']
            self.topic=r.create_topic(db,TopicCreate(project_id=self.project, research_kind='new_strategy',question='Fixture '+self.key),'topic'+self.key)['id'];db.commit()
    def parallel(self,fn):
        def run(i):
            with Session(self.engine,expire_on_commit=False) as db:
                try: result=fn(db,i);db.commit();return result
                except r.ResearchError as e:db.rollback();return e.code
        with ThreadPoolExecutor(max_workers=4) as pool:return list(pool.map(run,range(4)))
    def test_membership_compare_and_set_is_atomic(self):
        results=self.parallel(lambda db,i:p.assign(db,self.topic,MembershipInput(project_id=self.other,previous_project_id=self.project),self.key+str(i)))
        self.assertEqual(sum(isinstance(item,dict) for item in results),1)
        self.assertEqual(results.count('membership_changed'),3)
    def test_message_idempotency_and_scope_edit_conflict(self):
        with Session(self.engine) as db:
            db.merge(CodexRuntime(id=1,updated_at=chat.now(),snapshot={'models':MODELS}));db.commit()
            config=chat.configure(db,self.project,ConfigurationInput(model='a',effort='low'),self.key,'project');db.commit()
        results=self.parallel(lambda db,i:chat.enqueue_message(db,self.project,MessageInput(text='Fixture',config_id=config['id']),self.key))
        self.assertEqual(len({item['id'] for item in results}),1)
        with Session(self.engine) as db:
            with self.assertRaisesRegex(r.ResearchError,'pending'):
                p.assign(db,self.topic,MembershipInput(project_id=self.other,previous_project_id=self.project),'busy'+self.key)
            db.rollback()
            # This test's single queued message is never dispatched to a real model.
            item=db.get(CodexTurn,results[0]['id']);item.status='cancelled';db.commit()

    def test_summary_versions_are_immutable_in_postgres(self):
        from sqlalchemy.exc import DBAPIError
        from src.research.project_schemas import SummaryInput
        from src.codex.scope import actor
        with Session(self.engine,expire_on_commit=False) as db:
            db.merge(CodexRuntime(id=1,updated_at=chat.now(),snapshot={'models':MODELS}));db.commit()
            config=chat.configure(db,self.project,ConfigurationInput(model='a',effort='low'),self.key,'project');db.commit()
            result=chat.enqueue_message(db,self.project,MessageInput(text='Summarize',config_id=config['id']),self.key);db.commit()
            turn=db.get(CodexTurn,result['id']);turn.status='running';db.commit()
            token=actor.set({'conversation_id':self.project,'project_id':self.project,'turn_id':turn.id,'generation':turn.generation})
            try:
                saved=p.save_summary(db,self.project,SummaryInput(coverage_note='No empirical evidence'),self.key);db.commit()
            finally:actor.reset(token)
            chat.finish(db,turn.id,'completed');db.commit()
            with self.assertRaises(DBAPIError):
                db.execute(text('UPDATE research_project_summaries SET content=content WHERE id=:id'),{'id':saved['id']})
            db.rollback()
            self.assertEqual(db.get(ResearchProjectSummary,saved['id']).revision,1)
