"""Read-only workbench projections: budgets, identity and server-side discovery."""
from datetime import UTC, datetime, timedelta
from unittest import TestCase
from uuid import UUID
from sqlalchemy import select, event
from backend.tests import test_research_controller as fixtures
from src.research import service as s, workspace as w
from src.research.schemas import TopicCreate, PlanDraft, WorkspaceDetailOut, WorkspacePageOut
from src.models.tables import ResearchTopic, ResearchPlan, AITask, ExperimentTrial


class WorkspaceTests(TestCase):
    setUp = fixtures.ResearchControllerTests.setUp
    tearDown = fixtures.ResearchControllerTests.tearDown
    save = fixtures.ResearchControllerTests.save
    start = fixtures.ResearchControllerTests.start
    finish_round = fixtures.ResearchControllerTests.finish_round

    def test_direct_topic_origin(self):
        from unittest.mock import patch
        payload = TopicCreate(project_id=self.project_id, research_kind='new_strategy', question='Direct')
        for thread, expected in [('', 'direct'), ('example', 'codex')]:
            with patch.dict('os.environ', CODEX_THREAD_ID=thread):
                topic = s.create_topic(self.db, payload, expected)
                self.assertEqual(topic['creation_context']['creation_origin'], expected)

    def test_browser_topic_origin(self):
        from src.research.api import create
        topic = create(TopicCreate(project_id=self.project_id, research_kind='new_strategy', question='Browser'), self.db, 'browser')
        self.assertEqual(topic['creation_context']['creation_origin'], 'platform')

    def test_search_pagination_source_and_constant_queries(self):
        for i in range(12):
            s.create_topic(self.db, TopicCreate(project_id=self.project_id, research_kind='new_strategy',question=f'Literal 10%_ {i}',source_type='strategy',source_id=self.strategy.id),f'create{i}')
        self.db.commit()
        counts=[]
        def count(*args): counts.append(1)
        event.listen(self.engine,'before_cursor_execute',count)
        page=w.list_workspace_topics(self.db,project_id=self.project_id,limit=1,q='10%_',source_type='strategy',source_id=self.strategy.id)
        one=len(counts);counts.clear()
        full=w.list_workspace_topics(self.db,project_id=self.project_id,limit=10,q='10%_',source_type='strategy',source_id=self.strategy.id)
        self.assertEqual(len(counts),one)
        self.assertEqual(page['total'],12)
        self.assertEqual(len(full['items']),10)
        self.assertEqual(len(w.list_workspace_topics(self.db,project_id=self.project_id,limit=10,offset=10,q='10%_')['items']),2)
        WorkspacePageOut.model_validate(full)
        self.assertEqual(w.list_workspace_topics(self.db,project_id=self.project_id,view='running')['total'],0)
        self.assertEqual(w.list_workspace_topics(self.db,project_id=self.project_id,q='10xx')['total'],0)

    def test_budget_and_stage_follow_current_approved_plan(self):
        self.payload['stop_policy']={'maxDurationSeconds':3600}
        self.payload['sealed_holdout']={'startDate':'2025-01-02','endDate':'2025-06-30'}
        step=self.start()
        data=w.detail(self.db,self.topic['id']);WorkspaceDetailOut.model_validate(data)
        budget=data['summary']['budget']
        self.assertEqual(data['summary']['phase'],'experiment')
        self.assertEqual(budget['allocated'],4)
        self.assertEqual(budget['holdout_reserved'],2)
        self.assertEqual(budget['verification_reserved'],1)
        self.assertEqual(budget['remaining'],5)
        task=self.finish_round(step)
        self.assertEqual(w.detail(self.db,self.topic['id'])['summary']['phase'],'analysis')
        plan=self.db.get(ResearchPlan,step.plan_id)
        plan.approved_at=datetime.now(UTC)-timedelta(hours=2);self.db.commit()
        self.assertTrue(w.detail(self.db,self.topic['id'])['summary']['budget']['expired'])
        task.status='blocked';task.error={'error_code':'ai_failed','message':'Analysis must be retried'};self.db.commit()
        summary=w.detail(self.db,self.topic['id'])['summary']
        self.assertEqual(summary['phase'],'blocked');self.assertEqual(summary['block_reason'],'Analysis must be retried')
        s.cancel(self.db,self.topic['id'],'step',step.id,'stop');self.db.commit()
        self.payload['search_policy']['maxTrials']=16
        s.save_plan(self.db,self.topic['id'],PlanDraft.model_validate(self.payload),'save-v2');self.db.commit()
        summary=w.detail(self.db,self.topic['id'])['summary']
        self.assertEqual(summary['phase'],'approval');self.assertEqual(summary['budget']['allocated'],0)
        history=w.plan_history(self.db,self.topic['id'],limit=1)
        self.assertEqual(history['total'],2);self.assertEqual(history['previous_approved']['revision'],1)
        self.assertEqual(history['items'][0]['revision'],2)
        exact = w.plan_history(self.db, self.topic['id'], plan_id=step.plan_id)
        self.assertEqual([p['revision'] for p in exact['items']], [1])
        self.assertIsNone(exact['previous_approved'])
        other = s.create_topic(self.db, TopicCreate(project_id=self.project_id, research_kind='new_strategy',
            question='Independent topic'), 'other-plan-owner')
        self.assertEqual(w.plan_history(self.db, other['id'], plan_id=step.plan_id)['total'], 0)

    def test_source_identity_is_saved_and_missing_source_remains_explicit(self):
        topic=s.create_topic(self.db,TopicCreate(project_id=self.project_id, research_kind='new_strategy',question='Source study',source_type='strategy',source_id=self.strategy.id),'source');self.db.commit()
        original=self.strategy.name
        self.strategy.name='Renamed';self.db.commit()
        self.assertEqual(w.detail(self.db,topic['id'])['source']['name'],original)
        self.db.delete(self.strategy);self.db.commit()
        source=w.detail(self.db,topic['id'])['source']
        self.assertFalse(source['available']);self.assertEqual(source['name'],original);self.assertEqual(source['version'],1)

    def test_terminal_and_revision_phases(self):
        topic=self.db.get(ResearchTopic,self.topic['id'])
        for status,phase in [('waiting_ai','planning'),('waiting_user','revision'),('completed','completed'),('cancelled','cancelled')]:
            topic.status=status;self.db.commit()
            self.assertEqual(w.detail(self.db,topic.id)['summary']['phase'],phase)

    def test_owned_backtest_evidence_counts_and_sealed_or_missing_links(self):
        from datetime import date
        from uuid import uuid4
        from src.models.tables import StrategyRun, ResearchConclusion
        self.payload['sealed_holdout']={'startDate':'2025-01-02','endDate':'2025-06-30'}
        step=self.start()
        run=StrategyRun(strategy_id=self.strategy.id,strategy_version=1,mode='backtest',status='completed',window_start=date(2025,1,2),window_end=date(2025,6,30),summary_metrics={'total_return':.12,'trade_count':3})
        self.db.add(run);self.db.flush()
        trial=self.db.scalar(select(ExperimentTrial).where(ExperimentTrial.experiment_id==step.experiment_id));trial.backtest_run_id=run.id
        uri=f'quant://backtest/{run.id}/summary';missing=f'quant://backtest/{uuid4()}/summary'
        self.db.add(ResearchConclusion(topic_id=self.topic['id'],task_id=self.db.scalar(select(AITask.id)),text='Fixture references',evidence_refs=[uri,missing]));self.db.commit()
        page=w.list_workspace_topics(self.db,project_id=self.project_id,source_type='backtest',source_id=run.id)
        self.assertEqual(page['owner_topic']['id'],self.topic['id']);self.assertEqual(page['total'],0)
        cards={x['uri']:x for x in w.panel(self.db,self.topic['id'],'evidence')['evidence']}
        self.assertEqual(cards[uri]['status'],'sealed');self.assertEqual(cards[uri]['metrics'],{});self.assertIsNone(cards[uri]['sample_size'])
        self.assertFalse(cards[missing]['available'])
        run.window_start=date(2024,7,1);run.window_end=date(2024,12,31);self.db.commit()
        data=w.detail(self.db,self.topic['id']);WorkspaceDetailOut.model_validate(data)
        card=next(x for x in w.panel(self.db,self.topic['id'],'evidence')['evidence'] if x['uri']==uri)
        self.assertEqual(card['sample_size'],3);self.assertEqual(card['metrics']['total_return'],.12)
        self.assertEqual(next(x for x in w.panel(self.db,self.topic['id'],'activity')['events'] if x['kind']=='plan_approved')['revision'],1)

    def test_stale_approval_and_same_size_universe_change(self):
        first=self.save()
        s.approve_plan(self.db,self.topic['id'],first,'approve');self.db.commit()
        from src.models.tables import ResearchStep
        step=self.db.scalar(select(ResearchStep).where(ResearchStep.plan_id==first))
        s.cancel(self.db,self.topic['id'],'step',step.id,'end-step');self.db.commit()
        self.basket.symbols=['MSFT'];self.db.commit()
        second=s.save_plan(self.db,self.topic['id'],PlanDraft.model_validate(self.payload),'revision');self.db.commit()
        with self.assertRaisesRegex(s.ResearchError,'current waiting plan'):
            s.approve_plan(self.db,self.topic['id'],first,'stale-review')
        self.db.rollback()
        history=w.plan_history(self.db,self.topic['id'])
        before=history['previous_approved']['snapshot']['universe_summary']
        after=history['items'][0]['snapshot']['universe_summary']
        self.assertEqual(before['symbol_count'],after['symbol_count'])
        self.assertNotEqual(before['membership_fingerprint'],after['membership_fingerprint'])
        self.assertEqual(after['symbols_preview'],['MSFT'])
        result=s.approve_plan(self.db,self.topic['id'],second['plan_id'],'same-review');self.db.commit()
        self.assertEqual(s.approve_plan(self.db,self.topic['id'],second['plan_id'],'same-review'),result)
