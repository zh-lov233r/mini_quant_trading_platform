from unittest import TestCase
from unittest.mock import patch
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from backend.tests.research_fixtures import create_project
from backend.tests.test_codex_research import MODELS
from src.codex import service as chat
from src.codex.schemas import ConfigurationInput, ControlInput, MessageInput, ChatState
from src.models.tables import (Base, CodexConfiguration, CodexConversation, CodexRuntime,
    CodexTurn, ResearchPlan, ResearchTopic, ResearchTaskDraft, AITask)
from src.research import service as research
from src.research.schemas import TopicCreate


class CodexTokenBudgetTests(TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://')
        Base.metadata.create_all(self.engine)
        self.db=Session(self.engine,autoflush=False,expire_on_commit=False)
        self.db.add(CodexRuntime(id=1,updated_at=chat.now(),snapshot={'models':MODELS,'authenticated':True}))
        self.db.flush()
        self.topic=research.create_topic(self.db,TopicCreate(project_id=create_project(self.db),
            research_kind='new_strategy',question='Token budget'),'topic')['id']
        self.config=chat.configure(self.db,self.topic,ConfigurationInput(model='a',effort='low',max_auto_tokens=100), 'config')
        self.plan=ResearchPlan(topic_id=self.topic,revision=1,spec={'search_policy':{'maxRounds':1}},snapshot={},approved_at=chat.now())
        self.db.add(self.plan);self.db.flush()
        self.conversation=self.db.get(CodexConversation,self.topic)
        self.conversation.approved_config_id=self.config['id']
        self.conversation.approved_plan_id=self.plan.id
        self.conversation.paused=False
        self.db.get(ResearchTopic,self.topic).current_plan_id=self.plan.id
        self.db.get(ResearchTopic,self.topic).status='waiting_ai'
        self.db.commit()

    def tearDown(self):
        self.db.close();self.engine.dispose()

    def turn(self,kind='analysis',usage=None,status='completed',plan_id=None):
        turn=CodexTurn(conversation_id=self.topic,config_id=self.config['id'],generation=1,
            kind=kind,plan_id=plan_id or self.plan.id,user_text='Test',status=status,
            started_at=chat.now(),usage=usage)
        self.db.add(turn);self.db.flush()
        return turn

    def task(self):
        task=AITask(topic_id=self.topic,task_type='final_review',requested_output_schema={},status='waiting_external')
        self.db.add(task);self.db.flush()
        return task

    def test_aggregation_uses_final_total_across_plans_and_separates_chat(self):
        previous=ResearchPlan(topic_id=self.topic,revision=2,spec={},snapshot={})
        self.db.add(previous);self.db.flush()
        self.turn(usage={'last':{'totalTokens':1},'total':{'totalTokens':40,'cachedInputTokens':30,'reasoningOutputTokens':5}})
        self.turn(usage={'total':{'totalTokens':30}},status='failed',plan_id=previous.id)
        self.turn(kind='chat',usage={'total':{'totalTokens':500}})
        value=ChatState.model_validate(chat.state(self.db,self.topic)).token_usage
        self.assertEqual(value.automatic.total_tokens,70)
        self.assertEqual(value.manual.total_tokens,500)
        self.assertEqual(value.total.total_tokens,570)
        self.assertEqual(value.remaining_tokens,30)
        self.assertIsNone(chat.auto_token_budget_reason(self.db,self.topic,
            self.db.get(CodexConfiguration,self.config['id'])))

    def test_finished_unknown_usage_blocks_finite_budget_but_zero_is_valid(self):
        turn=self.turn(usage={'last':{'totalTokens':25}})
        config=self.db.get(CodexConfiguration,self.config['id'])
        self.assertEqual(chat.auto_token_budget_reason(self.db,self.topic,config),'ai_token_usage_unknown')
        for invalid in [True,-1,1.5,'20']:
            chat.record_usage(self.db,turn,{'total':{'totalTokens':invalid}})
            self.assertEqual(chat.token_usage(self.db,self.topic,100)['automatic']['unknown_turns'],1)
        chat.record_usage(self.db,turn,{'total':{'totalTokens':0}})
        self.assertIsNone(chat.auto_token_budget_reason(self.db,self.topic,config))
        config.max_auto_tokens=None
        turn.usage=None;self.db.flush()
        self.assertIsNone(chat.auto_token_budget_reason(self.db,self.topic,config))

    def test_usage_updates_replace_the_cumulative_event_and_running_call_finishes(self):
        turn=self.turn(status='running')
        for value in [60,110,110,90]:
            chat.record_usage(self.db,turn,{'total':{'totalTokens':value}})
        self.assertFalse(self.conversation.paused)
        self.assertEqual(chat.token_usage(self.db,self.topic,100)['automatic']['total_tokens'],110)
        chat.finish(self.db,turn.id,'completed')
        self.assertEqual(turn.status,'completed')
        self.assertTrue(self.conversation.paused)
        self.assertEqual(self.conversation.block_reason,'ai_token_budget_exhausted')
        self.assertEqual(chat.token_usage(self.db,self.topic,100)['overrun_tokens'],10)
        # Pausing automatic work leaves explicitly requested chat available.
        message=chat.enqueue_message(self.db,self.topic,MessageInput(text='Explain',config_id=self.config['id']),'manual')
        self.db.commit()
        self.assertEqual(chat.claim(self.db).id,message['id'])

    def test_queue_and_claim_both_recheck_token_budget(self):
        task=self.task()
        old=self.turn(usage={'total':{'totalTokens':99}})
        chat.queue_analyses(self.db);self.db.commit()
        queued=self.db.scalar(select(CodexTurn).where(CodexTurn.ai_task_id==task.id))
        self.assertEqual(queued.status,'queued')
        chat.record_usage(self.db,old,{'total':{'totalTokens':100}})
        self.conversation.paused=False;self.conversation.block_reason=None;self.db.commit()
        self.assertIsNone(chat.claim(self.db))
        self.assertIsNone(queued.started_at)
        self.assertEqual(queued.error_code,'ai_token_budget_exhausted')
        self.assertTrue(self.conversation.paused)

    def test_queue_does_not_create_a_model_turn_when_budget_is_unknown(self):
        task=self.task()
        self.turn(status='failed')
        chat.queue_analyses(self.db);self.db.flush()
        self.assertIsNone(self.db.scalar(select(CodexTurn.id).where(CodexTurn.ai_task_id==task.id)))
        self.assertEqual(self.conversation.block_reason,'ai_token_usage_unknown')

    def test_budget_changes_require_new_approval_and_approval_freezes_budget(self):
        config=chat.configure(self.db,self.topic,ConfigurationInput(model='a',effort='low',max_auto_tokens=200),'new-budget')
        self.db.commit()
        with self.assertRaisesRegex(research.ResearchError,'budget'):
            chat.control(self.db,self.topic,ControlInput(action='resume',config_id=config['id']),'resume')
        self.db.rollback()
        with patch('src.research.service.approve_plan',return_value={'plan_id':self.plan.id,'status':'running'}) as approve:
            chat.approve(self.db,self.topic,self.plan.id,config['id'],'approve')
        self.assertEqual(approve.call_args.kwargs['analysis_budget'],
            {'max_auto_turns':5,'max_auto_tokens':200,'timeout_seconds':None})

    def test_token_limit_accepts_only_positive_safe_integers(self):
        from pydantic import ValidationError
        for value in [0,-1,True,1.5,9007199254740992]:
            with self.assertRaises(ValidationError):
                ConfigurationInput(model='a',effort='low',max_auto_tokens=value)
        self.assertIsNone(ConfigurationInput(model='a',effort='low').max_auto_tokens)

    def test_research_usage_includes_own_intake_chat_and_excludes_other_drafts(self):
        project_id=self.db.get(ResearchTopic,self.topic).project_id
        config=chat.configure(self.db,project_id,ConfigurationInput(model='a',effort='low'),'project-config',kind='project')
        own=ResearchTaskDraft(project_id=project_id,config_id=config['id'],initial_text='Own intake',topic_id=self.topic)
        other=ResearchTaskDraft(project_id=project_id,config_id=config['id'],initial_text='Other intake')
        self.db.add_all([own,other]);self.db.flush()
        for draft,tokens in [(own,10),(other,500)]:
            self.db.add(CodexTurn(conversation_id=project_id,config_id=config['id'],generation=1,
                kind='chat',user_text=draft.initial_text,status='completed',started_at=chat.now(),
                context_manifest={'task_draft_id':draft.id},usage={'total':{'totalTokens':tokens}}))
        self.turn(kind='chat',usage={'total':{'totalTokens':20}})
        self.db.flush()
        self.assertEqual(chat.token_usage(self.db,self.topic,100)['manual']['total_tokens'],30)
