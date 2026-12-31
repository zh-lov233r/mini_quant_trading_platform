"""Human-owned candidate verification and immutable research outcomes."""
import copy
from datetime import UTC, datetime
from typing import get_args
from uuid import UUID
from sqlalchemy import select
from src.models.tables import (BacktestJob, ExperimentCandidate, ExperimentTrial, ResearchConclusion,
    ResearchExperiment, ResearchPlan, ResearchStep, ResearchTopic, Strategy, StrategyRun)
from src.research import service as r
from src.research.engineering_models import ResearchOutcome, RuntimeArtifact
from src.services.strategy_types import StrategyType


def candidate_context(db, topic_id, candidate_id, *, complete=False):
    topic = r.get(db, ResearchTopic, topic_id, lock=complete)
    candidate = r.get(db, ExperimentCandidate, UUID(str(candidate_id)))
    experiment = r.get(db, ResearchExperiment, candidate.experiment_id)
    if experiment.research_topic_id != topic.id:
        raise r.ResearchError('wrong_topic', 'Candidate belongs to another topic', 404)
    from src.services.research_read_service import ensure_experiments_visible
    ensure_experiments_visible(db, [experiment])
    step = db.scalar(select(ResearchStep).where(ResearchStep.experiment_id == experiment.id))
    if step is None:
        raise r.ResearchError('research_plan_missing', 'Candidate has no approved research plan')
    plan = r.get(db, ResearchPlan, step.plan_id)
    if complete:
        if plan.spec.get('kind', 'adaptive_backtest') != 'adaptive_backtest':
            raise r.ResearchError('study_not_adoptable', 'A fixed comparison is evidence, not a newly verified strategy candidate')
        from src.research.projects import human_only
        human_only()
        conclusion = db.scalar(select(ResearchConclusion).where(ResearchConclusion.topic_id == topic.id))
        if topic.status != 'completed' or conclusion is None or topic.current_plan_id != plan.id:
            raise r.ResearchError('research_not_completed', 'Save the current research conclusion before verification or adoption')
        r.validate_evidence(db, topic.id, conclusion.evidence_refs)
        if candidate.is_baseline:
            raise r.ResearchError('baseline_not_adoptable', 'The baseline is already a saved strategy version')
        if candidate.pareto_rank is None:
            raise r.ResearchError('candidate_not_rankable', 'Insufficient evidence: the candidate lacks an approved ranking objective')
        holdout = db.scalar(select(ResearchStep).where(ResearchStep.plan_id == plan.id, ResearchStep.step_type == 'holdout'))
        if holdout and (holdout.status != 'completed' or holdout.output_manifest.get('champion_hash') != candidate.params_hash):
            raise r.ResearchError('holdout_not_validated', 'Only the frozen and completed holdout candidate can be adopted')
        if not db.scalar(select(ExperimentTrial.id).where(ExperimentTrial.candidate_id == candidate.id,
                ExperimentTrial.status == 'completed', ExperimentTrial.sample_kind == 'out_of_sample', ExperimentTrial.cost_scenario == 'base')):
            raise r.ResearchError('candidate_evidence_missing', 'A completed OOS base trial is required')
    return topic, candidate, experiment, plan


def state(db, topic_id, candidate_id):
    _, candidate, _, _ = candidate_context(db, topic_id, candidate_id)
    verification = (candidate.aggregate_metrics or {}).get('verification', {})
    outcome = db.scalar(select(ResearchOutcome).where(ResearchOutcome.topic_id == topic_id, ResearchOutcome.candidate_id == str(candidate.id)))
    status = {'completed': 'verified', 'cancelled': 'failed'}.get(verification.get('status'), verification.get('status', 'not_verified'))
    if candidate.promoted_strategy_id:
        status = 'adopted'
    elif outcome and outcome.status == 'pending_integration':
        status = 'adopted_pending_integration'
    return dict(candidate_id=str(candidate.id), status=status,
        verification_run_id=verification.get('runId') or verification.get('verificationId'),
        strategy_id=str(candidate.promoted_strategy_id) if candidate.promoted_strategy_id else None,
        outcome_id=outcome.id if outcome else None, error=verification.get('error'))


