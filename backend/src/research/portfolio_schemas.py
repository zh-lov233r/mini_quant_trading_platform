"""Validated research-only portfolio contracts."""
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.research.comparison_schemas import ComparisonMember
from src.services.portfolio_accounting import Costs
from src.services.portfolio_engine import Policy, equal_weights


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class PortfolioMember(ComparisonMember):
    weight: float | None = Field(default=None, gt=0, le=1)
    parameter_options: list[dict[str, float | int | str | bool]] = Field(default_factory=list, max_length=4)
    priority: int = Field(default=0, ge=0, le=100000)


class PortfolioPlan(Strict):
    name: str = Field(min_length=1, max_length=128)
    start: date
    end: date
    members: list[PortfolioMember] = Field(min_length=2, max_length=32)
    universe: Literal["symbols", "annual_liquid"] = "symbols"
    symbols: list[str] = Field(default_factory=list, max_length=1024)
    top: int = Field(default=512, ge=1, le=1024)
    capital: float = Field(default=100000., gt=0, le=1e12)
    search: bool = False
    distribution: Literal["class", "member", "custom"] = "class"
    cash_fraction: float = Field(default=0., ge=0., lt=1.)
    pool: Literal["shared", "independent"] = "shared"
    execution: Literal["separate", "net"] = "separate"
    allocation: Literal["target", "proportional", "priority"] = "target"
    year: Literal["remove", "retain", "reset"] = "remove"
    weighting: Literal["drift", "equal", "inverse", "market", "combined", "risk_budget"] = "drift"
    cadence: Literal["monthly", "quarterly"] = "monthly"
    adjustment: Literal["natural", "active"] = "natural"
    concentration: Literal["monitor", "block", "trim"] = "monitor"
    limit: float = Field(default=.10, gt=0, le=1)
    exposure: float = Field(default=1., gt=0, le=1)
    names: int = Field(default=0, ge=0, le=1024)
    brake: Literal["none", "pause", "reduce"] = "none"
    threshold: float = Field(default=.12, gt=0, lt=1)
    commission_bps: float = Field(default=1., ge=0, lt=10000)
    minimum: float = Field(default=1., ge=0)
    slippage_bps: float = Field(default=2., ge=0, lt=10000)
    fee_policy: Literal["capped","full","reserve"] = "capped"
    persist: Literal["summary","full"] = "summary"

    @model_validator(mode="after")
    def coherence(self):
        if self.search and (len(self.members) > 11 or self.persist != "summary"):
            raise ValueError("member search supports up to 11 members and summary persistence")
        if any(m.parameter_options for m in self.members):
            if not self.search:
                raise ValueError("parameter options require optimization")
            for m in self.members:
                if m.parameter_options and m.strategy_type=="support_resistance":
                    raise ValueError("SR parameters are frozen")
                if any(not option or len(option)>30 for option in m.parameter_options):
                    raise ValueError("provide one to thirty overrides in each parameter option")
        keys = {m.key for m in self.members}
        if len(keys) != len(self.members):
            raise ValueError("duplicate member key")
        if self.start.year < 3 or self.start >= self.end:
            raise ValueError("invalid date window")
        if self.universe == "symbols":
            self.symbols = sorted({s.strip().upper() for s in self.symbols})
            if not self.symbols or any(not s or len(s)>32 for s in self.symbols):
                raise ValueError("provide valid symbols")
        elif self.symbols:
            raise ValueError("annual pool selects its own members")
        if self.pool == "independent" and (self.execution != "separate" or self.allocation != "target"):
            raise ValueError("crossing and shared cash allocation require a shared pool")
        if self.distribution == "custom":
            if any(m.weight is None for m in self.members) or abs(sum(m.weight for m in self.members)-1) > 1e-9:
                raise ValueError("custom relative weights must total one")
        elif any(m.weight is not None for m in self.members):
            raise ValueError("explicit member weights require custom distribution")
        self.members.sort(key=lambda m:m.key)
        return self

    def policy(self):
        relative = (tuple(m.weight for m in self.members) if self.distribution == "custom" else
                    equal_weights([m.strategy_type for m in self.members], self.distribution=="class"))
        return Policy(weights=tuple(w*(1-self.cash_fraction) for w in relative),
            costs=Costs(self.commission_bps,self.minimum,self.slippage_bps,self.fee_policy),
            **self.model_dump(include={"capital","pool","execution","allocation","year","weighting","cadence",
                "adjustment","concentration","limit","exposure","names","brake","threshold"}))


class PortfolioSubmit(Strict):
    plan: PortfolioPlan
    review: str = Field(pattern=r"^[0-9a-f]{64}$")


class PortfolioReview(Strict):
    review: str
    members: list[dict[str, Any]]
    periods: list[dict[str, Any]]
    alternatives: list[dict[str, Any]] = Field(default_factory=list)
    excluded_figis: list[str]
    estimated_rows: int
    estimated_replays: int | None = None
    binary: str
    engine: str


class PortfolioRunOut(Strict):
    id: str
    name: str
    status: Literal["queued","running","completed","failed","cancelled"]
    progress: int
    source_id: str | None
    created_at: datetime
    updated_at: datetime
    error_code: str | None
    error_detail: str | None
    persist: Literal["summary","full"]
    fee_policy: Literal["capped","full","reserve"]
    commission_bps: float
    minimum: float
    slippage_bps: float


class PortfolioDetail(PortfolioRunOut):
    spec: PortfolioPlan
    snapshot: dict[str, Any]
    inputs: str | None
    summary: dict[str, Any] | None


class PortfolioRows(Strict):
    total: int
    items: list[dict[str, Any]]
    offset: int
    limit: int
