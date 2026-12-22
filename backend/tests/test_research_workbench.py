from datetime import UTC, datetime, timedelta, date
from unittest import TestCase
from uuid import uuid4
from sqlalchemy import event, select
from backend.tests import test_research_controller as fixtures
from src.models.tables import AITask, CodexConversation, CodexTurn, CodexRuntime, ResearchProject, ResearchTopic, ResearchPlan, ExperimentTrial, ResearchConclusion
from src.research import workbench, workspace
from src.research.service import ResearchError
from src.research.schemas import ExperimentWorkspaceOut, WorkspaceSummaryOut


class WorkbenchTests(TestCase):
    setUp = fixtures.ResearchControllerTests.setUp
    tearDown = fixtures.ResearchControllerTests.tearDown
    save = fixtures.ResearchControllerTests.save
    start = fixtures.ResearchControllerTests.start

    def test_ai_activity_and_attention_filters_agree(self):
        topic_id=self.topic['id'];topic=self.db.get(ResearchTopic,topic_id)
        conv=CodexConversation(id=topic_id,topic_id=topic_id,config_id='chosen',paused=False)
        self.db.add_all([conv,CodexRuntime(id=1,updated_at=datetime.now(UTC),snapshot={})]);self.db.commit()
        for driver, paused, expected, attention in [('platform_codex',False,'pending',False),('platform_codex',True,'paused',True),('external_codex',True,'waiting_external',True)]:
            conv.driver=driver;conv.paused=paused;self.db.commit()
            self.assertEqual(workbench.activity(self.db,[topic_id])[topic_id]['ai_state'],expected)
            page=workspace.list_workspace_topics(self.db,project_id=self.project_id,view='attention')
            self.assertEqual(bool(page['items']),attention)
            self.assertEqual(bool(workspace.list_workspace_topics(self.db,project_id=self.project_id,view='running')['items']),not attention)
        topic.status='completed';self.db.commit()
        self.assertFalse(workbench.activity(self.db,[topic_id])[topic_id]['needs_attention'])
        self.assertEqual(workbench.activity(self.db,[topic_id])[topic_id]['ai_state'],'idle')

    def test_active_turn_takes_precedence_over_later_queue(self):
        topic_id=self.topic['id'];self.db.add(CodexConversation(id=topic_id,topic_id=topic_id,config_id='c',paused=False))
        now=datetime.now(UTC)
        first=CodexTurn(conversation_id=topic_id,config_id='c',generation=1,kind='chat',user_text='one',status='running',created_at=now)
        second=CodexTurn(conversation_id=topic_id,config_id='c',generation=1,kind='chat',user_text='two',status='queued',created_at=now+timedelta(seconds=1))
        self.db.add_all([first,second,CodexRuntime(id=1,updated_at=now,snapshot={})]);self.db.commit()
        self.assertEqual(workbench.activity(self.db,[topic_id])[topic_id]['ai_state'],'running')
        first.status='uncertain';self.db.commit()
        self.assertTrue(workbench.activity(self.db,[topic_id])[topic_id]['needs_attention'])

    def test_offline_service_marks_queued_request_actionable_without_requeue(self):
        topic_id=self.topic['id'];self.db.add(CodexConversation(id=topic_id,topic_id=topic_id,config_id='c',paused=False))
        turn=CodexTurn(conversation_id=topic_id,config_id='c',generation=1,kind='chat',user_text='one',status='queued')
        self.db.add_all([turn,CodexRuntime(id=1,updated_at=datetime.now(UTC)-timedelta(seconds=31),snapshot={})]);self.db.commit()
        value=workspace.summaries(self.db,[self.db.get(ResearchTopic,topic_id)])[topic_id]
        self.assertEqual(value['ai_state'],'worker_unavailable');self.assertTrue(value['needs_attention'])
        self.assertEqual(value['guide']['primary_action'],'resolve_blocker');self.assertFalse(value['progressing'])
        self.assertEqual(turn.status,'queued')

    def test_offline_pending_analysis_does_not_look_like_progress_before_a_turn_exists(self):
        topic_id=self.topic['id'];conv=CodexConversation(id=topic_id,topic_id=topic_id,config_id='c',paused=False)
        self.db.add(conv);self.db.commit()
        state=workbench.activity(self.db,[topic_id])[topic_id]
        self.assertEqual(state['ai_state'],'worker_unavailable');self.assertFalse(state['progressing'])
        conv.paused=True;self.db.commit()
        self.assertEqual(workbench.activity(self.db,[topic_id])[topic_id]['ai_state'],'paused')
        conv.paused=False
        self.db.add(CodexTurn(conversation_id=topic_id,config_id='c',generation=1,kind='analysis',status='uncertain',user_text='Analyze saved evidence'))
        self.db.commit()
        self.assertEqual(workbench.activity(self.db,[topic_id])[topic_id]['ai_state'],'uncertain')

    def test_original_plan_budget_and_round_counts(self):
        step=self.start();topic=self.db.get(ResearchTopic,self.topic['id']);plan=self.db.get(ResearchPlan,step.plan_id)
        topic.current_plan_id=None;self.db.commit()
        data=ExperimentWorkspaceOut(**workbench.experiment_workspace(self.db,step.experiment_id))
        self.assertEqual(data.plan_revision,plan.revision);self.assertFalse(data.is_current_plan)
        self.assertEqual(data.summary.budget.limit,12)
        self.assertEqual(data.round_progress.total,len(list(self.db.scalars(select(ExperimentTrial).where(ExperimentTrial.experiment_id==step.experiment_id)))))
        self.assertEqual(data.round_progress.completed,0)
        self.assertEqual(data.project_id, self.project_id)
        self.db.get(ResearchProject, self.project_id).is_independent = True
        self.db.commit()
        standalone = ExperimentWorkspaceOut(**workbench.experiment_workspace(self.db, step.experiment_id))
        self.assertEqual((standalone.project_id, standalone.project_name), (None, None))

    def test_workspace_projections_do_not_load_full_reports(self):
        step=self.start();identity=step.experiment_id;topic_id=self.topic['id']
        self.db.add(AITask(topic_id=topic_id,step_id=step.id,task_type='analysis',status='completed',requested_output_schema={},result={'analysis':'Saved evidence','outcome':'continue','evidence_refs':[f'quant://experiment/{identity}/summary']}))
        self.db.commit();self.db.expunge_all();statements=[]
        def record(_connection,_cursor,sql,*_args):statements.append(sql)
        event.listen(self.engine,'before_cursor_execute',record)
        try:
            workbench.experiment_workspace(self.db,identity)
            workspace.detail(self.db,topic_id)
        finally:
            event.remove(self.engine,'before_cursor_execute',record)
        self.assertFalse(any('research_experiments.report' in sql for sql in statements))

    def test_analysis_pages_preserve_text_and_reject_wrong_owner(self):
        step=self.start();now=datetime.now(UTC)
        task=AITask(topic_id=self.topic['id'],step_id=step.id,task_type='analysis',status='completed',requested_output_schema={},completed_at=now,result={'analysis':'文'*4200,'outcome':'continue','evidence_refs':[]})
        self.db.add(task);self.db.commit()
        self.assertEqual(len(workbench.latest_analysis(self.db,self.topic['id'])['text']),1000)
        parts=[workbench.analysis_page(self.db,self.topic['id'],task.id,offset,2000)['text'] for offset in (0,2000,4000)]
        self.assertEqual(''.join(parts),'文'*4200)
        with self.assertRaises(ResearchError):workbench.analysis_page(self.db,str(uuid4()),task.id)
        self.assertEqual(workbench.latest_analysis(self.db,self.topic['id'],'another-step'),None)
        task.result={**task.result,'outcome':'conclude'};self.db.commit()
        self.assertFalse(workbench.analysis_page(self.db,self.topic['id'],task.id)['is_final'])
        self.db.add(ResearchConclusion(topic_id=self.topic['id'],task_id=task.id,text='Saved conclusion',evidence_refs=[]));self.db.commit()
        self.assertTrue(workbench.analysis_page(self.db,self.topic['id'],task.id)['is_final'])

    def test_blocked_step_needs_attention_and_cancelled_topic_does_not(self):
        step=self.start();step.status='blocked';step.error_detail='Saved computation failed';self.db.commit()
        summary=workspace.summaries(self.db,[self.db.get(ResearchTopic,self.topic['id'])])[self.topic['id']]
        self.assertEqual(summary['phase'],'blocked');self.assertTrue(summary['needs_attention'])
        topic=self.db.get(ResearchTopic,self.topic['id']);topic.status='cancelled';self.db.commit()
        self.assertFalse(workbench.activity(self.db,[topic.id])[topic.id]['needs_attention'])
        self.assertFalse(workbench.activity(self.db,[topic.id])[topic.id]['progressing'])

    def test_missing_source_hides_analysis_and_conclusion_preview(self):
        from src.services.research_read_service import conclusion_previews
        task=AITask(topic_id=self.topic['id'],task_type='analysis',status='completed',requested_output_schema={},result={'analysis':'unavailable source','evidence_refs':[f'quant://backtest/{uuid4()}/summary']})
        self.db.add(task);self.db.flush()
        self.db.add(ResearchConclusion(topic_id=self.topic['id'],task_id=task.id,text='unavailable source',evidence_refs=task.result['evidence_refs']));self.db.commit()
        self.assertEqual(workbench.analysis_page(self.db,self.topic['id'],task.id)['text'],'')
        self.assertEqual(conclusion_previews(self.db,[self.topic['id']]),{})

    def test_sealed_analysis_is_hidden_even_without_explicit_refs(self):
        self.payload['sealed_holdout']={'startDate':'2025-01-01','endDate':'2025-12-31'}
        step=self.start()
        trial=self.db.scalar(select(ExperimentTrial).where(ExperimentTrial.experiment_id==step.experiment_id));trial.window_start=date(2025,1,1);trial.window_end=date(2025,3,1)
        task=AITask(topic_id=self.topic['id'],step_id=step.id,task_type='analysis',status='completed',requested_output_schema={},result={'analysis':'hidden','outcome':'continue','evidence_refs':[]})
        self.db.add(task);self.db.commit()
        page=workbench.analysis_page(self.db,self.topic['id'],task.id)
        self.assertEqual(page['unavailable_reason'],'sealed_holdout');self.assertEqual(page['text'],'')
        with self.assertRaises(ResearchError):workbench.experiment_workspace(self.db,step.experiment_id)
        task.status='blocked';task.error={'message':'hidden evidence in the failure reason'};self.db.commit()
        data=workspace.detail(self.db,self.topic['id'])
        self.assertEqual(data['summary']['block_reason'],'sealed_holdout')
        self.assertEqual(workspace.panel(self.db,self.topic['id'],'activity')['ai_tasks'][0]['error']['message'],'sealed_holdout')
