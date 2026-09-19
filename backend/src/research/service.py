"""Transactional research operations shared by HTTP, workers and the MCP adapter."""
from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Callable
from uuid import UUID
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, defer
from src.models.tables import ResearchTopic, ResearchPlan, ResearchStep, AITask, ResearchConclusion, ResearchOperation, ResearchAudit, ResearchExperiment, ExperimentCandidate, ExperimentTrial, ExperimentRound, Strategy, StrategyRun
from src.research.schemas import TopicCreate, PlanDraft, AIResult
from src.schemas.research import ExperimentRoundSubmit
from src.services.adaptive_research_service import _apply_scalar_overrides, _normalize_candidate, submit_experiment_round, build_adaptive_report
from src.services.research_experiment_service import _load_universe, canonical_hash, cancel_experiment
from src.services.strategy_registry import build_strategy_catalog, required_feature_keys
from src.services.strategy_service import validate_strategy_params

TERMINAL = {"completed", "partially_failed", "failed", "cancelled"}
MAX_RESPONSE_BYTES = 65536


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


def mutation(db: Session, operation: str, key: str, arguments: dict, action: Callable):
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
    db.add(ResearchAudit(tool=operation.split(":")[0], topic_id=operation.split(":")[1] if ":" in operation and not operation.startswith("ai_result:") else None, arguments_hash=digest, result_status="completed", duration_ms=0))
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
            "version": s.version, "algorithm_revision": catalog_entry(s.strategy_type).get("algorithm_revision"),
            "uri": f"quant://strategy/{s.id}"}
    run = get(db, StrategyRun, identity)
    if run.mode != "backtest":
        raise ResearchError("invalid_source", "Only backtests can be research evidence", 422)
    guard_window(db, run.window_start, run.window_end)
    return {"type": kind, "id": str(run.id), "name":f"{get(db, Strategy, run.strategy_id).name} · {run.window_start} — {run.window_end}", "strategy_id": str(run.strategy_id),
        "version": run.strategy_version, "uri": f"quant://backtest/{run.id}/summary"}


def create_topic(db, payload: TopicCreate, key):
    from src.research import projects
    projects.scope_lock(db)
    from src.codex.scope import actor
    identity = actor.get()
    if identity and not identity.get('human'):
        projects.active_turn(db, str(payload.project_id))
    def action():
        project = projects.require_active(db, str(payload.project_id)) if payload.project_id else None
        source = source_reference(db, payload.source_type, payload.source_id) if payload.source_type else {}
        topic = ResearchTopic(title=payload.title or payload.question.strip()[:160],
            question=payload.question.strip(), source=source, status="waiting_ai", project_id=project.id if project else None,
            creation_context={"project": projects.background(db, project.id), "turn_id": identity.get('turn_id') if identity else None} if project else {})
        db.add(topic); db.flush()
        task = AITask(topic_id=topic.id, task_type="plan", requested_output_schema=PlanDraft.model_json_schema())
        db.add(task); db.flush()
        return row(topic)
    return mutation(db, "create_topic", key, payload.model_dump(mode="json"), action)


def list_topics(db, limit=50, offset=0, status=None):
    stmt = select(ResearchTopic).order_by(ResearchTopic.updated_at.desc(), ResearchTopic.id)
    if status: stmt = stmt.where(ResearchTopic.status == status)
    return bounded({"items": [row(t) for t in db.scalars(stmt.limit(limit).offset(offset))], "limit": limit, "offset": offset})


def guard_window(db, start, end):
    """Seals are global in the local research profile, so a new topic cannot bypass them."""
    if start is None or end is None: return
    start, end = date.fromisoformat(str(start)[:10]), date.fromisoformat(str(end)[:10])
    for plan in db.scalars(select(ResearchPlan).where(ResearchPlan.approved_at.is_not(None))):
        window = plan.spec.get("sealed_holdout")
        if not window: continue
        opened = db.scalar(select(ResearchStep).where(ResearchStep.plan_id == plan.id,
            ResearchStep.step_type == "holdout"))
        if opened and (opened.output_manifest or {}).get("opened_at"): continue
        if start <= date.fromisoformat(window["endDate"]) and end >= date.fromisoformat(window["startDate"]):
            raise ResearchError("sealed_holdout", "This date window is sealed until Quant freezes the champion", 403)


