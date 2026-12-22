"""Natural-language intake, resolved subjects and automatic topic handoff."""
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID
from pydantic import Field, model_validator
from src.research.schemas import StrictModel
from src.research.context_schemas import ContextReference
from src.codex.schemas import ConfigurationInput, ChatState

ResearchKind = Literal['new_strategy', 'improve_strategy', 'diagnosis', 'signal_effectiveness', 'strategy_comparison']


class StrategySubject(StrictModel):
    kind: Literal['strategy']
    id: UUID


class BacktestSubject(StrictModel):
    kind: Literal['backtest']
    id: UUID


class CategorySubject(StrictModel):
    kind: Literal['strategy_type']
    strategy_type: str = Field(min_length=1, max_length=64)


class IdeaSubject(StrictModel):
    kind: Literal['idea']
    description: str = Field(min_length=1, max_length=4000)


ResearchSubject = Annotated[StrategySubject | BacktestSubject | CategorySubject | IdeaSubject, Field(discriminator='kind')]


class TaskProposal(StrictModel):
    research_kind: ResearchKind
    requires_new_computation: bool
    subjects: list[ResearchSubject] = Field(default_factory=list, max_length=8)
    title: str = Field(min_length=1, max_length=160)
    question: str = Field(min_length=1, max_length=4000)
    objective: str = Field(min_length=1, max_length=4000)
    scope: str = Field(default='', max_length=4000)
    constraints: str = Field(default='', max_length=4000)
    open_questions: list[str] = Field(default_factory=list, max_length=20)
    discussion_summary: str = Field(default='', max_length=8000)

    @model_validator(mode='after')
    def valid_task(self):
        if self.requires_new_computation != (self.research_kind != 'diagnosis'):
            raise ValueError('New computation requires an executable research kind; diagnosis only reads existing evidence')
        for key in ('title', 'question', 'objective'):
            value = getattr(self, key).strip()
            if not value: raise ValueError(f'{key} must not be blank')
            setattr(self, key, value)
        if any(not item.strip() or len(item) > 2000 for item in self.open_questions):
            raise ValueError('Open questions require 1 to 2000 characters')
        keys = [item.model_dump_json() for item in self.subjects]
        if len(keys) != len(set(keys)): raise ValueError('Research subjects must be unique')
        if self.research_kind == 'improve_strategy' and (len(self.subjects) != 1 or self.subjects[0].kind not in {'strategy', 'backtest'}):
            raise ValueError('Strategy improvement requires one exact version or backtest')
        if self.research_kind == 'strategy_comparison' and (len(self.subjects) < 2 or any(item.kind == 'idea' for item in self.subjects)):
            raise ValueError('Strategy comparison requires 2 to 8 resolved strategies or categories')
        return self


class StartResearch(StrictModel):
    context_references: list[ContextReference] = Field(default_factory=list, max_length=50)
    project_id: UUID | None = None
    source_topic_id: UUID | None = None
    subjects: list[ResearchSubject] = Field(default_factory=list, max_length=8)
    text: str = Field(min_length=1, max_length=4000)
    configuration: ConfigurationInput

    @model_validator(mode='after')
    def nonblank(self):
        if not self.text.strip(): raise ValueError('Message must not be blank')
        return self


class DraftUpdate(StrictModel):
    revision: int = Field(ge=1)
    proposal: TaskProposal


class SaveTaskDraft(DraftUpdate):
    project_id: UUID
    draft_id: UUID
    idempotency_key: str = Field(min_length=1, max_length=128)


class PromoteTaskDraft(StrictModel):
    project_id: UUID
    draft_id: UUID
    revision: int = Field(ge=1)
    idempotency_key: str = Field(min_length=1, max_length=128)


class ResearchDiscovery(StrictModel):
    project_id: UUID
    kind: Literal['strategy_type', 'strategy', 'backtest']
    query: str = Field(default='', max_length=200)
    limit: int = Field(default=10, ge=1, le=20)
    offset: int = Field(default=0, ge=0)


class ResearchSourceRead(StrictModel):
    project_id: UUID
    subject: ResearchSubject


class TaskDraftOut(StrictModel):
    id: str
    project_id: str
    current_project_id: str | None
    codex_promoted: bool
    source_topic_id: str | None
    revision: int
    research_kind: ResearchKind | None
    subjects: list[dict]
    initial_text: str
    proposal: TaskProposal | None
    topic_id: str | None
    initial_turn_id: str | None
    created_at: datetime
    updated_at: datetime
    handoff_status: Literal['intake', 'waiting', 'ready', 'blocked']
    handoff_error: str | None


class TaskDraftPage(StrictModel):
    items: list[TaskDraftOut]
    total: int
    limit: int
    offset: int


class ResearchStarted(StrictModel):
    project_id: str
    draft_id: str
    turn_id: str


class TaskPromoted(ResearchStarted):
    topic_id: str


class DraftMessage(StrictModel):
    context_references: list[ContextReference] | None = Field(default=None, max_length=50)
    context_revision: int | None = Field(default=None, ge=0)
    text: str = Field(min_length=1, max_length=12000)
    config_id: str = Field(min_length=1, max_length=64)


class DraftControl(StrictModel):
    action: Literal['stop', 'retry', 'pause', 'resume', 'external', 'platform']
    config_id: str | None = None
    turn_id: UUID | None = None


class DraftWorkspace(StrictModel):
    draft: TaskDraftOut
    conversation_id: str
    conversation_kind: Literal['project', 'topic']
    chat: ChatState
