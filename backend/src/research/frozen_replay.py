"""Operator-only replay of one completed candidate on its original frozen inputs.

The caller installs a verified, experiment-owned copy of the returned snapshot
and calls prepared_for_experiment before committing this transaction. No HTTP or
model tool exposes this approval operation.
"""
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from sqlalchemy import select

from src.codex.scope import actor, check_write
from src.models.tables import (AITask, ExperimentCandidate, ExperimentTrial, ResearchExperiment,
    ResearchPlan, ResearchStep, ResearchTopic, StrategyRun)
from src.research import projects, service as s
from src.research.artifact_dataset import FrozenPipeline, guard_frozen_windows
from src.research.artifact_runtime import digest, storage_root
from src.research.context_service import store_approved_context
from src.research.preflight import require_ready
from src.research.schemas import PlanDraft
from src.schemas.research import AdaptiveExperimentSpec
from src.services.adaptive_research_service import create_category_study
from src.services.market_data_maintenance_service import acquire_market_data_read_lock
from src.services.prepared_dataset_service import prepared_dataset_key
from src.services.research_read_service import ensure_experiments_visible


def _source(db, experiment_id, trial_ids):
    source = s.get(db, ResearchExperiment, experiment_id)
    ensure_experiments_visible(db, [source])
    step = db.scalar(select(ResearchStep).where(ResearchStep.experiment_id == source.id))
    plan = s.get(db, ResearchPlan, step.plan_id) if step else None
    if (source.status != 'completed' or source.study_kind != 'adaptive_category' or not plan
            or not plan.approved_at or step.step_type != 'experiment' or plan.spec.get('kind') != 'adaptive_backtest'):
        raise s.ResearchError('replay_source_unapproved', 'Replay requires a completed, approved adaptive experiment')
    draft = PlanDraft.model_validate(plan.spec)
    if (draft.runtime_artifact_id or draft.event_risk or draft.sealed_holdout or draft.selection_policy
            or source.run_manifest.get('eventRiskContext') or source.run_manifest.get('runtimeArtifactId')
            or plan.snapshot.get('baseline') or len(draft.cost_scenarios) != 2):
        raise s.ResearchError('replay_scope_unsupported', 'Replay supports one native candidate, two windows and two costs without event risk or holdout')
    frozen = plan.snapshot
    require_ready(frozen['preflight'])
    if s.catalog_entry(draft.strategy_type)['algorithm_revision'] != frozen['strategy']['algorithm_revision']:
        raise s.ResearchError('algorithm_changed', 'Replay requires the original native algorithm revision')
    if (source.run_manifest['baseParams'] != frozen['strategy']['params']
            or source.run_manifest['universe'] != frozen['universe']
            or source.run_manifest['algorithmRevision'] != frozen['strategy']['algorithm_revision']):
        raise s.ResearchError('replay_source_mismatch', 'Source experiment differs from its approved strategy or universe')
    if len(trial_ids) != 4 or len(set(trial_ids)) != 4:
        raise s.ResearchError('replay_cells_invalid', 'Select exactly four distinct completed trial cells')
    trials = [s.get(db, ExperimentTrial, identity) for identity in trial_ids]
    candidate_ids = {trial.candidate_id for trial in trials}
    if len(candidate_ids) != 1:
        raise s.ResearchError('replay_cells_invalid', 'Replay cells must belong to one candidate')
    candidate = s.get(db, ExperimentCandidate, next(iter(candidate_ids)))
    windows = {'in_sample': draft.in_sample, 'out_of_sample': draft.out_of_sample}
    costs = {cost.name: cost.model_dump(mode='json', by_alias=True) for cost in draft.cost_scenarios}
    if {(trial.sample_kind, trial.cost_scenario) for trial in trials} != {
            (kind, cost) for kind in windows for cost in costs}:
        raise s.ResearchError('replay_cells_invalid', 'Select both original windows and both original cost scenarios')
    for trial in trials:
        window = windows[trial.sample_kind]
        run = db.get(StrategyRun, trial.backtest_run_id) if trial.backtest_run_id else None
        if (trial.experiment_id != source.id or candidate.experiment_id != source.id or trial.status != 'completed'
                or trial.params != candidate.params or trial.params_hash != candidate.params_hash
                or s.canonical_hash(trial.params) != candidate.params_hash
                or (trial.window_start, trial.window_end) != (window.start_date, window.end_date)
                or trial.cost_config != costs[trial.cost_scenario] or not run or run.status != 'completed'
                or (run.summary_metrics or {}).get('research_data_fingerprint') != source.run_manifest.get('preparedDataset', {}).get('content_sha256')):
            raise s.ResearchError('replay_cells_invalid', 'Source cells, parameters, costs or completed runs differ from approval')
    prepared = source.run_manifest.get('preparedDataset')
    scope = frozen['preflight']['scope_fingerprint']
    if (not prepared or prepared['manifest'].get('research_scope_fingerprint') != scope
            or source.run_manifest.get('approved_input_fingerprint') != scope
            or prepared['manifest']['universe'] != frozen['universe']
            or prepared_dataset_key(prepared['manifest']) != prepared['key']
            or Path(prepared['artifact_dataset_path']) != storage_root() / 'datasets' / str(source.id)):
        raise s.ResearchError('dataset_identity_mismatch', 'Source snapshot is not the original approved experiment input')
    acquire_market_data_read_lock(db, required_scope='forward_only')
    guard_frozen_windows(db, prepared['manifest'])
    pipeline = FrozenPipeline(prepared, draft.in_sample.start_date, draft.out_of_sample.end_date, {})
    pipeline.close()
    return source, plan, draft, candidate, prepared


