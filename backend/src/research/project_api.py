from uuid import UUID
from typing import Literal
from fastapi import APIRouter, Depends, Header, Query, Request, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import inspect
from src.core.db import get_db
from src.codex.security import require_browser
from src.codex.api import events as chat_events, require_schema as require_chat_schema
from src.codex import service as chat
from src.codex.schemas import ChatState, ConfigurationInput, ConfigurationOut, MessageInput, TurnPage, Accepted, ControlInput
from src.research.api import call, require_schema, require_public_project
from src.research import projects, task_drafts, task_chat
from src.research.task_draft_schemas import StartResearch, ResearchStarted, TaskDraftPage, TaskDraftOut, DraftUpdate, DraftMessage, DraftControl, DraftWorkspace
from src.research.project_schemas import (ProjectInput, ProjectUpdate, ProjectOut, ProjectPage, ProjectDetail,
    SummaryPage, SummaryOut, SummarySelection, SummarizeInput, ProjectEvidencePage, ResearchNavigationPage, MembershipInput)
from src.research import project_assets
from src.research.project_asset_schemas import (ProjectStrategyInput, ProjectStrategyUpdate,
    ProjectStrategyMembership, ProjectStrategyPage, ProjectStrategyRemoved)

def require_project_center_schema(db: Session = Depends(get_db)):
    inspector = inspect(db.bind)
    if not {'project_strategy_links', 'knowledge_items', 'knowledge_jobs'}.issubset(inspector.get_table_names()) or \
            'project_id' not in {column['name'] for column in inspector.get_columns('strategy_portfolios')}:
        raise HTTPException(503, detail={'error_code': 'project_center_schema_missing',
            'message': 'Review and explicitly apply project-center-schema before using the project center.', 'retryable': False})


router = APIRouter(prefix='/api/research', tags=['research-projects'],
                   dependencies=[Depends(require_schema), Depends(require_project_center_schema)])
project_routes = APIRouter(prefix='/projects')
public_routes = APIRouter(dependencies=[Depends(require_public_project)])
writes = [Depends(require_browser)]
chat_dependencies = [Depends(require_browser), Depends(require_chat_schema)]


@public_routes.get('/{project_id}/strategies', response_model=ProjectStrategyPage)
def project_strategies(project_id: UUID, db: Session = Depends(get_db), limit: int = Query(20, ge=1, le=100),
        offset: int = Query(0, ge=0), q: str = Query('', max_length=200)):
    return call(db, project_assets.strategy_page, str(project_id), limit, offset, q)


@public_routes.post('/{project_id}/strategies', response_model=ProjectStrategyMembership, status_code=201, dependencies=writes)
def link_strategy(project_id: UUID, payload: ProjectStrategyInput, db: Session = Depends(get_db),
        idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, project_assets.link_version, str(project_id), payload, idempotency_key)


@public_routes.put('/{project_id}/strategies/{strategy_id}', response_model=ProjectStrategyMembership, dependencies=writes)
def edit_strategy_link(project_id: UUID, strategy_id: UUID, payload: ProjectStrategyUpdate,
        db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, project_assets.edit_link, str(project_id), strategy_id, payload, idempotency_key)


@public_routes.delete('/{project_id}/strategies/{strategy_id}', response_model=ProjectStrategyRemoved, dependencies=writes)
def unlink_strategy(project_id: UUID, strategy_id: UUID, revision: int = Query(..., ge=1),
        db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, project_assets.remove_link, str(project_id), strategy_id, revision, idempotency_key)


@project_routes.get('', response_model=ProjectPage)
def index(db: Session = Depends(get_db), limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0), q: str = Query('', max_length=200), archived: bool = False):
    return call(db, projects.list_projects, limit, offset, q, archived)


@project_routes.post('', response_model=ProjectOut, status_code=201, dependencies=writes)
def create(payload: ProjectInput, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, projects.create, payload, idempotency_key)


