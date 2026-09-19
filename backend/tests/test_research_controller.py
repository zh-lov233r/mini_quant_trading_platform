import copy
from datetime import date
from uuid import uuid4,UUID
from unittest import TestCase
from sqlalchemy import create_engine,select,func
from sqlalchemy.orm import Session
from src.models.tables import (Base,StockBasket,Strategy,ResearchTopic,ResearchPlan,ResearchStep,
    ResearchExperiment,ExperimentTrial,ExperimentCandidate,AITask,BacktestJob,ResearchConclusion)
from src.research import service as s
from src.research.controller import tick
from src.research.schemas import TopicCreate,PlanDraft,AIResult
from src.research.backtests import submit_backtest
from src.services.strategy_registry import build_strategy_catalog


def plan_payload(basket_id,strategy_id=None):
    return {"name":"Volume filter study","hypothesis":"Lower threshold may improve OOS return",
        "strategy_type":"mean_reversion","strategy_id":str(strategy_id) if strategy_id else None,
        "basket_id":str(basket_id),"in_sample":{"startDate":"2024-01-02","endDate":"2024-06-28"},
        "out_of_sample":{"startDate":"2024-07-01","endDate":"2024-12-31"},
        "cost_scenarios":[{"name":"base","slippageBps":1},{"name":"stress","slippageBps":5}],
        "search_policy":{"maxRounds":2,"maxTrials":12,"objectives":[{"metric":"oos_total_return","direction":"maximize"},{"metric":"oos_max_drawdown","direction":"minimize"}]},
        "initial_candidates":[{"overrides":{"signal.zscore_entry":2.0},"rationale":"baseline"}],
        "parameter_space":{"signal.zscore_entry":[1.5,2.0,2.5]}}