def require_verification_budget(db, plan):
    r.check_computation_budget(plan)
    from src.research.budgets import counts_by_plan
    counts, _ = counts_by_plan(db, [plan.id])
    if sum(counts.get(plan.id, {}).values()) >= plan.spec['search_policy']['maxTrials']:
        raise r.ResearchError('budget_exceeded', 'No approved verification budget remains')


def verify(db, topic_id, candidate_id, key):
    def action():
        _, candidate, experiment, plan = candidate_context(db, topic_id, candidate_id, complete=True)
        existing = state(db, topic_id, candidate_id)
        if existing['status'] not in {'not_verified', 'failed'}:
            return existing
        require_verification_budget(db, plan)
        from src.research.retention import keep_candidates, protect_run
        keep_candidates(db, experiment.id, [candidate.id], 'system', 'verification')
        if existing['status'] == 'failed' and not experiment.run_manifest.get('runtimeArtifactId'):
            from src.services.backtest_job_service import retry_failed_backtest_job
            retry_failed_backtest_job(db, UUID(existing['verification_run_id']))
            db.flush()
            return state(db, topic_id, candidate_id)
        source = db.scalar(select(ExperimentTrial).where(ExperimentTrial.candidate_id == candidate.id,
            ExperimentTrial.status == 'completed', ExperimentTrial.sample_kind == 'out_of_sample',
            ExperimentTrial.cost_scenario == 'base').order_by(ExperimentTrial.ordinal))
        if experiment.run_manifest.get('runtimeArtifactId'):
            from src.research.artifact_trial import queue_artifact_verification
            queue_artifact_verification(db, candidate, experiment, source, plan)
        else:
            from src.services.strategy_registry import require_strategy_algorithm
            from src.services.backtest_job_service import enqueue_backtest_job
            strategy = r.get(db, Strategy, UUID(experiment.spec['strategyId']))
            require_strategy_algorithm(strategy)
            if strategy.algorithm_revision != experiment.run_manifest['algorithmRevision']:
                raise r.ResearchError('algorithm_changed', 'Research evidence belongs to a different algorithm')
            costs, universe = source.cost_config, experiment.run_manifest['universe']
            prepared = experiment.run_manifest.get('preparedDataset')
            if experiment.run_manifest.get('dataSnapshotRequired'):
                from src.research.artifact_dataset import prepared_for_experiment
                prepared = prepared_for_experiment(db, experiment)
            run = StrategyRun(strategy_id=strategy.id, strategy_version=experiment.run_manifest['strategyVersion'],
                mode='backtest', status='queued', window_start=source.window_start, window_end=source.window_end,
                initial_cash=experiment.spec['initialCash'], benchmark_symbol=experiment.spec.get('benchmarkSymbol'),
                config_snapshot={**source.params, 'run_options': {'persist_level': 'full', 'source': 'verification'}})
            db.add(run); db.flush()
            protect_run(db, run.id, 'verification')
            enqueue_backtest_job(db, run=run, source='verification', priority=20, max_attempts=1, payload={
                'strategy_id': str(strategy.id), 'candidate_id': str(candidate.id), 'research_plan_id': plan.id,
                'start_date': str(source.window_start), 'end_date': str(source.window_end),
                'initial_cash': experiment.spec['initialCash'], 'benchmark_symbol': experiment.spec.get('benchmarkSymbol'),
                'commission_bps': costs.get('commissionBps', 0), 'commission_min': costs.get('commissionMin', 0),
                'slippage_bps': costs.get('slippageBps', 0), 'universe_symbols': None if universe.get('universePolicy') else universe.get('symbols'),
                'universe_metadata': universe, 'universe_policy': universe.get('universePolicy'),
                'runtime_params_override': source.params, 'expected_algorithm_revision': experiment.run_manifest['algorithmRevision'],
                'persist_level': 'full', 'expected_metrics': source.metrics, 'metric_tolerance': 1e-10,
                'prepared_dataset': prepared})
            candidate.aggregate_metrics = {**candidate.aggregate_metrics, 'verification': {
                'status': 'queued', 'runId': str(run.id), 'sourceTrialId': str(source.id)}}
        db.flush()
        return state(db, topic_id, candidate_id)
    return r.mutation(db, f'verify_candidate:{topic_id}', key, {'candidate_id': str(candidate_id)}, action)


