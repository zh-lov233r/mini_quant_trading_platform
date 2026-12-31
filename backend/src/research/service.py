"""Transactional research operations shared by HTTP, workers and the MCP adapter."""
from __future__ import annotations

import os
import json
import copy
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Callable
from uuid import UUID
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, defer
from src.models.tables import ResearchTopic, ResearchPlan, ResearchStep, AITask, ResearchConclusion, ResearchOperation, ResearchAudit, ResearchExperiment, ExperimentCandidate, ExperimentTrial, ExperimentRound, Strategy, StrategyRun
from src.research.schemas import CreationOrigin, TopicCreate, PlanDraft, PlanSpec, AIResult, parse_plan, plan_json_schema
from src.schemas.research import ExperimentRoundSubmit
from src.services.research_read_service import ensure_run_visible
from src.services.adaptive_research_service import _apply_scalar_overrides, _normalize_candidate, submit_experiment_round, build_adaptive_report
from src.services.research_experiment_service import _load_universe, canonical_hash, cancel_experiment
from src.services.strategy_registry import build_strategy_catalog, required_feature_keys
from src.services.strategy_service import validate_strategy_params

TERMINAL = {"completed", "partially_failed", "failed", "cancelled"}
MAX_RESPONSE_BYTES = 65536
AUDIT_OWNER_UNSET = object()


class ResearchError(ValueError):
    def __init__(self, code: str, message: str, status: int = 409, retryable: bool = False):
        self.code, self.status, self.retryable = code, status, retryable
        super().__init__(message)

    def payload(self):
        return {"error_code": self.code, "message": str(self), "retryable": self.retryable}


def json_value(value):
    return json.loads(json.dumps(value, default=lambda v: float(v) if isinstance(v, Decimal) else v.isoformat() if isinstance(v, (datetime,date)) else str(v), allow_nan=False))


def row(item):
    return json_value({c.name: getattr(item, c.name) for c in item.__table__.columns})


def bounded(value):
    value = json_value(value)
    if len(json.dumps(value, ensure_ascii=False).encode()) > MAX_RESPONSE_BYTES:
        raise ResearchError("response_too_large", "Use a smaller page or a specific evidence resource.", 413)
    return value


def get(db, model, identity, *, lock=False):
    item = db.scalar(select(model).where(model.id == identity).with_for_update()) if lock else db.get(model, identity)
    if item is None:
        raise ResearchError("not_found", f"{model.__tablename__} record not found", 404)
    return item


def mutation(db: Session, operation: str, key: str, arguments: dict, action: Callable, *, audit_topic_id=AUDIT_OWNER_UNSET):
    if not key or len(key) > 128:
        raise ResearchError("invalid_idempotency_key", "idempotency_key requires 1 to 128 characters", 422)
    from src.codex.scope import check_operation
    check_operation(db, operation)
    identity = canonical_hash([operation, key])
    if db.bind.dialect.name == "postgresql":
        # Same key serializes before lookup; the result and domain writes share one transaction.
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": int(identity[:16], 16) - 2**63})
    old = db.get(ResearchOperation, identity)
    digest = canonical_hash(arguments)
    if old:
        if old.request_hash != digest:
            raise ResearchError("idempotency_conflict", "This key already belongs to different arguments")
        return old.result
    result = bounded(action())
    db.add(ResearchOperation(id=identity, request_hash=digest, result=result))
    owner = (operation.split(":")[1] if ":" in operation and not operation.startswith("ai_result:") else None) if audit_topic_id is AUDIT_OWNER_UNSET else audit_topic_id
    db.add(ResearchAudit(tool=operation.split(":")[0], topic_id=owner, arguments_hash=digest, result_status="completed", duration_ms=0))
    db.flush()
    return result


def catalog_entry(strategy_type):
    item = next((x for x in build_strategy_catalog() if x["strategy_type"] == strategy_type), None)
    if item is None:
        raise ResearchError("unsupported_strategy", "Strategy is not in the native catalog", 422)
    return item


def source_reference(db, kind, identity):
    if kind == "strategy":
        s = get(db, Strategy, identity)
        return {"type": kind, "id": str(s.id), "name":s.name, "strategy_type": s.strategy_type,
            "version": s.version, "algorithm_revision": s.algorithm_revision,
            "uri": f"quant://strategy/{s.id}"}
    run = get(db, StrategyRun, identity)
    if run.mode != "backtest":
        raise ResearchError("invalid_source", "Only backtests can be research evidence", 422)
    ensure_run_visible(db, run)
    return backtest_reference(run, get(db, Strategy, run.strategy_id).name)


def backtest_reference(run, strategy_name):
    return {"type": "backtest", "id": str(run.id), "name":f"{strategy_name} · {run.window_start} — {run.window_end}", "strategy_id": str(run.strategy_id),
        "version": run.strategy_version, "uri": f"quant://backtest/{run.id}/summary"}


def selected_baseline(db, baseline_id, source):
    source_strategy_id = source.get('strategy_id') if source.get('type') == 'backtest' else source.get('id')
    baseline_id = baseline_id or UUID(source_strategy_id)
    if source_strategy_id and str(baseline_id) != source_strategy_id:
        raise ResearchError('baseline_source_mismatch', 'The selected version must match the source', 422)
    strategy = get(db, Strategy, baseline_id)
    params = copy.deepcopy(strategy.params)
    revision = strategy.algorithm_revision
    if source.get('type') == 'backtest':
        run = get(db, StrategyRun, UUID(source['id']))
        revision = (run.summary_metrics or {}).get('kernel', {}).get('strategy_revision')
        params = {k: copy.deepcopy(v) for k, v in run.config_snapshot.items() if k in {'signal','risk','execution','universe','metadata'}}
        if not all(k in params for k in ('signal','risk','execution')):
            raise ResearchError('baseline_snapshot_unavailable', 'The source backtest has no complete rule snapshot', 422)
        # A run's recorded version is authoritative, never reconstruct a historical version.
        if run.strategy_version != strategy.version:
            raise ResearchError('baseline_version_unavailable', 'The backtest version no longer matches its strategy record', 422)
    baseline = {'id': str(strategy.id), 'version': strategy.version, 'strategy_type': strategy.strategy_type,
        'name': strategy.name, 'params': params, 'params_hash': canonical_hash(params), 'algorithm_revision': revision}
    return baseline_id, baseline