class ResearchControllerTests(TestCase):
    def setUp(self):
        self.engine=create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.db=Session(self.engine,expire_on_commit=False)
        self.basket=StockBasket(name="Test",symbols=["AAPL"],status="active")
        params=next(x["defaults"] for x in build_strategy_catalog() if x["strategy_type"]=="mean_reversion")
        self.strategy=Strategy(strategy_key="test",name="Test",strategy_type="mean_reversion",version=1,params=copy.deepcopy(params),status="draft")
        self.db.add_all([self.basket,self.strategy]);self.db.commit()
        self.topic=s.create_topic(self.db,TopicCreate(question="Does volume filtering help?"),"create");self.db.commit()
        self.payload=plan_payload(self.basket.id,self.strategy.id)

    def tearDown(self):self.db.close();self.engine.dispose()
    def save(self):
        result=s.save_plan(self.db,self.topic["id"],PlanDraft.model_validate(self.payload),"save");self.db.commit();return result["plan_id"]
    def start(self):
        identity=self.save();s.approve_plan(self.db,self.topic["id"],identity,"approve");self.db.commit();tick(self.db);self.db.commit()
        return self.db.scalar(select(ResearchStep).where(ResearchStep.sequence==1))
    def finish_round(self,step):
        e=self.db.get(ResearchExperiment,step.experiment_id);e.status="waiting_ai"
        for trial in self.db.scalars(select(ExperimentTrial).where(ExperimentTrial.experiment_id==e.id)):
            trial.status="completed";trial.metrics={"total_return":0.1,"sharpe":1.5,"max_drawdown":0.03}
        self.db.commit();tick(self.db);self.db.commit()
        return self.db.scalar(select(AITask).where(AITask.step_id==step.id))

    def test_create_is_durable_idempotent_and_conflicting_key_fails(self):
        again=s.create_topic(self.db,TopicCreate(question="Does volume filtering help?"),"create")
        self.assertEqual(again["id"],self.topic["id"])
        with self.assertRaisesRegex(s.ResearchError,"different arguments"):
            s.create_topic(self.db,TopicCreate(question="Another"),"create")
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ResearchTopic)),1)

    def test_saving_does_not_compute_and_freezes_current_inputs_at_approval(self):
        plan_id=self.save();self.assertEqual(self.db.scalar(select(func.count()).select_from(ResearchExperiment)),0)
        s.approve_plan(self.db,self.topic["id"],plan_id,"approve");self.db.commit()
        self.basket.symbols=["MSFT"];self.strategy.version=2
        changed=copy.deepcopy(self.strategy.params);changed["signal"]["zscore_entry"]=4.0;self.strategy.params=changed;self.db.commit()
        tick(self.db);self.db.commit()
        e=self.db.scalar(select(ResearchExperiment));self.assertEqual(e.run_manifest["universe"]["symbols"],["AAPL"])
        self.assertEqual(e.run_manifest["baseParams"]["signal"]["zscore_entry"],2.0)
        self.assertEqual(e.run_manifest["strategyVersion"],1)
        with self.assertRaises(s.ResearchError):s.save_plan(self.db,self.topic["id"],PlanDraft.model_validate(self.payload),"revision")

    def test_restart_does_not_duplicate_experiment_or_ai_task(self):
        step=self.start();tick(self.db);self.db.commit()
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ResearchExperiment)),1)
        task=self.finish_round(step);tick(self.db);self.db.commit()
        self.assertEqual(self.db.scalar(select(func.count()).select_from(AITask).where(AITask.step_id==step.id)),1)
        self.db.close();self.db=Session(self.engine,expire_on_commit=False)
        self.assertEqual(s.get_context(self.db,self.topic["id"])["task"]["id"],task.id)

    def test_submit_returns_one_job_and_keeps_frozen_params(self):
        step=self.start();trial=self.db.scalar(select(ExperimentTrial).order_by(ExperimentTrial.ordinal))
        args=(self.topic["id"],step.id,str(trial.id),"submit")
        first=submit_backtest(self.db,*args);self.db.commit();again=submit_backtest(self.db,*args)
        self.assertEqual(first,again);self.assertEqual(first["status"],"queued")
        self.assertEqual(self.db.scalar(select(func.count()).select_from(BacktestJob)),1)
        job=self.db.get(BacktestJob,UUID(first["job_id"]))
        self.assertEqual(job.payload["runtime_params_override"]["signal"]["zscore_entry"],2.0)
        self.assertEqual(job.payload["slippage_bps"],1.0)

    def test_next_round_is_limited_to_approved_space_and_budget(self):
        step=self.start();task=self.finish_round(step)
        bad=AIResult(version=1,outcome="continue",analysis="Try more",candidates=[{"overrides":{"signal.zscore_entry":3.0}}])
        with self.assertRaises(s.ResearchError):s.submit_result(self.db,task.id,bad,"bad")
        self.db.rollback()
        good=AIResult(version=1,outcome="continue",analysis="Try allowed",candidates=[{"overrides":{"signal.zscore_entry":1.5}}])
        s.submit_result(self.db,task.id,good,"good");self.db.commit()
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ExperimentTrial)),8)
        self.assertEqual(self.db.get(ResearchTopic,self.topic["id"]).status,"running")

    def test_ai_failure_retains_evidence_and_increments_version(self):
        step=self.start();task=self.finish_round(step)
        result=AIResult(version=1,outcome="blocked",analysis="Unavailable",error_code="codex_unavailable")
        s.submit_result(self.db,task.id,result,"blocked");self.db.commit()
        self.assertEqual(task.version,2);self.assertEqual(self.db.scalar(select(func.count()).select_from(ExperimentTrial)),4)
        with self.assertRaises(s.ResearchError):s.submit_result(self.db,task.id,result,"stale")

    def test_cancellation_rejects_late_callback_but_preserves_trials(self):
        step=self.start();task=self.finish_round(step)
        s.cancel(self.db,self.topic["id"],"topic",self.topic["id"],"cancel");self.db.commit()
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ExperimentTrial)),4)
        with self.assertRaises(s.ResearchError):
            s.submit_result(self.db,task.id,AIResult(version=1,outcome="conclude",analysis="Done",evidence_refs=[f"quant://experiment/{step.experiment_id}/summary"]),"late")

    def test_cited_conclusion_is_saved_and_foreign_evidence_is_rejected(self):
        step=self.start();task=self.finish_round(step)
        with self.assertRaises(s.ResearchError):
            s.submit_result(self.db,task.id,AIResult(version=1,outcome="conclude",analysis="Done",evidence_refs=[f"quant://backtest/{uuid4()}/summary"]),"bad")
        self.db.rollback()
        s.submit_result(self.db,task.id,AIResult(version=1,outcome="conclude",analysis="Evidence is inconclusive",evidence_refs=[f"quant://experiment/{step.experiment_id}/summary"]),"conclude");self.db.commit()
        self.assertEqual(self.db.scalar(select(ResearchConclusion)).text,"Evidence is inconclusive")
        self.assertEqual(self.db.get(ResearchTopic,self.topic["id"]).status,"completed")

    def test_sealed_window_is_not_bypassed_by_another_topic(self):
        self.payload["sealed_holdout"]={"startDate":"2025-01-02","endDate":"2025-06-30"}
        self.start()
        with self.assertRaises(s.ResearchError):s.guard_window(self.db,date(2025,2,1),date(2025,2,28))
        with self.assertRaises(s.ResearchError):
            other=s.create_topic(self.db,TopicCreate(question="Other"),"other");self.db.flush()
            payload=copy.deepcopy(self.payload);payload["out_of_sample"]={"startDate":"2025-01-01","endDate":"2025-03-31"};payload["sealed_holdout"]=None
            s.validate_plan(self.db,other["id"],PlanDraft.model_validate(payload))

    def test_parameter_and_nested_execution_injection_rejected(self):
        payload=copy.deepcopy(self.payload);payload["cost_scenarios"][0]["submit_orders"]=True
        with self.assertRaises(ValueError):PlanDraft.model_validate(payload)
        payload=copy.deepcopy(self.payload);payload["parameter_space"]={"execution.order_type":[1]}
        with self.assertRaises(ValueError):s.validate_plan(self.db,self.topic["id"],PlanDraft.model_validate(payload))

    def test_sr_integer_search_space_validates_and_survives_saved_plan(self):
        payload=copy.deepcopy(self.payload)
        payload.update(strategy_type='support_resistance',strategy_id=None,
            parameter_space={f'signal.pivot_{side}_bars':[1,2,3,5,8] for side in ('left','right')},
            initial_candidates=[{'overrides':{'signal.pivot_left_bars':3,'signal.pivot_right_bars':3}}])
        draft=PlanDraft.model_validate(payload)
        snapshot=s.validate_plan(self.db,self.topic['id'],draft)
        self.assertEqual(snapshot['initial_trial_count'],4)
        saved=s.save_plan(self.db,self.topic['id'],draft,'sr-integers');self.db.commit()
        plan=self.db.get(ResearchPlan,saved['plan_id'])
        restored=PlanDraft.model_validate(plan.spec)
        for values in restored.parameter_space.values():
            self.assertEqual(values,[1,2,3,5,8])
            self.assertTrue(all(type(value) is int for value in values))
        self.assertIsNone(plan.approved_at)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(BacktestJob)),0)
        for invalid in (1.5,True,'1'):
            with self.subTest(invalid=invalid):
                payload['parameter_space']['signal.pivot_left_bars']=[invalid]
                with self.assertRaisesRegex(ValueError,'must be an integer'):
                    s.validate_plan(self.db,self.topic['id'],PlanDraft.model_validate(payload))

    def test_engineering_handoff_requires_user_approval_and_runs_no_code(self):
        step=self.start();task=self.finish_round(step)
        result=AIResult(version=1,outcome='engineering',analysis='Investigate a native implementation issue in an isolated worktree.',evidence_refs=[f'quant://experiment/{step.experiment_id}/summary'])
        s.submit_result(self.db,task.id,result,'engineering');self.db.commit()
        self.assertEqual(self.db.get(ResearchTopic,self.topic['id']).status,'waiting_user')
        approved=s.approve_engineering(self.db,self.topic['id'],task.id,'approve-handoff');self.db.commit()
        self.assertEqual(approved['version'],2)
        self.assertIn('worktree',approved['handoff']['workflow'])
        self.assertEqual(self.db.scalar(select(func.count()).select_from(BacktestJob)),0)

    def test_missing_source_is_explicit_and_cannot_be_cited(self):
        source=s.create_topic(self.db,TopicCreate(question='Source test',source_type='strategy',source_id=self.strategy.id),'source');self.db.commit()
        self.db.delete(self.strategy);self.db.commit()
        detail=s.topic_detail(self.db,source['id'])
        self.assertFalse(detail['source']['available'])
        self.assertEqual(detail['source']['version'],1)
        with self.assertRaises(s.ResearchError):s.validate_evidence(self.db,source['id'],[detail['source']['uri']])

    def test_sealed_holdout_freezes_champion_and_spends_only_reserved_trials(self):
        self.payload['sealed_holdout']={'startDate':'2025-01-01','endDate':'2025-03-31'}
        step=self.start();task=self.finish_round(step)
        candidate=self.db.scalar(select(ExperimentCandidate).where(ExperimentCandidate.experiment_id==step.experiment_id))
        candidate.pareto_rank=1;self.db.commit()
        s.submit_result(self.db,task.id,AIResult(version=1,outcome='conclude',analysis='Freeze this candidate.',evidence_refs=[f'quant://experiment/{step.experiment_id}/summary']),'freeze');self.db.commit()
        tick(self.db);self.db.commit()
        holdout=self.db.scalar(select(ResearchStep).where(ResearchStep.step_type=='holdout'))
        self.assertEqual(holdout.status,'running')
        self.assertEqual(holdout.output_manifest['champion_hash'],candidate.params_hash)
        trials=list(self.db.scalars(select(ExperimentTrial).where(ExperimentTrial.experiment_id==holdout.experiment_id)))
        self.assertEqual(len(trials),2)
        self.assertTrue(all(t.window_start==date(2025,1,1) for t in trials))
        s.guard_window(self.db,date(2025,1,1),date(2025,3,31))

    def test_plan_requires_ordered_windows_cost_stress_and_bounded_duration(self):
        for change in [
            {'out_of_sample':self.payload['in_sample']},
            {'cost_scenarios':self.payload['cost_scenarios'][:1]},
            {'stop_policy':{'maxDurationSeconds':30}},
        ]:
            with self.assertRaises(ValueError):PlanDraft.model_validate({**self.payload,**change})

    def test_cancelling_all_submitted_jobs_finalizes_without_stalling_controller(self):
        step=self.start()
        for trial in self.db.scalars(select(ExperimentTrial).where(ExperimentTrial.experiment_id==step.experiment_id)):
            job=submit_backtest(self.db,self.topic['id'],step.id,str(trial.id),str(trial.id));self.db.commit()
            s.cancel(self.db,self.topic['id'],'backtest',job['run_id'],'cancel:'+str(trial.id));self.db.commit()
        self.assertEqual(self.db.get(ResearchExperiment,step.experiment_id).status,'failed')
        tick(self.db);self.db.commit()
        self.assertEqual(self.db.get(ResearchTopic,self.topic['id']).status,'waiting_ai')

    def test_runtime_builder_uses_frozen_parameters_without_reading_later_configuration(self):
        from src.services.strategy_registry import build_runtime_payload
        frozen=copy.deepcopy(self.strategy.params)
        self.strategy.params={'invalid_later_configuration':True}
        runtime=build_runtime_payload(self.strategy,params_override=frozen)
        self.assertEqual(runtime['params']['signal']['zscore_entry'],2.0)

    def test_unknown_ai_task_returns_structured_not_found_from_http_boundary(self):
        from src.research.api import result
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as caught:
            result(UUID(self.topic['id']),uuid4(),AIResult(version=1,outcome='blocked',analysis='Unavailable',error_code='codex_unavailable'),db=self.db,idempotency_key='missing-task')
        self.assertEqual(caught.exception.status_code,404)
        self.assertEqual(caught.exception.detail['error_code'],'not_found')

    def test_expired_plan_cannot_extend_computation_after_ai_wait(self):
        from datetime import UTC, datetime, timedelta
        from unittest.mock import patch
        step=self.start();task=self.finish_round(step)
        with patch('src.research.service.datetime') as clock:
            clock.now.return_value=datetime.now(UTC)+timedelta(hours=2)
            with self.assertRaisesRegex(s.ResearchError,'duration has elapsed'):
                s.submit_result(self.db,task.id,AIResult(version=1,outcome='continue',analysis='Retry',candidates=[{'overrides':{'signal.zscore_entry':1.5}}]),'expired')
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ExperimentTrial)),4)

    def test_large_ai_history_stays_bounded_and_approval_activity_is_visible(self):
        self.start()
        for _ in range(12):
            self.db.add(AITask(topic_id=self.topic['id'],task_type='analyze',executor_type='external_codex',status='completed',version=1,context_manifest={},requested_output_schema={},result={'outcome':'continue','analysis':'x'*12000}))
        self.db.commit()
        detail=s.topic_detail(self.db,self.topic['id'])
        self.assertEqual(len(detail['ai_tasks']),10)
        self.assertTrue(all(t['result']['analysis_truncated'] for t in detail['ai_tasks']))
        self.assertTrue(any(event['tool']=='approve_plan' for event in detail['activity']))
