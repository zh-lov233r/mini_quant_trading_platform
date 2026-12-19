"""Read-only strategy family, provenance and fixed-reference contracts."""
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel
from src.services.strategy_types import StrategyType

StrategyOrigin = Literal['research', 'adopted', 'unknown']


class StrategyOut(BaseModel):
    id: UUID
    strategy_key: str
    display_name: str
    name: str
    description: str | None = None
    strategy_type: StrategyType
    params: dict[str, Any]
    status: str
    version: int
    parent_strategy_id: UUID | None
    algorithm_revision: int | None
    is_current: bool
    execution_unavailable_reason: Literal['algorithm_revision_unknown', 'algorithm_revision_unavailable'] | None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class MatchedStrategyVersion(BaseModel):
    id: UUID
    version: int
    strategy_type: StrategyType
    status: str
    origin: StrategyOrigin


class StrategyFamilyOut(BaseModel):
    strategy_key: str
    name: str
    strategy_types: list[StrategyType]
    current: StrategyOut | None
    current_origin: StrategyOrigin | None
    version_count: int
    matched_version_count: int
    matched_version: MatchedStrategyVersion
    latest_version: int
    origins: list[StrategyOrigin]
    updated_at: datetime | None


class StrategyFamilyPage(BaseModel):
    items: list[StrategyFamilyOut]
    total: int
    total_versions: int
    category_counts: dict[str, int]
    limit: int
    offset: int


class StrategyOriginOut(BaseModel):
    kind: StrategyOrigin
    visibility: Literal['visible', 'unavailable', 'none']
    topic_id: str | None = None
    topic_title: str | None = None
    plan_id: str | None = None
    plan_revision: int | None = None
    experiment_id: UUID | None = None
    candidate_id: UUID | None = None
    outcome_id: str | None = None
    verification_run_id: UUID | None = None
    href: str | None = None
    reason: str | None = None


class StrategyReferenceOut(BaseModel):
    id: str
    title: str
    status: str
    href: str


class StrategyReferencePage(BaseModel):
    total: int
    unavailable_count: int
    items: list[StrategyReferenceOut]
    limit: int


class FollowingSignalPlan(BaseModel):
    id: UUID
    name: str
    enabled: bool


class FollowingSignalPlans(BaseModel):
    total: int
    enabled_count: int
    paused_count: int
    items: list[FollowingSignalPlan]
    limit: int | None = None


class StrategyFixedReferences(BaseModel):
    backtests: StrategyReferencePage
    research: StrategyReferencePage
    paper_allocations: StrategyReferencePage
    signal_plans: StrategyReferencePage
    signal_scans: StrategyReferencePage


class StrategyUsageOut(BaseModel):
    strategy_id: UUID
    strategy_key: str
    version: int
    is_current: bool
    current_strategy_id: UUID | None
    origin: StrategyOriginOut
    following_signal_plans: FollowingSignalPlans
    fixed_references: StrategyFixedReferences
    projects: StrategyReferencePage
