from datetime import UTC, datetime, timedelta
import json
from unittest import TestCase
from sqlalchemy import select
from backend.tests import test_codex_research as fixtures
from backend.tests.research_fixtures import create_project
from src.models.tables import ResearchTopic, ResearchTaskDraft, ResearchConclusion, AITask, CodexTurn
from src.research import navigation, workspace, projects, service
from src.research.schemas import WorkspaceDetailOut, WorkspacePanelOut
from src.research.project_schemas import ResearchNavigationPage


class NavigationTests(TestCase):
    setUp = fixtures.ChatTests.setUp
    tearDown = fixtures.ChatTests.tearDown

    def test_unified_pagination_and_promotion_keep_identity_and_membership(self):
        for i in range(23):
            self.db.add(ResearchTaskDraft(project_id=self.project_id,initial_text=f'Find draft {i}',subjects=[],updated_at=datetime(2025,1,1,tzinfo=UTC)+timedelta(days=i)))
        self.db.flush()
        page=navigation.research(self.db,self.project_id,q='Find',limit=20)
        ResearchNavigationPage.model_validate(page)
        self.assertEqual((page['total'],len(page['items'])),(23,20))
        self.assertEqual(len(navigation.research(self.db,self.project_id,q='Find',offset=20)['items']),3)
        first=page['items'][0];draft=self.db.get(ResearchTaskDraft,first['draft_id']);draft.topic_id=self.topic;self.db.flush()
        page=navigation.research(self.db,self.project_id,entry_ids=[first['entry_id']])
        self.assertEqual(page['items'][0]['entry_id'],first['entry_id'])
        self.assertEqual(page['items'][0]['topic_id'],self.topic)
        other=create_project(self.db)
        self.db.get(ResearchTopic,self.topic).project_id=other;self.db.flush()
        self.assertEqual(navigation.research(self.db,self.project_id,entry_ids=[first['entry_id']])['items'],[])
        self.assertEqual(navigation.research(self.db,other)['items'][0]['entry_id'],first['entry_id'])

    def test_draft_turns_are_scoped_before_status_filtering(self):
        drafts=[ResearchTaskDraft(project_id=self.project_id,initial_text=f'Discussion {i}',subjects=[]) for i in range(2)]
        self.db.add_all(drafts);self.db.flush()
        self.db.add(CodexTurn(conversation_id=self.project_id,config_id=self.config['id'],generation=0,user_text='hello',status='running',context_manifest={'task_draft_id':drafts[0].id}))
        self.db.flush()
        running=navigation.research(self.db,self.project_id,q='Discussion',view='running')
        self.assertEqual([x['draft_id'] for x in running['items']],[drafts[0].id])
        attention=navigation.research(self.db,self.project_id,q='Discussion',view='attention')
        self.assertEqual([x['draft_id'] for x in attention['items']],[drafts[1].id])

    def test_large_context_does_not_enter_bootstrap_and_conclusion_is_paged(self):
        topic=self.db.get(ResearchTopic,self.topic)
        topic.creation_context={'large':'x'*100000}
        task=self.db.scalar(select(AITask).where(AITask.topic_id==self.topic))
        self.db.add(ResearchConclusion(topic_id=self.topic,task_id=task.id,text='Evidence sentence. '*1000,evidence_refs=[]));self.db.flush()
        with self.assertRaises(service.ResearchError): service.topic_detail(self.db,self.topic)
        data=workspace.detail(self.db,self.topic);WorkspaceDetailOut.model_validate(data)
        self.assertLess(len(json.dumps(data)),15000)
        self.assertNotIn('creation_context',data['topic']);self.assertNotIn('conclusion',data)
        panel=workspace.panel(self.db,self.topic,'conclusion');WorkspacePanelOut.model_validate(panel)
        self.assertEqual(len(panel['conclusion']['text']),4000)
        self.assertEqual(panel['next_text_offset'],4000)
        self.assertEqual(workspace.panel(self.db,self.topic,'conclusion',text_offset=4000)['conclusion']['text'],('Evidence sentence. '*1000)[4000:8000])

    def test_title_skips_markup_and_enum_only_sentences(self):
        self.assertEqual(projects.navigation_sentence('## 结论：conclude。\n**成本消除了优势。** 后续细节。'),'成本消除了优势。')
        self.assertEqual(projects.navigation_sentence('Conclusion: completed.\nTBD'),'')
        self.assertEqual(projects.navigation_sentence('1. **结论：conclude。**\n2. 成本敏感。'),'成本敏感。')
        self.assertEqual(projects.navigation_sentence('## Summary\n[Robustness](https://example.test) deteriorates.'),'Robustness deteriorates.')