def create_topic(db, payload: TopicCreate, key, origin: CreationOrigin | None = None):
    from src.research import projects
    projects.scope_lock(db)
    from src.codex.scope import actor
    identity = actor.get()
    if origin is None:
        origin = 'codex' if os.environ.get('CODEX_THREAD_ID') else 'direct'
    if identity and not identity.get('human'):
        raise ResearchError('tool_disabled', 'Only browser confirmation can create a research topic', 403)
    def action():
        project = projects.require_active(db, str(payload.project_id), public=True)
        source = source_reference(db, payload.source_type, payload.source_id) if payload.source_type else {}
        baseline_id = payload.baseline_strategy_id
        baseline = None
        if payload.research_kind == 'improve_strategy':
            baseline_id, baseline = selected_baseline(db, baseline_id, source)
        topic = ResearchTopic(title=payload.title or payload.question.strip()[:160],
            question=payload.question.strip(), source=source, status="waiting_ai", project_id=project.id,
            research_kind=payload.research_kind, baseline_strategy_id=baseline_id, baseline_snapshot=baseline,
            creation_context={"creation_origin": origin, "project": projects.background(db, project.id), "turn_id": identity.get('turn_id') if identity else None})
        db.add(topic); db.flush()
        task = AITask(topic_id=topic.id, task_type='diagnose' if topic.research_kind == 'diagnosis' else 'plan',
            requested_output_schema=AIResult.model_json_schema() if topic.research_kind == 'diagnosis' else plan_json_schema())
        db.add(task); db.flush()
        return row(topic)
    return mutation(db, "create_topic", key, payload.model_dump(mode="json"), action)


def create_topic_from_intake(db, *, project_id, proposal, subjects, creation_context):
    """Internal transaction kernel; the draft promotion command owns authorization and locks."""
    from src.research import projects
    project = projects.require_active(db, project_id)
    kind = proposal['research_kind']
    concrete = [item for item in subjects if item['kind'] in {'strategy', 'backtest'}]
    source = {key: deepcopy_value for key, deepcopy_value in concrete[0].items()
        if key in {'id', 'name', 'version', 'uri'}} if concrete else {}
    if concrete:
        source['type'] = concrete[0]['kind']
        source['strategy_id'] = concrete[0]['strategy_snapshot']['id']
    baseline = None
    if kind == 'improve_strategy':
        if len(concrete) != 1:
            raise ResearchError('baseline_required', 'Improvement requires one exact baseline version', 422)
        baseline = copy.deepcopy(concrete[0]['strategy_snapshot'])
    topic = ResearchTopic(project_id=project.id, title=proposal['title'], question=proposal['question'],
        hypothesis=proposal.get('objective'), research_kind=kind, source=source, status='waiting_ai',
        baseline_strategy_id=UUID(baseline['id']) if baseline else None, baseline_snapshot=baseline,
        creation_context={**copy.deepcopy(creation_context), 'creation_origin': 'platform', 'subjects': copy.deepcopy(subjects),
            'objective': proposal.get('objective'), 'project': projects.background(db, project.id)})
    db.add(topic); db.flush()
    db.add(AITask(topic_id=topic.id, task_type='diagnose' if kind == 'diagnosis' else 'plan',
        context_manifest={'research_kind': kind},
        requested_output_schema=AIResult.model_json_schema() if kind == 'diagnosis' else plan_json_schema()))
    db.flush()
    return topic


def list_topics(db, project_id, limit=50, offset=0, status=None):
    stmt = select(ResearchTopic).where(ResearchTopic.project_id == project_id).order_by(ResearchTopic.updated_at.desc(), ResearchTopic.id)
    if status: stmt = stmt.where(ResearchTopic.status == status)
    return bounded({"items": [row(t) for t in db.scalars(stmt.limit(limit).offset(offset))], "limit": limit, "offset": offset})


def guard_window(db, start, end):
    """Seals are global in the local research profile, so a new topic cannot bypass them."""
    from src.services.research_read_service import sealed_windows, window_sealed
    if window_sealed(sealed_windows(db), start, end):
        raise ResearchError("sealed_holdout", "This date window is sealed until Quant freezes the champion", 403)


def check_computation_budget(plan):
    from src.research.budgets import deadline
    expires = deadline(plan)
    if expires and datetime.now(UTC)>=expires:
        raise ResearchError("time_budget_exceeded","The approved plan duration has elapsed; approve a new plan before more computation")


def retry_unstarted_holdout(db, topic_id, step_id, key):
    """Retry a seal-gate failure before any holdout experiment was created."""
    from src.research.projects import human_only
    from src.research.budgets import plan_budget
    human_only()
    def action():
        topic = get(db, ResearchTopic, topic_id, lock=True)
        step = get(db, ResearchStep, step_id)
        plan = get(db, ResearchPlan, step.plan_id)
        if (step.topic_id != topic.id or topic.current_plan_id != plan.id or not plan.approved_at
                or step.executor_type != 'quant' or step.step_type != 'holdout'
                or step.status != 'blocked' or step.error_code != 'sealed_holdout'
                or step.experiment_id is not None or topic.status != 'waiting_user'):
            raise ResearchError('holdout_retry_not_allowed', 'Only an unstarted current approved holdout blocked by its seal can retry')
        manifests = db.scalars(select(ResearchExperiment.run_manifest).join(ResearchStep,
            ResearchStep.experiment_id == ResearchExperiment.id).where(ResearchStep.plan_id == plan.id))
        if any((value or {}).get('technical_failure') for value in manifests):
            raise ResearchError('research_technical_failure', 'A technical failure requires a new approved plan')
        check_computation_budget(plan)
        budget = plan_budget(db, plan)
        if budget['holdout_reserved'] < plan.snapshot['holdout_reserved']:
            raise ResearchError('budget_exceeded', 'The reserved holdout budget is no longer available')
        step.output_manifest = {**(step.output_manifest or {}), 'blocked_attempts': [
            *(step.output_manifest or {}).get('blocked_attempts', []),
            {'error_code': step.error_code, 'error_detail': step.error_detail,
             'retried_at': datetime.now(UTC).isoformat()}]}
        step.status, topic.status = 'ready', 'running'
        step.error_code = step.error_detail = None
        return {'step_id': step.id, 'status': step.status}
    return mutation(db, f'holdout_retry:{topic_id}', key, {'step_id': step_id}, action)


def check_candidates(draft: PlanDraft, candidates):
    for candidate in candidates:
        for path, value in candidate.overrides.items():
            allowed = draft.parameter_space.get(path)
            if allowed is None or not any(type(v) is type(value) and v == value or
                not isinstance(v, bool) and not isinstance(value, bool) and v == value for v in allowed):
                raise ResearchError("outside_approved_parameters", f"Parameter outside approved space: {path}", 422)


