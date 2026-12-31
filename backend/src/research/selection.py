"""Deterministic selection from completed, approved out-of-sample trials."""
from datetime import UTC, datetime
import math
from uuid import UUID

from sqlalchemy import select

from src.models.tables import ExperimentCandidate, ExperimentTrial, ResearchExperiment
from src.services.research_experiment_service import canonical_hash


EXECUTION_RULES = {
    'candidate_selection': 'oos_cost_robustness',
    'sample_kind': 'out_of_sample',
    'excess_return': {'cost_scenarios': ['base', 'stress'], 'operator': 'gt', 'value': 0.0},
    'max_drawdown': {'cost_scenario': 'base', 'operator': 'lte', 'reference': 'frozen_baseline'},
    'ranking': [{'metric': 'stress_excess_return', 'direction': 'maximize'},
                {'metric': 'params_hash', 'direction': 'ascending'}],
    'missing_metrics': 'insufficient_evidence',
    'analysis': 'final_only',
}


def _metric(trial, key):
    if trial is None or trial.status != 'completed' or not isinstance(trial.metrics, dict):
        return None
    value = trial.metrics.get(key)
    if type(value) not in (int, float) or not math.isfinite(value):
        return None
    return float(value) if key != 'max_drawdown' or value >= 0 else None


def _require_frozen_protocol(plan):
    from src.research.service import ResearchError
    saved = plan.snapshot.get('execution_protocol', {})
    if any(saved.get(key) != value for key, value in EXECUTION_RULES.items()):
        raise ResearchError('selection_protocol_changed', 'The approved selection rules changed; review a new plan')


def rank_candidates(candidates, trials, baseline_drawdown, excluded):
    """Evaluate both cost scenarios and tie-break qualified trials deterministically."""
    decisions = []
    for candidate in candidates:
        if candidate.is_baseline:
            continue
        checks = []
        for scenario in ('base', 'stress'):
            trial = trials.get((candidate.id, scenario))
            value = _metric(trial, 'excess_return')
            checks.append(dict(metric='excess_return', cost_scenario=scenario, operator='gt', reference=0.0,
                value=value, passed=value is not None and value > 0,
                reason='metric_unavailable' if value is None else None,
                trial_id=str(trial.id) if trial else None,
                run_id=str(trial.backtest_run_id) if trial and trial.backtest_run_id else None))
        trial = trials.get((candidate.id, 'base'))
        value = _metric(trial, 'max_drawdown')
        checks.append(dict(metric='max_drawdown', cost_scenario='base', operator='lte', reference=baseline_drawdown,
            value=value, passed=value is not None and baseline_drawdown is not None and value <= baseline_drawdown,
            reason='baseline_metric_unavailable' if baseline_drawdown is None else 'metric_unavailable' if value is None else None,
            trial_id=str(trial.id) if trial else None,
            run_id=str(trial.backtest_run_id) if trial and trial.backtest_run_id else None))
        status = ('insufficient_evidence' if any(check['reason'] for check in checks)
                  else 'qualified' if all(check['passed'] for check in checks) else 'not_qualified')
        rejected = excluded.get(candidate.id)
        if rejected:
            status = "not_qualified"
        decisions.append(dict(candidate_id=str(candidate.id), params_hash=candidate.params_hash,
            archive_reason=rejected,
            status=status, checks=checks, stress_excess_return=checks[1]['value']))
    qualified = sorted((row for row in decisions if row['status'] == 'qualified'),
        key=lambda row: (-row['stress_excess_return'], row['params_hash']))
    return decisions, qualified


