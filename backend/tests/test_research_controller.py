from backend.tests.research_fixtures import create_project
import copy
from datetime import date
from uuid import uuid4,UUID
from unittest import TestCase
from unittest.mock import patch
from sqlalchemy import create_engine,select,func
from sqlalchemy.orm import Session
from src.models.tables import (Base,StockBasket,Strategy,ResearchTopic,ResearchPlan,ResearchStep,
    ResearchExperiment,ExperimentTrial,ExperimentCandidate,AITask,BacktestJob,ResearchConclusion)
from src.research import service as s
from src.research.controller import tick
from src.research.schemas import TopicCreate,PlanDraft,AIResult
from src.research.backtests import submit_backtest
from src.services.strategy_registry import build_strategy_catalog
from src.services.adaptive_research_service import finalize_adaptive_round_if_ready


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
        # These state-machine tests do not execute market IO; PostgreSQL/native tests do.
        frozen = patch('src.research.service.freeze_universe', side_effect=lambda db, draft, universe: {**universe, 'instrumentIds': [1]})
        frozen.start(); self.addCleanup(frozen.stop)
        preflight = patch('src.research.preflight.check_plan', return_value={
            'status': 'ready', 'checked_at': '2026-10-04T00:00:00+00:00', 'checks': [],
            'latest_observed_date': '2024-12-31', 'latest_research_ready_date': '2024-12-31',
            'scope_fingerprint': 'synthetic-state-machine-inputs'})
        self.preflight = preflight.start(); self.addCleanup(preflight.stop)
        prepared = patch('src.research.artifact_dataset.prepared_for_experiment', return_value=None)
        prepared.start(); self.addCleanup(prepared.stop)
        self.engine=create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.db=Session(self.engine,expire_on_commit=False)
        self.basket=StockBasket(name="Test",symbols=["AAPL"],status="active")
        params=next(x["defaults"] for x in build_strategy_catalog() if x["strategy_type"]=="mean_reversion")
        # SQLite assigns numeric affinity to UUID. A random ID containing just
        # digits and an exponent can otherwise come back as a float.
        self.strategy=Strategy(id=UUID("83a3ee7d-49c4-4467-b6d3-9c1fcc37f158"),strategy_key="test",name="Test",strategy_type="mean_reversion",version=1,params=copy.deepcopy(params),status="draft")
        self.strategy.algorithm_revision=next(x['algorithm_revision'] for x in build_strategy_catalog() if x['strategy_type']=='mean_reversion')
        self.db.add_all([self.basket,self.strategy]);self.db.commit()
        self.project_id = create_project(self.db)
        self.topic=s.create_topic(self.db,TopicCreate(project_id=self.project_id, research_kind='new_strategy',question="Does volume filtering help?"),"create");self.db.commit()
        self.payload=plan_payload(self.basket.id,self.strategy.id)

    def tearDown(self):self.db.close();self.engine.dispose()
    def save(self):
        result=s.save_plan(self.db,self.topic["id"],PlanDraft.model_validate(self.payload),"save");self.db.commit();return result["plan_id"]
    def start(self):
        identity=self.save();s.approve_plan(self.db,self.topic["id"],identity,"approve");self.db.commit();tick(self.db);self.db.commit()
        return self.db.scalar(select(ResearchStep).where(ResearchStep.sequence==1))
    def finish_round(self,step):
        e=self.db.get(ResearchExperiment,step.experiment_id)
        for trial in self.db.scalars(select(ExperimentTrial).where(ExperimentTrial.experiment_id==e.id)):
            trial.status="completed";trial.metrics={"total_return":0.1,"sharpe":1.5,"max_drawdown":0.03}
        self.db.flush();finalize_adaptive_round_if_ready(self.db,e)
        self.db.commit();tick(self.db);self.db.commit()
        return self.db.scalar(select(AITask).where(AITask.step_id==step.id))

    def test_batch_reserves_verification_and_blocks_partial_winner(self):
        self.payload["batch_search"] = {"mode":"exact"}
        self.payload["search_policy"].update(maxRounds=1,maxTrials=101)
        self.payload["parameter_space"] = {"signal.zscore_entry":[1.,1.5,2.,2.5,3.],
                                           "signal.min_strength_score":[0,5,10,15,20]}
        step = self.start()
        self.assertEqual(step.status,"running",step.error_detail)
        exp = self.db.get(ResearchExperiment, step.experiment_id)
        trials = list(self.db.scalars(select(ExperimentTrial)))
        self.assertEqual(len(trials),100)
        for trial in trials:
            trial.status = "completed"
        trials[-1].status = "failed"
        self.db.flush()
        finalize_adaptive_round_if_ready(self.db,exp)
        self.db.commit()
        tick(self.db)
        self.assertEqual(step.error_code,"batch_incomplete")

    def test_exact_grid_is_not_limited_by_manual_round(self):
        self.payload["batch_search"] = {"mode":"exact"}
        self.payload["parameter_space"] = {"signal.zscore_entry":[1.,1.5,2.,2.5,3.,3.5,3.5]}
        self.payload["search_policy"].update(maxRounds=1,maxTrials=24)
        with self.assertRaisesRegex(s.ResearchError,"short by 1"):
            s.validate_plan(self.db,self.topic["id"],PlanDraft.model_validate(self.payload))
        self.payload["search_policy"]["maxTrials"] = 25
        step = self.start()
        self.assertEqual(step.status,"running",step.error_detail)
        self.assertEqual(len(list(self.db.scalars(select(ExperimentTrial)))),24)
        tick(self.db)
        self.assertEqual(len(list(self.db.scalars(select(ExperimentTrial)))),24)

    def test_replay_rechecks_approved_topic_and_seals_before_idempotency(self):
        from src.codex.scope import actor
        from src.models.tables import StrategyRun
        from src.research.backtests import enqueue_trial, replay_backtest

        step = self.start()
        experiment = self.db.get(ResearchExperiment, step.experiment_id)
        trial = self.db.scalar(select(ExperimentTrial).where(ExperimentTrial.experiment_id == experiment.id))
        job = enqueue_trial(self.db, trial, experiment)
        run = self.db.get(StrategyRun, job.run_id)
        run.status = job.status = trial.status = "completed"
        self.db.commit()
        args = self.db, self.topic["id"], run.id, "replay"
        with self.assertRaises(s.ResearchError) as error:
            replay_backtest(*args)
        self.assertEqual(error.exception.status, 403)
        token = actor.set({"human": True})
        self.addCleanup(actor.reset, token)
        with self.assertRaises(s.ResearchError) as error:
            replay_backtest(self.db, str(uuid4()), run.id, "replay")
        self.assertEqual(error.exception.status, 404)
        with patch("src.research.backtests.guard_replay_windows"), patch(
                "src.research.backtests.replay_run", return_value={"matched": True}) as worker:
            first = replay_backtest(*args)
            self.db.commit()
            self.assertEqual(replay_backtest(*args), first)
            with patch("src.services.research_read_service.sealed_windows",
                       return_value=[(trial.window_start, trial.window_end)]):
                with self.assertRaises(s.ResearchError) as error:
                    replay_backtest(*args)
                self.assertEqual(error.exception.code, "sealed_holdout")
            worker.assert_called_once_with(run)

    def test_create_is_durable_idempotent_and_conflicting_key_fails(self):
        again=s.create_topic(self.db,TopicCreate(project_id=self.project_id, research_kind='new_strategy',question="Does volume filtering help?"),"create")
        self.assertEqual(again["id"],self.topic["id"])
        with self.assertRaisesRegex(s.ResearchError,"different arguments"):
            s.create_topic(self.db,TopicCreate(project_id=self.project_id, research_kind='new_strategy',question="Another"),"create")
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
        self.assertEqual(job.payload['persist_level'], 'summary')

    def test_approved_persist_level_reaches_experiment_job_and_run_snapshot(self):
        from src.models.tables import StrategyRun
        for level in ('trades', 'full'):
            with self.subTest(level=level):
                topic = s.create_topic(self.db, TopicCreate(project_id=self.project_id,
                    research_kind='new_strategy', question=f'Persist {level}'), f'create-{level}')
                self.db.commit()
                payload = {**copy.deepcopy(self.payload), 'persist_level': level}
                saved = s.save_plan(self.db, topic['id'], PlanDraft.model_validate(payload), f'save-{level}')
                self.db.commit()
                s.approve_plan(self.db, topic['id'], saved['plan_id'], f'approve-{level}')
                self.db.commit(); tick(self.db); self.db.commit()
                step = self.db.scalar(select(ResearchStep).where(ResearchStep.plan_id == saved['plan_id']))
                experiment = self.db.get(ResearchExperiment, step.experiment_id)
                self.assertEqual(self.db.get(ResearchPlan, step.plan_id).spec['persist_level'], level)
                self.assertEqual(experiment.spec['persistLevel'], level)
                trial = self.db.scalar(select(ExperimentTrial).where(ExperimentTrial.experiment_id == experiment.id))
                result = submit_backtest(self.db, topic['id'], step.id, str(trial.id), f'submit-{level}')
                self.db.commit()
                job = self.db.get(BacktestJob, UUID(result['job_id']))
                run = self.db.get(StrategyRun, job.run_id)
                self.assertEqual(job.payload['persist_level'], level)
                self.assertEqual(run.config_snapshot['run_options']['persist_level'], level)

    def test_human_can_revise_only_unapproved_plan_persistence_idempotently(self):
        from src.codex.scope import actor
        from src.models.tables import CodexConversation
        from src.research import api
        from src.research.schemas import PlanPersistLevelInput
        from fastapi import HTTPException
        original_id = self.save()
        original = self.db.get(ResearchPlan, original_id)
        original_spec = copy.deepcopy(original.spec)
        self.db.add(CodexConversation(id=self.topic['id'], topic_id=self.topic['id'], driver='platform_codex'))
        self.db.commit()
        with self.assertRaisesRegex(s.ResearchError, 'controlled by platform Codex'):
            s.save_plan(self.db, self.topic['id'], PlanDraft.model_validate(original_spec), 'untrusted-edit')
        self.db.rollback()
        args = (UUID(self.topic['id']), UUID(original_id), PlanPersistLevelInput(persist_level='full'))
        saved = api.save_persist_level(*args, db=self.db, idempotency_key='human-persist')
        self.assertEqual(api.save_persist_level(*args, db=self.db, idempotency_key='human-persist'), saved)
        revised = self.db.get(ResearchPlan, saved['plan_id'])
        self.assertEqual(revised.spec, {**original_spec, 'persist_level': 'full'})
        self.assertEqual(original.spec, original_spec)
        self.assertIsNone(revised.approved_at)
        self.assertIsNone(actor.get())
        with self.assertRaisesRegex(s.ResearchError, 'controlled by platform Codex'):
            s.save_plan_persist_level(self.db, self.topic['id'], original_id, 'full', 'human-persist')
        self.db.rollback()
        with self.assertRaises(HTTPException) as stale:
            api.save_persist_level(*args, db=self.db, idempotency_key='stale-persist')
        self.assertEqual(stale.exception.status_code, 409)
        s.approve_plan(self.db, self.topic['id'], revised.id, 'approve-revised')
        self.db.commit()
        with self.assertRaises(HTTPException) as approved:
            api.save_persist_level(UUID(self.topic['id']), UUID(revised.id),
                PlanPersistLevelInput(persist_level='summary'), db=self.db, idempotency_key='approved-persist')
        self.assertEqual(approved.exception.status_code, 409)

    def test_artifact_plan_rejects_detail_revision_and_invalid_stored_approval(self):
        from fastapi import HTTPException
        from src.research import api
        from src.research.schemas import PlanPersistLevelInput
        plan_id = self.save()
        plan = self.db.get(ResearchPlan, plan_id)
        plan.spec = {**plan.spec, 'runtime_artifact_id': str(uuid4())}
        self.db.commit()
        with self.assertRaises(HTTPException) as rejected:
            api.save_persist_level(UUID(self.topic['id']), UUID(plan_id),
                PlanPersistLevelInput(persist_level='full'), db=self.db, idempotency_key='artifact-full')
        self.assertEqual(rejected.exception.status_code, 422)
        self.assertIn('only persist_level=summary', rejected.exception.detail['message'])
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ResearchPlan)), 1)
        plan = self.db.get(ResearchPlan, plan_id)
        plan.spec = {**plan.spec, 'persist_level': 'full'}
        self.db.commit()
        with self.assertRaisesRegex(ValueError, 'only persist_level=summary'):
            s.approve_plan(self.db, self.topic['id'], plan_id, 'artifact-approve')
        self.db.rollback()
        self.assertIsNone(self.db.get(ResearchPlan, plan_id).approved_at)

    def test_persistence_revision_preserves_exact_knowledge_and_rejects_withdrawal(self):
        from datetime import UTC, datetime
        from fastapi import HTTPException
        from src.knowledge.models import KnowledgeItem, KnowledgeRevision
        from src.research import api
        from src.research.schemas import PlanPersistLevelInput
        original_id = self.save()
        original = self.db.get(ResearchPlan, original_id)
        item = KnowledgeItem(kind='lesson', current_revision=2, published_revision=2)
        self.db.add(item); self.db.flush()
        for revision, status, fingerprint in ((1, 'superseded', 'a' * 64), (2, 'published', 'b' * 64)):
            self.db.add(KnowledgeRevision(item_id=item.id, revision=revision, status=status,
                title='Costs', summary='Frozen evidence', content='Use approved costs.',
                source_fingerprint=fingerprint, sources=[]))
        refs = [{'id': item.id, 'revision': 1, 'source_fingerprint': 'a' * 64,
            'read_ranges': [[0, 4], [8, 12]]}]
        original.snapshot = {**original.snapshot, 'knowledge_refs': copy.deepcopy(refs)}
        self.db.commit()
        result = api.save_persist_level(UUID(self.topic['id']), UUID(original_id),
            PlanPersistLevelInput(persist_level='trades'), db=self.db, idempotency_key='keep-knowledge')
        revised = self.db.get(ResearchPlan, result['plan_id'])
        self.assertEqual(revised.snapshot['knowledge_refs'], refs)
        self.assertEqual(original.snapshot['knowledge_refs'], refs)
        self.assertIsNot(revised.snapshot['knowledge_refs'], original.snapshot['knowledge_refs'])
        self.assertIsNot(revised.snapshot['knowledge_refs'][0]['read_ranges'],
            original.snapshot['knowledge_refs'][0]['read_ranges'])
        item.withdrawn_at = datetime.now(UTC)
        self.db.commit()
        with self.assertRaises(HTTPException) as rejected:
            api.save_persist_level(UUID(self.topic['id']), UUID(revised.id),
                PlanPersistLevelInput(persist_level='full'), db=self.db, idempotency_key='withdrawn-knowledge')
        self.assertEqual(rejected.exception.detail['error_code'], 'knowledge_unpublished')
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ResearchPlan)), 2)
        self.assertEqual(self.db.get(ResearchTopic, self.topic['id']).current_plan_id, revised.id)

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

    def test_superseded_lab_ledger_is_stale_but_still_visible(self):
        from src.models.tables import ParameterExploration
        from src.services.exploration_catalog import visible_rows

        lab = dict(conditions={"start": "2018-01-01", "end": "2020-12-31"},
                   origins=[{"name": "original"}], params={}, metrics={}, ledger="old",
                   audit={"validation": "replay", "superseded_by": "corrected"})
        self.db.add(ParameterExploration(key="original", lab=lab))
        self.db.flush()
        row = next(visible_rows(self.db, "original"))
        self.assertTrue(row["stale"])
        self.assertEqual(row["audit"]["superseded_by"], "corrected")

    def test_cited_screening_is_bound_to_this_experiment_and_respects_manual_review(self):
        from src.models.tables import ParameterExploration
        from src.services.exploration_catalog import visible_rows, review
        from uuid import uuid4
        step = self.start()
        task = self.finish_round(step)
        trials = list(self.db.scalars(select(ExperimentTrial).where(ExperimentTrial.experiment_id == step.experiment_id)))
        for trial in trials:
            trial.metrics = {**trial.metrics, "exploration": {"key": trial.id.hex}}
            self.db.add(ParameterExploration(key=trial.id.hex, trial_id=trial.id))
        self.db.commit()
        def result(candidate_id):
            return AIResult(version=task.version, outcome="conclude", analysis="Excluded by stress review",
                evidence_refs=[f"quant://experiment/{step.experiment_id}/summary"],
                screening=[dict(candidate_id=candidate_id, decision="reject", reason="stress limit")])
        with self.assertRaisesRegex(s.ResearchError, "distinct completed"):
            s.submit_result(self.db, task.id, result(uuid4()), "unrelated")
        self.db.rollback()
        s.submit_result(self.db, task.id, result(trials[0].candidate_id), "judged")
        self.db.commit()
        key = trials[0].id.hex
        self.assertEqual(next(visible_rows(self.db, key))["decision"], "reject")
        review(self.db, key, "keep", "manual")
        self.assertEqual(next(visible_rows(self.db, key))["decision"], "keep")
        review(self.db, key, "pending", None)
        self.assertEqual(next(visible_rows(self.db, key))["reason"], "stress limit")

    def test_cited_conclusion_is_saved_and_foreign_evidence_is_rejected(self):
        step=self.start();task=self.finish_round(step)
        with self.assertRaises(s.ResearchError):
            s.submit_result(self.db,task.id,AIResult(version=1,outcome="conclude",analysis="Done",evidence_refs=[f"quant://backtest/{uuid4()}/summary"]),"bad")
        self.db.rollback()
        s.submit_result(self.db,task.id,AIResult(version=1,outcome="conclude",analysis="Evidence is inconclusive",evidence_refs=[f"quant://experiment/{step.experiment_id}/summary"]),"conclude");self.db.commit()
        self.assertEqual(self.db.scalar(select(ResearchConclusion)).text,"Evidence is inconclusive")
        self.assertEqual(self.db.get(ResearchTopic,self.topic["id"]).status,"completed")

    def test_undefined_objective_concludes_insufficient_evidence_without_opening_holdout(self):
        self.payload['sealed_holdout']={'startDate':'2025-01-01','endDate':'2025-03-31'}
        self.payload['search_policy']['objectives'][0]['metric']='oos_sharpe'
        step=self.start()
        experiment=self.db.get(ResearchExperiment,step.experiment_id)
        trials=list(self.db.scalars(select(ExperimentTrial).where(ExperimentTrial.experiment_id==experiment.id)))
        for trial in trials:
            trial.status='completed'
            trial.metrics={'total_return':0.0,'sharpe':None,'max_drawdown':0.0,
                'metric_unavailable_reasons':{'sharpe':'zero_return_variance'}}
        self.db.flush();finalize_adaptive_round_if_ready(self.db,experiment);self.db.commit()
        self.assertEqual(experiment.status,'completed')
        self.assertEqual(experiment.run_manifest['termination']['reason'],'no_valid_candidates')
        self.assertNotIn('technical_failure',experiment.run_manifest)
        tick(self.db);self.db.commit()
        task=self.db.scalar(select(AITask).where(AITask.step_id==step.id))
        evidence=[f'quant://experiment/{experiment.id}/summary']
        result=AIResult(version=1,outcome='conclude',analysis='The strategy is effective.',evidence_refs=evidence)
        s.submit_result(self.db,task.id,result,'undefined-conclude');self.db.commit()
        tick(self.db);self.db.commit()
        conclusion=self.db.scalar(select(ResearchConclusion))
        self.assertTrue(conclusion.text.startswith('Insufficient evidence:'))
        self.assertEqual(conclusion.evidence_refs,evidence)
        self.assertEqual(task.result['analysis'],result.analysis)
        self.assertEqual(step.output_manifest['conclusion']['status'],'insufficient_evidence')
        self.assertEqual(self.db.get(ResearchTopic,self.topic['id']).status,'completed')
        holdout=self.db.scalar(select(ResearchStep).where(ResearchStep.step_type=='holdout'))
        self.assertEqual(holdout.status,'cancelled')
        self.assertEqual(holdout.output_manifest['not_opened_reason'],'insufficient_evidence')
        self.assertNotIn('opened_at',holdout.output_manifest)
        self.assertIsNone(holdout.experiment_id)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ExperimentTrial)),len(trials))
        with self.assertRaises(s.ResearchError):
            s.guard_window(self.db,date(2025,1,1),date(2025,3,31))

    def test_technical_failure_rejects_old_review_callbacks(self):
        self.payload['sealed_holdout']={'startDate':'2025-01-01','endDate':'2025-03-31'}
        step=self.start();task=self.finish_round(step)
        experiment=self.db.get(ResearchExperiment,step.experiment_id)
        experiment.run_manifest={**experiment.run_manifest,'technical_failure':{
            'error_code':'benchmark_data_incomplete','message':'Frozen benchmark is invalid'}}
        step.status='blocked';self.db.get(ResearchTopic,self.topic['id']).status='waiting_user'
        self.db.commit()
        for outcome in ('conclude','blocked','engineering'):
            with self.subTest(outcome=outcome),self.assertRaises(s.ResearchError) as caught:
                s.submit_result(self.db,task.id,AIResult(version=1,outcome=outcome,analysis='Late review',
                    error_code='codex_unavailable' if outcome == 'blocked' else None,
                    evidence_refs=[f'quant://experiment/{experiment.id}/summary']),f'late-{outcome}')
            self.assertEqual(caught.exception.code,'research_technical_failure')
        self.assertIsNone(self.db.scalar(select(ResearchConclusion)))
        self.assertEqual(self.db.get(ResearchTopic,self.topic['id']).status,'waiting_user')
        self.assertEqual(task.status,'waiting_external')
        self.assertEqual(self.db.scalar(select(ResearchStep).where(ResearchStep.step_type=='holdout')).status,'pending')

    def test_sealed_window_is_not_bypassed_by_another_topic(self):
        self.payload["sealed_holdout"]={"startDate":"2025-01-02","endDate":"2025-06-30"}
        self.start()
        with self.assertRaises(s.ResearchError):s.guard_window(self.db,date(2025,2,1),date(2025,2,28))
        with self.assertRaises(s.ResearchError):
            other=s.create_topic(self.db,TopicCreate(project_id=self.project_id, research_kind='new_strategy',question="Other"),"other");self.db.flush()
            payload=copy.deepcopy(self.payload);payload["out_of_sample"]={"startDate":"2025-01-01","endDate":"2025-03-31"};payload["sealed_holdout"]=None
            s.validate_plan(self.db,other["id"],PlanDraft.model_validate(payload))

    def test_unapproved_replacement_does_not_remove_latest_approved_seal(self):
        self.payload['sealed_holdout']={'startDate':'2025-01-01','endDate':'2025-03-31'}
        step=self.start();approved=self.db.get(ResearchPlan,step.plan_id)
        draft=ResearchPlan(topic_id=approved.topic_id,revision=approved.revision+1,
            spec=copy.deepcopy(approved.spec),snapshot=copy.deepcopy(approved.snapshot))
        self.db.add(draft);self.db.flush()
        self.db.get(ResearchTopic,approved.topic_id).current_plan_id=draft.id;self.db.commit()
        with self.assertRaises(s.ResearchError):s.guard_window(self.db,date(2025,1,1),date(2025,3,31))
        draft.approved_at=approved.approved_at
        self.db.add(ResearchStep(topic_id=approved.topic_id,plan_id=draft.id,sequence=2,
            step_type='holdout',executor_type='quant',status='running',output_manifest={'opened_at':approved.approved_at.isoformat()}))
        self.db.commit()
        s.guard_window(self.db,date(2025,1,1),date(2025,3,31))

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

    def test_engineering_proposal_waits_for_specification_and_runs_no_code(self):
        step=self.start();task=self.finish_round(step)
        result=AIResult(version=1,outcome='engineering',analysis='Investigate a native implementation issue in an isolated worktree.',evidence_refs=[f'quant://experiment/{step.experiment_id}/summary'])
        s.submit_result(self.db,task.id,result,'engineering');self.db.commit()
        self.assertEqual(self.db.get(ResearchTopic,self.topic['id']).status,'waiting_user')
        self.assertEqual(self.db.scalar(select(func.count()).select_from(BacktestJob)),0)

    def test_missing_source_is_explicit_and_cannot_be_cited(self):
        source=s.create_topic(self.db,TopicCreate(project_id=self.project_id, research_kind='new_strategy',question='Source test',source_type='strategy',source_id=self.strategy.id),'source');self.db.commit()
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
        # An earlier approved revision remains audit evidence, but cannot reseal its replacement.
        current=self.db.get(ResearchPlan,step.plan_id)
        old=ResearchPlan(topic_id=current.topic_id,revision=0,spec=copy.deepcopy(current.spec),
            snapshot=copy.deepcopy(current.snapshot),approved_at=current.approved_at)
        self.db.add(old);self.db.flush()
        self.db.add(ResearchStep(topic_id=current.topic_id,plan_id=old.id,sequence=2,
            step_type='holdout',executor_type='quant',status='pending'));self.db.commit()
        with self.assertRaises(s.ResearchError):s.guard_window(self.db,date(2025,1,1),date(2025,3,31))
        def preflight(db,draft,snapshot,**kwargs):
            if kwargs.get('holdout'):
                opened=db.scalar(select(ResearchStep).where(ResearchStep.plan_id==current.id,ResearchStep.step_type=='holdout'))
                self.assertEqual(opened.output_manifest['source_candidate_id'],str(candidate.id))
                self.assertEqual(opened.output_manifest['champion_params'],candidate.params)
                self.assertEqual(opened.output_manifest['pareto_rank'],1)
                self.assertEqual(opened.output_manifest['objective_values'],{
                    item.metric:candidate.aggregate_metrics[item.metric] for item in draft.search_policy.objectives})
                s.guard_window(db,date(2025,1,1),date(2025,3,31))
            return self.preflight.return_value
        self.preflight.side_effect=preflight
        s.submit_result(self.db,task.id,AIResult(version=1,outcome='conclude',analysis='Freeze this candidate.',evidence_refs=[f'quant://experiment/{step.experiment_id}/summary']),'freeze');self.db.commit()
        tick(self.db);self.db.commit()
        holdout=self.db.scalar(select(ResearchStep).where(ResearchStep.plan_id==current.id,ResearchStep.step_type=='holdout'))
        self.assertEqual(holdout.status,'running')
        self.assertEqual(holdout.output_manifest['champion_hash'],candidate.params_hash)
        trials=list(self.db.scalars(select(ExperimentTrial).where(ExperimentTrial.experiment_id==holdout.experiment_id)))
        self.assertEqual(len(trials),2)
        self.assertTrue(all(t.window_start==date(2025,1,1) for t in trials))
        held_experiment = self.db.get(ResearchExperiment, holdout.experiment_id)
        self.assertEqual(held_experiment.spec['persistLevel'], 'full')
        result = submit_backtest(self.db, self.topic['id'], holdout.id, str(trials[0].id), 'submit-holdout')
        job = self.db.get(BacktestJob, UUID(result['job_id']))
        self.assertEqual(job.payload['persist_level'], 'full')
        s.guard_window(self.db,date(2025,1,1),date(2025,3,31))

    def test_artifact_holdout_keeps_summary_instead_of_promising_native_details(self):
        from src.research import controller
        self.payload['sealed_holdout'] = {'startDate': '2025-01-01', 'endDate': '2025-03-31'}
        first = self.start()
        self.finish_round(first)
        plan = self.db.get(ResearchPlan, first.plan_id)
        plan.spec = {**plan.spec, 'runtime_artifact_id': str(uuid4())}
        holdout = self.db.scalar(select(ResearchStep).where(ResearchStep.plan_id == plan.id,
            ResearchStep.step_type == 'holdout'))
        topic = self.db.get(ResearchTopic, self.topic['id'])
        with patch('src.research.artifact_runtime.artifact_catalog', return_value=plan.snapshot['strategy']), \
                patch.object(controller, 'create_category_study', side_effect=RuntimeError('spec reached')) as create:
            with self.assertRaisesRegex(RuntimeError, 'spec reached'):
                controller.start_step(self.db, topic, holdout)
        self.assertEqual(create.call_args.kwargs['spec'].persist_level, 'summary')

    def test_unstarted_seal_retry_preserves_error_and_budget_then_uses_normal_start(self):
        from src.research.budgets import plan_budget
        self.payload['sealed_holdout']={'startDate':'2025-01-01','endDate':'2025-03-31'}
        step=self.start();task=self.finish_round(step)
        s.submit_result(self.db,task.id,AIResult(version=1,outcome='conclude',analysis='Freeze.',
            evidence_refs=[f'quant://experiment/{step.experiment_id}/summary']),'freeze');self.db.commit()
        holdout=self.db.scalar(select(ResearchStep).where(ResearchStep.step_type=='holdout'))
        topic=self.db.get(ResearchTopic,self.topic['id']);plan=self.db.get(ResearchPlan,step.plan_id)
        holdout.status='blocked';holdout.error_code='sealed_holdout';holdout.error_detail='Previous seal';topic.status='waiting_user';self.db.commit()
        before=plan_budget(self.db,plan)
        with patch('src.research.projects.human_only'):
            first=s.retry_unstarted_holdout(self.db,topic.id,holdout.id,'seal-retry');self.db.commit()
            self.assertEqual(s.retry_unstarted_holdout(self.db,topic.id,holdout.id,'seal-retry'),first)
        self.assertEqual(plan_budget(self.db,plan),before)
        self.assertIsNone(holdout.experiment_id)
        self.assertEqual(holdout.output_manifest['blocked_attempts'][0]['error_detail'],'Previous seal')
        tick(self.db);self.db.commit()
        self.assertEqual(holdout.status,'running')
        self.assertEqual(holdout.output_manifest['blocked_attempts'][0]['error_code'],'sealed_holdout')
        with patch('src.research.projects.human_only'),self.assertRaises(s.ResearchError):
            s.retry_unstarted_holdout(self.db,topic.id,holdout.id,'cannot-retry-started')

    def test_seal_retry_rejects_technical_failure_and_expired_budget(self):
        from datetime import timedelta
        self.payload['sealed_holdout']={'startDate':'2025-01-01','endDate':'2025-03-31'}
        step=self.start();holdout=self.db.scalar(select(ResearchStep).where(ResearchStep.step_type=='holdout'))
        topic=self.db.get(ResearchTopic,self.topic['id']);plan=self.db.get(ResearchPlan,step.plan_id)
        holdout.status='blocked';holdout.error_code='sealed_holdout';topic.status='waiting_user'
        experiment=self.db.get(ResearchExperiment,step.experiment_id)
        experiment.run_manifest={**experiment.run_manifest,'technical_failure':{'error_code':'source_missing'}};self.db.commit()
        with patch('src.research.projects.human_only'),self.assertRaises(s.ResearchError) as caught:
            s.retry_unstarted_holdout(self.db,topic.id,holdout.id,'technical-retry')
        self.assertEqual(caught.exception.code,'research_technical_failure')
        experiment.run_manifest={k:v for k,v in experiment.run_manifest.items() if k!='technical_failure'}
        plan.snapshot={**plan.snapshot,'execution_started_at':(plan.approved_at-timedelta(days=1)).isoformat()};self.db.commit()
        with patch('src.research.projects.human_only'),self.assertRaises(s.ResearchError) as caught:
            s.retry_unstarted_holdout(self.db,topic.id,holdout.id,'expired-retry')
        self.assertEqual(caught.exception.code,'time_budget_exceeded')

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
