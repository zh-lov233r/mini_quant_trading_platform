from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, model_validator
from src.schemas.research import (DateWindow, CostScenario, AdaptiveSearchPolicy,
    AdaptiveCandidateProposal, PointInTimeUniversePolicy, ExperimentStopPolicy)
from src.services.strategy_types import StrategyType


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class TopicCreate(StrictModel):
    project_id: UUID | None = None
    question: str = Field(min_length=1, max_length=4000)
    title: str | None = Field(default=None, min_length=1, max_length=160)
    source_type: Literal["strategy", "backtest"] | None = None
    source_id: UUID | None = None

    @model_validator(mode="after")
    def source_pair(self):
        if (self.source_type is None) != (self.source_id is None):
            raise ValueError("source_type and source_id must be supplied together")
        if not self.question.strip():
            raise ValueError("question must not be blank")
        return self


class PlanDraft(StrictModel):
    name: str = Field(min_length=1, max_length=128)
    hypothesis: str = Field(min_length=1, max_length=2000)
    strategy_type: StrategyType
    strategy_id: UUID | None = None
    strategy_overrides: dict[str, Any] = Field(default_factory=dict, max_length=30)
    basket_id: UUID | None = None
    universe_policy: PointInTimeUniversePolicy | None = None
    in_sample: DateWindow
    out_of_sample: DateWindow
    cost_scenarios: list[CostScenario] = Field(min_length=2, max_length=5)
    initial_cash: float = Field(default=100000, gt=0)
    benchmark_symbol: str | None = None
    search_policy: AdaptiveSearchPolicy
    stop_policy: ExperimentStopPolicy = Field(default_factory=lambda: ExperimentStopPolicy(maxDurationSeconds=3600))
    initial_candidates: list[AdaptiveCandidateProposal] = Field(min_length=1, max_length=5)
    parameter_space: dict[str, list[int | float | bool | str]] = Field(min_length=1, max_length=30)
    sealed_holdout: DateWindow | None = None

    @model_validator(mode="after")
    def boundaries(self):
        if (self.basket_id is None) == (self.universe_policy is None):
            raise ValueError("exactly one of basket_id or universe_policy is required")
        if self.in_sample.end_date >= self.out_of_sample.start_date:
            raise ValueError("out_of_sample must follow in_sample")
        names = [c.name for c in self.cost_scenarios]
        if len(names) != len(set(names)) or "base" not in names:
            raise ValueError("cost_scenarios require unique names including base and stress")
        if self.sealed_holdout and self.sealed_holdout.start_date <= self.out_of_sample.end_date:
            raise ValueError("sealed_holdout must follow out_of_sample")
        for values in self.parameter_space.values():
            if not values or len(values) > 20:
                raise ValueError("each parameter requires 1 to 20 allowed values")
        return self


class AIResult(StrictModel):
    version: int = Field(ge=1)
    outcome: Literal["continue", "conclude", "blocked", "engineering"]
    analysis: str = Field(min_length=1, max_length=12000)
    candidates: list[AdaptiveCandidateProposal] = Field(default_factory=list, max_length=5)
    evidence_refs: list[str] = Field(default_factory=list, max_length=30)
    error_code: Literal["codex_unavailable", "codex_auth_required"] | None = None

    @model_validator(mode="after")
    def result_shape(self):
        if (self.outcome == "continue") != bool(self.candidates):
            raise ValueError("only continue requires candidates")
        if (self.outcome == "blocked") != (self.error_code is not None):
            raise ValueError("only blocked requires error_code")
        if self.outcome in {"conclude", "engineering"} and not self.evidence_refs:
            raise ValueError("conclusion and engineering requests require evidence_refs")
        return self


class TopicOut(StrictModel):
    project_id: str | None
    creation_context: dict[str, Any]
    id: str
    title: str
    question: str
    hypothesis: str | None
    status: str
    current_plan_id: str | None
    source: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    closed_at: datetime | None


class PlanOut(StrictModel):
    id: str
    topic_id: str
    revision: int
    spec: PlanDraft
    snapshot: dict[str, Any]
    approved_at: datetime | None
    created_at: datetime