def select_candidate(db, plan, step):
    from src.research.service import ResearchError
    _require_frozen_protocol(plan)
    baseline = plan.snapshot['baseline']
    candidates = list(db.scalars(select(ExperimentCandidate)
        .where(ExperimentCandidate.experiment_id == step.experiment_id).order_by(ExperimentCandidate.params_hash)))
    baselines = [row for row in candidates if row.is_baseline]
    if len(baselines) != 1 or baselines[0].params_hash != baseline['params_hash']:
        raise ResearchError('selection_baseline_mismatch', 'The fixed matrix must retain its exact approved baseline')
    by_id = {row.id: row for row in candidates}
    if any(canonical_hash(row.params) != row.params_hash for row in candidates):
        raise ResearchError('selection_candidate_mismatch', 'Saved candidate parameters do not match their frozen identity')
    window = plan.spec['out_of_sample']
    trials = {}
    for row in db.scalars(select(ExperimentTrial).where(ExperimentTrial.experiment_id == step.experiment_id,
            ExperimentTrial.sample_kind == 'out_of_sample')):
        if str(row.window_start) != window['startDate'] or str(row.window_end) != window['endDate']:
            raise ResearchError('selection_window_mismatch', 'Selection trials must use the approved out-of-sample window')
        owner = by_id.get(row.candidate_id)
        if owner is None or row.params_hash != owner.params_hash or canonical_hash(row.params) != owner.params_hash:
            raise ResearchError('selection_trial_mismatch', 'Trial metrics belong to a different parameter identity')
        key = (row.candidate_id, row.cost_scenario)
        if key in trials:
            raise ResearchError('selection_trial_ambiguous', 'A fixed candidate has duplicate cost-scenario trials')
        trials[key] = row
    baseline_trial = trials.get((baselines[0].id, 'base'))
    baseline_drawdown = _metric(baseline_trial, 'max_drawdown')
    from src.services.exploration_screening import rejections
    excluded = rejections(db, db.get(ResearchExperiment, step.experiment_id), candidates)
    decisions, qualified = rank_candidates(candidates, trials, baseline_drawdown, excluded)
    winner = qualified[0] if qualified else None
    status = ('qualified' if winner else 'insufficient_evidence' if not decisions or any(
        row['status'] == 'insufficient_evidence' for row in decisions) else 'not_qualified')
    policy = plan.spec['selection_policy']
    return dict(status=status, policy=policy, policy_hash=canonical_hash(policy),
        experiment_id=str(step.experiment_id), baseline_candidate_id=str(baselines[0].id),
        baseline_strategy_id=baseline['id'], baseline_params_hash=baseline['params_hash'],
        baseline_trial_id=str(baseline_trial.id) if baseline_trial else None,
        baseline_run_id=str(baseline_trial.backtest_run_id) if baseline_trial and baseline_trial.backtest_run_id else None,
        selected_candidate_id=winner['candidate_id'] if winner else None,
        selected_params_hash=winner['params_hash'] if winner else None,
        candidates=decisions, selected_at=datetime.now(UTC).isoformat())


def frozen_candidate(db, plan, discovery):
    from src.research.schemas import PlanDraft
    from src.research.service import ResearchError, normalize_plan_candidate
    _require_frozen_protocol(plan)
    selected = discovery.output_manifest.get('selection') or {}
    if (selected.get('status') != 'qualified' or selected.get('experiment_id') != str(discovery.experiment_id)
            or selected.get('policy_hash') != canonical_hash(plan.spec['selection_policy'])
            or selected.get('baseline_params_hash') != plan.snapshot['baseline']['params_hash']):
        raise ResearchError('selection_changed', 'The approved candidate selection is unavailable or changed')
    candidate = db.get(ExperimentCandidate, UUID(selected['selected_candidate_id']))
    if (candidate is None or candidate.is_baseline or candidate.experiment_id != discovery.experiment_id
            or candidate.params_hash != selected['selected_params_hash']
            or canonical_hash(candidate.params) != candidate.params_hash):
        raise ResearchError('selection_changed', 'The frozen candidate identity or parameters changed')
    experiment = db.get(ResearchExperiment, discovery.experiment_id)
    from src.services.exploration_screening import rejections
    if rejections(db, experiment, [candidate]):
        raise ResearchError("archive_rejected", "The selected candidate has since been rejected")
    if experiment.run_manifest.get('baseline', {}).get('params_hash') != plan.snapshot['baseline']['params_hash']:
        raise ResearchError('selection_baseline_mismatch', 'The experiment baseline differs from the approved source')
    draft = PlanDraft.model_validate(plan.spec)
    policy = draft.universe_policy.model_dump(mode='json', by_alias=True) if draft.universe_policy else None
    params = normalize_plan_candidate(db, draft, plan.snapshot['strategy']['params'],
        candidate.parameter_overrides, plan.snapshot['universe'].get('symbols', []), policy)
    if canonical_hash(params) != selected['selected_params_hash']:
        raise ResearchError('selection_changed', 'The selected overrides no longer reconstruct the frozen candidate')
    return candidate
