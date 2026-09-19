from uuid import UUID
from fastapi import APIRouter, Depends, Header, Query, Request
from sqlalchemy.orm import Session
from src.core.db import get_db
from src.codex.security import require_browser
from src.codex.api import events as chat_events, require_schema as require_chat_schema
from src.codex import service as chat
from src.codex.schemas import ChatState, ConfigurationInput, ConfigurationOut, MessageInput, TurnPage, Accepted, ControlInput
from src.research.api import call, require_schema
from src.research import projects
from src.research.project_schemas import (ProjectInput, ProjectUpdate, ProjectOut, ProjectPage, ProjectDetail,
    SummaryPage, SummaryOut, SummarySelection, SummarizeInput, ProjectEvidencePage)

router = APIRouter(prefix='/api/research/projects', tags=['research-projects'], dependencies=[Depends(require_schema)])
writes = [Depends(require_browser)]
chat_dependencies = [Depends(require_browser), Depends(require_chat_schema)]


@router.get('', response_model=ProjectPage)
def index(db: Session = Depends(get_db), limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0), q: str = Query('', max_length=200), archived: bool = False):
    return call(db, projects.list_projects, limit, offset, q, archived)


@router.post('', response_model=ProjectOut, status_code=201, dependencies=writes)
def create(payload: ProjectInput, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, projects.create, payload, idempotency_key)


@router.get('/{project_id}', response_model=ProjectDetail)
def detail(project_id: UUID, db: Session = Depends(get_db)):
    return call(db, projects.detail, str(project_id))


@router.patch('/{project_id}', response_model=ProjectOut, dependencies=writes)
def update(project_id: UUID, payload: ProjectUpdate, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, projects.update, str(project_id), payload, idempotency_key)


@router.get('/{project_id}/evidence', response_model=ProjectEvidencePage)
def evidence(project_id: UUID, db: Session = Depends(get_db), limit: int = Query(10, ge=1, le=20), offset: int = Query(0, ge=0)):
    return call(db, projects.evidence_page, str(project_id), limit, offset)


@router.get('/{project_id}/summaries', response_model=SummaryPage)
def summaries(project_id: UUID, db: Session = Depends(get_db), limit: int = Query(10, ge=1, le=20), offset: int = Query(0, ge=0)):
    return call(db, projects.summaries, str(project_id), limit, offset)


@router.post('/{project_id}/summaries/current', response_model=SummaryOut, dependencies=writes)
def select_summary(project_id: UUID, payload: SummarySelection, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, projects.select_summary, str(project_id), str(payload.summary_id), idempotency_key)


@router.get('/{project_id}/chat', response_model=ChatState, dependencies=chat_dependencies)
def state(project_id: UUID, db: Session = Depends(get_db)):
    return call(db, chat.state, str(project_id), 'project')


@router.post('/{project_id}/chat/configuration', response_model=ConfigurationOut, dependencies=chat_dependencies)
def configure(project_id: UUID, payload: ConfigurationInput, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, chat.configure, str(project_id), payload, idempotency_key, 'project')


@router.post('/{project_id}/chat/messages', response_model=Accepted, status_code=202, dependencies=chat_dependencies)
def message(project_id: UUID, payload: MessageInput, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    chat.owner(db, str(project_id), 'project')
    return call(db, chat.enqueue_message, str(project_id), payload, idempotency_key)


@router.post('/{project_id}/summarize', response_model=Accepted, status_code=202, dependencies=chat_dependencies)
def summarize(project_id: UUID, payload: SummarizeInput, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    request = MessageInput(config_id=payload.config_id, text='请总结本项目：读取项目背景、成员课题及可见证据，记录覆盖范围，区分已有发现、证据不足、待验证问题和下一步。使用 save_project_summary 保存一个带引用的新摘要版本，不创建课题或安排实验。')
    return message(project_id, request, db, idempotency_key)


@router.get('/{project_id}/chat/messages', response_model=TurnPage, dependencies=chat_dependencies)
def history(project_id: UUID, db: Session = Depends(get_db), limit: int = Query(10, ge=1, le=20), offset: int = Query(0, ge=0)):
    return call(db, chat.history, str(project_id), limit, offset, 'project')


@router.post('/{project_id}/chat/control', response_model=Accepted, dependencies=chat_dependencies)
def control(project_id: UUID, payload: ControlInput, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    chat.owner(db, str(project_id), 'project')
    return call(db, chat.control, str(project_id), payload, idempotency_key)


@router.get('/{project_id}/chat/events', dependencies=chat_dependencies, responses={200: {'content': {'text/event-stream': {'schema': {'type': 'string'}}}}})
def events(project_id: UUID, request: Request, db: Session = Depends(get_db), after: int = Query(0, ge=0), last_event_id: str | None = Header(None)):
    chat.owner(db, str(project_id), 'project')
    return chat_events(project_id, request, after, last_event_id)
