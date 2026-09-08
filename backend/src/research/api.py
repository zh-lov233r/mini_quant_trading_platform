from uuid import UUID
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import inspect
from sqlalchemy.orm import Session
from src.core.db import get_db
from src.research import service, workspace
from src.research.schemas import TopicCreate, TopicOut, PlanDraft, AIResult, StrictModel, PlanSavedOut, PlanValidationOut, PlanApprovedOut
from typing import Literal
from src.research.schemas import WorkspacePageOut, WorkspaceDetailOut, PlanHistoryOut


def require_schema(db:Session=Depends(get_db)):
    required={"research_topics","research_plans","research_steps","ai_tasks","research_conclusions","research_operations","research_audit","research_worker_heartbeat"}
    if not required.issubset(inspect(db.bind).get_table_names()):
        raise HTTPException(503,detail={"error_code":"research_schema_missing","message":"Install the reviewed research schema before using research.","retryable":False})


router=APIRouter(prefix="/api/research/topics",tags=["research-topics"],dependencies=[Depends(require_schema)])


def call(db, fn, *args):
    try:
        result=fn(db,*args);db.commit();return result
    except service.ResearchError as exc:
        db.rollback();raise HTTPException(exc.status,detail=exc.payload()) from exc
    except ValueError as exc:
        db.rollback();raise HTTPException(422,detail={"error_code":"invalid_request","message":str(exc),"retryable":False}) from exc


@router.get("",response_model=WorkspacePageOut)
def topics(db:Session=Depends(get_db),limit:int=Query(50,ge=1,le=200),offset:int=Query(0,ge=0),
    status:str|None=None,view:Literal['all','attention','running','completed']='all',q:str|None=Query(None,max_length=200),
    source_type:Literal['strategy','backtest']|None=None,source_id:UUID|None=None):
    if (source_type is None) != (source_id is None):
        raise HTTPException(422,detail={"error_code":"invalid_source","message":"source_type and source_id must be supplied together","retryable":False})
    return call(db,workspace.list_workspace_topics,limit,offset,status,view,q,source_type,source_id)


@router.post("",response_model=TopicOut,status_code=201)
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


@router.post("/{topic_id}/plans/{plan_id}/approve",response_model=PlanApprovedOut)
def approve(topic_id:UUID,plan_id:UUID,db:Session=Depends(get_db),idempotency_key:str=Header(...,min_length=1,max_length=128)):
    # Local user API only; deliberately absent from the MCP tool registry.
    return call(db,service.approve_plan,str(topic_id),str(plan_id),idempotency_key)


class CancelRequest(StrictModel):
    target_type:Literal["topic","step","experiment","backtest"]="topic"
    target_id:UUID


@router.post("/{topic_id}/cancel")
def cancel(topic_id:UUID,payload:CancelRequest,db:Session=Depends(get_db),idempotency_key:str=Header(...,min_length=1,max_length=128)):
    return call(db,service.cancel,str(topic_id),payload.target_type,str(payload.target_id),idempotency_key)


@router.post("/{topic_id}/ai-tasks/{task_id}/result")
def result(topic_id:UUID,task_id:UUID,payload:AIResult,db:Session=Depends(get_db),idempotency_key:str=Header(...,min_length=1,max_length=128)):
    return call(db,service.submit_topic_result,str(topic_id),str(task_id),payload,idempotency_key)


@router.post("/{topic_id}/ai-tasks/{task_id}/approve-engineering")
def approve_engineering(topic_id:UUID,task_id:UUID,db:Session=Depends(get_db),idempotency_key:str=Header(...,min_length=1,max_length=128)):
    return call(db,service.approve_engineering,str(topic_id),str(task_id),idempotency_key)


@router.get("/{topic_id}/plans",response_model=PlanHistoryOut)
def history(topic_id:UUID,db:Session=Depends(get_db),limit:int=Query(10,ge=1,le=20),offset:int=Query(0,ge=0)):
    return call(db,workspace.plan_history,str(topic_id),limit,offset)
