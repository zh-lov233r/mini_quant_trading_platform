from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationInfo, model_validator
from src.schemas.research import (DateWindow, CostScenario, AdaptiveSearchPolicy,
    AdaptiveCandidateProposal, PointInTimeUniversePolicy, ExperimentStopPolicy)
from src.services.strategy_types import StrategyType
from src.research.comparison_schemas import ComparisonPlan
from src.research.signal_schemas import SignalStudyPlan
from src.services.event_risk_execution import EventRiskPolicy


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


ResearchKind = Literal['new_strategy', 'improve_strategy', 'diagnosis', 'signal_effectiveness', 'strategy_comparison']


class ScreenRow(StrictModel):
    params_hash: str
    events: int
    score: float | None
    training_return: float | None
    training_fills: int | None
    training_drawdown: float | None
    window_returns: list[float] | None
    quality_score: float | None
    exploration_score: float | None
    rolling_adjustment: float | None
    model_adjustment: float | None
    model_through: int | None
    model_confidence: float | None = Field(ge=0, le=1)
    neighbor_count: int | None = Field(ge=0)
    neighbor_dispersion: float | None = Field(ge=0, le=.5)
    neighbor_adjustment: float | None
    market_regime: Literal["up_normal", "up_high", "range_normal", "range_high", "down_normal", "down_high"] | None
    top_k_probability: float | None = Field(ge=0, le=1)
    unique_first_probability: float | None = Field(ge=0, le=1)
    coverage_penalty: float | None = Field(ge=0)
    selected_window: int | None = Field(ge=1)
    selected_by: Literal["event", "return", "diversity", "quality", "exploration", "window", "rolling", "model"] | None
    selected: bool


class ScreenPage(StrictModel):
    offset: int
    limit: int
    total: int
    next_offset: int | None
    items: list[ScreenRow]


class SignalEvidencePage(StrictModel):
    offset: int
    limit: int
    total: int
    next_offset: int | None
    items: list[dict[str, Any]]
    summary: dict[str, Any]
    sha256: str


class StudySummaryOut(StrictModel):
    kind: Literal['strategy_comparison', 'signal_effectiveness']
    step_id: str
    status: str
    uri: str
    result: dict[str, Any] | None
    available: bool
    error: str | None


class TopicCreate(StrictModel):
    project_id: UUID
    question: str = Field(min_length=1, max_length=4000)
    title: str | None = Field(default=None, min_length=1, max_length=160)
    source_type: Literal["strategy", "backtest"] | None = None
    source_id: UUID | None = None
    research_kind: ResearchKind
    baseline_strategy_id: UUID | None = None

    @model_validator(mode="after")
    def source_pair(self):
        if (self.source_type is None) != (self.source_id is None):
            raise ValueError("source_type and source_id must be supplied together")
        if not self.question.strip():
            raise ValueError("question must not be blank")
        if self.research_kind == "new_strategy" and self.baseline_strategy_id:
            raise ValueError("New strategy research does not have a baseline strategy")
        if self.research_kind == "improve_strategy" and not (self.baseline_strategy_id or self.source_id):
            raise ValueError("Existing strategy research requires a strategy version")
        return self


class OosCostRobustnessSelection(StrictModel):
    kind: Literal['oos_cost_robustness'] = 'oos_cost_robustness'
    cost_scenarios: tuple[Literal['base'], Literal['stress']] = ('base', 'stress')


class ExactSearch(StrictModel):
    mode: Literal["exact"]
    backend: Literal["cpu", "auto", "verify"] = "auto"


class GpuSearch(StrictModel):
    rerank_factor: int = Field(default=8, ge=1, le=10)
    mode: Literal["gpu"]
    top_k: int = Field(ge=1, le=1000)
    min_events: int = Field(ge=1, le=1000000)
    max_prefix_calls: int = Field(ge=1, le=1000000)