def approved_verification(db, topic, plan):
    """Worker-only. An approval grants one attempt at the frozen selection, never adoption."""
    from src.services.exploration_screening import eligible_champion, rejections
    if not plan.approved_at or plan.snapshot.get('auto_verify') is not True or plan.spec['kind'] != 'adaptive_backtest':
        raise r.ResearchError('verification_not_authorized', 'This plan did not authorize verification')
    steps = list(db.scalars(select(ResearchStep).where(ResearchStep.plan_id == plan.id).order_by(ResearchStep.sequence)))
    first = steps[0]
    experiment = r.get(db, ResearchExperiment, first.experiment_id)
    holdout = next((s for s in steps if s.step_type == 'holdout'), None)
    if holdout and holdout.status != 'completed':
        return 'holdout_not_validated'
    if plan.spec.get('selection_policy'):
        from src.research.selection import frozen_candidate
        if (first.output_manifest or {}).get('selection', {}).get('status') != 'qualified':
            return 'no_champion'
        candidate = frozen_candidate(db, plan, first)
    elif holdout:
        candidate = r.get(db, ExperimentCandidate, UUID(holdout.output_manifest['source_candidate_id']))
    else:
        candidate = eligible_champion(db, experiment)
    if not candidate or rejections(db, experiment, [candidate]):
        return 'no_champion'
    if (candidate.experiment_id != experiment.id or r.canonical_hash(candidate.params) != candidate.params_hash
            or (holdout and holdout.output_manifest['source_candidate_id'] != str(candidate.id))):
        raise r.ResearchError('selection_changed', 'Approved candidate identity changed')
    current = state(db, topic.id, candidate.id)
    if current['status'] != 'not_verified':
        return 'already_requested'
    verify(db, topic.id, candidate.id, f'auto-verify:{plan.id}')
    return 'requested'


def save_version(db, topic, candidate, experiment, name, key, *, verified_algorithm_revision=None):
    from src.services.strategy_service import create_strategy_version, derive_strategy_version
    params = copy.deepcopy(candidate.params)
    catalog = r.catalog_entry(experiment.spec['strategyType'])
    params['universe'] = copy.deepcopy(catalog['defaults']['universe'])
    params.setdefault('metadata', {})['research_lineage'] = {
        'researchTopicId': topic.id, 'experimentId': str(experiment.id), 'candidateId': str(candidate.id),
        'paramsHash': candidate.params_hash, 'verificationRunId': candidate.aggregate_metrics['verification'].get('runId'),
        'baseline': topic.baseline_snapshot,
    }
    if topic.research_kind == 'improve_strategy':
        strategy = derive_strategy_version(db, topic.baseline_strategy_id, params=params,
            description=f'Research {topic.id}', idempotency_key=key, commit=False,
            verified_algorithm_revision=verified_algorithm_revision)
    else:
        strategy = create_strategy_version(db, name=name or f"{experiment.spec['name']} · {candidate.params_hash[:8]}",
            strategy_type=experiment.spec['strategyType'], params=params, description=f'Research {topic.id}',
            status='draft', idempotency_key=key, commit=False)
    candidate.promoted_strategy_id = strategy.id
    from src.research.retention import keep_candidates
    keep_candidates(db, experiment.id, [candidate.id], 'system', 'adopted')
    from src.research.project_assets import ensure_link
    ensure_link(db, topic.project_id, strategy.id)
    return strategy