def validate_plan(db, topic_id: str, draft: PlanSpec, *, frozen_universe=None):
    topic = get(db, ResearchTopic, topic_id)
    if draft.kind == 'strategy_comparison':
        if topic.research_kind != 'strategy_comparison':
            raise ResearchError('research_kind_mismatch', 'Comparison plans require a comparison topic', 422)
        from src.research.comparison import validate
        return validate(db, topic_id, draft, frozen_universe=frozen_universe)
    if draft.kind == 'signal_effectiveness':
        if topic.research_kind != 'signal_effectiveness':
            raise ResearchError('research_kind_mismatch', 'Signal plans require a signal research topic', 422)
        from src.research.signal_execution import validate_signal_plan
        return validate_signal_plan(db, topic_id, draft, frozen_universe=frozen_universe)
    if topic.research_kind not in {'new_strategy', 'improve_strategy'}:
        raise ResearchError('research_kind_mismatch', 'Adaptive plans require strategy research', 422)
    guard_window(db, draft.in_sample.start_date, draft.out_of_sample.end_date)
    if draft.runtime_artifact_id:
        from src.research.artifact_runtime import artifact_catalog
        catalog = artifact_catalog(db, draft.runtime_artifact_id, topic_id=topic_id)
        if catalog['strategy_type'] != draft.strategy_type:
            raise ResearchError('artifact_algorithm_mismatch', 'Artifact does not contain the approved algorithm', 422)
    else:
        catalog = catalog_entry(draft.strategy_type)
    strategy = get(db, Strategy, draft.strategy_id) if draft.strategy_id else None
    if strategy and strategy.strategy_type != draft.strategy_type and not draft.runtime_artifact_id:
        raise ResearchError("strategy_type_mismatch", "Selected strategy has a different type", 422)
    baseline = copy.deepcopy(topic.baseline_snapshot) if topic.research_kind == 'improve_strategy' else None
    if draft.selection_policy and baseline is None:
        raise ResearchError('selection_baseline_required', 'Fixed selection requires an improve-strategy topic with an exact baseline', 422)
    if baseline:
        if str(draft.strategy_id) != baseline['id']:
            raise ResearchError('baseline_version_mismatch', 'The research plan must use its selected baseline version', 422)
        if draft.strategy_type != baseline['strategy_type']:
            raise ResearchError('baseline_algorithm_type_mismatch', 'Improve the selected algorithm revision; use new-strategy research for another algorithm category', 422)
        from src.services.strategy_registry import require_strategy_algorithm
        require_strategy_algorithm(strategy)
        if baseline.get('algorithm_revision') is None:
            raise ResearchError('baseline_algorithm_unknown', 'The source has no recorded algorithm identity', 422)
        if baseline['algorithm_revision'] != strategy.algorithm_revision:
            raise ResearchError('baseline_algorithm_unavailable', 'The recorded baseline algorithm is not installed', 422)
    base = baseline['params'] if baseline and not draft.runtime_artifact_id else strategy.params if strategy and not draft.runtime_artifact_id else catalog['defaults']
    params = _apply_scalar_overrides(base, draft.strategy_overrides)
    if draft.runtime_artifact_id:
        from src.research.artifact_runtime import normalize_candidate
        params = normalize_candidate(db, draft.runtime_artifact_id, params)
    else:
        params = validate_strategy_params(db, strategy_type=draft.strategy_type, params=params, description=draft.hypothesis)
    if frozen_universe is None:
        symbols, universe = _load_universe(db, draft)
    else:
        universe = frozen_universe
        symbols = universe.get('symbols', [])
    policy = draft.universe_policy.model_dump(mode="json", by_alias=True) if draft.universe_policy else None
    for path, values in draft.parameter_space.items():
        for value in values:
            normalize_plan_candidate(db, draft, params, {path:value}, symbols, policy)
    check_candidates(draft, draft.initial_candidates)
    hashes = set()
    for candidate in draft.initial_candidates:
        normalized = normalize_plan_candidate(db, draft, params, candidate.overrides, symbols, policy)
        hashes.add(canonical_hash(normalized))
    if baseline:
        baseline['params'] = _normalize_candidate(db, strategy_type=baseline['strategy_type'], base_params=baseline['params'],
            overrides={}, symbols=symbols, basket_id=draft.basket_id, universe_policy=policy)
        baseline['params_hash'] = canonical_hash(baseline['params'])
        hashes.add(baseline['params_hash'])
    reserve = len(draft.cost_scenarios) * (2 if baseline else 1) if draft.sealed_holdout else 0
    verification_reserve = 1
    discovery_budget = draft.search_policy.max_trials - reserve - verification_reserve
    batch = None
    if draft.batch_search:
        from src.research.batch_search import bind_ranker, enumerate_grid
        batch, _ = enumerate_grid(db, draft, params, symbols, baseline)
    initial_count = (batch["formal"] if batch else len(hashes)) * 2 * len(draft.cost_scenarios)
    if discovery_budget < max(4, initial_count):
        raise ResearchError("budget_exceeded", f"Budget must cover initial trials and reserved holdout trials. Required {initial_count + reserve + verification_reserve}, short by {initial_count - discovery_budget}", 422)
    snapshot = {"batch_search": batch, "strategy": {"id": str(strategy.id) if strategy else None,
        "version": strategy.version if strategy else 1, "strategy_type": draft.strategy_type,
        "params": params, "algorithm_revision": catalog.get("algorithm_revision"),
        "required_features": catalog.get('required_features', []) if draft.runtime_artifact_id else required_feature_keys(draft.strategy_type, params)},
        "runtime_artifact_id": str(draft.runtime_artifact_id) if draft.runtime_artifact_id else None,
        "baseline": baseline, "verification_reserved": verification_reserve,
        "universe": universe, "initial_trial_count": initial_count,
        "discovery_budget": discovery_budget, "holdout_reserved": reserve}
    from src.research.preflight import check_plan, execution_protocol
    snapshot['preflight'] = check_plan(db, draft, snapshot)
    if batch:
        bind_ranker(batch, draft, snapshot['preflight'])
    snapshot['execution_protocol'] = execution_protocol([item.model_dump(mode='json') for item in draft.search_policy.objectives])
    if draft.selection_policy:
        from src.research.selection import EXECUTION_RULES
        snapshot['execution_protocol'] = {**snapshot['execution_protocol'], **copy.deepcopy(EXECUTION_RULES)}
    return snapshot


def normalize_plan_candidate(db, draft, params, overrides, symbols, policy):
    if draft.runtime_artifact_id:
        from src.research.artifact_runtime import normalize_candidate
        value = _apply_scalar_overrides(params, overrides)
        value['universe'] = {'symbols': symbols, 'selection_mode': 'point_in_time_liquid' if policy else 'stock_basket', **({'policy': policy} if policy else {})}
        return normalize_candidate(db, draft.runtime_artifact_id, value)
    return _normalize_candidate(db, strategy_type=draft.strategy_type, base_params=params,
        overrides=overrides, symbols=symbols, basket_id=draft.basket_id, universe_policy=policy)


