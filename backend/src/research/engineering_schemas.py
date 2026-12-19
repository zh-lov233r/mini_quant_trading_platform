from datetime import datetime
from typing import Any, Literal
from pydantic import Field, model_validator
from src.research.schemas import StrictModel

ALLOWED_ENGINEERING_PATHS = ("backend/native/src", "backend/tests/test_engineering_candidate.py")


class EngineeringSpec(StrictModel):
    name: str = Field(min_length=1, max_length=128)
    strategy_type: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    rules: str = Field(min_length=20, max_length=20000)
    acceptance_criteria: list[str] = Field(min_length=1, max_length=20)
    base_commit: str = Field(pattern=r"^[0-9a-f]{40}$")
    allowed_paths: list[str] = Field(default_factory=lambda: list(ALLOWED_ENGINEERING_PATHS), min_length=1, max_length=20)
    parameter_contract: dict[str, Any]
    required_features: list[str] = Field(min_length=1, max_length=64)
    history_length: int = Field(default=0, ge=0, le=252)
    research_plan: dict[str, Any]
    model: str = Field(min_length=1, max_length=128)
    effort: str = Field(min_length=1, max_length=24)
    max_turns: int = Field(default=8, ge=1, le=30)
    max_builds: int = Field(default=5, ge=1, le=20)
    max_duration_seconds: int = Field(default=7200, ge=60, le=86400)
    turn_timeout_seconds: int | None = Field(default=None, ge=30, le=86400)

    @model_validator(mode="after")
    def same_algorithm(self):
        if self.research_plan.get("kind") == "signal_effectiveness":
            from src.research.signal_schemas import SignalStudyPlan
            plan = SignalStudyPlan.model_validate(self.research_plan, context={"engineering": True})
            pending = [item for item in plan.definitions if not item.strategy_id and not item.runtime_artifact_id]
            if not pending or any(item.strategy_type != self.strategy_type for item in pending):
                raise ValueError("Pending signal definitions must use the approved engineering algorithm")
        elif self.research_plan.get("strategy_type") != self.strategy_type:
            raise ValueError("research_plan.strategy_type must match the engineering algorithm")
        if self.research_plan.get("runtime_artifact_id"):
            raise ValueError("the runtime is frozen after engineering validation")
        for path in self.allowed_paths:
            if path not in ALLOWED_ENGINEERING_PATHS and not path.startswith("backend/native/src/"):
                raise ValueError("engineering paths must stay inside native implementation and the candidate regression test")
            if ".." in path.split("/") or path.startswith("/"):
                raise ValueError("engineering paths must be repository-relative")
        if self.parameter_contract.get("type") != "object" or not self.parameter_contract.get("properties"):
            raise ValueError("parameter_contract requires an explicit object JSON schema")
        return self


class EngineeringRunOut(StrictModel):
    id: str
    topic_id: str
    revision: int
    status: str
    spec: dict[str, Any]
    approved_at: datetime | None
    base_commit: str | None
    source_commit: str | None
    turn_count: int
    build_count: int
    result: dict[str, Any]
    error_code: str | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime


class EngineeringControl(StrictModel):
    action: Literal["cancel", "retry"]


class ArtifactTrialRetryOut(StrictModel):
    trial_id: str
    status: Literal["queued"]
    next_attempt: int


class RuntimeArtifactOut(StrictModel):
    id: str
    engineering_run_id: str
    topic_id: str
    status: str
    strategy_type: str
    algorithm_revision: int
    source_commit: str
    artifact_sha256: str
    manifest: dict[str, Any]
    created_at: datetime
    expires_at: datetime | None
