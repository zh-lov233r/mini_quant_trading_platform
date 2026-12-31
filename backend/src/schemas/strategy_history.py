"""Contracts for the family journal and human-controlled transitions."""
from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from src.schemas.strategy_families import StrategyOut

RefName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64,
                                           pattern=r'^[\p{L}\p{N}_][\p{L}\p{N}_./-]*$')]
Message = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class VersionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StrategyVersionCreate(VersionInput):
    description: str | None = Field(default=None, max_length=500)
    params: dict[str, Any]
    message: Message | None = None
    branch: RefName | None = None


class RefInput(VersionInput):
    kind: Literal["branch", "tag"]
    name: RefName


class UpgradeInput(VersionInput):
    message: Message
    params: dict[str, Any] | None = None


class RevertInput(VersionInput):
    message: Message
    source_id: UUID


class PreviewInput(VersionInput):
    branch: RefName
    ai: bool = False


class MergeInput(VersionInput):
    branch: RefName
    source_id: UUID
    base_id: UUID
    choices: dict[str, Literal["ours", "theirs"]]
    message: Message


class AdmitInput(VersionInput):
    expected_main_id: UUID | None
    message: Message


class ReleaseInput(VersionInput):
    preview_token: str = Field(pattern=r"^[0-9a-f]{64}$")
    message: Message


class RunInput(VersionInput):
    run_id: UUID


class RefOut(RefInput):
    strategy_id: UUID


class EventOut(BaseModel):
    action: str
    strategy_id: UUID
    second_parent_id: UUID | None
    run_id: UUID | None
    message: str
    created_at: datetime


class RunOut(BaseModel):
    id: UUID
    strategy_id: UUID
    window_start: date
    window_end: date
    metrics: dict[str, float]
    conditions: str
    replayable: bool


class HistoryOut(BaseModel):
    versions: list[StrategyOut]
    refs: list[RefOut]
    events: list[EventOut]
    current_id: UUID | None
    verified_ids: list[UUID]
    released_ids: list[UUID]
    preview_token: str
    runs: list[RunOut]


class ConflictOut(BaseModel):
    path: str
    base: Any
    ours: Any
    theirs: Any
    suggestion: Literal["ours", "theirs"] | None = None
    reason: str | None = None


class PreviewOut(BaseModel):
    base_id: UUID
    source_id: UUID
    params: dict[str, Any]
    conflicts: list[ConflictOut]
    fast_forward: bool
    ai_error: str | None = None


class ReplayOut(BaseModel):
    replay_id: UUID
    source_run_id: UUID
    matched: bool
    first_difference: str | None
    algorithm_revision: int
    binary_sha256: str