def validate_engineering_research_plan(db, topic_id, payload):
    """Approve the future experiment's scope without pretending its code already exists."""
    topic = get(db, ResearchTopic, topic_id)
    if topic.research_kind == 'signal_effectiveness':
        from src.research.signal_execution import validate_signal_plan
        draft = parse_plan(payload, engineering=True)
        if draft.kind != 'signal_effectiveness':
            raise ResearchError('research_kind_mismatch', 'Signal engineering requires a signal plan', 422)
        snapshot = validate_signal_plan(db, topic_id, draft, engineering=True)
        return {**snapshot, 'spec': draft.model_dump(mode='json', by_alias=True)}
    if topic.research_kind not in {'new_strategy', 'improve_strategy'}:
        raise ResearchError('research_kind_required', 'Choose the research type before engineering', 422)
    draft = PlanDraft.model_validate(payload, context={'engineering': True})
    guard_window(db, draft.in_sample.start_date, draft.out_of_sample.end_date)
    check_candidates(draft, draft.initial_candidates)
    if topic.research_kind == 'improve_strategy' and str(draft.strategy_id) != str(topic.baseline_strategy_id):
        raise ResearchError('baseline_version_mismatch', 'Engineering must retain its baseline version', 422)
    if topic.research_kind == 'improve_strategy' and draft.strategy_type != topic.baseline_snapshot['strategy_type']:
        raise ResearchError('baseline_algorithm_type_mismatch', 'Improve the selected algorithm revision; use new-strategy research for another algorithm category', 422)
    _, universe = _load_universe(db, draft)
    universe = freeze_universe(db, draft, universe)
    baseline = topic.research_kind == 'improve_strategy'
    reserve = len(draft.cost_scenarios) * (2 if baseline else 1) if draft.sealed_holdout else 0
    initial = (len({canonical_hash(c.overrides) for c in draft.initial_candidates}) + int(baseline)) * 2 * len(draft.cost_scenarios)
    if initial + reserve + 1 > draft.search_policy.max_trials:
        raise ResearchError('budget_exceeded', 'Budget must include baseline, candidates, holdout and full verification', 422)
    return {'spec': draft.model_dump(mode='json', by_alias=True), 'universe': universe,
        'initial_trial_count': initial, 'holdout_reserved': reserve, 'verification_reserved': 1}


def freeze_universe(db, draft, universe):
    if draft.kind == 'signal_effectiveness':
        return universe  # Signal validation resolves exact instrument IDs and its approved calendar.
    if not universe.get('instrumentIds'):
        from src.services.backtest_universe_service import resolve_backtest_universe
        resolved = resolve_backtest_universe(db, universe['symbols'], start_date=draft.in_sample.start_date,
            end_date=draft.sealed_holdout.end_date if draft.sealed_holdout else draft.out_of_sample.end_date)
        universe = {**universe, 'instrumentIds': resolved.instrument_ids,
            'instrumentCount': len(resolved.instrument_ids), 'instrumentIdentity': resolved.manifest()}
    return universe


def activate_engineering_experiments(db, run, artifact):
    topic = get(db, ResearchTopic, run.topic_id, lock=True)
    if not run.approved_at or topic.status == 'cancelled':
        raise ResearchError('engineering_not_approved', 'Approved engineering is required')
    origin = {'kind': 'engineering_design', 'engineering_run_id': run.id}
    for existing in db.scalars(select(ResearchPlan).where(ResearchPlan.topic_id == topic.id)):
        if existing.snapshot.get('approval_origin') == origin:
            return {'plan_id': existing.id, 'status': topic.status}
    approved = run.approval_snapshot['research_plan']
    if approved['spec'].get('kind') == 'signal_effectiveness':
        spec = copy.deepcopy(approved['spec'])
        for definition in spec['definitions']:
            if not definition.get('strategy_id') and definition.get('strategy_type') == artifact.strategy_type:
                definition['runtime_artifact_id'] = artifact.id
        draft = parse_plan(spec)
    else:
        draft = PlanDraft.model_validate({**approved['spec'], 'runtime_artifact_id': artifact.id})
    snapshot = validate_plan(db, topic.id, draft, frozen_universe=approved['universe'])
    snapshot['approval_origin'] = origin
    snapshot['execution_started_at'] = datetime.now(UTC).isoformat()
    revision = (db.scalar(select(func.max(ResearchPlan.revision)).where(ResearchPlan.topic_id == topic.id)) or 0) + 1
    plan = ResearchPlan(topic_id=topic.id, revision=revision, spec=draft.model_dump(mode='json', by_alias=True),
        snapshot=snapshot, approved_at=run.approved_at)
    check_computation_budget(plan)
    db.add(plan); db.flush()
    from src.research.context_models import ResearchApprovedContext
    db.add(ResearchApprovedContext(plan_id=plan.id, snapshot=copy.deepcopy(run.approval_snapshot.get('research_context'))))
    queue_plan_steps(db, topic, plan, draft)
    topic.current_plan_id, topic.status, topic.hypothesis = plan.id, 'running', draft.hypothesis
    from src.codex import service as codex
    conversation = codex.lock_conversation(db, topic.id)
    config_id = run.approval_snapshot['analysis_config_id']
    from src.models.tables import CodexConfiguration
    config = get(db, CodexConfiguration, config_id)
    plan.snapshot = {**plan.snapshot, 'analysis_budget': {field: getattr(config, field)
        for field in ('max_auto_turns', 'max_auto_tokens', 'timeout_seconds')}}
    conversation.config_id = conversation.approved_config_id = config_id
    conversation.approved_plan_id = plan.id
    conversation.paused = False
    conversation.block_reason = None
    codex.event(db, topic.id, 'engineering_activated', {'plan_id': plan.id, 'engineering_run_id': run.id, 'config_id': config_id})
    for task in db.scalars(select(AITask).where(AITask.topic_id == topic.id, AITask.task_type == 'plan', AITask.status.in_(['waiting_external','blocked']))):
        task.status, task.completed_at, task.result = 'completed', datetime.now(UTC), {'plan_id': plan.id}
    db.flush()
    return {'plan_id': plan.id, 'status': topic.status}


def save_plan(db, topic_id, draft: PlanSpec, key):
    def action():
        topic = get(db, ResearchTopic, topic_id, lock=True)
        from src.codex.scope import check_operation
        check_operation(db, f"save_plan:{topic_id}")
        if topic.status in {"running", "completed", "cancelled"}:
            raise ResearchError("topic_not_editable", "Cancel active work before creating another plan")
        opened_holdout = db.scalar(select(ResearchStep.id).where(ResearchStep.topic_id == topic_id,
            ResearchStep.step_type == 'holdout', ResearchStep.output_manifest['opened_at'].as_string().is_not(None)).limit(1))
        if opened_holdout:
            raise ResearchError('holdout_frozen', 'An opened holdout cannot be used to revise this research')
        snapshot = validate_plan(db, topic_id, draft)
        snapshot = {**snapshot, 'knowledge_extraction': {'enabled': True,
            'budget_scope': 'approved_topic_automatic', 'drafts_require_human_review': True}}
        # Revisions may replace only a finished/cancelled computation, never live work.
        active = db.scalar(select(ResearchStep.id).where(ResearchStep.topic_id == topic_id,
            ResearchStep.status.in_(["running", "ready", "waiting_external"])))
        if active: raise ResearchError("active_step", "Finish or cancel the active step first")
        revision = (db.scalar(select(func.max(ResearchPlan.revision)).where(ResearchPlan.topic_id == topic_id)) or 0) + 1
        plan = ResearchPlan(topic_id=topic_id, revision=revision, spec=draft.model_dump(mode="json", by_alias=True), snapshot=snapshot)
        db.add(plan); db.flush()
        topic.current_plan_id, topic.status, topic.hypothesis = plan.id, "waiting_user", draft.hypothesis
        for task in db.scalars(select(AITask).where(AITask.topic_id == topic_id, AITask.status.in_(["waiting_external", "blocked"]))):
            task.status = "completed" if task.task_type == "plan" else "cancelled"
            task.completed_at = datetime.now(UTC)
            task.result = {"plan_id": plan.id}
        return {"plan_id": plan.id, "revision": revision, "status": topic.status}
    return mutation(db, f"save_plan:{topic_id}", key, draft.model_dump(mode="json", by_alias=True), action)


