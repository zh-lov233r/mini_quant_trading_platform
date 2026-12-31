from uuid import UUID
from src.codex.security import require_browser
from src.codex.scope import actor
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import inspect
from sqlalchemy.orm import Session
from src.core.db import get_db
from src.research import projects, service, workspace
from src.research import adoption
from src.research.backtests import replay_backtest
from src.schemas.strategy_history import RunInput, ReplayOut
from src.research.schemas import CandidateAdoptionInput, CandidateAdoptionOut, ResearchOutcomeOut
from src.research.schemas import TopicCreate, TopicOut, PlanSpec, AIResult, StrictModel, PlanSavedOut, PlanValidationOut, PlanApprovedOut, ScreenPage, SignalEvidencePage, StudySummaryOut, PlanPersistLevelInput
from typing import Literal
from src.research.schemas import WorkspacePageOut, WorkspaceDetailOut, WorkspacePanelOut, PlanHistoryOut


def require_schema(db:Session=Depends(get_db)):
    required={"research_task_drafts","research_projects","research_project_summaries","research_topics","research_plans","research_steps","ai_tasks","research_conclusions","research_operations","research_audit","research_worker_heartbeat",
        "research_engineering_runs","research_runtime_artifacts","research_artifact_verifications","research_outcomes","research_retention"}
    inspector = inspect(db.bind)
    columns = {'research_topics': {'project_id','research_kind','baseline_strategy_id','baseline_snapshot'},
        'research_projects': {'is_independent'},
        'research_task_drafts': {'assigned_project_id', 'subjects', 'topic_id', 'initial_turn_id', 'promoted_by_turn_id', 'source_topic_id', 'config_id'},
        'strategies': {'parent_strategy_id','algorithm_revision','is_current'}, 'experiment_candidates': {'is_baseline'}}
    installed = required.issubset(inspector.get_table_names())
    if not installed or any(not names.issubset({c['name'] for c in inspector.get_columns(table)}) for table, names in columns.items()):
        raise HTTPException(503,detail={"error_code":"research_schema_missing","message":"Review the research, project and task draft schema upgrades before using research.","retryable":False})


def require_public_project(project_id: UUID, db: Session = Depends(get_db)):
    try:
        projects.require_public(db, str(project_id))
    except service.ResearchError as exc:
        raise HTTPException(exc.status, detail=exc.payload()) from exc


router=APIRouter(prefix="/api/research/topics",tags=["research-topics"],dependencies=[Depends(require_schema)])


def call(db, fn, *args):
    try:
        token=actor.set({"human":True}) if fn in (service.cancel,service.save_plan_persist_level,adoption.verify,adoption.adopt,adoption.integrate,replay_backtest) else None
        try: result=fn(db,*args)
        finally:
            if token is not None:actor.reset(token)
        db.commit();return result
    except service.ResearchError as exc:
        db.rollback();raise HTTPException(exc.status,detail=exc.payload()) from exc
    except ValueError as exc:
        db.rollback();raise HTTPException(422,detail={"error_code":"invalid_request","message":str(exc),"retryable":False}) from exc


@router.get("",response_model=WorkspacePageOut)
def topics(db:Session=Depends(get_db),limit:int=Query(50,ge=1,le=200),offset:int=Query(0,ge=0),
    status:str|None=None,view:Literal['all','attention','running','completed']='all',q:str|None=Query(None,max_length=200),
    source_type:Literal['strategy','backtest']|None=None,source_id:UUID|None=None,project_id:UUID|None=None):
    if (source_type is None) != (source_id is None):
        raise HTTPException(422,detail={"error_code":"invalid_source","message":"source_type and source_id must be supplied together","retryable":False})
    if project_id:
        require_public_project(project_id, db)
    return call(db,workspace.list_workspace_topics,limit,offset,status,view,q,source_type,source_id,str(project_id) if project_id else None)


@router.post("",response_model=TopicOut,status_code=201,dependencies=[Depends(require_browser)])
def create(payload:TopicCreate,db:Session=Depends(get_db),idempotency_key:str=Header(...,min_length=1,max_length=128)):
    return call(db,service.create_topic,payload,idempotency_key,'platform')


@router.get("/{topic_id}",response_model=WorkspaceDetailOut)
def detail(topic_id:UUID,db:Session=Depends(get_db)):
    return call(db,workspace.detail,str(topic_id))


