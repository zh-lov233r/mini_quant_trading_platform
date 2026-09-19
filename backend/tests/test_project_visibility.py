from unittest import TestCase
from sqlalchemy import select
from src.models.tables import ResearchConclusion, AITask, ResearchProject, ResearchTopic, ResearchPlan, ResearchProjectSummary
from src.research import projects as p
from src.research.project_schemas import ProjectInput, SummaryInput, Finding
from src.codex import service as chat
from src.codex.schemas import ConfigurationInput, MessageInput
from src.codex.scope import actor
from backend.tests import test_research_ui_reads as fixtures
from backend.tests.test_codex_research import MODELS
from src.models.tables import CodexRuntime


class ProjectVisibilityTests(TestCase):
    setUp = fixtures.ResearchUIReadTests.setUp
    tearDown = fixtures.ResearchUIReadTests.tearDown
    save = fixtures.ResearchUIReadTests.save
    start = fixtures.ResearchUIReadTests.start
    make_run = fixtures.ResearchUIReadTests.make_run

    def test_sealed_evidence_hides_project_summary_and_chat_history(self):
        self.start();run=self.make_run()
        project=p.create(self.db,ProjectInput(name='Visibility',goal='Evidence'),'project')['id']
        topic=self.db.get(ResearchTopic,self.topic['id']);topic.project_id=project
        topic.source={'type':'backtest','id':str(run.id),'uri':f'quant://backtest/{run.id}/summary'}
        conclusion=ResearchConclusion(topic_id=topic.id,task_id=self.db.scalar(select(AITask.id)),text='Secret result',evidence_refs=[topic.source['uri']])
        self.db.add(conclusion);self.db.add(CodexRuntime(id=1,updated_at=chat.now(),snapshot={'models':MODELS}));self.db.commit()
        config=chat.configure(self.db,project,ConfigurationInput(model='a',effort='low'),'config','project');self.db.commit()
        chat.enqueue_message(self.db,project,MessageInput(config_id=config['id'],text='Summarize'),'message');self.db.commit()
        turn=chat.claim(self.db);turn.status='running';turn.assistant_text='Secret result';self.db.commit()
        token=actor.set({'conversation_id':project,'project_id':project,'turn_id':turn.id,'generation':turn.generation})
        try:
            uri=f'quant://research/{topic.id}/conclusion';p.read_evidence(self.db,project,uri)
            p.save_summary(self.db,project,SummaryInput(findings=[Finding(text='Secret result',evidence_refs=[uri])],coverage_note='One conclusion'),'save');self.db.commit()
        finally:actor.reset(token)
        token=actor.set({'conversation_id':project,'project_id':project,'turn_id':turn.id,'generation':turn.generation})
        try:
            turn.context_manifest={'sources':{}};self.db.commit()
            p.topics(self.db,project);self.db.commit()
            self.assertIn(uri,turn.context_manifest['context_sources'])
            self.assertEqual(turn.context_manifest['sources'],{})
        finally:actor.reset(token)
        chat.finish(self.db,turn.id,'completed');self.db.commit()
        # Simulate a newly sealed global window; every derived read must re-check it.
        plan=self.db.get(ResearchPlan,topic.current_plan_id)
        plan.spec={**plan.spec,'sealed_holdout':{'startDate':'2024-07-01','endDate':'2024-12-31'}};self.db.commit()
        self.assertIsNone(p.detail(self.db,project)['current_summary']['content'])
        self.assertEqual(p.summaries(self.db,project)['items'][0]['unavailable_reason'],'sealed_holdout')
        self.assertEqual(chat.history(self.db,project,kind='project')['items'][0]['assistant_text'],'')
        self.assertIsNone(p.topics(self.db,project)['items'][0]['conclusion_uri'])
        self.assertIsNone(p.evidence_page(self.db,project)['items'][0]['conclusion'])