def save_plan_persist_level(db, topic_id, plan_id, persist_level, key, options=None):
    def action():
        topic = get(db, ResearchTopic, topic_id, lock=True)
        plan = get(db, ResearchPlan, plan_id)
        if (plan.topic_id != topic.id or topic.current_plan_id != plan.id or plan.approved_at
                or topic.status != 'waiting_user' or plan.spec.get('kind') != 'adaptive_backtest'):
            raise ResearchError('stale_plan', 'Choose the current unapproved backtest plan')
        spec = {**plan.spec, "persist_level": persist_level}
        if options:
            spec["batch_search"] = options["batch_search"]
            spec["search_policy"] = {**spec["search_policy"], "maxTrials": options["max_trials"]}
            if spec["batch_search"]:
                spec["search_policy"]["maxRounds"] = 1
        draft = PlanDraft.model_validate(spec)
        refs = copy.deepcopy(plan.snapshot.get('knowledge_refs', []))
        from src.knowledge.service import validate_refs
        reason = validate_refs(db, refs)
        if reason:
            raise ResearchError(reason, 'Knowledge changed before the plan was saved')
        result = save_plan(db, topic_id, draft, key)
        if 'knowledge_refs' in plan.snapshot:
            revised = get(db, ResearchPlan, result['plan_id'])
            revised.snapshot = {**revised.snapshot, 'knowledge_refs': refs}
        return result
    return mutation(db, f'plan_persist_level:{topic_id}', key,
        {'plan_id': plan_id, 'persist_level': persist_level, 'options': options}, action)


def queue_plan_steps(db, topic, plan, draft):
    if draft.kind == 'strategy_comparison':
        from src.research.comparison import queue_steps
        queue_steps(db, topic, plan)
        return
    is_signal = draft.kind == 'signal_effectiveness'
    db.add(ResearchStep(topic_id=topic.id, plan_id=plan.id, sequence=1,
        step_type='signal_study' if is_signal else 'experiment',
        executor_type='signal' if is_signal else 'quant', status='ready'))
    if draft.sealed_holdout:
        db.add(ResearchStep(topic_id=topic.id, plan_id=plan.id, sequence=2,
            step_type='holdout', executor_type='signal' if is_signal else 'quant', status='pending'))


def approve_plan(db, topic_id, plan_id, key, auto_verify=False, *, analysis_budget=None):
    from src.research.projects import scope_lock
    scope_lock(db)
    def action():
        topic = get(db, ResearchTopic, topic_id, lock=True)
        plan = get(db, ResearchPlan, plan_id)
        if plan.topic_id != topic.id or topic.current_plan_id != plan.id or topic.status != "waiting_user":
            raise ResearchError("stale_plan", "Only the current waiting plan can be approved")
        if plan.approved_at: return {"plan_id":plan.id, "status":topic.status}
        draft = parse_plan(plan.spec)
        if auto_verify and draft.kind != 'adaptive_backtest':
            raise ResearchError('verification_not_supported', 'Only candidate studies support verification', 422)
        # Freeze at approval, after checking current data and strategy inputs again.
        reviewed_batch = plan.snapshot.get("batch_search")
        knowledge_refs = plan.snapshot.get('knowledge_refs', [])
        extraction = plan.snapshot.get('knowledge_extraction')
        plan.snapshot = {**validate_plan(db, topic_id, draft), 'knowledge_refs': knowledge_refs}
        if reviewed_batch != plan.snapshot.get("batch_search"):
            raise ResearchError("grid_changed", "Grid changed after review. Save a new revision.")
        if extraction: plan.snapshot = {**plan.snapshot, 'knowledge_extraction': extraction}
        plan.snapshot = {**plan.snapshot, 'universe': freeze_universe(db, draft, plan.snapshot['universe'])}
        if analysis_budget is not None:
            plan.snapshot = {**plan.snapshot, 'analysis_budget': analysis_budget}
        if auto_verify:
            plan.snapshot = {**plan.snapshot, 'auto_verify': True}
        if draft.kind == 'adaptive_backtest':
            from src.research.preflight import require_ready
            require_ready(plan.snapshot['preflight'])
        plan.approved_at = datetime.now(UTC)
        from src.research.context_service import store_approved_context
        store_approved_context(db, topic_id, plan_id)
        queue_plan_steps(db, topic, plan, draft)
        topic.status = "running"
        return {"plan_id":plan.id, "status":topic.status}
    return mutation(db, f"approve_plan:{topic_id}", key, {"plan_id":plan_id, "auto_verify":auto_verify}, action)


def plan_preview(plan):
    data = row(plan)
    if data['snapshot'].get('preflight'):
        data['snapshot']['preflight'].pop('event_risk_context', None)
    universe = data["snapshot"].pop("universe")
    data["snapshot"]["universe_summary"] = {k:v for k,v in universe.items()
        if k not in {"symbols", "instrumentIds", "sessions", "holdout_sessions", "closes_at", "instrumentIdentity"}}
    data["snapshot"]["universe_summary"]["symbol_count"] = len(universe.get("symbols", [])) or universe.get("instrumentCount", 0)
    if 'sessions' in universe:
        data['snapshot']['universe_summary'].update(session_count=len(universe['sessions']),
            holdout_session_count=len(universe['holdout_sessions']), calendar_fingerprint=canonical_hash(universe['closes_at']))
    return data


def screen_page(db, topic_id, step_id, offset, limit):
    step = get(db, ResearchStep, step_id)
    evidence = step.output_manifest.get("screen")
    if str(step.topic_id) != str(topic_id) or step.sequence != 1 or not evidence:
        raise ResearchError("screen_unavailable", "No verified screen for this step", 404)
    rows = evidence["scores"]
    selected = set(evidence["selected"])
    empty = dict(training_return=None, training_fills=None, training_drawdown=None,
                 window_returns=None, quality_score=None, exploration_score=None, rolling_adjustment=None,
                 model_adjustment=None, model_through=None, market_regime=None, top_k_probability=None,
                 unique_first_probability=None, coverage_penalty=None, model_confidence=None, neighbor_count=None,
                 neighbor_dispersion=None, neighbor_adjustment=None, selected_window=None, selected_by=None)
    items = [{**empty, **x, "selected": x["params_hash"] in selected} for x in rows[offset:offset+limit]]
    return dict(offset=offset, limit=limit, total=len(rows), items=items,
                next_offset=offset+limit if offset+limit < len(rows) else None)


