"""Fixed comparison members reuse the approved trial queue and native backtester."""
from copy import deepcopy
from datetime import UTC, date, datetime

from sqlalchemy import select

from src.models.tables import ResearchExperiment, ResearchStep, ExperimentTrial, Strategy
from src.research.comparison_schemas import ComparisonPlan
from src.schemas.research import AdaptiveExperimentSpec, AdaptiveCandidateProposal, AdaptiveSearchPolicy


def validate(db, topic_id, draft: ComparisonPlan, *, frozen_universe=None):
    from src.research import service as s
    from src.services.adaptive_research_service import _normalize_candidate
    from src.services.research_experiment_service import _load_universe
    from src.services.strategy_registry import require_strategy_algorithm, required_feature_keys, strategy_data_requirements
    s.get(db, s.ResearchTopic, topic_id)
    s.guard_window(db, draft.in_sample.start_date, draft.out_of_sample.end_date)
    universe = frozen_universe or _load_universe(db, draft)[1]
    symbols = universe.get('symbols', [])
    policy = draft.universe_policy.model_dump(mode='json', by_alias=True) if draft.universe_policy else None
    members, identities = [], set()
    for member in draft.members:
        catalog = s.catalog_entry(member.strategy_type)
        strategy = s.get(db, Strategy, member.strategy_id) if member.strategy_id else None
        if strategy:
            require_strategy_algorithm(strategy)
            if strategy.strategy_type != member.strategy_type:
                raise s.ResearchError('strategy_type_mismatch', 'Comparison member has a different algorithm', 422)
        params = _normalize_candidate(db, strategy_type=member.strategy_type,
            base_params=deepcopy(strategy.params if strategy else catalog['defaults']), overrides=member.strategy_overrides,
            symbols=symbols, basket_id=draft.basket_id, universe_policy=policy)
        identity = s.canonical_hash([member.strategy_type, params])
        if identity in identities:
            raise s.ResearchError('duplicate_comparison_member', 'Members must have distinct rules or parameter configurations', 422)
        identities.add(identity)
        members.append({'key': member.key, 'name': member.name,
            'id': str(strategy.id) if strategy else None, 'version': strategy.version if strategy else 1,
            'strategy_type': member.strategy_type, 'params': params, 'params_hash': s.canonical_hash(params),
            'algorithm_revision': catalog['algorithm_revision'],
            'required_features': required_feature_keys(member.strategy_type, params),
            'history_length': strategy_data_requirements(member.strategy_type).history_length})
    count = len(members) * 2 * len(draft.cost_scenarios)
    conditions = {key: draft.model_dump(mode='json', by_alias=True)[key] for key in
        ('in_sample', 'out_of_sample', 'cost_scenarios', 'initial_cash', 'benchmark_symbol')}
    return {'kind': draft.kind, 'members': members, 'reference_key': draft.reference_key,
        'universe': universe, 'conditions': conditions, 'initial_trial_count': count,
        'discovery_budget': draft.max_backtests, 'holdout_reserved': 0, 'verification_reserved': 0}


def queue_steps(db, topic, plan):
    for index, member in enumerate(plan.snapshot['members'], 1):
        db.add(ResearchStep(topic_id=topic.id, plan_id=plan.id, sequence=index,
            step_type='comparison_member', executor_type='quant', status='ready', input_manifest={'member_key': member['key']}))


def start_member(db, topic, plan, step):
    from src.research import service as s
    from src.research.budgets import plan_budget
    from src.services.adaptive_research_service import create_category_study
    s.check_computation_budget(plan)
    draft = ComparisonPlan.model_validate(plan.spec)
    required = 2 * len(draft.cost_scenarios)
    if plan_budget(db, plan)['remaining'] < required:
        raise s.ResearchError('budget_exceeded', 'Comparison budget cannot cover this member')
    member = next(item for item in plan.snapshot['members'] if item['key'] == step.input_manifest['member_key'])
    if s.catalog_entry(member['strategy_type'])['algorithm_revision'] != member['algorithm_revision']:
        raise s.ResearchError('algorithm_changed', 'Comparison algorithm changed after approval')
    strategy_id = member['id']
    if strategy_id is None:
        key = f'research:{plan.id}:{member["key"]}'
        strategy = db.scalar(select(Strategy).where(Strategy.strategy_key == key))
        if strategy is None:
            strategy = Strategy(strategy_key=key, name=member['name'], strategy_type=member['strategy_type'], is_current=False,
                params=member['params'], status='draft', version=1, algorithm_revision=member['algorithm_revision'])
            db.add(strategy); db.flush()
        strategy_id = str(strategy.id)
    spec = AdaptiveExperimentSpec(name=member['name'], hypothesis=draft.hypothesis,
        strategyId=strategy_id, strategyType=member['strategy_type'], basketId=draft.basket_id,
        universePolicy=draft.universe_policy, inSample=draft.in_sample, outOfSample=draft.out_of_sample,
        costScenarios=draft.cost_scenarios, initialCash=draft.initial_cash, benchmarkSymbol=draft.benchmark_symbol,
        stopPolicy=draft.stop_policy, searchPolicy=AdaptiveSearchPolicy(maxRounds=1, maxTrials=required,
            objectives=[{'metric': 'oos_total_return', 'direction': 'maximize'}, {'metric': 'oos_max_drawdown', 'direction': 'minimize'}]),
        initialCandidates=[AdaptiveCandidateProposal(overrides={}, rationale='Fixed approved comparison member; no parameter search')])
    experiment = create_category_study(db, research_topic_id=topic.id, spec=spec,
        idempotency_key=f'research-step:{step.id}', study_kind='strategy_comparison',
        frozen={'strategy': member, 'universe': plan.snapshot['universe']}, commit=False)
    experiment.run_manifest = {**experiment.run_manifest, 'comparisonPlanId': plan.id,
        'comparisonMemberKey': member['key'], 'comparisonMembers': plan.snapshot['members'],
        'dataSnapshotRequired': True, 'policyStartedAt': plan.approved_at.isoformat()}
    step.experiment_id, step.status, step.started_at = experiment.id, 'running', datetime.now(UTC)