class PlanSavedOut(StrictModel):
    plan_id: str
    revision: int
    status: str


class PlanValidationOut(StrictModel):
    valid: bool
    initial_trial_count: int
    discovery_budget: int
    holdout_reserved: int


class PlanApprovedOut(StrictModel):
    plan_id: str
    status: str


class TopicDetailOut(StrictModel):
    topic: TopicOut
    source: dict[str, Any]
    plan: PlanOut | None
    steps: list[dict[str, Any]]
    ai_tasks: list[dict[str, Any]]
    activity: list[dict[str, Any]]
    experiments: list[dict[str, Any]]
    evidence: list[dict[str, Any]]
    conclusion: dict[str, Any] | None


class ResearchBudgetOut(StrictModel):
    limit: int
    allocated: int
    completed: int
    failed: int
    cancelled: int
    holdout_reserved: int
    remaining: int
    deadline: datetime | None
    expired: bool
    approved: bool


class RoundProgressOut(StrictModel):
    round_id: str
    ordinal: int
    total: int
    queued: int
    running: int
    completed: int
    failed: int
    cancelled: int


class AnalysisPageOut(StrictModel):
    is_final: bool
    task_id: str
    topic_id: str
    step_id: str | None
    outcome: str | None
    created_at: datetime
    text: str
    total: int
    offset: int
    next_offset: int | None
    evidence_refs: list[str]
    unavailable_reason: str | None


class WorkspaceSummaryOut(StrictModel):
    next_action: Literal["copy_planning","review_plan","view_experiment","copy_analysis","view_evidence","resolve_blocker","review_engineering","request_revision"]
    phase: Literal['planning','approval','experiment','analysis','completed','cancelled','blocked','engineering','revision']
    source: dict[str, Any]
    plan_revision: int | None
    step_id: str | None
    experiment_id: str | None
    current_round: int
    task: dict[str, Any] | None
    block_reason: str | None
    budget: ResearchBudgetOut
    round_progress: RoundProgressOut | None
    ai_state: str
    needs_attention: bool
    progressing: bool


class ConclusionPreviewOut(StrictModel):
    text: str = Field(max_length=240)
    created_at: datetime


class WorkspaceTopicOut(TopicOut):
    summary: WorkspaceSummaryOut
    conclusion_preview: ConclusionPreviewOut | None


class WorkspacePageOut(StrictModel):
    items: list[WorkspaceTopicOut]
    total: int
    limit: int
    offset: int
    owner_topic: dict[str, str] | None


class WorkspaceEventOut(StrictModel):
    id: str
    kind: Literal['plan_saved','plan_approved','round_finished','planning','waiting_analysis','ai_result','completed','cancelled']
    at: datetime
    revision: int | None = None
    round: int | None = None
    status: str | None = None


class WorkspaceEvidenceOut(StrictModel):
    uri: str
    kind: Literal['experiment','backtest','strategy']
    id: str
    available: bool
    name: str
    status: str
    start_date: date | None
    end_date: date | None
    sample_size: int | None
    metrics: dict[str, float | None]


class WorkspaceDetailOut(TopicDetailOut):
    latest_analysis: AnalysisPageOut | None
    conclusion_unavailable_reason: str | None
    summary: WorkspaceSummaryOut
    events: list[WorkspaceEventOut]
    evidence: list[WorkspaceEvidenceOut]


class PlanHistoryOut(StrictModel):
    items: list[PlanOut]
    previous_approved: PlanOut | None
    total: int
    limit: int
    offset: int


class ExperimentWorkspaceOut(StrictModel):
    id: str
    name: str
    status: str
    topic_id: str
    topic_title: str
    project_id: str | None
    project_name: str | None
    plan_id: str | None
    plan_revision: int | None
    is_current_plan: bool
    summary: WorkspaceSummaryOut
    round_progress: RoundProgressOut | None
    analysis: AnalysisPageOut | None
    next_steps: list[dict[str, Any]]
    events: list[dict[str, Any]]
    error_code: str | None
    error_message: str | None
    updated_at: datetime | None
