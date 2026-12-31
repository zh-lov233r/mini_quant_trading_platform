from backend.tests.research_fixtures import create_project, synthetic_research_stock
"""Concurrency tests opt in only to the named, isolated local research database."""
import os
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from uuid import uuid4, UUID
import unittest
from sqlalchemy import create_engine, select, func
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.exc import DBAPIError
from src.models.tables import ResearchTopic, ResearchPlan, ResearchStep, ResearchExperiment, ExperimentTrial, AITask, Strategy, StockBasket, BacktestJob
from src.research import service as s
from src.research.schemas import TopicCreate, PlanDraft, AIResult
from src.research.controller import tick
from src.research.backtests import submit_backtest
from src.services.strategy_registry import build_strategy_catalog
from backend.tests.test_research_controller import plan_payload

URL=os.getenv('RESEARCH_TEST_DATABASE_URL','')
@unittest.skipUnless(URL,'set RESEARCH_TEST_DATABASE_URL for isolated PostgreSQL research contracts')
class ResearchPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        url=make_url(URL)
        if url.host not in {'localhost','127.0.0.1'} or url.database!='quant_ai_research_test':
            raise RuntimeError('Research tests require local quant_ai_research_test')
        cls.engine=create_engine(URL)
    @classmethod
    def tearDownClass(cls):cls.engine.dispose()
    def setUp(self):
        self.db=Session(self.engine,autoflush=False,expire_on_commit=False)
        self.suffix=uuid4().hex
        stock=synthetic_research_stock(self.db,self.suffix)
        self.basket=StockBasket(name=self.suffix,symbols=[stock.ticker_canonical],status='active')
        params=next(x['defaults'] for x in build_strategy_catalog() if x['strategy_type']=='mean_reversion')
        self.strategy=Strategy(strategy_key=self.suffix,name='Postgres contract',strategy_type='mean_reversion',params=deepcopy(params),status='draft',version=1)
        self.strategy.algorithm_revision=next(x['algorithm_revision'] for x in build_strategy_catalog() if x['strategy_type']=='mean_reversion')
        self.db.add_all([self.basket,self.strategy]);self.db.commit()
        self.project_id = create_project(self.db)
        self.topic=s.create_topic(self.db,TopicCreate(project_id=self.project_id, research_kind='new_strategy',question='Concurrent research contract'),self.suffix);self.db.commit()
        self.payload=PlanDraft.model_validate(plan_payload(self.basket.id,self.strategy.id))
        self.plan=s.save_plan(self.db,self.topic['id'],self.payload,self.suffix)['plan_id'];self.db.commit()
    def tearDown(self):self.db.close()
    def parallel(self,operation):
        def run(i):
            with Session(self.engine,autoflush=False,expire_on_commit=False) as db:
                try: result=operation(db,i);db.commit();return result
                except (ValueError,DBAPIError) as exc:db.rollback();return type(exc).__name__
        with ThreadPoolExecutor(max_workers=4) as pool:return list(pool.map(run,range(4)))
    def start(self):
        s.approve_plan(self.db,self.topic['id'],self.plan,self.suffix);self.db.commit();tick(self.db);self.db.commit()
        return self.db.scalar(select(ResearchStep).where(ResearchStep.plan_id==self.plan))
    def test_same_key_concurrent_create_and_conflicting_payload(self):
        key=self.suffix+'parallel'
        results=self.parallel(lambda db,i:s.create_topic(db,TopicCreate(project_id=self.project_id, research_kind='new_strategy',question='one'),key))
        self.assertEqual(len({r['id'] for r in results}),1)
        with self.assertRaises(s.ResearchError):s.create_topic(self.db,TopicCreate(project_id=self.project_id, research_kind='new_strategy',question='two'),key)
    def test_concurrent_approval_and_immutable_database_snapshot(self):
        results=self.parallel(lambda db,i:s.approve_plan(db,self.topic['id'],self.plan,'approve-same'))
        self.assertTrue(all(isinstance(r,dict) for r in results),results)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ResearchStep).where(ResearchStep.plan_id==self.plan)),1)
        plan=self.db.get(ResearchPlan,self.plan);plan.spec={**plan.spec,'name':'tampered'}
        with self.assertRaises(DBAPIError):self.db.commit()
        self.db.rollback()
    def test_concurrent_claim_submission_and_cancel_only_target(self):
        step=self.start();trial=self.db.scalar(select(ExperimentTrial).where(ExperimentTrial.experiment_id==step.experiment_id).order_by(ExperimentTrial.ordinal))
        results=self.parallel(lambda db,i:submit_backtest(db,self.topic['id'],step.id,str(trial.id),f'key{i}'))
        self.assertTrue(all(isinstance(r,dict) for r in results),results)
        self.assertEqual(len({r['job_id'] for r in results}),1)
        s.cancel(self.db,self.topic['id'],'backtest',results[0]['run_id'],'cancel-one');self.db.commit()
        others=list(self.db.scalars(select(ExperimentTrial).where(ExperimentTrial.experiment_id==step.experiment_id,ExperimentTrial.id!=trial.id)))
        self.assertTrue(all(t.status=='queued' for t in others))
        self.assertEqual(self.db.get(ResearchTopic,self.topic['id']).status,'running')
    def test_ai_write_conflict_and_budget_serialization(self):
        step=self.start();exp=self.db.get(ResearchExperiment,step.experiment_id);exp.status='waiting_ai';self.db.commit();tick(self.db);self.db.commit()
        task=self.db.scalar(select(AITask).where(AITask.step_id==step.id))
        result=AIResult(version=1,outcome='continue',analysis='approved candidate',candidates=[{'overrides':{'signal.zscore_entry':1.5}}])
        results=self.parallel(lambda db,i:s.submit_result(db,task.id,result,f'ai{i}'))
        self.assertEqual(sum(isinstance(r,dict) for r in results),1,results)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ExperimentTrial).where(ExperimentTrial.experiment_id==step.experiment_id)),8)
