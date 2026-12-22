from datetime import UTC, datetime, timedelta
import json
from unittest import TestCase
from sqlalchemy import select
from backend.tests import test_codex_research as fixtures
from backend.tests.research_fixtures import create_project
from src.models.tables import ResearchProject, ResearchTopic, ResearchTaskDraft, ResearchConclusion, AITask, CodexTurn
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
        tail=navigation.research(self.db,q='Find',offset=20)
        self.assertEqual(len(tail['items']),3)
        self.assertEqual(len({item['entry_id'] for item in page['items'] + tail['items']}), 23)
        self.assertEqual(navigation.research(self.db)['total'], 24)  # Include the original unlinked topic.
        self.assertEqual(navigation.research(self.db, offset=30)['total'], 24)
        first=page['items'][0];draft=self.db.get(ResearchTaskDraft,first['draft_id']);draft.topic_id=self.topic;self.db.flush()
        page=navigation.research(self.db,self.project_id,entry_ids=[first['entry_id']])
        self.assertEqual(page['items'][0]['entry_id'],first['entry_id'])
        self.assertEqual(page['items'][0]['topic_id'],self.topic)
        other=create_project(self.db)
        self.db.get(ResearchTopic,self.topic).project_id=other;self.db.flush()
        self.assertEqual(navigation.research(self.db,self.project_id,entry_ids=[first['entry_id']])['items'],[])
        self.assertEqual(navigation.research(self.db,other)['items'][0]['entry_id'],first['entry_id'])

    def test_independent_membership_search_and_refresh_follow_current_project(self):
        internal = ResearchProject(name='Internal container', goal='', is_independent=True)
        self.db.add(internal)
        self.db.flush()
        draft = ResearchTaskDraft(project_id=internal.id, initial_text='信号研究',
            proposal={'title': '进场条件', 'question': '如何估计成交成本？'})
        self.db.add(draft)
        project = self.db.get(ResearchProject, self.project_id)
        project.name = '普通项目'
        self.db.flush()
        entry = f'draft:{draft.id}'
        page = navigation.research(self.db, independent_only=True, q='成交成本')
        ResearchNavigationPage.model_validate(page)
        self.assertEqual(page['total'], 1)
        item = page['items'][0]
        self.assertEqual((item['entry_id'], item['current_project_id'], item['project_name'], item['snippet']),
                         (entry, None, None, None))
        self.assertEqual(navigation.research(self.db, q='Internal container')['total'], 0)
        with self.assertRaises(service.ResearchError) as error:
            navigation.research(self.db, internal.id)
        self.assertEqual(error.exception.code, 'independent_project')

        draft.assigned_project_id = project.id
        self.db.flush()
        self.assertEqual(navigation.research(self.db, independent_only=True)['total'], 0)
        self.assertEqual(navigation.research(self.db, q='普通项目')['total'], 2)
        self.assertEqual(navigation.research(self.db, project.id, q='进场条件')['total'], 1)
        item = navigation.research(self.db, entry_ids=[entry])['items'][0]
        self.assertEqual((item['intake_project_id'], item['current_project_id'], item['project_name']),
                         (internal.id, project.id, '普通项目'))
        project.archived_at = datetime.now(UTC)
        self.db.flush()
        self.assertEqual(navigation.research(self.db, entry_ids=[entry])['total'], 0)
        self.assertEqual(navigation.research(self.db, q='成交成本')['total'], 0)
        archived = navigation.research(self.db, q='成交成本', include_archived=True)
        self.assertEqual(archived['total'], 1)
        self.assertTrue(archived['items'][0]['archived'])

    def turn(self, conversation, text, **fields):
        turn = CodexTurn(conversation_id=conversation, config_id=self.config['id'], generation=0,
                         user_text=text, status='completed', **fields)
        self.db.add(turn)
        self.db.flush()
        return turn

    def test_search_joins_intake_and_topic_but_skips_prompts_and_other_discussions(self):
        handoff = self.turn(self.topic, 'handoff prompt')
        draft = ResearchTaskDraft(project_id=self.project_id, initial_text='开始', topic_id=self.topic,
                                  initial_turn_id=handoff.id)
        self.db.add_all([draft, ResearchTaskDraft(project_id=self.project_id, initial_text='同项目其他讨论')])
        self.db.flush()
        self.turn(self.project_id, '追问 20 日退出', context_manifest={'task_draft_id': draft.id})
        self.turn(self.project_id, 'project chat only')
        self.turn(self.topic, 'analysis prompt', kind='analysis', assistant_text='可见答复')
        self.turn(self.topic, '早期样本' * 100 + '20 日退出' + '剩余数据' * 100,
                  created_at=datetime(2099, 1, 1, tzinfo=UTC))
        for query in ('analysis prompt', 'handoff prompt', 'project chat only'):
            self.assertEqual(navigation.research(self.db, q=query)['total'], 0)
        self.assertEqual(navigation.research(self.db, q='追问')['total'], 1)
        self.assertEqual(navigation.research(self.db, q='可见答复')['items'][0]['snippet'], '可见答复')
        page = navigation.research(self.db, q='20 日退出')
        self.assertEqual(page['total'], 1)
        self.assertEqual(page['items'][0]['entry_id'], f'draft:{draft.id}')
        snippet = page['items'][0]['snippet']
        self.assertLessEqual(len(snippet), 200)
        self.assertIn('早期样本20 日退出', snippet)

    def test_hidden_replies_do_not_affect_count_pagination_or_snippets(self):
        self.turn(self.topic, '可见追问', assistant_text='隐藏证据 50%_X',
                  context_manifest={'research_context': {'context_id': 'wrong', 'references': []}},
                  created_at=datetime(2099, 1, 1, tzinfo=UTC))
        self.assertEqual(navigation.research(self.db, q='隐藏证据')['total'], 0)
        self.assertEqual(navigation.research(self.db, q='可见追问')['items'][0]['snippet'], '可见追问')
        self.db.add_all([ResearchTaskDraft(project_id=self.project_id, initial_text=text)
                         for text in ('50%_X', '50xxX')])
        self.db.flush()
        page = navigation.research(self.db, q='50%_x', limit=1)
        self.assertEqual((page['total'], page['items'][0]['title']), (1, '50%_X'))
        self.assertEqual(navigation.research(self.db, q='50%_x', limit=1, offset=1)['items'], [])

    def test_handoff_retries_keep_original_and_intermediate_prompts_hidden(self):
        source = self.turn(self.project_id, '用户提问')
        first = self.turn(self.topic, '内部建题指令', context_manifest={'handoff_source_turn_id': source.id})
        retry = self.turn(self.topic, first.user_text, context_manifest={'retry_of_turn_id': first.id},
                          assistant_text='可以查看的回复')
        current = self.turn(self.topic, first.user_text, context_manifest={'retry_of_turn_id': retry.id})
        self.db.add(ResearchTaskDraft(project_id=self.project_id, initial_text='用户提问',
                                      topic_id=self.topic, initial_turn_id=current.id))
        self.db.flush()
        self.assertEqual(navigation.research(self.db, q='内部建题指令')['total'], 0)
        self.assertEqual(navigation.research(self.db, q='可以查看')['items'][0]['snippet'], '可以查看的回复')

    def test_unavailable_followup_proposal_cannot_match_even_by_title(self):
        draft = ResearchTaskDraft(project_id=self.project_id, source_topic_id=self.topic,
            initial_text='公开问题', proposal={'title': '旧结论标题', 'question': '旧结论详情'})
        self.db.add(draft)
        self.db.flush()
        # The original topic is no longer complete. The proposal is hidden in draft detail.
        self.assertEqual(navigation.research(self.db, q='旧结论')['total'], 0)
        self.assertEqual(navigation.research(self.db, q='公开问题')['items'][0]['title'], '公开问题')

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
