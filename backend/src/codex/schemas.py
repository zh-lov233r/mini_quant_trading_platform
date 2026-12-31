from typing import Any, Literal
from uuid import UUID
from pydantic import Field, model_validator
from src.research.schemas import StrictModel
from src.research.context_schemas import ContextReference


class ConfigurationInput(StrictModel):
    model: str = Field(min_length=1, max_length=128)
    effort: str = Field(min_length=1, max_length=24)
    max_auto_turns: int = Field(default=5, ge=1, le=100)
    max_auto_tokens: int | None = Field(default=None, gt=0, le=9007199254740991, strict=True)
    timeout_seconds: int | None = Field(default=None, ge=60, le=86400)


class MessageInput(StrictModel):
    context_references: list[ContextReference] | None = Field(default=None, max_length=50)
    context_revision: int | None = Field(default=None, ge=0)
    task_draft_id: UUID | None = None
    text: str = Field(min_length=1, max_length=12000)
    config_id: str = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def nonblank(self):
        if not self.text.strip():
            raise ValueError("Message must not be blank")
        return self


class ControlInput(StrictModel):
    action: Literal["pause", "resume", "stop", "external", "platform"]
    config_id: str | None = None


class ApprovalInput(StrictModel):
    config_id: str = Field(min_length=1, max_length=64)
    auto_verify: bool = Field(False, strict=True)


class CommandInput(StrictModel):
    action: Literal["login", "logout", "refresh"]


class Accepted(StrictModel):
    id: str
    status: str


class ConfigurationOut(ConfigurationInput):
    id: str
    conversation_id: str
    revision: int
    created_at: str


class TurnOut(StrictModel):
    context_references: list[ContextReference] = Field(default_factory=list)
    artifacts: list[dict[str, Any]] = Field(default_factory=list)
    task_draft_id: str | None = None
    id: str
    conversation_id: str
    config_id: str
    plan_id: str | None
    ai_task_id: str | None
    task_version: int | None
    generation: int
    kind: str
    status: str
    user_text: str
    assistant_text: str
    remote_turn_id: str | None
    effective_model: str | None
    effective_effort: str | None
    usage: dict[str, Any] | None
    error_code: str | None
    interrupt_requested: bool
    lease_until: str | None
    created_at: str
    started_at: str | None
    completed_at: str | None


class CurrentTurn(StrictModel):
    id: str
    status: str
    error_code: str | None
    created_at: str


class TokenUsageBucket(StrictModel):
    turns: int
    total_tokens: int
    unknown_turns: int


class ResearchTokenUsage(StrictModel):
    automatic: TokenUsageBucket
    manual: TokenUsageBucket
    total: TokenUsageBucket
    max_auto_tokens: int | None
    remaining_tokens: int | None
    overrun_tokens: int | None


class ChatState(StrictModel):
    current_turn: CurrentTurn | None
    connected: bool
    driver: str | None
    paused: bool
    block_reason: str | None
    config: ConfigurationOut | None
    approved_config: ConfigurationOut | None
    approved_plan_id: str | None
    auto_turns_used: int
    manual_turns_used: int
    default_max_auto_turns: int
    token_usage: ResearchTokenUsage


class TurnPage(StrictModel):
    items: list[TurnOut]
    total: int
    offset: int
    limit: int

class ModelEffort(StrictModel):
    reasoningEffort: str
    description: str


class ModelEntry(StrictModel):
    inputModalities: list[str] | None = None
    id: str
    model: str
    displayName: str
    isDefault: bool
    defaultReasoningEffort: str
    supportedReasoningEfforts: list[ModelEffort]


class ModelPage(StrictModel):
    items: list[ModelEntry]
    total: int
    offset: int
    limit: int


class RuntimeOut(StrictModel):
    available: bool
    worker_state: Literal['online', 'offline']
    heartbeat_at: str | None
    checked_at: str
    authenticated: bool = False
    account: dict[str, Any] | None = None
    models: list[ModelEntry] = Field(default_factory=list)
    rate_limits: dict[str, Any] | None = None
    last_error: str | None = None


class CommandOut(Accepted):
    result: dict[str, Any] | None = None


class BrowserSessionOut(StrictModel):
    csrf_token: str