@project_routes.post('/start', response_model=ResearchStarted, status_code=202, dependencies=chat_dependencies)
def start(payload: StartResearch, request: Request, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    from src.codex.security import browser_owner
    return call(db, task_drafts.start, payload, idempotency_key, browser_owner(request))


@router.get('/conversations', response_model=ResearchNavigationPage, dependencies=chat_dependencies)
def research_navigation(project_id: UUID | None = None, independent_only: bool = False,
    include_archived: bool = False, db: Session = Depends(get_db), q: str = Query('', max_length=200),
    view: Literal['all', 'attention', 'running', 'completed'] = 'all', limit: int = Query(20, ge=1, le=20),
    offset: int = Query(0, ge=0), entry_ids: list[str] | None = Query(None, max_length=20)):
    from src.research import navigation
    if project_id is not None and independent_only:
        raise HTTPException(422, detail='Choose a project or independent conversations')
    if entry_ids is not None:
        for value in entry_ids:
            kind, separator, identity = value.partition(':')
            if kind not in ('draft', 'topic') or not separator:
                raise HTTPException(422, detail='Invalid navigation entry')
            try: UUID(identity)
            except ValueError: raise HTTPException(422, detail='Invalid navigation entry') from None
        if q or view != 'all' or offset:
            raise HTTPException(422, detail='Entry refresh cannot include search or pagination')
    return call(db, navigation.research, str(project_id) if project_id else None, q, view, limit, offset,
                entry_ids, independent_only, include_archived)


@project_routes.patch('/{project_id}/drafts/{draft_id}/project', response_model=TaskDraftOut, dependencies=writes)
def assign_draft(project_id: UUID, draft_id: UUID, payload: MembershipInput, db: Session = Depends(get_db),
        idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, projects.assign_draft, str(project_id), str(draft_id), payload, idempotency_key)


@public_routes.get('/{project_id}/drafts', response_model=TaskDraftPage)
def drafts(project_id: UUID, db: Session = Depends(get_db), limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    return call(db, task_drafts.list_drafts, str(project_id), limit, offset)


@project_routes.get('/{project_id}/drafts/{draft_id}', response_model=TaskDraftOut)
def draft(project_id: UUID, draft_id: UUID, db: Session = Depends(get_db)):
    return call(db, task_drafts.detail, str(project_id), str(draft_id))


@project_routes.patch('/{project_id}/drafts/{draft_id}', response_model=TaskDraftOut, dependencies=writes)
def edit_draft(project_id: UUID, draft_id: UUID, payload: DraftUpdate, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, task_drafts.update, str(project_id), str(draft_id), payload, idempotency_key)


@project_routes.get('/{project_id}/drafts/{draft_id}/workspace', response_model=DraftWorkspace, dependencies=chat_dependencies)
def draft_workspace(project_id: UUID, draft_id: UUID, db: Session = Depends(get_db)):
    return call(db, task_chat.state, str(project_id), str(draft_id))


@project_routes.get('/{project_id}/drafts/{draft_id}/messages', response_model=TurnPage, dependencies=chat_dependencies)
def draft_history(project_id: UUID, draft_id: UUID, db: Session = Depends(get_db), limit: int = Query(20, ge=1, le=20), offset: int = Query(0, ge=0)):
    return call(db, task_chat.history, str(project_id), str(draft_id), limit, offset)


@project_routes.post('/{project_id}/drafts/{draft_id}/messages', response_model=Accepted, status_code=202, dependencies=chat_dependencies)
def draft_message(project_id: UUID, draft_id: UUID, payload: DraftMessage, request: Request, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    from src.codex.security import browser_owner
    return call(db, task_chat.message, str(project_id), str(draft_id), payload, idempotency_key, browser_owner(request))


@project_routes.post('/{project_id}/drafts/{draft_id}/configuration', response_model=ConfigurationOut, dependencies=chat_dependencies)
def draft_configuration(project_id: UUID, draft_id: UUID, payload: ConfigurationInput, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, task_chat.configuration, str(project_id), str(draft_id), payload, idempotency_key)


@project_routes.post('/{project_id}/drafts/{draft_id}/control', response_model=Accepted, dependencies=chat_dependencies)
def draft_control(project_id: UUID, draft_id: UUID, payload: DraftControl, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, task_chat.control, str(project_id), str(draft_id), payload, idempotency_key)


@project_routes.get('/{project_id}/drafts/{draft_id}/events', dependencies=chat_dependencies, responses={200: {'content': {'text/event-stream': {'schema': {'type': 'string'}}}}})
def draft_events(project_id: UUID, draft_id: UUID, request: Request, db: Session = Depends(get_db), after: int = Query(0, ge=0), last_event_id: str | None = Header(None)):
    call(db, task_drafts.get, str(project_id), str(draft_id))
    return task_chat.events(str(project_id), str(draft_id), request, after, last_event_id)


@public_routes.get('/{project_id}', response_model=ProjectDetail)
def detail(project_id: UUID, db: Session = Depends(get_db)):
    return call(db, projects.detail, str(project_id))


@public_routes.patch('/{project_id}', response_model=ProjectOut, dependencies=writes)
def update(project_id: UUID, payload: ProjectUpdate, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, projects.update, str(project_id), payload, idempotency_key)


@public_routes.get('/{project_id}/evidence', response_model=ProjectEvidencePage)
def evidence(project_id: UUID, db: Session = Depends(get_db), limit: int = Query(10, ge=1, le=20), offset: int = Query(0, ge=0)):
    return call(db, projects.evidence_page, str(project_id), limit, offset)


@public_routes.get('/{project_id}/summaries', response_model=SummaryPage)
def summaries(project_id: UUID, db: Session = Depends(get_db), limit: int = Query(10, ge=1, le=20), offset: int = Query(0, ge=0)):
    return call(db, projects.summaries, str(project_id), limit, offset)


@public_routes.post('/{project_id}/summaries/current', response_model=SummaryOut, dependencies=writes)
def select_summary(project_id: UUID, payload: SummarySelection, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, projects.select_summary, str(project_id), str(payload.summary_id), idempotency_key)


@public_routes.get('/{project_id}/chat', response_model=ChatState, dependencies=chat_dependencies)
def state(project_id: UUID, db: Session = Depends(get_db)):
    return call(db, chat.state, str(project_id), 'project')


@public_routes.post('/{project_id}/chat/configuration', response_model=ConfigurationOut, dependencies=chat_dependencies)
def configure(project_id: UUID, payload: ConfigurationInput, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return call(db, chat.configure, str(project_id), payload, idempotency_key, 'project')


@public_routes.post('/{project_id}/chat/messages', response_model=Accepted, status_code=202, dependencies=chat_dependencies)
def message(project_id: UUID, payload: MessageInput, request: Request, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    chat.owner(db, str(project_id), 'project')
    from src.codex.security import browser_owner
    return call(db, chat.enqueue_message, str(project_id), payload, idempotency_key, browser_owner(request))


@public_routes.post('/{project_id}/summarize', response_model=Accepted, status_code=202, dependencies=chat_dependencies)
def summarize(project_id: UUID, payload: SummarizeInput, request: Request, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    message_input = MessageInput(config_id=payload.config_id, text='请总结本项目：读取项目背景、成员课题及可见证据，记录覆盖范围，区分已有发现、证据不足、待验证问题和下一步。使用 save_project_summary 保存一个带引用的新摘要版本，不创建课题或安排实验。')
    return message(project_id, message_input, request, db, idempotency_key)


@public_routes.get('/{project_id}/chat/messages', response_model=TurnPage, dependencies=chat_dependencies)
def history(project_id: UUID, db: Session = Depends(get_db), limit: int = Query(10, ge=1, le=20), offset: int = Query(0, ge=0), task_draft_id: UUID | None = None):
    return call(db, chat.history, str(project_id), limit, offset, 'project', str(task_draft_id) if task_draft_id else None)


@public_routes.post('/{project_id}/chat/control', response_model=Accepted, dependencies=chat_dependencies)
def control(project_id: UUID, payload: ControlInput, db: Session = Depends(get_db), idempotency_key: str = Header(..., min_length=1, max_length=128)):
    chat.owner(db, str(project_id), 'project')
    return call(db, chat.control, str(project_id), payload, idempotency_key)


@public_routes.get('/{project_id}/chat/events', dependencies=chat_dependencies, responses={200: {'content': {'text/event-stream': {'schema': {'type': 'string'}}}}})
def events(project_id: UUID, request: Request, db: Session = Depends(get_db), after: int = Query(0, ge=0), last_event_id: str | None = Header(None), task_draft_id: UUID | None = None):
    chat.owner(db, str(project_id), 'project')
    return chat_events(project_id, request, after, last_event_id, task_draft_id)


project_routes.include_router(public_routes)
router.include_router(project_routes)
