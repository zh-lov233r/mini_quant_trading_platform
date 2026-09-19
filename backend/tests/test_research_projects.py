import os
from datetime import date
from uuid import uuid4
from unittest import TestCase
from unittest.mock import patch
from sqlalchemy import select, func
from src.models.tables import (ResearchProject, ResearchProjectSummary, ResearchTopic, ResearchPlan, ResearchConclusion,
    CodexConversation, CodexTurn, AITask, ResearchStep, ResearchExperiment)
from src.research import projects as p, service as r, workspace
from src.research.project_schemas import ProjectInput, ProjectUpdate, MembershipInput, SummaryInput, Finding
from src.research.schemas import TopicCreate
from src.codex import service as chat
from src.codex.schemas import ConfigurationInput, MessageInput, ControlInput
from src.codex.scope import actor
from src.codex.mcp_scope import guard
from backend.tests import test_codex_research as fixtures


class ProjectTests(TestCase):
    setUp = fixtures.ChatTests.setUp
    tearDown = fixtures.ChatTests.tearDown

    def project(self, name='Project'):
        item = p.create(self.db, ProjectInput(name=name, goal='Understand evidence'), name)
        self.db.commit(); return item['id']

    def assign(self, project_id, topic_id=None, previous=None):
        item = p.assign(self.db, topic_id or self.topic, MembershipInput(project_id=project_id, previous_project_id=previous), str(uuid4()))
        self.db.commit(); return item

    def turn(self, project_id):
        config = chat.configure(self.db, project_id, ConfigurationInput(model='a', effort='low'), 'config-'+project_id, 'project')
        self.db.commit()
        result = chat.enqueue_message(self.db, project_id, MessageInput(text='Summarize this project', config_id=config['id']), str(uuid4()))
        self.db.commit(); turn = chat.claim(self.db); turn.status='running'; self.db.commit()
        self.assertEqual(turn.id, result['id'])
        return turn

    def identity(self, project_id, turn):
        return {'project_id': project_id, 'conversation_id': project_id, 'turn_id': turn.id, 'generation': turn.generation}

    def conclusion(self):
        task = self.db.scalar(select(AITask).where(AITask.topic_id == self.topic))
        c = ResearchConclusion(topic_id=self.topic, task_id=task.id, text='Saved evidence', evidence_refs=[])
        self.db.add(c); self.db.commit()
        return f'quant://research/{self.topic}/conclusion'

    def test_membership_filter_and_idempotent_project_creation(self):
        project = self.project(); self.assertEqual(project, self.project())
        self.assertEqual(workspace.list_workspace_topics(self.db, unassigned=True)['total'], 1)
        self.assign(project)
        self.assertEqual(workspace.list_workspace_topics(self.db, project_id=project)['total'], 1)
        self.assertEqual(workspace.list_workspace_topics(self.db, unassigned=True)['total'], 0)
        self.assertEqual(p.detail(self.db, project)['project']['topic_count'], 1)
        self.assertEqual(self.db.get(CodexConversation, self.topic).generation, 2)
        self.assign(None, previous=project)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(CodexTurn)), 0)

    def test_stale_membership_and_busy_scope_rejected(self):
        project = self.project(); self.assign(project)
        with self.assertRaisesRegex(r.ResearchError, 'Reload'):
            p.assign(self.db, self.topic, MembershipInput(project_id=None, previous_project_id=None), 'stale')
        self.db.rollback()
        turn = self.turn(project)
        with self.assertRaisesRegex(r.ResearchError, 'pending'):
            p.assign(self.db, self.topic, MembershipInput(project_id=None, previous_project_id=project), 'busy')
        self.assertEqual(turn.status, 'running')

    def test_archive_preserves_topics_and_blocks_new_work(self):
        project=self.project();self.assign(project)
        old=self.db.get(ResearchProject,project)
        request=ProjectUpdate(name=old.name,goal=old.goal,revision=old.revision,archived=True)
        p.update(self.db,project,request,'archive');self.db.commit()
        self.assertEqual(self.db.get(ResearchTopic,self.topic).status,'waiting_ai')
        with self.assertRaisesRegex(r.ResearchError,'Restore'):
            r.create_topic(self.db,TopicCreate(question='New',project_id=project),'new')
        with self.assertRaisesRegex(r.ResearchError,'Restore'):
            chat.configure(self.db,project,ConfigurationInput(model='a',effort='low'),'config','project')
        self.db.rollback()
        request.revision=2;request.archived=False
        p.update(self.db,project,request,'restore');self.db.commit()
        self.assertIsNone(self.db.get(ResearchProject,project).archived_at)

    def test_project_tools_cannot_modify_topics_or_other_projects(self):
        project=self.project();other=self.project('Other');turn=self.turn(project)
        env={'QUANT_CODEX_CONVERSATION_ID':project,'QUANT_CODEX_SCOPE_KIND':'project','QUANT_CODEX_TURN_ID':turn.id,'QUANT_CODEX_GENERATION':str(turn.generation)}
        token=actor.set(None)
        try:
            with patch.dict(os.environ,env):
                guard(self.db,'get_project_context',{'project_id':project})
                for name,args in [('get_project_context',{'project_id':other}),('save_research_plan',{'topic_id':self.topic}),('submit_backtest',{}),('cancel_research',{})]:
                    with self.assertRaises(r.ResearchError):guard(self.db,name,args)
                with self.assertRaises(r.ResearchError):guard(self.db,'read_resource',{'uri':f'quant://research/{self.topic}'},True)
                with self.assertRaises(r.ResearchError):p.assign(self.db,self.topic,MembershipInput(project_id=project,previous_project_id=None),'forbidden')
                turn.interrupt_requested=True;self.db.commit()
                with self.assertRaises(r.ResearchError):guard(self.db,'get_project_context',{'project_id':project})
        finally:actor.reset(token)

    def test_ai_creates_draft_only_with_origin_and_no_computation(self):
        project=self.project();turn=self.turn(project);token=actor.set(self.identity(project,turn))
        try:
            payload=TopicCreate(project_id=project,question='Test the hypothesis')
            item=r.create_topic(self.db,payload,'new');self.db.commit()
            self.assertEqual(item['id'],r.create_topic(self.db,payload,'new')['id'])
            self.assertEqual(item['status'],'waiting_ai')
            self.assertEqual(item['creation_context']['turn_id'],turn.id)
            self.assertIsNone(self.db.get(CodexConversation,item['id']))
            self.assertEqual(self.db.scalar(select(func.count()).select_from(ResearchPlan)),0)
            self.assertEqual(self.db.scalar(select(func.count()).select_from(ResearchExperiment)),0)
            self.assertEqual(self.db.scalar(select(func.count()).select_from(CodexTurn)),1)
        finally:actor.reset(token)

    def test_cited_summaries_are_versioned_and_sources_must_be_read(self):
        project=self.project();self.assign(project);uri=self.conclusion();turn=self.turn(project)
        token=actor.set(self.identity(project,turn))
        payload=SummaryInput(findings=[Finding(text='A finding',evidence_refs=[uri])],coverage_note='One topic reviewed')
        try:
            with self.assertRaisesRegex(r.ResearchError,'Read each'):
                p.save_summary(self.db,project,payload,'unread')
            p.read_evidence(self.db,project,uri)
            item=p.save_summary(self.db,project,payload,'save');self.db.commit()
            self.assertEqual(item['id'],p.save_summary(self.db,project,payload,'save')['id'])
            self.assertFalse(item['stale']);self.assertEqual(len(item['sources']),1)
            self.assertEqual(p.detail(self.db,project)['current_summary']['id'],item['id'])
        finally:actor.reset(token)
        chat.finish(self.db,turn.id,'completed');self.db.commit()
        self.assign(None,previous=project)
        hidden=p.summaries(self.db,project)['items'][0]
        self.assertIsNone(hidden['content']);self.assertEqual(hidden['unavailable_reason'],'wrong_project')
        self.assertTrue(hidden['stale'])

    def test_empty_project_summary_has_no_fabricated_findings(self):
        project=self.project();turn=self.turn(project);token=actor.set(self.identity(project,turn))
        try:
            saved=p.save_summary(self.db,project,SummaryInput(questions=['Which hypothesis should be tested?'],coverage_note='No topics or empirical evidence'), 'empty')
            self.db.commit();self.assertEqual(saved['sources'],[]);self.assertEqual(saved['content']['findings'],[])
        finally:actor.reset(token)

    def test_project_background_changes_topic_context_and_resets_remote_context(self):
        project=self.project();self.assign(project)
        c=self.db.get(CodexConversation,self.topic);c.thread_id='old-thread';self.db.commit()
        p.update(self.db,project,ProjectUpdate(name='Project',goal='New scope',background='Background',revision=1),'update');self.db.commit()
        self.assertEqual(r.get_context(self.db,self.topic)['project_background']['goal'],'New scope')
        result=chat.enqueue_message(self.db,self.topic,MessageInput(text='Plan',config_id=self.config['id']),'message');self.db.commit()
        turn=chat.claim(self.db);self.db.commit()
        self.assertEqual(turn.context_manifest['project']['revision'],2)
        self.assertIsNone(c.thread_id)
        self.assertEqual(turn.id,result['id'])

    def test_project_stop_cancels_queue_and_never_enables_automatic_analysis(self):
        project=self.project();turn=self.turn(project)
        config=self.db.get(CodexConversation,project).config_id
        second=chat.enqueue_message(self.db,project,MessageInput(text='Next',config_id=config),'next');self.db.commit()
        chat.control(self.db,project,ControlInput(action='stop'),'stop');self.db.commit()
        self.assertTrue(turn.interrupt_requested);self.assertEqual(self.db.get(CodexTurn,second['id']).status,'cancelled')
        with self.assertRaises(r.ResearchError):chat.control(self.db,project,ControlInput(action='external'),'external')
        chat.queue_analyses(self.db)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(CodexTurn)),2)

    def test_topic_listing_does_not_repeat_large_project_background(self):
        project=p.create(self.db,ProjectInput(name='Large',goal='g'*4000,background='b'*8000,scope='s'*4000),'large')['id'];self.db.commit()
        for i in range(6):
            r.create_topic(self.db,TopicCreate(project_id=project,question='Topic '+str(i)),'large-'+str(i));self.db.commit()
        page=p.topics(self.db,project)
        self.assertEqual(page['total'],6)
        self.assertEqual(page['items'][0]['creation_context']['project']['id'],project)
        self.assertNotIn('background',page['items'][0]['creation_context']['project'])

    def test_history_projection_matches_public_contract(self):
        from src.codex.schemas import TurnPage
        project=self.project();turn=self.turn(project)
        page=chat.history(self.db,project,kind='project')
        self.assertNotIn('context_manifest',page['items'][0])
        self.assertEqual(TurnPage.model_validate(page).items[0].id,turn.id)
