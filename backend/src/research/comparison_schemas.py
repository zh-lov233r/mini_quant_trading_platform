"""A fixed, approved comparison of strategies under common execution conditions."""
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.schemas.research import DateWindow, CostScenario, PointInTimeUniversePolicy, ExperimentStopPolicy


class ComparisonMember(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    key: str = Field(pattern=r'^[a-zA-Z0-9_-]{1,40}$')
    name: str = Field(min_length=1, max_length=128)
    strategy_type: str = Field(min_length=1, max_length=64)
    strategy_id: UUID | None = None
    strategy_overrides: dict[str, Any] = Field(default_factory=dict, max_length=30)


class ComparisonPlan(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    kind: Literal['strategy_comparison'] = 'strategy_comparison'
    name: str = Field(min_length=1, max_length=128)
    hypothesis: str = Field(min_length=1, max_length=2000)
    members: list[ComparisonMember] = Field(min_length=2, max_length=8)
    reference_key: str
    basket_id: UUID | None = None
    universe_policy: PointInTimeUniversePolicy | None = None
    in_sample: DateWindow
    out_of_sample: DateWindow
    cost_scenarios: list[CostScenario] = Field(min_length=2, max_length=5)
    initial_cash: float = Field(default=100000, gt=0)
    benchmark_symbol: str | None = None
    max_backtests: int = Field(ge=1, le=100)
    stop_policy: ExperimentStopPolicy = Field(default_factory=lambda: ExperimentStopPolicy(maxDurationSeconds=3600))
    sealed_holdout: None = None

    @model_validator(mode='after')
    def common_conditions(self):
        keys = [member.key for member in self.members]
        if len(set(keys)) != len(keys) or self.reference_key not in keys:
            raise ValueError('Comparison requires unique member keys and an explicit reference member')
        if (self.basket_id is None) == (self.universe_policy is None):
            raise ValueError('exactly one of basket_id or universe_policy is required')
        if self.in_sample.end_date >= self.out_of_sample.start_date:
            raise ValueError('out_of_sample must follow in_sample')
        names = [scenario.name for scenario in self.cost_scenarios]
        if len(set(names)) != len(names) or 'base' not in names:
            raise ValueError('cost_scenarios require unique names including base')
        if len(self.members) * 2 * len(self.cost_scenarios) > self.max_backtests:
            raise ValueError('Budget must cover every member, sample window and cost scenario')
        return self