def result(db, plan, steps):
    from src.research import service as s
    from src.research.backtests import METRICS
    rows, fingerprints = [], set()
    for step in steps:
        member = next(item for item in plan.snapshot['members'] if item['key'] == step.input_manifest['member_key'])
        experiment = s.get(db, ResearchExperiment, step.experiment_id)
        prepared = experiment.run_manifest.get('preparedDataset')
        if prepared:
            fingerprints.add(prepared['content_sha256'])
        trials = list(db.scalars(select(ExperimentTrial).where(ExperimentTrial.experiment_id == experiment.id)
            .order_by(ExperimentTrial.sample_kind, ExperimentTrial.cost_scenario)))
        samples = []
        for trial in trials:
            s.guard_window(db, trial.window_start, trial.window_end)
            if trial.status == 'completed':
                run = s.get(db, s.StrategyRun, trial.backtest_run_id)
                if not prepared or (run.summary_metrics or {}).get('research_data_fingerprint') != prepared['content_sha256']:
                    raise s.ResearchError('comparison_dataset_mismatch', 'A completed run has no matching frozen dataset identity')
                actual_params = {key: run.config_snapshot.get(key) for key in member['params']}
                actual_params['universe'] = {key: (actual_params.get('universe') or {}).get(key)
                    for key in member['params']['universe']}
                if (trial.params_hash != member['params_hash'] or s.canonical_hash(trial.params) != member['params_hash']
                        or s.canonical_hash(actual_params) != member['params_hash']):
                    raise s.ResearchError('comparison_rules_mismatch', 'Comparison parameters changed after approval')
                summary = run.summary_metrics
                if (run.status != 'completed' or str(run.strategy_id) != experiment.spec['strategyId']
                        or run.strategy_version != member['version'] or summary.get('strategy_type') != member['strategy_type']
                        or summary.get('kernel', {}).get('strategy_revision') != member['algorithm_revision']):
                    raise s.ResearchError('comparison_algorithm_mismatch', 'Completed comparison algorithm does not match approval')
                conditions = plan.snapshot['conditions']
                window = conditions[trial.sample_kind]
                approved_dates = (date.fromisoformat(window['startDate']), date.fromisoformat(window['endDate']))
                scenario = next(item for item in conditions['cost_scenarios'] if item['name'] == trial.cost_scenario)
                costs = {key: float(scenario.get(alias, 0)) for key, alias in
                    [('commission_bps', 'commissionBps'), ('commission_min', 'commissionMin'), ('slippage_bps', 'slippageBps')]}
                if ((run.window_start, run.window_end) != approved_dates or (trial.window_start, trial.window_end) != approved_dates
                        or float(run.initial_cash) != conditions['initial_cash'] or summary.get('cost_model') != costs):
                    raise s.ResearchError('comparison_conditions_mismatch', 'Completed comparison conditions do not match approval')
            samples.append({'sample_kind': trial.sample_kind, 'cost_scenario': trial.cost_scenario,
                'start_date': trial.window_start, 'end_date': trial.window_end, 'status': trial.status,
                'run_id': str(trial.backtest_run_id) if trial.backtest_run_id else None,
                'metrics': {key: (trial.metrics or {}).get(key) if trial.status == 'completed' else None for key in METRICS},
                'error': trial.error_message})
        rows.append({'member': {key: value for key, value in member.items() if key not in {'params', 'required_features'}},
            'experiment_id': str(experiment.id), 'status': experiment.status, 'samples': samples})
    if len(fingerprints) > 1:
        raise s.ResearchError('comparison_dataset_mismatch', 'Members did not use the same immutable dataset')
    reference = next(item for item in rows if item['member']['key'] == plan.snapshot['reference_key'])
    for member in rows:
        for sample in member['samples']:
            base = next(item for item in reference['samples'] if (item['sample_kind'], item['cost_scenario']) == (sample['sample_kind'], sample['cost_scenario']))
            sample['delta'] = {key: sample['metrics'][key] - base['metrics'][key]
                if isinstance(sample['metrics'][key], (int, float)) and isinstance(base['metrics'][key], (int, float)) else None for key in METRICS}
    return s.json_value({'kind': 'strategy_comparison', 'reference_key': plan.snapshot['reference_key'],
        'conditions': plan.snapshot['conditions'], 'data_fingerprint': next(iter(fingerprints), None), 'members': rows,
        'evidence_refs': [f'quant://experiment/{item["experiment_id"]}/summary' for item in rows]})