def topic_detail(db, topic_id):
    topic = get(db, ResearchTopic, topic_id)
    plan = get(db, ResearchPlan, topic.current_plan_id) if topic.current_plan_id else None
    steps = list(db.scalars(select(ResearchStep).where(ResearchStep.topic_id == topic_id).order_by(ResearchStep.plan_id, ResearchStep.sequence).limit(100)))
    tasks = list(db.scalars(select(AITask).options(defer(AITask.context_manifest), defer(AITask.requested_output_schema)).where(AITask.topic_id == topic_id).order_by(AITask.created_at.desc()).limit(10)))
    experiments = list(db.scalars(select(ResearchExperiment).options(defer(ResearchExperiment.report), defer(ResearchExperiment.run_manifest)).where(ResearchExperiment.research_topic_id == topic_id).order_by(ResearchExperiment.created_at).limit(50)))
    conclusion = db.scalar(select(ResearchConclusion).where(ResearchConclusion.topic_id == topic_id))
    evidence = [{"uri":f"quant://experiment/{e.id}/summary", "status":e.status} for e in experiments]
    source = dict(topic.source)
    if source:
        model = Strategy if source["type"] == "strategy" else StrategyRun
        source["available"] = db.get(model, UUID(source["id"])) is not None
    task_rows = []
    for task in tasks:
        item = json_value({c.name:getattr(task,c.name) for c in task.__table__.columns if c.name not in {"context_manifest","requested_output_schema"}})
        if task.result:
            analysis = task.result.get("analysis", "")
            # Pending engineering descriptions must remain complete for informed approval.
            limit = 12000 if task.result.get("outcome") == "engineering" and topic.status == "waiting_user" and task.id == tasks[0].id else 1000
            item["result"] = {"outcome":task.result.get("outcome"), "analysis":analysis[:limit], "analysis_truncated":len(analysis)>limit}
        if item.get("error"):
            item["error"]["message"] = str(item["error"].get("message", ""))[:500]
        task_rows.append(item)
    activity = list(db.scalars(select(ResearchAudit).where(ResearchAudit.topic_id == topic_id)
        .order_by(ResearchAudit.created_at.desc()).limit(20)))
    studies = [study_summary(db, step.id, include_result=False) for step in steps
        if (step.output_manifest or {}).get('study_result')]
    evidence.extend({'uri': item['uri'], 'status': item['status']} for item in studies)
    origin = topic.creation_context
    from src.research.budgets import cumulative_budget
    return bounded({"topic":row(topic), "source":source, "plan":plan_preview(plan) if plan else None,
        'cumulative_budget': cumulative_budget(db, topic_id),
        'intake': {'project_id': origin['project_conversation_id'], 'draft_id': origin['task_draft_id']} if origin.get('task_draft_id') else None,
        'studies': studies,
        "steps":[{**row(s), 'output_manifest': {key: value for key, value in (s.output_manifest or {}).items()
            if key not in ('study_result', 'screen', 'screen_partial')}} for s in steps], "ai_tasks":task_rows,
        "activity":[row(event) for event in activity],
        "experiments":[{"id":str(e.id),"status":e.status,"progress":e.progress} for e in experiments],
        "evidence":evidence, "conclusion":row(conclusion) if conclusion else None})


def study_summary(db, step_id, *, include_result=True):
    step = get(db, ResearchStep, step_id)
    plan = get(db, ResearchPlan, step.plan_id)
    value = (step.output_manifest or {}).get('study_result')
    if value is None:
        raise ResearchError('study_not_available', 'The study has no saved result', 404)
    window = plan.spec.get('sealed_holdout') if step.step_type == 'holdout' else plan.spec.get('window')
    if window:
        guard_window(db, window['startDate'], window['endDate'])
    for ref in value.get('evidence_refs', []):
        if ref.startswith('quant://experiment/'):
            experiment_summary(db, ref.split('/')[3])
    if value.get('evidence'):
        value = {**value, 'evidence': {key: value['evidence'][key] for key in ('uri', 'sha256')}}
    if value.get('summary', {}).get('definitions'):
        summary = value['summary']
        definitions = [{key: definition[key] for key in ('key', 'name', 'identity', 'params_hash') if key in definition}
            | {'strategy_type': definition['runtime']['strategy_type']} for definition in summary['definitions']]
        value = {**value, 'summary': {**summary, 'definitions': definitions}}
    return bounded({'kind': plan.spec['kind'], 'step_id': step.id, 'status': step.status,
        'uri': f'quant://study/{step.id}/summary', 'result': value if include_result else None,
        'available': True, 'error': step.error_detail})


def topic_study(db, topic_id, step_id):
    step = get(db, ResearchStep, step_id)
    if step.topic_id != topic_id:
        raise ResearchError('wrong_owner', 'Study does not belong to this research', 403)
    return study_summary(db, step_id)


def experiment_summary(db, experiment_id):
    e = db.get(ResearchExperiment, UUID(str(experiment_id)), options=[defer(ResearchExperiment.report), defer(ResearchExperiment.run_manifest)])
    if e is None:
        raise ResearchError('not_found', 'Experiment not found', 404)
    from src.services.research_read_service import ensure_experiments_visible
    ensure_experiments_visible(db, [e])
    step = db.scalar(select(ResearchStep).where(ResearchStep.experiment_id == e.id))
    candidates = list(db.scalars(select(ExperimentCandidate).where(ExperimentCandidate.experiment_id == e.id)
        .order_by(ExperimentCandidate.params_hash).limit(25)))
    return bounded({"id":str(e.id),"topic_id":e.research_topic_id,"status":e.status,"progress":e.progress,
        "candidates":[{"id":str(c.id),"params_hash":c.params_hash,"overrides":c.parameter_overrides,
            "is_baseline":c.is_baseline,"metrics":c.aggregate_metrics,"pareto_rank":c.pareto_rank} for c in candidates],
        "error_code":e.error_code,"error_message":e.error_message,
        "selection": (step.output_manifest or {}).get('selection') if step else None,
        "evidence_refs":[f"quant://experiment/{e.id}/summary"]})


def get_context(db, topic_id, task_id=None):
    from src.research.input_context import get_context as task_context
    return task_context(db, topic_id, task_id)