@router.post("/{topic_id}/replays", response_model=ReplayOut, dependencies=[Depends(require_browser)])
def replay_research_backtest(topic_id: UUID, payload: RunInput, db: Session = Depends(get_db),
                             idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, replay_backtest, str(topic_id), payload.run_id, idempotency_key)


@router.get('/{topic_id}/panels/{panel}', response_model=WorkspacePanelOut)
def read_panel(topic_id: UUID, panel: Literal['overview', 'evidence', 'activity', 'conclusion'],
    db: Session = Depends(get_db), offset: int = Query(0, ge=0), limit: int = Query(10, ge=1, le=20), text_offset: int = Query(0, ge=0)):
    return call(db, workspace.panel, str(topic_id), panel, offset, limit, text_offset)


@router.get("/{topic_id}/context", description="Read compact schema-v2 task context and evidence directories. "
    "Supply task_id to select among multiple pending external tasks; platform turns use their bound task.")
def context(topic_id:UUID,db:Session=Depends(get_db),task_id:UUID|None=None):
    return call(db,service.get_context,str(topic_id),str(task_id) if task_id else None)


@router.get('/{topic_id}/candidates/{candidate_id}/adoption', response_model=CandidateAdoptionOut)
def adoption_state(topic_id: UUID, candidate_id: UUID, db: Session = Depends(get_db)):
    return call(db, adoption.state, str(topic_id), candidate_id)


@router.post('/{topic_id}/candidates/{candidate_id}/verification', response_model=CandidateAdoptionOut, dependencies=[Depends(require_browser)])
def verify_candidate(topic_id: UUID, candidate_id: UUID, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, adoption.verify, str(topic_id), candidate_id, idempotency_key)


@router.post('/{topic_id}/candidates/{candidate_id}/adopt', response_model=CandidateAdoptionOut, dependencies=[Depends(require_browser)])
def adopt_candidate(topic_id: UUID, candidate_id: UUID, payload: CandidateAdoptionInput, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, adoption.adopt, str(topic_id), candidate_id, payload.name, idempotency_key)


@router.get('/{topic_id}/outcomes', response_model=list[ResearchOutcomeOut])
def outcomes(topic_id: UUID, db: Session = Depends(get_db)):
    return call(db, adoption.outcomes, str(topic_id))


@router.post('/{topic_id}/outcomes/{outcome_id}/integrate', response_model=ResearchOutcomeOut, dependencies=[Depends(require_browser)])
def integrate_outcome(topic_id: UUID, outcome_id: UUID, payload: CandidateAdoptionInput, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, adoption.integrate, str(topic_id), str(outcome_id), payload.name, idempotency_key)


@router.post("/{topic_id}/plans/validate",response_model=PlanValidationOut)
def validate(topic_id:UUID,payload:PlanSpec,db:Session=Depends(get_db)):
    result=call(db,service.validate_plan,str(topic_id),payload)
    preflight = result.get("preflight")
    if preflight:
        preflight = {key:value for key,value in preflight.items() if key != "event_risk_context"}
    return {"valid":True, "batch_search":result.get("batch_search"),
            "verification_reserved":result.get("verification_reserved",0),
            "initial_trial_count":result["initial_trial_count"], "discovery_budget":result["discovery_budget"],
            "holdout_reserved":result["holdout_reserved"], "preflight":preflight}


@router.post("/{topic_id}/plans",status_code=201,response_model=PlanSavedOut)
def save(topic_id:UUID,payload:PlanSpec,db:Session=Depends(get_db),idempotency_key:str=Header(...,min_length=1,max_length=128)):
    return call(db,service.save_plan,str(topic_id),payload,idempotency_key)


@router.post('/{topic_id}/plans/{plan_id}/persist-level', status_code=201,
    response_model=PlanSavedOut, dependencies=[Depends(require_browser)])
def save_persist_level(topic_id: UUID, plan_id: UUID, payload: PlanPersistLevelInput,
        db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, service.save_plan_persist_level, str(topic_id), str(plan_id), payload.persist_level, idempotency_key,
        payload.model_dump() if payload.max_trials is not None else None)


