from typing import Literal
from uuid import UUID
from pydantic import Field
from src.research.schemas import StrictModel


Purpose = Literal['baseline', 'optimize', 'compare', 'outcome']


class ProjectStrategyInput(StrictModel):
    strategy_id: UUID
    purpose: Purpose
    note: str = Field(default='', max_length=2000)


class ProjectStrategyUpdate(StrictModel):
    purpose: Purpose
    note: str = Field(default='', max_length=2000)
    revision: int = Field(ge=1)


class ProjectStrategyMembership(StrictModel):
    purpose: Purpose
    note: str
    revision: int


class ProjectStrategySource(StrictModel):
    kind: Literal['research', 'adopted', 'paper']
    id: str
    title: str
    href: str


class ProjectStrategyVersion(StrictModel):
    strategy_id: UUID
    strategy_type: str
    version: int
    status: str
    is_current: bool
    algorithm_revision: int | None
    execution_unavailable_reason: str | None
    manual_link: ProjectStrategyMembership | None
    derived: list[ProjectStrategySource]


class ProjectStrategyFamily(StrictModel):
    strategy_key: str
    name: str
    current_version: int | None
    current_strategy_id: UUID | None
    versions: list[ProjectStrategyVersion]


class ProjectStrategyPage(StrictModel):
    items: list[ProjectStrategyFamily]
    total: int
    version_count: int
    limit: int
    offset: int


class ProjectStrategyRemoved(StrictModel):
    strategy_id: UUID
    removed: bool


class ProjectStrategyCounts(StrictModel):
    family_count: int
    version_count: int
    manual_version_count: int
    unavailable_version_count: int


class ProjectPaperCounts(StrictModel):
    total: int
    draft: int
    active: int
    archived: int
    attention_count: int


class ProjectComputationCounts(StrictModel):
    scheduled: int
    completed: int
    failed: int
    cancelled: int


class ProjectTokenBucket(StrictModel):
    turns: int
    total_tokens: int
    unknown_turns: int


class ProjectTokens(StrictModel):
    automatic: ProjectTokenBucket
    manual: ProjectTokenBucket
    total: ProjectTokenBucket


class ProjectKnowledgeCounts(StrictModel):
    pending_review: int
    published: int
    stale: int
    unprocessed_sources: int


class ProjectOverview(StrictModel):
    strategies: ProjectStrategyCounts
    paper: ProjectPaperCounts
    computation: ProjectComputationCounts
    tokens: ProjectTokens
    knowledge: ProjectKnowledgeCounts