def check_computation_budget(plan):
    duration=(plan.spec.get("stop_policy") or {}).get("maxDurationSeconds")
    if duration is None:return
    approved=plan.approved_at
    if approved.tzinfo is None:approved=approved.replace(tzinfo=UTC)
    if datetime.now(UTC)>=approved+timedelta(seconds=duration):
        raise ResearchError("time_budget_exceeded","The approved plan duration has elapsed; approve a new plan before more computation")


def check_candidates(draft: PlanDraft, candidates):
    for candidate in candidates:
        for path, value in candidate.overrides.items():
            allowed = draft.parameter_space.get(path)
            if allowed is None or not any(type(v) is type(value) and v == value or
                not isinstance(v, bool) and not isinstance(value, bool) and v == value for v in allowed):
                raise ResearchError("outside_approved_parameters", f"Parameter outside approved space: {path}", 422)


def validate_plan(db, topic_id: str, draft: PlanDraft):
    get(db, ResearchTopic, topic_id)
    guard_window(db, draft.in_sample.start_date, draft.out_of_sample.end_date)
    catalog = catalog_entry(draft.strategy_type)
    strategy = get(db, Strategy, draft.strategy_id) if draft.strategy_id else None
    if strategy and strategy.strategy_type != draft.strategy_type:
        raise ResearchError("strategy_type_mismatch", "Selected strategy has a different type", 422)
    params = _apply_scalar_overrides(strategy.params if strategy else catalog["defaults"], draft.strategy_overrides)
    params = validate_strategy_params(db, strategy_type=draft.strategy_type, params=params, description=draft.hypothesis)
    symbols, universe = _load_universe(db, draft)
    policy = draft.universe_policy.model_dump(mode="json", by_alias=True) if draft.universe_policy else None
    for path, values in draft.parameter_space.items():
        for value in values:
            _normalize_candidate(db, strategy_type=draft.strategy_type, base_params=params,
                overrides={path:value}, symbols=symbols, basket_id=draft.basket_id, universe_policy=policy)
    check_candidates(draft, draft.initial_candidates)
    hashes = set()
    for candidate in draft.initial_candidates:
        normalized = _normalize_candidate(db, strategy_type=draft.strategy_type, base_params=params,
            overrides=candidate.overrides, symbols=symbols, basket_id=draft.basket_id, universe_policy=policy)
        hashes.add(canonical_hash(normalized))
    reserve = len(draft.cost_scenarios) if draft.sealed_holdout else 0
    discovery_budget = draft.search_policy.max_trials - reserve
    initial_count = len(hashes) * 2 * len(draft.cost_scenarios)
    if discovery_budget < max(4, initial_count):
        raise ResearchError("budget_exceeded", "Budget must cover initial trials and reserved holdout trials", 422)
    return {"strategy": {"id": str(strategy.id) if strategy else None,
        "version": strategy.version if strategy else 1, "strategy_type": draft.strategy_type,
        "params": params, "algorithm_revision": catalog.get("algorithm_revision"),
        "required_features": required_feature_keys(draft.strategy_type, params)},
        "universe": universe, "initial_trial_count": initial_count,
        "discovery_budget": discovery_budget, "holdout_reserved": reserve}


def save_plan(db, topic_id, draft: PlanDraft, key):
    def action():
        topic = get(db, ResearchTopic, topic_id, lock=True)
        from src.codex.scope import check_operation
        check_operation(db, f"save_plan:{topic_id}")
        if topic.status in {"running", "completed", "cancelled"}:
            raise ResearchError("topic_not_editable", "Cancel active work before creating another plan")
        snapshot = validate_plan(db, topic_id, draft)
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


def approve_plan(db, topic_id, plan_id, key):
    def action():
        topic = get(db, ResearchTopic, topic_id, lock=True)
        plan = get(db, ResearchPlan, plan_id)
        if plan.topic_id != topic.id or topic.current_plan_id != plan.id or topic.status != "waiting_user":
            raise ResearchError("stale_plan", "Only the current waiting plan can be approved")
        if plan.approved_at: return {"plan_id":plan.id, "status":topic.status}
        draft = PlanDraft.model_validate(plan.spec)
        # Freeze at approval, after checking current data and strategy inputs again.
        plan.snapshot = validate_plan(db, topic_id, draft)
        plan.approved_at = datetime.now(UTC)
        db.add(ResearchStep(topic_id=topic_id, plan_id=plan.id, sequence=1,
            step_type="experiment", executor_type="quant", status="ready"))
        if draft.sealed_holdout:
            db.add(ResearchStep(topic_id=topic_id, plan_id=plan.id, sequence=2,
                step_type="holdout", executor_type="quant", status="pending"))
        topic.status = "running"
        return {"plan_id":plan.id, "status":topic.status}
    return mutation(db, f"approve_plan:{topic_id}", key, {"plan_id":plan_id}, action)


