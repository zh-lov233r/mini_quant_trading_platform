"""Different research purposes share approval and evidence, not a fake optimizer."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from src.models.tables import (Base, AITask, ResearchProject, ResearchTopic, ResearchPlan,
    ResearchStep, ResearchExperiment, ExperimentTrial, ResearchConclusion, StockBasket, StrategyRun)
from src.research import service as s
from src.research.controller import tick
from src.research.schemas import AIResult, TopicCreate, parse_plan
from src.research.budgets import plan_budget


class ResearchRouteTests(TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine, expire_on_commit=False)
        self.project = ResearchProject(name='Unified research', goal='Protocol regression')
        self.basket = StockBasket(name='Test', symbols=['AAPL'], status='active')
        self.db.add_all([self.project, self.basket]); self.db.commit()
        frozen = patch('src.research.service.freeze_universe', side_effect=lambda db, draft, universe: {**universe, 'instrumentIds': [1]})
        frozen.start(); self.addCleanup(frozen.stop)

    def tearDown(self):
        self.db.close(); self.engine.dispose()

    def comparison(self):
        topic = s.create_topic(self.db, TopicCreate(project_id=self.project.id, research_kind='strategy_comparison',
            question='Compare two fixed entry thresholds'), 'topic')
        self.db.commit()
        payload = {'kind': 'strategy_comparison', 'name': 'Same conditions', 'hypothesis': 'Compare fixed configurations',
            'members': [{'key': 'reference', 'name': 'Reference', 'strategy_type': 'mean_reversion'},
                {'key': 'second', 'name': 'Second', 'strategy_type': 'mean_reversion', 'strategy_overrides': {'signal.zscore_entry': 3.0}}],
            'reference_key': 'reference', 'basket_id': str(self.basket.id),
            'in_sample': {'startDate': '2024-01-02', 'endDate': '2024-06-28'},
            'out_of_sample': {'startDate': '2024-07-01', 'endDate': '2024-12-31'},
            'cost_scenarios': [{'name': 'base', 'slippageBps': 1}, {'name': 'stress', 'slippageBps': 5}],
            'max_backtests': 9}
        saved = s.save_plan(self.db, topic['id'], parse_plan(payload), 'save')
        self.db.commit()
        return topic, self.db.get(ResearchPlan, saved['plan_id']), payload

    def test_diagnosis_concludes_without_fabricated_experiment_or_approval(self):
        topic = s.create_topic(self.db, TopicCreate(project_id=self.project.id, research_kind='diagnosis', question='Explain a drawdown'), 'diagnosis')
        self.db.commit()
        task = self.db.scalar(select(AITask).where(AITask.topic_id == topic['id']))
        self.assertEqual(task.task_type, 'diagnose')
        result = AIResult(version=1, outcome='conclude', analysis='Conceptual explanation; no new performance was measured.', analysis_basis='reasoning')
        s.submit_result(self.db, task.id, result, 'result'); self.db.commit()
        self.assertEqual(self.db.get(ResearchTopic, topic['id']).status, 'completed')
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ResearchExperiment)), 0)
        self.assertIsNotNone(self.db.scalar(select(ResearchConclusion)))
        with self.assertRaises(s.ResearchError):
            s.submit_result(self.db, task.id, result, 'another-key')

    def test_comparison_approval_queues_each_fixed_member_once_and_counts_all_trials(self):
        topic, plan, _ = self.comparison()
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ResearchExperiment)), 0)
        s.approve_plan(self.db, topic['id'], plan.id, 'approve'); self.db.commit()
        tick(self.db); self.db.commit(); tick(self.db); self.db.commit()
        experiments = list(self.db.scalars(select(ResearchExperiment)))
        self.assertEqual(len(experiments), 2)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ExperimentTrial)), 8)
        self.assertEqual({item.run_manifest['comparisonPlanId'] for item in experiments}, {plan.id})
        self.assertTrue(all(item.spec['searchPolicy']['maxRounds'] == 1 for item in experiments))
        self.assertEqual(plan_budget(self.db, plan)['remaining'], 1)
        self.assertTrue(all(item.run_manifest['comparisonMembers'] == plan.snapshot['members'] for item in experiments))

    def test_comparison_waits_for_all_members_and_preserves_missing_metrics(self):
        topic, plan, _ = self.comparison()
        s.approve_plan(self.db, topic['id'], plan.id, 'approve'); self.db.commit(); tick(self.db); self.db.commit()
        steps = list(self.db.scalars(select(ResearchStep).order_by(ResearchStep.sequence)))
        for index, step in enumerate(steps):
            experiment = self.db.get(ResearchExperiment, step.experiment_id)
            member = plan.snapshot['members'][index]
            experiment.run_manifest = {**experiment.run_manifest, 'preparedDataset': {'content_sha256': 'frozen'}}
            for trial in self.db.scalars(select(ExperimentTrial).where(ExperimentTrial.experiment_id == experiment.id)):
                run = StrategyRun(strategy_id=experiment.spec['strategyId'], strategy_version=1, mode='backtest', status='completed',
                    window_start=trial.window_start, window_end=trial.window_end, initial_cash=100000,
                    config_snapshot={**deepcopy(trial.params), 'run_options': {'persist_level': 'summary'}},
                    summary_metrics={'research_data_fingerprint': 'frozen', 'strategy_type': member['strategy_type'],
                        'kernel': {'strategy_revision': member['algorithm_revision']}, 'cost_model': {
                            'commission_bps': 0, 'commission_min': 0, 'slippage_bps': trial.cost_config['slippageBps']}})
                # UUID columns require an actual UUID with SQLite's native adapter.
                from uuid import UUID
                run.strategy_id = UUID(run.strategy_id)
                self.db.add(run); self.db.flush()
                trial.backtest_run_id, trial.status = run.id, 'completed'
                trial.metrics = {'total_return': 0.1 + index * 0.05}
            experiment.status = 'completed'; self.db.commit(); tick(self.db); self.db.commit()
            self.assertEqual(self.db.get(ResearchTopic, topic['id']).status, 'running' if index == 0 else 'waiting_ai')
        study = s.study_summary(self.db, steps[-1].id)
        samples = study['result']['members'][1]['samples']
        self.assertAlmostEqual(samples[0]['delta']['total_return'], 0.05)
        self.assertIsNone(samples[0]['delta']['sharpe'])
        from src.research.comparison import result
        original = deepcopy(run.config_snapshot)
        run.config_snapshot = {**original, 'signal': {**original['signal'], 'zscore_entry': 99}}
        with self.assertRaisesRegex(s.ResearchError, 'parameters'):
            result(self.db, plan, steps)
        run.config_snapshot = original
        original_summary = deepcopy(run.summary_metrics)
        run.summary_metrics = {**original_summary, 'kernel': {'strategy_revision': 'wrong'}}
        with self.assertRaisesRegex(s.ResearchError, 'algorithm'):
            result(self.db, plan, steps)
        run.summary_metrics = original_summary
        task = self.db.scalar(select(AITask).where(AITask.step_id == steps[-1].id))
        s.submit_result(self.db, task.id, AIResult(version=1, outcome='conclude', analysis='No reliable improvement claim.',
            evidence_refs=[study['uri']]), 'done'); self.db.commit()
        self.assertEqual(self.db.get(ResearchTopic, topic['id']).status, 'completed')

    def test_duplicate_members_and_underfunded_protocol_are_rejected(self):
        topic, _, payload = self.comparison()
        insufficient = deepcopy(payload); insufficient['max_backtests'] = 7
        with self.assertRaises(ValueError): parse_plan(insufficient)
        duplicate = deepcopy(payload); duplicate['members'][1]['strategy_overrides'] = {}
        with self.assertRaisesRegex(s.ResearchError, 'distinct'):
            s.validate_plan(self.db, topic['id'], parse_plan(duplicate))

    def test_signal_calendar_does_not_overflow_plan_read_projection(self):
        _, plan, _ = self.comparison()
        sessions = [str(index) for index in range(2000)]
        calendar = {day: '2024-01-02T21:00:00+00:00' for day in sessions}
        plan.snapshot = {**plan.snapshot, 'universe': {**plan.snapshot['universe'],
            'sessions': sessions, 'holdout_sessions': [], 'closes_at': calendar}}
        preview = s.bounded(s.plan_preview(plan))
        summary = preview['snapshot']['universe_summary']
        self.assertEqual(summary['session_count'], 2000)
        self.assertEqual(summary['calendar_fingerprint'], s.canonical_hash(calendar))
        self.assertNotIn('closes_at', summary)
        self.assertEqual(len(plan.snapshot['universe']['closes_at']), 2000)

    def test_cancelled_opened_holdout_does_not_allow_retuning(self):
        topic, plan, payload = self.comparison()
        self.db.add(ResearchStep(topic_id=topic['id'], plan_id=plan.id, sequence=1,
            step_type='holdout', executor_type='signal', status='cancelled',
            output_manifest={'opened_at': '2024-01-01T00:00:00+00:00'}))
        self.db.commit()
        with self.assertRaisesRegex(s.ResearchError, 'opened holdout'):
            s.save_plan(self.db, topic['id'], parse_plan(payload), 'revision-after-holdout')

    def test_study_history_loads_metadata_and_one_owned_report(self):
        from src.research.signal_statistics import infer
        from src.research.signal_schemas import SignalStatistics
        topic, plan, _ = self.comparison()
        keys = [f'definition_{index}' for index in range(8)]
        statistics = infer([], ['2024-01-02'], keys, ['bullish', 'bearish'],
            SignalStatistics(), max_cells=800000)
        definitions = [{'key': key, 'name': key, 'identity': {'revision': '1'},
            'params_hash': 'a' * 64, 'runtime': {'strategy_type': 'mean_reversion',
                'params': {'description': 'Frozen parameter detail ' * 100}}} for key in keys]
        result = {'summary': {'definitions': definitions, 'statistics': statistics},
            'evidence': {'uri': 'quant://signals/test', 'sha256': 'b' * 64, 'path': '/private/never-expose'}}
        for sequence in (1, 2):
            step = ResearchStep(topic_id=topic['id'], plan_id=plan.id, sequence=sequence,
                step_type='development', executor_type='signal', status='completed',
                output_manifest={'study_result': deepcopy(result)})
            self.db.add(step)
        self.db.commit()
        detail = s.topic_detail(self.db, topic['id'])
        self.assertEqual(len(detail['studies']), 2)
        self.assertTrue(all(item['result'] is None and item['available'] for item in detail['studies']))
        task = self.db.scalar(select(AITask).where(AITask.topic_id == topic['id']))
        task.step_id = step.id
        self.db.commit()
        self.assertTrue(all(item['result'] is None for item in s.get_context(self.db, topic['id'])['studies']))
        report = s.topic_study(self.db, topic['id'], step.id)
        self.assertEqual(len(report['result']['summary']['statistics']['hypotheses']), 80)
        self.assertNotIn('runtime', report['result']['summary']['definitions'][0])
        self.assertNotIn('path', report['result']['evidence'])
        self.assertIn('runtime', step.output_manifest['study_result']['summary']['definitions'][0])
        with self.assertRaises(s.ResearchError) as error:
            s.topic_study(self.db, 'another-topic', step.id)
        self.assertEqual(error.exception.status, 403)