class PlanDraft(StrictModel):
    batch_search: ExactSearch | GpuSearch | None = None
    kind: Literal['adaptive_backtest'] = 'adaptive_backtest'
    name: str = Field(min_length=1, max_length=128)
    hypothesis: str = Field(min_length=1, max_length=2000)
    strategy_type: str = Field(min_length=1, max_length=64)
    runtime_artifact_id: UUID | None = None
    strategy_id: UUID | None = None
    strategy_overrides: dict[str, Any] = Field(default_factory=dict, max_length=30)
    basket_id: UUID | None = None
    universe_policy: PointInTimeUniversePolicy | None = None
    in_sample: DateWindow
    out_of_sample: DateWindow
    cost_scenarios: list[CostScenario] = Field(min_length=2, max_length=5)
    initial_cash: float = Field(default=100000, gt=0)
    benchmark_symbol: str | None = None
    persist_level: Literal['summary', 'trades', 'full'] = 'summary'
    event_risk: EventRiskPolicy | None = None
    search_policy: AdaptiveSearchPolicy
    stop_policy: ExperimentStopPolicy = Field(default_factory=lambda: ExperimentStopPolicy(maxDurationSeconds=3600))
    initial_candidates: list[AdaptiveCandidateProposal] = Field(min_length=1, max_length=5)
    parameter_space: dict[str, list[int | float | bool | str]] = Field(min_length=1, max_length=30)
    sealed_holdout: DateWindow | None = None
    selection_policy: OosCostRobustnessSelection | None = None

    @model_validator(mode="after")
    def boundaries(self, info: ValidationInfo):
        if self.batch_search:
            if self.runtime_artifact_id or (info.context or {}).get("engineering") or self.search_policy.max_rounds != 1:
                raise ValueError("Batch search requires a registered native strategy and maxRounds=1")
            if self.batch_search.mode == "gpu" and not self.benchmark_symbol:
                raise ValueError("GPU event scoring requires a same-market benchmark")
        if self.event_risk and (self.runtime_artifact_id is not None or (info.context or {}).get('engineering')):
            raise ValueError("Event risk requires a registered native backtest")
        if (self.runtime_artifact_id is not None or (info.context or {}).get('engineering')) and self.persist_level != 'summary':
            raise ValueError("Runtime artifact research supports only persist_level=summary; trades/full backtest details are unavailable")
        if self.runtime_artifact_id is None and not (info.context or {}).get('engineering'):
            from typing import get_args
            if self.strategy_type not in get_args(StrategyType):
                raise ValueError("Unregistered algorithms require a verified runtime artifact")
        if (self.basket_id is None) == (self.universe_policy is None):
            raise ValueError("exactly one of basket_id or universe_policy is required")
        if self.in_sample.end_date >= self.out_of_sample.start_date:
            raise ValueError("out_of_sample must follow in_sample")
        names = [c.name for c in self.cost_scenarios]
        if len(names) != len(set(names)) or "base" not in names:
            raise ValueError("cost_scenarios require unique names including base and stress")
        if self.sealed_holdout and self.sealed_holdout.start_date <= self.out_of_sample.end_date:
            raise ValueError("sealed_holdout must follow out_of_sample")
        if self.selection_policy:
            if self.search_policy.max_rounds != 1:
                raise ValueError('Fixed selection requires maxRounds=1')
            if not {'base', 'stress'}.issubset(names):
                raise ValueError('Fixed selection requires base and stress cost scenarios')
        for values in self.parameter_space.values():
            if not values or len(values) > 20:
                raise ValueError("each parameter requires 1 to 20 allowed values")
        return self


class PlanPersistLevelInput(StrictModel):
    @model_validator(mode="after")
    def require_budget(self):
        if self.batch_search and self.max_trials is None:
            raise ValueError("Select a formal trial budget")
        return self

    batch_search: ExactSearch | GpuSearch | None = None
    max_trials: int | None = Field(default=None, ge=4, le=10010)
    persist_level: Literal['summary', 'trades', 'full']


PlanSpec = PlanDraft | ComparisonPlan | SignalStudyPlan


def parse_plan(payload, *, engineering=False):
    return TypeAdapter(PlanSpec).validate_python(payload, context={'engineering': engineering})


def plan_json_schema():
    return TypeAdapter(PlanSpec).json_schema()


class CandidateScreening(StrictModel):
    candidate_id: UUID
    decision: Literal["keep", "missed", "reject", "review"]
    reason: str = Field(min_length=1, max_length=500, pattern=r"\S")


class RetentionSelection(StrictModel):
    scope: Literal['candidate', 'related', 'experiment']
    candidate_ids: list[UUID] = Field(default_factory=list, max_length=100)
    reason: str = Field(min_length=1, max_length=500, pattern=r"\S")

    @model_validator(mode='after')
    def target(self):
        count = len(self.candidate_ids)
        if len(set(self.candidate_ids)) != count or (
            self.scope == 'candidate' and count != 1 or self.scope == 'related' and count < 2
            or self.scope == 'experiment' and count
        ):
            raise ValueError('Select one candidate, a distinct related group, or the experiment without IDs')
        return self