def validate_evidence(db, topic_id, refs):
    topic = get(db, ResearchTopic, topic_id)
    allowed = {topic.source.get("uri")} if topic.source else set()
    allowed.update(item['uri'] for item in topic.creation_context.get('subjects', []) if item.get('uri'))
    allowed.update(topic.creation_context.get('discovered_evidence', []))
    allowed.update(f'quant://study/{step.id}/summary' for step in db.scalars(select(ResearchStep).where(
        ResearchStep.topic_id == topic_id)) if (step.output_manifest or {}).get('study_result'))
    allowed.update(f'quant://research-step/{step.id}/signals' for step in db.scalars(select(ResearchStep).where(
        ResearchStep.topic_id == topic_id, ResearchStep.executor_type == 'signal')) if (step.output_manifest or {}).get('study_result'))
    for e in db.scalars(select(ResearchExperiment).options(defer(ResearchExperiment.report), defer(ResearchExperiment.run_manifest)).where(ResearchExperiment.research_topic_id == topic_id)):
        allowed.add(f"quant://experiment/{e.id}/summary")
        for t in db.scalars(select(ExperimentTrial).where(ExperimentTrial.experiment_id == e.id)):
            if t.backtest_run_id:
                allowed.add(f"quant://backtest/{t.backtest_run_id}/summary")
    if any(ref not in allowed for ref in refs):
        raise ResearchError("invalid_evidence", "Evidence must belong to this topic", 422)
    for ref in refs:
        if ref.startswith("quant://backtest/"):
            ensure_run_visible(db, get(db, StrategyRun, UUID(ref.split('/')[3])))
        elif ref.startswith("quant://experiment/"):
            experiment_summary(db,ref.split('/')[3])
        elif ref.startswith("quant://strategy/"):
            get(db,Strategy,UUID(ref.split('/')[3]))
        elif ref.startswith('quant://study/'):
            study_summary(db, ref.split('/')[3])
        elif ref.startswith('quant://research-step/'):
            from src.research.signal_execution import read_evidence
            read_evidence(db, topic_id, ref.split('/')[3], 0, 1)


def complete_research_step(db, topic, plan, step, *, stop_reason=None):
    """Finish computation and advance the approved next step in the same transaction."""
    step.status, step.completed_at = 'completed', datetime.now(UTC)
    holdout = db.scalar(select(ResearchStep).where(ResearchStep.plan_id == plan.id,
        ResearchStep.step_type == 'holdout'))
    if stop_reason:
        step.output_manifest = {**(step.output_manifest or {}), 'conclusion': {'status': stop_reason}}
        if holdout and holdout.status == 'pending':
            holdout.status, holdout.completed_at = 'cancelled', datetime.now(UTC)
            holdout.output_manifest = {**(holdout.output_manifest or {}), 'not_opened_reason': stop_reason}
    if holdout and holdout.status == 'pending':
        holdout.status, topic.status = 'ready', 'running'
        return False
    return True


def queue_final_review(db, topic, step):
    """Topic locking serializes the one final review for this completed step."""
    from src.research.executors import research_executor
    task = db.scalar(select(AITask).where(AITask.step_id == step.id, AITask.task_type == 'final_review'))
    if task is None:
        task = research_executor().prepare(topic_id=topic.id, step_id=step.id, task_type='final_review',
            context={'experiment_id': str(step.experiment_id),
                'evidence_uri': f'quant://experiment/{step.experiment_id}/summary'})
        db.add(task)
    step.status, topic.status = 'waiting_external', 'waiting_ai'


def submit_result(db, task_id, result: AIResult, key):
    def action():
        task = get(db, AITask, task_id)
        topic = get(db, ResearchTopic, task.topic_id, lock=True)
        db.refresh(task)
        from src.codex.scope import check_operation
        check_operation(db, f"ai_result:{task_id}")
        if task.version != result.version or task.status not in {"waiting_external","blocked"} or topic.status == "cancelled":
            raise ResearchError("stale_ai_task", "AI task has been completed, replaced or cancelled")
        from src.research.history import ensure_pending_revisions_read
        ensure_pending_revisions_read(db, topic, task)
        if task.task_type == "plan":
            raise ResearchError("plan_required", "Use validate_research_plan and save_research_plan", 422)
        if task.task_type == 'extract_knowledge':
            raise ResearchError('extraction_result_required', 'Use the bound knowledge extraction result tool', 422)
        if result.screening and (not task.step_id or task.task_type not in ("analyze", "final_review")):
            raise ResearchError("invalid_screening", "Screening requires a research analysis task", 422)
        if result.retention and (not task.step_id or task.task_type not in ("analyze", "final_review")):
            raise ResearchError("invalid_retention", "Retention requires an assigned analysis task", 422)
        if task.task_type == 'diagnose':
            if topic.research_kind != 'diagnosis' or result.outcome not in {'conclude', 'blocked'}:
                raise ResearchError('diagnosis_read_only', 'Diagnosis can conclude or request input; it cannot start computation', 422)
            if result.outcome == 'conclude':
                if result.analysis_basis is None or (result.analysis_basis == 'observed_evidence' and not result.evidence_refs):
                    raise ResearchError('diagnosis_basis_required', 'State the reasoning or provide observed evidence', 422)
                validate_evidence(db, topic.id, result.evidence_refs)
                from src.research.retention import retain_references
                retain_references(db, result.evidence_refs)
                db.add(ResearchConclusion(topic_id=topic.id, task_id=task.id, text=result.analysis, evidence_refs=result.evidence_refs))
                topic.status, topic.closed_at = 'completed', datetime.now(UTC)
                task.status, task.completed_at, task.result = 'completed', datetime.now(UTC), result.model_dump(mode='json')
            else:
                task.status, task.error = 'blocked', {'error_code': result.error_code, 'message': result.analysis}
                task.version += 1
            return {'task_id': task.id, 'status': task.status, 'topic_status': topic.status}
        step = get(db, ResearchStep, task.step_id)
        plan = get(db, ResearchPlan, step.plan_id)
        from src.knowledge.service import validate_refs
        knowledge_reason = validate_refs(db, plan.snapshot.get('knowledge_refs', []))
        if knowledge_reason: raise ResearchError(knowledge_reason, 'Frozen knowledge changed or became unavailable before analysis submission')
        if topic.current_plan_id != plan.id or not plan.approved_at:
            raise ResearchError("stale_plan", "Task does not belong to the approved current plan")
        manifests = db.scalars(select(ResearchExperiment.run_manifest).join(
            ResearchStep, ResearchStep.experiment_id == ResearchExperiment.id).where(ResearchStep.plan_id == plan.id))
        if any((manifest or {}).get('technical_failure') for manifest in manifests):
            raise ResearchError('research_technical_failure', 'Research stopped after a technical failure; fix the cause and approve a new plan')
        validate_evidence(db, topic.id, result.evidence_refs)
        if result.retention:
            from src.research.retention import retain_analysis
            retain_analysis(db, task, step, result)
        if result.screening:
            if not step.experiment_id or plan.spec.get("selection_policy"):
                raise ResearchError("invalid_screening", "Only adaptive backtest candidates can be assessed", 422)
            from src.services.exploration_screening import sync_analysis
            sync_analysis(db, get(db, ResearchExperiment, step.experiment_id, lock=True), step, result)
        if result.outcome == 'conclude' and not result.evidence_refs:
            raise ResearchError('evidence_required', 'Computed research conclusions require saved evidence', 422)
        if result.outcome == "blocked":
            task.status="blocked";task.error={"error_code":result.error_code,"message":result.analysis}
            task.version += 1;task.retry_count += 1
            topic.status="waiting_ai"
            return {"task_id":task.id,"status":task.status,"version":task.version}
        if result.outcome == "continue":
            if plan.spec.get('selection_policy'):
                raise ResearchError('fixed_study', 'A fixed matrix accepts one final analysis and cannot propose additional candidates', 422)
            if plan.spec.get('kind', 'adaptive_backtest') != 'adaptive_backtest':
                raise ResearchError('fixed_study', 'Fixed signal and comparison studies require a new approved revision for changes', 422)
            check_computation_budget(plan)
            if step.step_type == "holdout":
                raise ResearchError("holdout_frozen", "Holdout results cannot propose another round")
            draft=PlanDraft.model_validate(plan.spec);check_candidates(draft,result.candidates)
            e=get(db,ResearchExperiment,step.experiment_id,lock=True)
            if e.status != "waiting_ai":
                raise ResearchError("experiment_terminal", "This experiment cannot accept another round")
            ordinal=(db.scalar(select(func.max(ExperimentRound.ordinal)).where(ExperimentRound.experiment_id==e.id)) or 0)+1
            submit_experiment_round(db,e.id,ExperimentRoundSubmit(researchTopicId=topic.id,
                roundOrdinal=ordinal,candidates=result.candidates),idempotency_key=f"ai:{task.id}",commit=False)
            step.status="running";topic.status="running"
        elif result.outcome == "engineering":
            topic.status="waiting_user"
            task.error={"error_code":"engineering_approval_required","message":"Save a bounded engineering specification for human approval."}
        else:
            insufficient_evidence = False
            if plan.spec.get('kind', 'adaptive_backtest') == 'adaptive_backtest':
                e=get(db,ResearchExperiment,step.experiment_id,lock=True)
                if e.status == "waiting_ai":
                    e.status="completed";e.finished_at=datetime.now(UTC);e.report=build_adaptive_report(db,e)
                if e.status not in TERMINAL:
                    raise ResearchError("computation_running","Wait for the computation to finish")
                from src.services.exploration_screening import eligible_champion
                insufficient_evidence = eligible_champion(db, e) is None
            elif not (step.output_manifest or {}).get('study_result'):
                raise ResearchError('computation_running', 'Wait for the saved study result')
            selection = (step.output_manifest or {}).get('selection')
            stop_reason = selection['status'] if selection and selection['status'] != 'qualified' else (
                'insufficient_evidence' if insufficient_evidence else None)
            if complete_research_step(db, topic, plan, step, stop_reason=stop_reason):
                conclusion = ('Insufficient evidence: no eligible candidate has all approved ranking objectives. '
                    'The saved results cannot establish strategy effectiveness.'
                    if insufficient_evidence and not plan.spec.get('selection_policy') else result.analysis)
                db.add(ResearchConclusion(topic_id=topic.id,task_id=task.id,text=conclusion,evidence_refs=result.evidence_refs))
                topic.status="completed";topic.closed_at=datetime.now(UTC)
                from src.research.retention import retain_conclusion
                retain_conclusion(db, plan, step, result)
                if plan.snapshot.get('auto_verify') is True:
                    step.output_manifest = {**(step.output_manifest or {}), 'auto_verification': 'pending'}
                origin = plan.snapshot.get('approval_origin', {})
                if origin.get('kind') == 'engineering_design':
                    from src.research.engineering_models import EngineeringRun
                    run = get(db, EngineeringRun, origin['engineering_run_id'])
                    run.status = 'completed' if insufficient_evidence or plan.spec.get('kind') == 'signal_effectiveness' else 'awaiting_adoption'
        task.status="completed";task.completed_at=datetime.now(UTC);task.result=result.model_dump(mode="json")
        return {"task_id":task.id,"status":task.status,"topic_status":topic.status}
    return mutation(db,f"ai_result:{task_id}",key,result.model_dump(mode="json"),action)