def adopt(db, topic_id, candidate_id, name, key):
    def action():
        topic, candidate, experiment, plan = candidate_context(db, topic_id, candidate_id, complete=True)
        current = state(db, topic_id, candidate_id)
        if current['status'] in {'adopted', 'adopted_pending_integration'}:
            return current
        if current['status'] != 'verified':
            raise r.ResearchError('verification_required', 'Full verification must pass before adoption')
        artifact_id = experiment.run_manifest.get('runtimeArtifactId')
        conclusion = db.scalar(select(ResearchConclusion).where(ResearchConclusion.topic_id == topic_id))
        universe = plan.snapshot['universe']
        review = {'conclusion': conclusion.text, 'evidence_refs': conclusion.evidence_refs,
            'experiment_id': str(experiment.id), 'plan_id': plan.id, 'plan_revision': plan.revision,
            'baseline': copy.deepcopy(topic.baseline_snapshot),
            'applicability': {**{key: plan.spec.get(key) for key in ('in_sample','out_of_sample','sealed_holdout',
                'cost_scenarios','initial_cash','benchmark_symbol')},
                'universe': {key: value for key, value in universe.items() if key not in {'symbols','instrumentIds','instrumentIdentity'}},
                'instrument_count': len(universe.get('instrumentIds', [])) or len(universe.get('symbols', []))},
            'data_fingerprint': (experiment.run_manifest.get('preparedDataset') or {}).get('content_sha256')}
        outcome = ResearchOutcome(topic_id=topic_id, candidate_id=str(candidate.id), runtime_artifact_id=artifact_id,
            rules=copy.deepcopy(candidate.params), evidence_refs=[f'quant://experiment/{experiment.id}/summary'],
            review=review, decision=name, decided_at=datetime.now(UTC))
        if artifact_id:
            r.get(db, RuntimeArtifact, artifact_id)
            outcome.status = 'pending_integration'
        else:
            outcome.strategy_id = str(save_version(db, topic, candidate, experiment, name, f'adopt:{candidate.id}').id)
            outcome.status = 'integrated'
        db.add(outcome); db.flush()
        if artifact_id:
            from src.research.engineering_models import EngineeringRun
            artifact = r.get(db, RuntimeArtifact, artifact_id)
            r.get(db, EngineeringRun, artifact.engineering_run_id).status = 'completed'
        topic.updated_at = datetime.now(UTC)
        return state(db, topic_id, candidate_id)
    return r.mutation(db, f'adopt_candidate:{topic_id}', key, {'candidate_id': str(candidate_id), 'name': name}, action)


def outcomes(db, topic_id):
    r.get(db, ResearchTopic, topic_id)
    rows = list(db.scalars(select(ResearchOutcome).where(ResearchOutcome.topic_id == topic_id).order_by(ResearchOutcome.created_at.desc())))
    for item in rows:
        r.validate_evidence(db, topic_id, item.evidence_refs)
    return [r.row(item) for item in rows]


def integrate(db, topic_id, outcome_id, name, key):
    def action():
        outcome = r.get(db, ResearchOutcome, outcome_id, lock=True)
        if outcome.topic_id != topic_id:
            raise r.ResearchError('wrong_topic', 'Outcome belongs to another topic', 404)
        topic, candidate, experiment, _ = candidate_context(db, topic_id, outcome.candidate_id, complete=True)
        if outcome.status == 'integrated':
            return r.row(outcome)
        artifact = r.get(db, RuntimeArtifact, outcome.runtime_artifact_id)
        if artifact.strategy_type not in get_args(StrategyType):
            raise r.ResearchError('algorithm_contract_not_integrated',
                'Register the accepted algorithm in the formal API and frontend contracts before integration')
        import quant_kernel
        catalog = r.catalog_entry(artifact.strategy_type)
        if quant_kernel.BUILD_ID != artifact.source_commit or catalog['algorithm_revision'] != artifact.algorithm_revision:
            raise r.ResearchError('algorithm_not_integrated', 'Install and validate the exact accepted algorithm build first')
        if catalog != artifact.manifest['catalog_entry']:
            raise r.ResearchError('algorithm_contract_changed', 'The installed algorithm contract differs; repeat research validation')
        strategy = save_version(db, topic, candidate, experiment, name or outcome.decision, f'outcome:{outcome.id}',
            verified_algorithm_revision=artifact.algorithm_revision)
        outcome.strategy_id, outcome.status = str(strategy.id), 'integrated'
        db.flush()
        return r.row(outcome)
    return r.mutation(db, f'integrate_outcome:{topic_id}', key, {'outcome_id': outcome_id, 'name': name}, action)
