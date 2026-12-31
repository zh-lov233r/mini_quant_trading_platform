import asyncio
import json
from uuid import UUID
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session
from src.core.db import get_db, SessionLocal
from src.models.tables import CodexCommand, CodexEvent, CodexTurn
from src.research.api import call
from src.research.schemas import PlanApprovedOut
from src.research import service as research
from src.codex import service
from src.codex.schemas import (ConfigurationInput, ConfigurationOut, MessageInput, ControlInput,
    CommandInput, Accepted, ChatState, TurnPage, ApprovalInput, ModelPage, RuntimeOut, CommandOut, BrowserSessionOut)
from src.codex.security import open_session, require_browser


def require_schema(db: Session = Depends(get_db)):
    if not inspect(db.bind).has_table("codex_conversations") or not {'project_id', 'knowledge_id'}.issubset({c["name"] for c in inspect(db.bind).get_columns("codex_conversations")}):
        raise HTTPException(503, detail={"error_code": "codex_schema_missing", "message": "Review and explicitly apply project-center-schema before using Codex chat"})
    if not inspect(db.bind).has_table('research_contexts'):
        raise HTTPException(503, detail={'error_code':'research_context_schema_missing', 'message':'Run the reviewed research-context-schema upgrade first'})


router = APIRouter(prefix="/api/research", tags=["research-codex"])
protected = APIRouter(dependencies=[Depends(require_schema), Depends(require_browser)])


@router.post('/browser-session', response_model=BrowserSessionOut)
def session(request: Request, response: Response):
    return open_session(request, response)


@protected.get('/codex/status', response_model=RuntimeOut)
def status(db: Session = Depends(get_db)):
    state = service.runtime(db)
    fields = ('id','model','displayName','isDefault','defaultReasoningEffort','supportedReasoningEfforts')
    state['models'] = [{**{key: model[key] for key in fields}, 'inputModalities': model.get('inputModalities')} for model in state.get('models', [])]
    return state


@protected.get('/codex/models', response_model=ModelPage)
def models(db: Session = Depends(get_db), limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    rows = status(db).get('models', [])
    return {"items": rows[offset:offset+limit], "total": len(rows), "limit": limit, "offset": offset}


@protected.post('/codex/commands', response_model=Accepted, status_code=202)
def command(payload: CommandInput, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, service.enqueue_command, payload.action, idempotency_key)


@protected.get('/codex/commands/{command_id}', response_model=CommandOut)
def command_status(command_id: UUID, db: Session = Depends(get_db)):
    record = research.get(db, CodexCommand, str(command_id))
    return {"id": record.id, "status": record.status, "result": record.result}


@protected.get('/topics/{topic_id}/chat', response_model=ChatState)
def chat(topic_id: UUID, db: Session = Depends(get_db)):
    return call(db, service.state, str(topic_id))


@protected.post('/topics/{topic_id}/chat/configuration', response_model=ConfigurationOut)
def configuration(topic_id: UUID, payload: ConfigurationInput, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, service.configure, str(topic_id), payload, idempotency_key)


@protected.post('/topics/{topic_id}/chat/messages', response_model=Accepted, status_code=202)
def message(topic_id: UUID, payload: MessageInput, request: Request, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    service.owner(db, str(topic_id))
    from src.codex.security import browser_owner
    return call(db, service.enqueue_message, str(topic_id), payload, idempotency_key, browser_owner(request))


@protected.get('/topics/{topic_id}/chat/messages', response_model=TurnPage)
def messages(topic_id: UUID, db: Session = Depends(get_db), limit: int = Query(10, ge=1, le=20), offset: int = Query(0, ge=0)):
    return call(db, service.history, str(topic_id), limit, offset)


@protected.post('/topics/{topic_id}/chat/control', response_model=Accepted)
def control(topic_id: UUID, payload: ControlInput, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    service.owner(db, str(topic_id))
    return call(db, service.control, str(topic_id), payload, idempotency_key)


@protected.post('/topics/{topic_id}/chat/plans/{plan_id}/approve', response_model=PlanApprovedOut)
def approve(topic_id: UUID, plan_id: UUID, payload: ApprovalInput, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, service.approve, str(topic_id), str(plan_id), payload.config_id, idempotency_key, payload.auto_verify)


@protected.get('/topics/{topic_id}/chat/events', response_class=StreamingResponse, responses={200: {'content': {'text/event-stream': {'schema': {'type': 'string'}}}}})
def events(topic_id: UUID, request: Request, after: int = Query(0, ge=0), last_event_id: str | None = Header(None), task_draft_id: UUID | None = None):
    try: cursor = max(after, int(last_event_id or 0))
    except ValueError as exc: raise HTTPException(422, detail="Invalid event cursor") from exc
    draft_id = str(task_draft_id) if task_draft_id else None
    if draft_id:
        from src.research import task_drafts
        with SessionLocal() as db:
            call(db, task_drafts.get, str(topic_id), draft_id)
    async def stream():
        nonlocal cursor
        for _ in range(20):
            if await request.is_disconnected(): return
            with SessionLocal() as db:
                rows = list(db.scalars(select(CodexEvent).where(CodexEvent.conversation_id == str(topic_id), CodexEvent.id > cursor).order_by(CodexEvent.id).limit(100)))
                from src.research.projects import turn_visibility
                visibility = {}
                for item in rows:
                    cursor = item.id
                    turn = db.get(CodexTurn, item.turn_id) if item.turn_id else None
                    if draft_id and ((turn and turn.context_manifest.get('task_draft_id') != draft_id)
                            or (not turn and item.payload.get('draft_id') not in (None, draft_id))):
                        continue
                    if item.turn_id and item.turn_id not in visibility:
                        visibility[item.turn_id] = turn_visibility(db, turn)
                    payload = {} if visibility.get(item.turn_id) else item.payload
                    yield f'id: {item.id}\ndata: {json.dumps({"kind":item.kind,"turn_id":item.turn_id,"payload":payload},ensure_ascii=False)}\n\n'
            if not rows: yield ': heartbeat\n\n'
            await asyncio.sleep(1)
    return StreamingResponse(stream(), media_type='text/event-stream', headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


router.include_router(protected)
