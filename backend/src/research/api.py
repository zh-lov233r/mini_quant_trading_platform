from uuid import UUID
from src.codex.security import require_browser
from src.codex.scope import actor
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import inspect
from sqlalchemy.orm import Session
from src.core.db import get_db
from src.research import service, workspace
from src.research.schemas import TopicCreate, TopicOut, PlanDraft, AIResult, StrictModel, PlanSavedOut, PlanValidationOut, PlanApprovedOut
from typing import Literal
from src.research.schemas import WorkspacePageOut, WorkspaceDetailOut, PlanHistoryOut


def require_schema(db:Session=Depends(get_db)):
    required={"research_projects","research_project_summaries","research_topics","research_plans","research_steps","ai_tasks","research_conclusions","research_operations","research_audit","research_worker_heartbeat"}
    inspector = inspect(db.bind)
    if not required.issubset(inspector.get_table_names()) or "project_id" not in {c["name"] for c in inspector.get_columns("research_topics")}:
        raise HTTPException(503,detail={"error_code":"research_schema_missing","message":"Install the reviewed research schema before using research.","retryable":False})


router=APIRouter(prefix="/api/research/topics",tags=["research-topics"],dependencies=[Depends(require_schema)])


def call(db, fn, *args):
    try:
        token=actor.set({"human":True}) if fn in (service.cancel,service.approve_engineering) else None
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
    source_type:Literal['strategy','backtest']|None=None,source_id:UUID|None=None,project_id:UUID|None=None,unassigned:bool=False):
    if project_id and unassigned:
        raise HTTPException(422, detail="Choose a project or unassigned topics")
    if (source_type is None) != (source_id is None):
        raise HTTPException(422,detail={"error_code":"invalid_source","message":"source_type and source_id must be supplied together","retryable":False})
    return call(db,workspace.list_workspace_topics,limit,offset,status,view,q,source_type,source_id,str(project_id) if project_id else None,unassigned)


@router.post("",response_model=TopicOut,status_code=201,dependencies=[Depends(require_browser)])
def create(payload:TopicCreate,db:Session=Depends(get_db),idempotency_key:str=Header(...,min_length=1,max_length=128)):
    return call(db,service.create_topic,payload,idempotency_key)


@router.get("/{topic_id}",response_model=WorkspaceDetailOut)
def detail(topic_id:UUID,db:Session=Depends(get_db)):
    return call(db,workspace.detail,str(topic_id))


@router.get("/{topic_id}/context")
def context(topic_id:UUID,db:Session=Depends(get_db)):
    return call(db,service.get_context,str(topic_id))


@router.post("/{topic_id}/plans/validate",response_model=PlanValidationOut)
def validate(topic_id:UUID,payload:PlanDraft,db:Session=Depends(get_db)):
    result=call(db,service.validate_plan,str(topic_id),payload)
    return {"valid":True,"initial_trial_count":result["initial_trial_count"],"discovery_budget":result["discovery_budget"],"holdout_reserved":result["holdout_reserved"]}


@router.post("/{topic_id}/plans",status_code=201,response_model=PlanSavedOut)
def save(topic_id:UUID,payload:PlanDraft,db:Session=Depends(get_db),idempotency_key:str=Header(...,min_length=1,max_length=128)):
    return call(db,service.save_plan,str(topic_id),payload,idempotency_key)


@router.post("/{topic_id}/plans/{plan_id}/approve",dependencies=[Depends(require_browser)],response_model=PlanApprovedOut)
def approve(topic_id:UUID,plan_id:UUID,db:Session=Depends(get_db),idempotency_key:str=Header(...,min_length=1,max_length=128)):
    from src.models.tables import CodexConversation
    if inspect(db.bind).has_table("codex_conversations"):
        conversation=db.get(CodexConversation,str(topic_id))
        if conversation and conversation.driver=="platform_codex":
            raise HTTPException(409,detail="Approve the platform AI configuration with this plan")
    # Local user API only; deliberately absent from the MCP tool registry.
    return call(db,service.approve_plan,str(topic_id),str(plan_id),idempotency_key)


class CancelRequest(StrictModel):
    target_type:Literal["topic","step","experiment","backtest"]="topic"
    target_id:UUID


@router.post("/{topic_id}/cancel",dependencies=[Depends(require_browser)])
def cancel(topic_id:UUID,payload:CancelRequest,db:Session=Depends(get_db),idempotency_key:str=Header(...,min_length=1,max_length=128)):
    return call(db,service.cancel,str(topic_id),payload.target_type,str(payload.target_id),idempotency_key)


@router.post("/{topic_id}/ai-tasks/{task_id}/result")
def result(topic_id:UUID,task_id:UUID,payload:AIResult,db:Session=Depends(get_db),idempotency_key:str=Header(...,min_length=1,max_length=128)):
    return call(db,service.submit_topic_result,str(topic_id),str(task_id),payload,idempotency_key)


@router.post("/{topic_id}/ai-tasks/{task_id}/approve-engineering",dependencies=[Depends(require_browser)])
def approve_engineering(topic_id:UUID,task_id:UUID,db:Session=Depends(get_db),idempotency_key:str=Header(...,min_length=1,max_length=128)):
    return call(db,service.approve_engineering,str(topic_id),str(task_id),idempotency_key)


@router.get("/{topic_id}/plans",response_model=PlanHistoryOut)
def history(topic_id:UUID,db:Session=Depends(get_db),limit:int=Query(10,ge=1,le=20),offset:int=Query(0,ge=0)):
    return call(db,workspace.plan_history,str(topic_id),limit,offset)


from src.research.project_schemas import MembershipInput
from src.research import projects

@router.patch('/{topic_id}/project', response_model=TopicOut, dependencies=[Depends(require_browser)])
def membership(topic_id: UUID, payload: MembershipInput, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, projects.assign, str(topic_id), payload, idempotency_key)


from src.research.schemas import AnalysisPageOut

@router.get("/{topic_id}/tasks/{task_id}/analysis", response_model=AnalysisPageOut)
def task_analysis(topic_id: UUID, task_id: UUID, db: Session = Depends(get_db),
    offset: int = Query(0, ge=0), limit: int = Query(2000, ge=1, le=2000)):
    from src.research.workbench import analysis_page
    return call(db, analysis_page, str(topic_id), str(task_id), offset, limit)