class AIResult(StrictModel):
    version: int = Field(ge=1)
    outcome: Literal["continue", "conclude", "blocked", "engineering"]
    analysis: str = Field(min_length=1, max_length=12000)
    analysis_basis: Literal['reasoning', 'observed_evidence'] | None = None
    retention: RetentionSelection | None = Field(None, description=(
        "Preserve evidence independently of screening. Cite the current experiment summary. "
        "Use experiment for whole rankings or a study where no candidate qualified."))
    screening: list[CandidateScreening] = Field(default_factory=list, max_length=25,
        description="For explicit candidate decisions, include the experiment summary in evidence_refs. Never infer rejection from rank alone.")
    candidates: list[AdaptiveCandidateProposal] = Field(default_factory=list, max_length=5)
    evidence_refs: list[str] = Field(default_factory=list, max_length=30)
    error_code: Literal["codex_unavailable", "codex_auth_required"] | None = None

    @model_validator(mode="after")
    def result_shape(self):
        if self.retention and (self.outcome not in ('continue', 'conclude') or not self.evidence_refs):
            raise ValueError('Retention requires a cited analysis')
        if self.screening and (self.outcome not in ("continue", "conclude") or not self.evidence_refs):
            raise ValueError("Screening requires cited research analysis")
        if (self.outcome == "continue") != bool(self.candidates):
            raise ValueError("only continue requires candidates")
        if (self.outcome == "blocked") != (self.error_code is not None):
            raise ValueError("only blocked requires error_code")
        if self.outcome == 'engineering' and not self.evidence_refs:
            raise ValueError('engineering requests require evidence_refs')
        return self


class TopicOut(StrictModel):
    research_kind: ResearchKind
    baseline_strategy_id: UUID | None
    baseline_snapshot: dict[str, Any] | None
    project_id: str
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
    auto_verification_status: str | None = None
    topic_id: str
    revision: int
    spec: PlanSpec
    snapshot: dict[str, Any]
    approved_at: datetime | None
    created_at: datetime


class PlanSavedOut(StrictModel):
    plan_id: str
    revision: int
    status: str


class PreflightCheckOut(StrictModel):
    code: str
    status: Literal['ready', 'warn', 'blocked']
    message: str
    details: dict[str, Any]


class ResearchPreflightOut(StrictModel):
    market: Literal['US', 'CN'] | None = None
    status: Literal['ready', 'warn', 'blocked']
    checked_at: datetime
    checks: list[PreflightCheckOut]
    latest_observed_date: date | None
    latest_research_ready_date: date | None
    scope_fingerprint: str


class CumulativeResearchBudgetOut(StrictModel):
    allocated: int
    completed: int
    failed: int
    cancelled: int
    plan_count: int


class PlanValidationOut(StrictModel):
    batch_search: dict[str, Any] | None = None
    verification_reserved: int = 0
    valid: bool
    initial_trial_count: int
    discovery_budget: int
    holdout_reserved: int
    preflight: ResearchPreflightOut | None = None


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
    intake: dict[str, str] | None = None
    studies: list[StudySummaryOut] = Field(default_factory=list)
    cumulative_budget: CumulativeResearchBudgetOut


class ResearchBudgetOut(StrictModel):
    unit: Literal['backtests', 'prefix_calls'] = 'backtests'
    limit: int
    allocated: int
    completed: int
    failed: int
    cancelled: int
    holdout_reserved: int
    verification_reserved: int = 0
    remaining: int
    deadline: datetime | None
    expired: bool
    approved: bool


class CandidateAdoptionInput(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)


class CandidateAdoptionOut(StrictModel):
    candidate_id: UUID
    status: Literal['not_verified','queued','running','failed','verified','adopted','adopted_pending_integration']
    verification_run_id: str | None
    strategy_id: UUID | None
    outcome_id: str | None
    error: str | None


class ResearchOutcomeOut(StrictModel):
    id: str
    topic_id: str
    candidate_id: str
    runtime_artifact_id: str | None
    strategy_id: str | None
    status: Literal['pending_integration','integrated']
    rules: dict[str, Any]
    review: dict[str, Any]
    evidence_refs: list[str]
    decision: str | None
    created_at: datetime
    decided_at: datetime | None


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


ResearchAction = Literal["copy_planning", "review_plan", "view_experiment", "copy_analysis", "view_evidence", "resolve_blocker", "review_engineering", "request_revision", "resume_ai", "reconcile_ai", "view_progress", "review_candidates", "view_outcomes", "view_conclusion"]


class GuideEngineeringOut(StrictModel):
    id: str
    status: str
    revision: int
    error_message: str | None


class GuideCandidateOut(StrictModel):
    id: str
    experiment_id: str
    status: Literal['not_verified', 'queued', 'running', 'failed', 'verified', 'adopted', 'adopted_pending_integration']


class GuideOutcomesOut(StrictModel):
    total: int
    pending_integration: int
    integrated: int