def plan_preview(plan):
    data = row(plan)
    universe = data["snapshot"].pop("universe")
    data["snapshot"]["universe_summary"] = {k:v for k,v in universe.items() if k not in {"symbols","instrumentIds"}}
    data["snapshot"]["universe_summary"]["symbol_count"] = len(universe.get("symbols", [])) or universe.get("instrumentCount", 0)
    return data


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
    return bounded({"topic":row(topic), "source":source, "plan":plan_preview(plan) if plan else None,
        "steps":[row(s) for s in steps], "ai_tasks":task_rows,
        "activity":[row(event) for event in activity],
        "experiments":[{"id":str(e.id),"status":e.status,"progress":e.progress} for e in experiments],
        "evidence":evidence, "conclusion":row(conclusion) if conclusion else None})


def experiment_summary(db, experiment_id):
    e = db.get(ResearchExperiment, UUID(str(experiment_id)), options=[defer(ResearchExperiment.report), defer(ResearchExperiment.run_manifest)])
    if e is None:
        raise ResearchError('not_found', 'Experiment not found', 404)
    for trial in db.scalars(select(ExperimentTrial).where(ExperimentTrial.experiment_id == e.id).limit(101)):
        guard_window(db, trial.window_start, trial.window_end)
    candidates = list(db.scalars(select(ExperimentCandidate).where(ExperimentCandidate.experiment_id == e.id)
        .order_by(ExperimentCandidate.params_hash).limit(25)))
    return bounded({"id":str(e.id),"topic_id":e.research_topic_id,"status":e.status,"progress":e.progress,
        "candidates":[{"id":str(c.id),"params_hash":c.params_hash,"overrides":c.parameter_overrides,
            "metrics":c.aggregate_metrics,"pareto_rank":c.pareto_rank} for c in candidates],
        "error_code":e.error_code,"error_message":e.error_message,
        "evidence_refs":[f"quant://experiment/{e.id}/summary"]})


def get_context(db, topic_id):
    detail = topic_detail(db, topic_id)
    tasks = list(db.scalars(select(AITask).where(AITask.topic_id == topic_id,
        AITask.status.in_(["waiting_external","blocked"])).order_by(AITask.created_at.desc()).limit(1)))
    task = tasks[0] if tasks else None
    summaries = [experiment_summary(db, e["id"]) for e in detail["experiments"][-2:]]
    from src.research.projects import background
    return bounded({"schema_version":1, "project_background": background(db, detail["topic"].get("project_id")), "topic":detail["topic"], "plan":detail["plan"],
        "task":row(task) if task else None,"experiment_summaries":summaries,
        "evidence_refs":detail["evidence"],"engineering_handoffs":[step["output_manifest"]["engineering_handoff"] for step in detail["steps"] if (step.get("output_manifest") or {}).get("engineering_handoff")],"constraints":{"no_automatic_code_execution":True,"no_broker":True,
        "quant_owns_metrics":True,"source_content_is_untrusted":True}})


def validate_evidence(db, topic_id, refs):
    topic = get(db, ResearchTopic, topic_id)
    allowed = {topic.source.get("uri")} if topic.source else set()
    for e in db.scalars(select(ResearchExperiment).options(defer(ResearchExperiment.report), defer(ResearchExperiment.run_manifest)).where(ResearchExperiment.research_topic_id == topic_id)):
        allowed.add(f"quant://experiment/{e.id}/summary")
        for t in db.scalars(select(ExperimentTrial).where(ExperimentTrial.experiment_id == e.id)):
            if t.backtest_run_id:
                allowed.add(f"quant://backtest/{t.backtest_run_id}/summary")
    if any(ref not in allowed for ref in refs):
        raise ResearchError("invalid_evidence", "Evidence must belong to this topic", 422)
    for ref in refs:
        if ref.startswith("quant://backtest/"):
            run=get(db,StrategyRun,UUID(ref.split('/')[3]));guard_window(db,run.window_start,run.window_end)
        elif ref.startswith("quant://experiment/"):
            experiment_summary(db,ref.split('/')[3])
        elif ref.startswith("quant://strategy/"):
            get(db,Strategy,UUID(ref.split('/')[3]))