def create_frozen_replay(db, *, topic_id, source_experiment_id, source_trial_ids, idempotency_key):
    """Create, approve and start four full trials; caller owns clone and commit."""
    identity = actor.get()
    if identity and not identity.get('human'):
        raise s.ResearchError('tool_disabled', 'Frozen replay approval is an operator-only operation', 403)
    projects.scope_lock(db)
    check_write(db, topic_id)
    source_experiment_id = UUID(str(source_experiment_id))
    trial_ids = sorted((UUID(str(item)) for item in source_trial_ids), key=str)

    def action():
        topic = s.get(db, ResearchTopic, topic_id, lock=True)
        projects.require_active(db, topic.project_id)
        if topic.research_kind != 'new_strategy' or topic.status != 'waiting_ai' or topic.current_plan_id:
            raise s.ResearchError('topic_not_editable', 'Frozen replay requires a new, unplanned research topic')
        source, original, draft, candidate, prepared = _source(db, source_experiment_id, trial_ids)
        source_topic = s.get(db, ResearchTopic, source.research_topic_id)
        if topic.project_id != source_topic.project_id:
            raise s.ResearchError('replay_project_mismatch', 'Operator replay must remain in the source project', 403)
        if topic.source.get('type') != 'strategy' or topic.source.get('id') != original.snapshot['strategy']['id']:
            raise s.ResearchError('replay_strategy_mismatch', 'Replay topic must reference the original exact strategy version')
        proposal = {'overrides': candidate.parameter_overrides, 'rationale': 'Exact completed candidate frozen-input replay'}
        space = {path: [value] for path, value in candidate.parameter_overrides.items()}
        if not space:
            # Keep the original allowed space when this candidate has no overrides;
            # the single round and four-trial budget still prohibit another candidate.
            space = draft.parameter_space
        draft = PlanDraft.model_validate({**draft.model_dump(mode='json', by_alias=True),
            'name': topic.title[:128], 'persist_level': 'full',
            'initial_candidates': [proposal], 'parameter_space': space,
            'search_policy': {**draft.search_policy.model_dump(mode='json', by_alias=True), 'maxRounds': 1, 'maxTrials': 5}})
        now = datetime.now(UTC)
        provenance = {'kind': 'completed_frozen_replay', 'source_topic_id': source.research_topic_id,
            'source_plan_id': original.id, 'source_experiment_id': str(source.id),
            'source_trial_ids': [str(item) for item in trial_ids], 'source_candidate_id': str(candidate.id),
            'source_scope_fingerprint': prepared['manifest']['research_scope_fingerprint'],
            'dataset_key': prepared['key'], 'content_sha256': prepared['content_sha256'],
            'metadata_sha256': digest(Path(prepared['artifact_dataset_path']) / 'metadata.json'),
            'candidate_params_hash': candidate.params_hash, 'approved_at': now.isoformat(),
            'input_basis': 'original_approved_frozen_files', 'event_risk_enabled': False}
        snapshot = {**deepcopy(original.snapshot), 'initial_trial_count': 4, 'discovery_budget': 4,
            'holdout_reserved': 0, 'verification_reserved': 1, 'knowledge_refs': [],
            'knowledge_extraction': {'enabled': False}, 'approval_origin': provenance,
            'execution_started_at': now.isoformat()}
        plan = ResearchPlan(topic_id=topic.id, revision=1, spec=draft.model_dump(mode='json', by_alias=True),
            snapshot=snapshot, approved_at=now)
        s.check_computation_budget(plan)
        db.add(plan); db.flush()
        topic.current_plan_id, topic.status, topic.hypothesis = plan.id, 'running', draft.hypothesis
        store_approved_context(db, topic.id, plan.id)
        s.queue_plan_steps(db, topic, plan, draft)
        db.flush()
        step = db.scalar(select(ResearchStep).where(ResearchStep.plan_id == plan.id))
        spec = AdaptiveExperimentSpec(name=draft.name, hypothesis=draft.hypothesis,
            strategyId=draft.strategy_id, strategyType=draft.strategy_type, basketId=draft.basket_id,
            universePolicy=draft.universe_policy, inSample=draft.in_sample, outOfSample=draft.out_of_sample,
            costScenarios=draft.cost_scenarios, initialCash=draft.initial_cash, benchmarkSymbol=draft.benchmark_symbol,
            stopPolicy=draft.stop_policy, persistLevel='full', searchPolicy=draft.search_policy.model_copy(update={'max_trials': 4}),
            initialCandidates=draft.initial_candidates)
        experiment = create_category_study(db, research_topic_id=topic.id, spec=spec,
            idempotency_key=f'research-step:{step.id}', parent_experiment_id=source.id, frozen=snapshot, commit=False)
        created = list(db.scalars(select(ExperimentTrial).where(ExperimentTrial.experiment_id == experiment.id)))
        if len(created) != 4 or any(trial.params_hash != candidate.params_hash or trial.params != candidate.params for trial in created):
            raise s.ResearchError('replay_parameters_changed', 'Current normalization changed the original candidate parameters')
        experiment.run_manifest = {**experiment.run_manifest, 'policyStartedAt': now.isoformat(),
            'dataSnapshotRequired': True, 'approved_input_fingerprint': provenance['source_scope_fingerprint'],
            'frozenReplay': provenance}
        if source.run_manifest.get('benchmark'):
            experiment.run_manifest = {**experiment.run_manifest, 'benchmark': deepcopy(source.run_manifest['benchmark'])}
        step.experiment_id, step.status, step.started_at = experiment.id, 'running', now
        for task in db.scalars(select(AITask).where(AITask.topic_id == topic.id, AITask.status.in_(['waiting_external', 'blocked']))):
            task.status, task.completed_at, task.result = 'completed', now, {'plan_id': plan.id}
        return {'plan_id': plan.id, 'experiment_id': str(experiment.id), 'step_id': step.id,
            'approved_input_fingerprint': provenance['source_scope_fingerprint'],
            'source_trial_ids': provenance['source_trial_ids']}

    result = s.mutation(db, f'frozen_replay:{topic_id}', idempotency_key,
        {'source_experiment_id': str(source_experiment_id), 'source_trial_ids': [str(item) for item in trial_ids]}, action)
    source = s.get(db, ResearchExperiment, source_experiment_id)
    return {**result, 'source_dataset': deepcopy(source.run_manifest['preparedDataset'])}