class ResearchGuideOut(StrictModel):
    stage: Literal['planning', 'approval', 'execution', 'conclusion', 'adoption']
    notice: Literal['needs_input', 'cancelled', 'concluded', 'pending_integration', 'adopted', 'verifying', 'ready_to_adopt', 'verification_failed', 'review_candidates', 'awaiting_approval', 'executing', 'uncertain', 'failed', 'analyzing', 'engineering_required', 'revision', 'paused', 'needs_configuration', 'ai_working', 'service_offline']
    primary_action: ResearchAction
    primary_target: Literal['discussion', 'plan', 'engineering', 'progress', 'conclusion']
    engineering: GuideEngineeringOut | None
    candidates: list[GuideCandidateOut]
    candidate_count: int
    outcomes: GuideOutcomesOut


CreationOrigin = Literal['platform', 'codex', 'direct']


class WorkspaceSummaryOut(StrictModel):
    creation_origin: CreationOrigin
    guide: ResearchGuideOut
    next_action: ResearchAction
    phase: Literal['planning','approval','experiment','analysis','completed','cancelled','blocked','engineering','revision']
    source: dict[str, Any]
    plan_revision: int | None
    step_id: str | None
    experiment_id: str | None
    current_round: int
    task: dict[str, Any] | None
    block_reason: str | None
    budget: ResearchBudgetOut
    cumulative_budget: CumulativeResearchBudgetOut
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
    kind: Literal['experiment','backtest','strategy','study']
    id: str
    available: bool
    name: str
    status: str
    start_date: date | None
    end_date: date | None
    sample_size: int | None
    metrics: dict[str, float | None]


class WorkspaceTopicIdentity(StrictModel):
    id: str
    title: str
    question: str
    hypothesis: str | None
    status: str
    project_id: str
    current_project_id: str | None
    codex_promoted: bool
    research_kind: ResearchKind
    baseline_strategy_id: UUID | None
    current_plan_id: str | None
    source: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    closed_at: datetime | None


class WorkspacePlanIdentity(StrictModel):
    id: str
    revision: int
    approved_at: datetime | None


class SelectionCheckOut(StrictModel):
    metric: Literal['excess_return', 'max_drawdown']
    cost_scenario: Literal['base', 'stress']
    operator: Literal['gt', 'lte']
    reference: float | None
    value: float | None
    passed: bool
    reason: str | None
    trial_id: UUID | None
    run_id: UUID | None


class CandidateSelectionOut(StrictModel):
    candidate_id: UUID
    params_hash: str
    status: Literal['qualified', 'not_qualified', 'insufficient_evidence']
    archive_reason: str | None = None
    checks: list[SelectionCheckOut]
    stress_excess_return: float | None


class SelectionDecisionOut(StrictModel):
    status: Literal['qualified', 'not_qualified', 'insufficient_evidence']
    policy: OosCostRobustnessSelection
    policy_hash: str
    experiment_id: UUID
    baseline_candidate_id: UUID
    baseline_strategy_id: UUID
    baseline_params_hash: str
    baseline_trial_id: UUID | None
    baseline_run_id: UUID | None
    selected_candidate_id: UUID | None
    selected_params_hash: str | None
    candidates: list[CandidateSelectionOut]
    selected_at: datetime


class WorkspaceStepOut(StrictModel):
    screen_processed: int | None = None
    screen_device: str | None = None
    screen_selected: int | None = None
    id: str
    plan_id: str
    sequence: int
    step_type: str
    executor_type: str
    status: str
    experiment_id: UUID | None
    error_code: str | None
    error_detail: str | None
    started_at: datetime | None
    completed_at: datetime | None
    selection: SelectionDecisionOut | None
    selection_unavailable_reason: str | None


class WorkspaceDetailOut(StrictModel):
    topic: WorkspaceTopicIdentity
    source: dict[str, Any]
    summary: WorkspaceSummaryOut
    cumulative_budget: CumulativeResearchBudgetOut
    intake: dict[str, str] | None
    plan: WorkspacePlanIdentity | None
    steps: list[WorkspaceStepOut]


class WorkspacePanelOut(StrictModel):
    panel: Literal['overview', 'evidence', 'activity', 'conclusion']
    offset: int
    limit: int
    total: int
    topic: TopicOut | None
    steps: list[WorkspaceStepOut]
    studies: list[StudySummaryOut]
    experiments: list[dict[str, Any]]
    evidence: list[WorkspaceEvidenceOut]
    events: list[WorkspaceEventOut]
    activity: list[dict[str, Any]]
    ai_tasks: list[dict[str, Any]]
    latest_analysis: AnalysisPageOut | None
    conclusion: dict[str, Any] | None
    conclusion_unavailable_reason: str | None
    text_offset: int
    text_total: int
    next_text_offset: int | None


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