@router.post("/{topic_id}/plans/{plan_id}/approve",dependencies=[Depends(require_browser)],response_model=PlanApprovedOut)
def approve(topic_id:UUID,plan_id:UUID,db:Session=Depends(get_db),idempotency_key:str=Header(...,min_length=1,max_length=128),
            auto_verify: bool = False):
    from src.models.tables import CodexConversation
    if inspect(db.bind).has_table("codex_conversations"):
        conversation=db.get(CodexConversation,str(topic_id))
        if conversation and conversation.driver=="platform_codex":
            raise HTTPException(409,detail="Approve the platform AI configuration with this plan")
    # Local user API only; deliberately absent from the MCP tool registry.
    return call(db,service.approve_plan,str(topic_id),str(plan_id),idempotency_key,auto_verify)


class CancelRequest(StrictModel):
    target_type:Literal["topic","step","experiment","backtest"]="topic"
    target_id:UUID


@router.post("/{topic_id}/cancel",dependencies=[Depends(require_browser)])
def cancel(topic_id:UUID,payload:CancelRequest,db:Session=Depends(get_db),idempotency_key:str=Header(...,min_length=1,max_length=128)):
    return call(db,service.cancel,str(topic_id),payload.target_type,str(payload.target_id),idempotency_key)


@router.post("/{topic_id}/ai-tasks/{task_id}/result")
def result(topic_id:UUID,task_id:UUID,payload:AIResult,db:Session=Depends(get_db),idempotency_key:str=Header(...,min_length=1,max_length=128)):
    return call(db,service.submit_topic_result,str(topic_id),str(task_id),payload,idempotency_key)


@router.get("/{topic_id}/plans",response_model=PlanHistoryOut)
def history(topic_id: UUID, db: Session = Depends(get_db), limit: int = Query(10, ge=1, le=20),
            offset: int = Query(0, ge=0), plan_id: UUID | None = None):
    """Read plan history, optionally restricted to one saved revision owned by this topic."""
    return call(db, workspace.plan_history, str(topic_id), limit, offset, str(plan_id) if plan_id else None)


@router.post('/{topic_id}/steps/{step_id}/retry', dependencies=[Depends(require_browser)])
def retry_step(topic_id: UUID, step_id: UUID, db: Session = Depends(get_db),
    idempotency_key: str = Header(..., min_length=1, max_length=128)):
    """Browser-only explicit retry within the original approved budget/deadline.

    Supports signal computation and a current approved holdout blocked by sealed_holdout
    before experiment creation, retaining the blocked attempt and rerunning normal
    preflight/freezing. No technical-failure retry or trial expansion.
    """
    from src.research.signal_jobs import retry
    token = actor.set({'human': True})
    try:
        from src.models.tables import ResearchStep
        def retry_current(db, topic_id, step_id, key):
            step = service.get(db, ResearchStep, step_id)
            handler = service.retry_unstarted_holdout if step.executor_type == 'quant' else retry
            return handler(db, topic_id, step_id, key)
        return call(db, retry_current, str(topic_id), str(step_id), idempotency_key)
    finally:
        actor.reset(token)


@router.get('/{topic_id}/steps/{step_id}/screen', response_model=ScreenPage)
def screen_evidence(topic_id: UUID, step_id: UUID, db: Session = Depends(get_db),
    offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100)):
    return call(db, service.screen_page, str(topic_id), str(step_id), offset, limit)


@router.get('/{topic_id}/steps/{step_id}/signals', response_model=SignalEvidencePage)
def signal_evidence(topic_id: UUID, step_id: UUID, db: Session = Depends(get_db),
    offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100)):
    from src.research.signal_execution import read_evidence
    return call(db, read_evidence, str(topic_id), str(step_id), offset, limit)


@router.get('/{topic_id}/steps/{step_id}/study', response_model=StudySummaryOut)
def study(topic_id: UUID, step_id: UUID, db: Session = Depends(get_db)):
    return call(db, service.topic_study, str(topic_id), str(step_id))


from src.research.project_schemas import MembershipInput, TopicMembership

@router.patch('/{topic_id}/project', response_model=TopicMembership, dependencies=[Depends(require_browser)])
def membership(topic_id: UUID, payload: MembershipInput, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, projects.assign, str(topic_id), payload, idempotency_key)


from src.research.schemas import AnalysisPageOut

@router.get("/{topic_id}/tasks/{task_id}/analysis", response_model=AnalysisPageOut)
def task_analysis(topic_id: UUID, task_id: UUID, db: Session = Depends(get_db),
    offset: int = Query(0, ge=0), limit: int = Query(2000, ge=1, le=2000)):
    from src.research.workbench import analysis_page
    return call(db, analysis_page, str(topic_id), str(task_id), offset, limit)
