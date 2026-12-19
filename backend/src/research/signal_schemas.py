"""Approved daily signal research; algorithms and statistical choices are frozen together."""
from typing import Any, Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, model_validator
from src.schemas.research import DateWindow, PointInTimeUniversePolicy


class SignalModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class SignalDefinition(SignalModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,47}$")
    name: str = Field(min_length=1, max_length=128)
    strategy_id: UUID | None = None
    runtime_artifact_id: UUID | None = None
    strategy_type: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{0,63}$")
    params: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def identity(self, info: ValidationInfo):
        if self.strategy_id and self.runtime_artifact_id:
            raise ValueError("Choose a strategy version or a runtime artifact")
        if not self.strategy_id and not self.runtime_artifact_id:
            from src.services.strategy_types import StrategyType
            from typing import get_args
            if not self.strategy_type or (self.strategy_type not in get_args(StrategyType) and not (info.context or {}).get("engineering")):
                raise ValueError("A signal definition requires a registered native category, exact strategy version or approved runtime")
        return self


class SignalStatistics(SignalModel):
    method: Literal["calendar_moving_block"] = "calendar_moving_block"
    seed: int = Field(default=20260926, ge=0, le=2**32-1)
    replicates: Literal[10000] = 10000
    block_length: Literal[80] = 80
    alpha: Literal[0.05] = 0.05
    correction: Literal["holm"] = "holm"


class SignalBudget(SignalModel):
    max_prefix_calls: int = Field(default=2000, ge=1, le=20000)
    max_events: int = Field(default=100000, ge=1, le=1000000)
    max_duration_seconds: int = Field(default=7200, ge=60, le=86400)
    max_statistic_cells: int = Field(default=100000000, ge=10000, le=1000000000)


class SignalStudyPlan(SignalModel):
    kind: Literal["signal_effectiveness"] = "signal_effectiveness"
    name: str = Field(min_length=1, max_length=128)
    hypothesis: str = Field(min_length=1, max_length=2000)
    definitions: list[SignalDefinition] = Field(min_length=1, max_length=8)
    basket_id: UUID | None = None
    universe_policy: PointInTimeUniversePolicy | None = None
    window: DateWindow
    sealed_holdout: DateWindow | None = None
    benchmark_symbol: str = Field(min_length=1, max_length=32)
    directions: list[Literal["bullish", "bearish"]] = Field(default_factory=lambda: ["bullish"], min_length=1, max_length=2)
    horizons: tuple[Literal[1], Literal[5], Literal[10], Literal[20], Literal[40]] = (1, 5, 10, 20, 40)
    primary_horizon: Literal[20] = 20
    dedupe_sessions: Literal[40] = 40
    statistics: SignalStatistics = Field(default_factory=SignalStatistics)
    budget: SignalBudget = Field(default_factory=SignalBudget)

    @model_validator(mode="after")
    def boundaries(self):
        if (self.basket_id is None) == (self.universe_policy is None):
            raise ValueError("Choose exactly one basket or point-in-time universe")
        if len({item.key for item in self.definitions}) != len(self.definitions):
            raise ValueError("Signal definition keys must be unique")
        if len(set(self.directions)) != len(self.directions):
            raise ValueError("Directions must be unique")
        if self.sealed_holdout and self.sealed_holdout.start_date <= self.window.end_date:
            raise ValueError("The sealed holdout must follow the development window")
        self.benchmark_symbol = self.benchmark_symbol.strip().upper()
        if not self.benchmark_symbol:
            raise ValueError("A benchmark is required")
        return self