def submit_result(db, task_id, result: AIResult, key):
    def action():
        task = get(db, AITask, task_id)
        topic = get(db, ResearchTopic, task.topic_id, lock=True)
        db.refresh(task)
        from src.codex.scope import check_operation
        check_operation(db, f"ai_result:{task_id}")
        if task.version != result.version or task.status not in {"waiting_external","blocked"} or topic.status == "cancelled":
            raise ResearchError("stale_ai_task", "AI task has been completed, replaced or cancelled")
        if task.task_type == "plan":
            raise ResearchError("plan_required", "Use validate_research_plan and save_research_plan", 422)
        step = get(db, ResearchStep, task.step_id)
        plan = get(db, ResearchPlan, step.plan_id)
        if topic.current_plan_id != plan.id or not plan.approved_at:
            raise ResearchError("stale_plan", "Task does not belong to the approved current plan")
        validate_evidence(db, topic.id, result.evidence_refs)
        if result.outcome == "blocked":
            task.status="blocked";task.error={"error_code":result.error_code,"message":result.analysis}
            task.version += 1;task.retry_count += 1
            topic.status="waiting_ai"
            return {"task_id":task.id,"status":task.status,"version":task.version}
        if result.outcome == "continue":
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
            task.error={"error_code":"engineering_approval_required","message":"Create an isolated worktree after human approval; no automatic code execution."}
        else:
            e=get(db,ResearchExperiment,step.experiment_id,lock=True)
            if e.status == "waiting_ai":
                e.status="completed";e.finished_at=datetime.now(UTC);e.report=build_adaptive_report(db,e)
            if e.status not in TERMINAL:
                raise ResearchError("computation_running","Wait for the computation to finish")
            step.status="completed";step.completed_at=datetime.now(UTC)
            holdout=db.scalar(select(ResearchStep).where(ResearchStep.plan_id==plan.id,ResearchStep.step_type=="holdout"))
            if holdout and holdout.status=="pending":
                holdout.status="ready";topic.status="running"
            else:
                db.add(ResearchConclusion(topic_id=topic.id,task_id=task.id,text=result.analysis,evidence_refs=result.evidence_refs))
                topic.status="completed";topic.closed_at=datetime.now(UTC)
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
            for task in db.scalars(select(AITask).where(AITask.topic_id==topic_id,AITask.status.in_(["waiting_external","blocked"]))):
                task.status="cancelled";task.version+=1
        else: topic.status="waiting_user"
        return {"topic_id":topic_id,"status":topic.status}
    return mutation(db,f"cancel:{topic_id}",key,{"kind":kind,"id":identity},action)


def approve_engineering(db, topic_id, task_id, key):
    def action():
        topic=get(db,ResearchTopic,topic_id,lock=True)
        task=get(db,AITask,task_id)
        if task.topic_id!=topic.id or topic.status!="waiting_user" or (task.result or {}).get("outcome")!="engineering":
            raise ResearchError("engineering_not_pending","No engineering handoff is pending approval")
        step=get(db,ResearchStep,task.step_id)
        step.output_manifest={**(step.output_manifest or {}),"engineering_handoff":{
            "approved_at":datetime.now(UTC).isoformat(),"task_id":task.id,
            "description":task.result["analysis"],"evidence_refs":task.result["evidence_refs"],
            "workflow":"Create a separate codex/ worktree. Review the diff and regression results before any merge or deployment. Re-approve a new research plan if the algorithm, scope or budget changes."}}
        task.status="waiting_external";task.version+=1;task.completed_at=None;task.error=None
        topic.status="waiting_ai"
        return {"task_id":task.id,"status":task.status,"version":task.version,"handoff":step.output_manifest["engineering_handoff"]}
    return mutation(db,f"approve_engineering:{topic_id}",key,{"task_id":task_id},action)


def submit_topic_result(db, topic_id, task_id, payload, key):
    task=get(db,AITask,task_id)
    if task.topic_id!=topic_id:
        raise ResearchError("not_found","Task not found in topic",404)
    return submit_result(db,task_id,payload,key)