def cancel(db, topic_id, kind, identity, key):
    def action():
        topic=get(db,ResearchTopic,topic_id,lock=True)
        if kind=="topic":
            if identity!=topic_id: raise ResearchError("wrong_owner","Topic ID mismatch",403)
            steps=list(db.scalars(select(ResearchStep).where(ResearchStep.topic_id==topic_id)))
        elif kind=="step":
            step=get(db,ResearchStep,identity)
            if step.topic_id!=topic_id: raise ResearchError("wrong_owner","Step belongs to another topic",403)
            steps=[step]
        else:
            if kind=="backtest":
                trial=db.scalar(select(ExperimentTrial).where(ExperimentTrial.backtest_run_id==UUID(identity)))
                if trial is None: raise ResearchError("wrong_owner","Backtest is not a topic trial",403)
                experiment_id=trial.experiment_id
            else: experiment_id=UUID(identity)
            e=get(db,ResearchExperiment,experiment_id)
            if e.research_topic_id!=topic_id: raise ResearchError("wrong_owner","Experiment belongs to another topic",403)
            if kind=="backtest":
                from src.services.backtest_job_service import request_backtest_cancel
                job=request_backtest_cancel(db,UUID(identity),commit=False)
                from src.services.research_experiment_service import _finalize_if_ready
                db.flush();_finalize_if_ready(db,e)
                return {"topic_id":topic_id,"status":topic.status,"job_id":str(job.id),"job_status":job.status}
            steps=list(db.scalars(select(ResearchStep).where(ResearchStep.experiment_id==e.id)))
        # Cancellation is a safe stop of the owning computation, never an untracked process kill.
        for step in steps:
            if step.experiment_id:
                cancel_experiment(db,step.experiment_id,commit=False)
            if step.status not in {"completed","failed","cancelled"}:
                step.status="cancelled";step.completed_at=datetime.now(UTC)
            for task in db.scalars(select(AITask).where(AITask.step_id==step.id,AITask.status.in_(["waiting_external","blocked"]))):
                task.status="cancelled";task.version+=1
        if kind=="topic":
            topic.status="cancelled";topic.closed_at=datetime.now(UTC)
            from src.research.engineering_models import EngineeringRun
            for run in db.scalars(select(EngineeringRun).where(EngineeringRun.topic_id == topic_id,
                    EngineeringRun.status.in_(['queued','developing','validating','ready','researching','uncertain']))):
                run.cancel_requested = True
                if run.status not in {'developing','validating'}:
                    run.status = 'cancelled'; run.generation += 1
            for task in db.scalars(select(AITask).where(AITask.topic_id==topic_id,AITask.status.in_(["waiting_external","blocked"]))):
                task.status="cancelled";task.version+=1
        else: topic.status="waiting_user"
        return {"topic_id":topic_id,"status":topic.status}
    return mutation(db,f"cancel:{topic_id}",key,{"kind":kind,"id":identity},action)


def submit_topic_result(db, topic_id, task_id, payload, key):
    task=get(db,AITask,task_id)
    if task.topic_id!=topic_id:
        raise ResearchError("not_found","Task not found in topic",404)
    return submit_result(db,task_id,payload,key)
