# src/api/strategies.py
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Dict, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.core.db import get_db
from src.codex.security import require_browser
from src.services import strategy_history as journal
from src.schemas.strategy_history import (AdmitInput, HistoryOut, MergeInput, PreviewInput, PreviewOut,
    RefInput, ReleaseInput, ReplayOut, RevertInput, RunInput, StrategyVersionCreate, UpgradeInput)
from src.schemas.dashboard import DashboardStrategyEvidence
from src.schemas.strategy_families import StrategyOut, StrategyFamilyPage, StrategyUsageOut
from src.services.strategy_family_service import list_strategy_families, strategy_output, strategy_usage
from src.services.strategy_evidence_service import strategy_evidence
from src.models.tables import (
    PortfolioSnapshot,
    ExperimentCandidate,
    ResearchTopic,
    ResearchTaskDraft,
    ResearchPlan,
    SignalScanPlan,
    SignalScanStrategyRun,
    Signal,
    Strategy,
    StrategyAllocation,
    StrategyRun,
    SupportResistanceMaterializationEvent,
    SupportResistanceRunEvent,
    SupportResistanceRunMaterialization,
    Transaction,
)
from src.services.alpaca_services import AlpacaClientError
from src.services.strategy_delete_service import (
    StrategyDeleteCloseError,
    build_strategy_delete_manual_reconcile_message,
    build_strategy_delete_position_close_message,
    inspect_strategy_delete_broker_positions,
    close_strategy_delete_broker_positions,
)
from src.services.strategy_registry import build_runtime_payload, build_strategy_catalog, extract_description, normalize_strategy_params, strategy_execution_issue, require_strategy_algorithm
from src.services.strategy_service import (
    StrategyCreateConflictError,
    StrategyNameConflictError,
    create_independent_strategy,
    create_strategy_version,
    load_feature_support,
    validate_strategy_params,
)
from src.services.strategy_types import StrategyType
from src.research.service import ResearchError


class StrategyCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128, description="策略名称")
    description: Optional[str] = Field(default=None, max_length=500, description="策略说明")
    strategy_type: StrategyType = Field(..., description="策略类型")
    params: Dict[str, Any] = Field(..., description="策略参数 (JSON 对象)")
    status: Literal["draft", "active", "archived"] = "draft"
    project_id: UUID | None = None


def require_project_creation_browser(payload: StrategyCreate, request: Request):
    if payload.project_id:
        from src.codex.security import require_browser
        require_browser(request)


class StrategyRename(BaseModel):
    name: str = Field(..., min_length=1, max_length=128, description="新的策略名称")


class StrategyCloneCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=128, description="独立副本名称")
    description: Optional[str] = Field(default=None, max_length=500, description="策略说明")
    params: Dict[str, Any] = Field(..., description="基于来源策略修改后的参数")


class StrategyStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["draft", "active", "archived"]


class ResearchPreset(BaseModel):
    key: str
    grade: Literal["A", "B", "C", "D"]
    label_zh: str
    label_en: str
    scale: dict[str, float]
    values: dict[str, float | int | str | bool]


class StrategyCatalogItem(BaseModel):
    strategy_type: StrategyType
    label: str
    description: str
    defaults: Dict[str, Any]
    parameter_schema: Dict[str, Any]
    required_features: list[str]
    algorithm_revision: int | None
    history_length: int = 0
    research_presets: list[ResearchPreset] = Field(default_factory=list)


class TrendIndicatorSupportOut(BaseModel):
    ema_windows: list[int]
    sma_windows: list[int]


class StrategyFeatureSupportOut(BaseModel):
    trend: TrendIndicatorSupportOut


class StrategyRuntimeOut(BaseModel):
    strategy_id: str
    strategy_key: str
    display_name: str
    name: str
    version: int
    status: str
    strategy_type: StrategyType
    params: Dict[str, Any]


class StrategyValidationOut(BaseModel):
    valid: bool = True
    strategy_type: StrategyType
    normalized_params: Dict[str, Any]


class StrategyParameterOverride(BaseModel):
    path: str = Field(min_length=1, max_length=120)
    value: Any


class StrategyProposal(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=500)
    strategy_type: StrategyType
    overrides: list[StrategyParameterOverride] = Field(default_factory=list, max_length=30)
    symbols: list[str] = Field(min_length=1, max_length=500)


class StrategyProposalValidationOut(BaseModel):
    valid: bool = True
    strategy: StrategyCreate




class StrategyDeleteOut(BaseModel):
    strategy_id: UUID
    strategy_name: str
    deleted_backtest_runs: int
    deleted_paper_runs: int
    deleted_live_runs: int
    deleted_backtest_snapshots: int
    deleted_signals: int
    deleted_transactions: int
    deleted_allocations: int
    deleted_support_resistance_run_events: int
    deleted_support_resistance_run_links: int
    retained_support_resistance_materializations: int
    retained_support_resistance_materialization_events: int


router = APIRouter(prefix="/api/strategies", tags=["strategies"])


def _to_strategy_out(obj: Strategy) -> StrategyOut:
    return strategy_output(obj)


def _build_feature_support_payload(db: Session) -> StrategyFeatureSupportOut:
    support = load_feature_support(db)["trend"]
    return StrategyFeatureSupportOut(
        trend=TrendIndicatorSupportOut(
            ema_windows=support["ema_windows"],
            sma_windows=support["sma_windows"],
        )
    )


def _build_delete_summary(db: Session, strategy_id: UUID) -> dict[str, int]:
    run_counts = {
        str(mode): int(count)
        for mode, count in db.execute(
            select(StrategyRun.mode, func.count())
            .where(StrategyRun.strategy_id == strategy_id)
            .group_by(StrategyRun.mode)
        ).all()
    }

    deleted_backtest_snapshots = int(
        db.execute(
            select(func.count())
            .select_from(PortfolioSnapshot)
            .join(StrategyRun, StrategyRun.id == PortfolioSnapshot.run_id)
            .where(StrategyRun.strategy_id == strategy_id)
            .where(StrategyRun.mode == "backtest")
        ).scalar_one()
    )

    deleted_signals = int(
        db.execute(
            select(func.count())
            .select_from(Signal)
            .where(Signal.strategy_id == strategy_id)
        ).scalar_one()
    )
    deleted_transactions = int(
        db.execute(
            select(func.count())
            .select_from(Transaction)
            .where(Transaction.strategy_id == strategy_id)
        ).scalar_one()
    )
    deleted_allocations = int(
        db.execute(
            select(func.count())
            .select_from(StrategyAllocation)
            .where(StrategyAllocation.strategy_id == strategy_id)
        ).scalar_one()
    )
    deleted_support_resistance_run_events = int(
        db.execute(
            select(func.count())
            .select_from(SupportResistanceRunEvent)
            .join(StrategyRun, StrategyRun.id == SupportResistanceRunEvent.run_id)
            .where(StrategyRun.strategy_id == strategy_id)
        ).scalar_one()
    )
    deleted_support_resistance_run_links = int(
        db.execute(
            select(func.count())
            .select_from(SupportResistanceRunMaterialization)
            .join(StrategyRun, StrategyRun.id == SupportResistanceRunMaterialization.run_id)
            .where(StrategyRun.strategy_id == strategy_id)
        ).scalar_one()
    )
    retained_support_resistance_materializations = int(
        db.execute(
            select(func.count(func.distinct(SupportResistanceRunMaterialization.materialization_id)))
            .select_from(SupportResistanceRunMaterialization)
            .join(StrategyRun, StrategyRun.id == SupportResistanceRunMaterialization.run_id)
            .where(StrategyRun.strategy_id == strategy_id)
        ).scalar_one()
    )
    retained_support_resistance_materialization_events = int(
        db.execute(
            select(func.count(func.distinct(SupportResistanceMaterializationEvent.id)))
            .select_from(SupportResistanceMaterializationEvent)
            .join(
                SupportResistanceRunMaterialization,
                SupportResistanceRunMaterialization.materialization_id
                == SupportResistanceMaterializationEvent.materialization_id,
            )
            .join(StrategyRun, StrategyRun.id == SupportResistanceRunMaterialization.run_id)
            .where(StrategyRun.strategy_id == strategy_id)
        ).scalar_one()
    )

    return {
        "deleted_backtest_runs": int(run_counts.get("backtest", 0)),
        "deleted_paper_runs": int(run_counts.get("paper", 0)),
        "deleted_live_runs": int(run_counts.get("live", 0)),
        "deleted_backtest_snapshots": deleted_backtest_snapshots,
        "deleted_signals": deleted_signals,
        "deleted_transactions": deleted_transactions,
        "deleted_allocations": deleted_allocations,
        "deleted_support_resistance_run_events": deleted_support_resistance_run_events,
        "deleted_support_resistance_run_links": deleted_support_resistance_run_links,
        "retained_support_resistance_materializations": retained_support_resistance_materializations,
        "retained_support_resistance_materialization_events": (
            retained_support_resistance_materialization_events
        ),
    }


class StrategyEvidencePage(BaseModel):
    items: list[DashboardStrategyEvidence]


@router.get('/families', response_model=StrategyFamilyPage,
    description='Filters must match one version in a family. Counts include every version of matching families. '
                'Category counts describe current versions across the whole library.')
def strategy_families(q: str = Query('', max_length=128), strategy_type: StrategyType | None = None,
        status: Literal['all', 'draft', 'active', 'archived'] = 'all',
        origin: Literal['all', 'research', 'adopted', 'unknown'] = 'all',
        limit: int = Query(20, ge=1, le=50), offset: int = Query(0, ge=0), db: Session = Depends(get_db)):
    return list_strategy_families(db, q=q, strategy_type=strategy_type, status=status, origin=origin, limit=limit, offset=offset)


@router.get("/evidence", response_model=StrategyEvidencePage)
def get_strategy_evidence(strategy_id: list[UUID] = Query(..., min_length=1, max_length=50), db: Session = Depends(get_db)):
    strategies = list(db.scalars(select(Strategy).where(Strategy.id.in_(strategy_id)).order_by(Strategy.id)))
    errors = {}
    for strategy in strategies:
        try:
            if strategy_execution_issue(strategy) is None:
                normalize_strategy_params(strategy.strategy_type, strategy.params)
        except ValueError as exc:
            errors[strategy.id] = str(exc)
    return StrategyEvidencePage(items=strategy_evidence(db, strategies, errors))


@router.get("/catalog", response_model=list[StrategyCatalogItem])
def get_strategy_catalog():
    return [StrategyCatalogItem(**item) for item in build_strategy_catalog()]


@router.get("/feature-support", response_model=StrategyFeatureSupportOut)
def get_strategy_feature_support(db: Session = Depends(get_db)):
    return _build_feature_support_payload(db)


@router.post("/validate", response_model=StrategyValidationOut)
def validate_strategy(payload: StrategyCreate, db: Session = Depends(get_db)):
    try:
        normalized = validate_strategy_params(
            db,
            strategy_type=payload.strategy_type,
            params=payload.params,
            description=payload.description,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "invalid_strategy", "message": str(exc)}) from exc
    return StrategyValidationOut(
        strategy_type=payload.strategy_type,
        normalized_params=normalized,
    )


@router.post("/proposals/validate", response_model=StrategyProposalValidationOut)
def validate_strategy_proposal(payload: StrategyProposal, db: Session = Depends(get_db)):
    catalog_item = next(
        (item for item in build_strategy_catalog() if item["strategy_type"] == payload.strategy_type),
        None,
    )
    if catalog_item is None:
        raise HTTPException(status_code=422, detail={"code": "invalid_strategy", "message": "unsupported strategy type"})
    params = catalog_item["defaults"]
    override_paths = [item.path for item in payload.overrides]
    if len(override_paths) != len(set(override_paths)):
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_strategy", "message": "override paths must be unique"},
        )
    for override in sorted(payload.overrides, key=lambda item: item.path):
        if not override.path.startswith(("signal.", "risk.")):
            raise HTTPException(
                status_code=422,
                detail={"code": "invalid_strategy", "message": f"override path is not allowed: {override.path}"},
            )
        current: Any = params
        parts = override.path.split(".")
        for part in parts[:-1]:
            if not isinstance(current, dict) or part not in current:
                raise HTTPException(status_code=422, detail={"code": "invalid_strategy", "message": f"override path does not exist: {override.path}"})
            current = current[part]
        if not isinstance(current, dict) or parts[-1] not in current:
            raise HTTPException(status_code=422, detail={"code": "invalid_strategy", "message": f"override path does not exist: {override.path}"})
        current[parts[-1]] = override.value
    params["universe"]["symbols"] = sorted({symbol.strip().upper() for symbol in payload.symbols if symbol.strip()})
    params["universe"]["selection_mode"] = "manual"
    try:
        normalized = validate_strategy_params(
            db,
            strategy_type=payload.strategy_type,
            params=params,
            description=payload.description,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "invalid_strategy", "message": str(exc)}) from exc
    return StrategyProposalValidationOut(
        strategy=StrategyCreate(
            name=payload.name,
            description=payload.description,
            strategy_type=payload.strategy_type,
            params=normalized,
            status="draft",
        )
    )


@router.get("", response_model=list[StrategyOut])
def list_strategies(
    db: Session = Depends(get_db),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    current_only: bool = False,
    strategy_type: Optional[StrategyType] = Query(default=None),
    name: Optional[str] = Query(default=None, description="按策略名模糊搜索"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    stmt = select(Strategy).order_by(Strategy.created_at.desc(), Strategy.version.desc())

    if current_only:
        stmt = stmt.where(Strategy.is_current.is_(True))
    if status_filter:
        stmt = stmt.where(Strategy.status == status_filter)
    if strategy_type:
        stmt = stmt.where(Strategy.strategy_type == strategy_type)
    if name:
        stmt = stmt.where(Strategy.name.ilike(f"%{name.strip()}%"))

    rows = db.execute(stmt.offset(offset).limit(limit)).scalars().all()
    return [_to_strategy_out(row) for row in rows]


@router.post("", response_model=StrategyOut, status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_project_creation_browser)])
def create_strategy(
    payload: StrategyCreate,
    db: Session = Depends(get_db),
    idem_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    try:
        if payload.project_id:
            from src.research import projects
            projects.human_only(); projects.scope_lock(db)
            projects.require_active(db, str(payload.project_id), public=True)
        obj = create_strategy_version(
            db,
            name=payload.name,
            strategy_type=payload.strategy_type,
            params=payload.params,
            description=payload.description,
            status=payload.status,
            idempotency_key=idem_key,
            commit=False,
        )
        if payload.project_id:
            from src.research.project_assets import ensure_link
            ensure_link(db, str(payload.project_id), obj.id)
        db.commit()
    except ResearchError as exc:
        db.rollback()
        raise HTTPException(exc.status, detail=exc.payload()) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except StrategyCreateConflictError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="create strategy failed",
        ) from exc
    return _to_strategy_out(obj)


@router.post("/{strategy_id}/clone", response_model=StrategyOut, status_code=status.HTTP_201_CREATED)
def clone_strategy(
    strategy_id: UUID,
    payload: StrategyCloneCreate,
    db: Session = Depends(get_db),
    idem_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    source = db.get(Strategy, strategy_id)
    if source is None:
        raise HTTPException(status_code=404, detail="strategy not found")

    try:
        clone = create_independent_strategy(
            db,
            name=payload.name,
            strategy_type=source.strategy_type,
            params=payload.params,
            description=payload.description,
            idempotency_key=idem_key,
        )
    except StrategyNameConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "strategy_name_conflict",
                "message": str(exc),
            },
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except StrategyCreateConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "strategy_clone_conflict",
                "message": str(exc),
            },
        ) from exc
    return _to_strategy_out(clone)


@router.get("/{strategy_id}/runtime", response_model=StrategyRuntimeOut)
def get_strategy_runtime(strategy_id: UUID, db: Session = Depends(get_db)):
    obj = db.get(Strategy, strategy_id)
    if not obj:
        raise HTTPException(status_code=404, detail="strategy not found")
    try:
        return StrategyRuntimeOut(**build_runtime_payload(obj))
    except ValueError as exc:
        raise HTTPException(409, detail=str(exc)) from exc


@router.get("/{strategy_id}", response_model=StrategyOut)
def get_strategy(strategy_id: UUID, db: Session = Depends(get_db)):
    obj = db.get(Strategy, strategy_id)
    if not obj:
        raise HTTPException(status_code=404, detail="strategy not found")
    return _to_strategy_out(obj)


@router.patch("/{strategy_id}", response_model=StrategyOut)
def rename_strategy(
    strategy_id: UUID,
    payload: StrategyRename,
    db: Session = Depends(get_db),
):
    obj = db.get(Strategy, strategy_id)
    if not obj:
        raise HTTPException(status_code=404, detail="strategy not found")

    next_name = payload.name.strip()
    if not next_name:
        raise HTTPException(status_code=422, detail="strategy name cannot be empty")

    if next_name == obj.name:
        return _to_strategy_out(obj)

    conflicting = db.execute(
        select(Strategy)
        .where(Strategy.strategy_key != obj.strategy_key)
        .where(Strategy.name == next_name)
        .limit(1)
    ).scalars().first()
    if conflicting is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "target strategy name already exists; first rename version only allows "
                "renaming to a brand-new name to avoid merging strategy version families"
            ),
        )

    db.execute(Strategy.__table__.update().where(Strategy.strategy_key == obj.strategy_key).values(name=next_name))

    try:
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"rename strategy failed: {str(exc)}",
        ) from exc

    db.refresh(obj)
    return _to_strategy_out(obj)


@router.get("/{strategy_id}/versions", response_model=list[StrategyOut])
def strategy_versions(strategy_id: UUID, db: Session = Depends(get_db)):
    source = db.get(Strategy, strategy_id)
    if source is None:
        raise HTTPException(404, detail="strategy not found")
    return [_to_strategy_out(item) for item in db.scalars(select(Strategy)
        .where(Strategy.strategy_key == source.strategy_key).order_by(Strategy.version.desc()))]


@router.get('/{strategy_id}/usage', response_model=StrategyUsageOut,
    description='Lists every signal plan following the family. The limit applies independently to the visible '
                'items in each fixed-reference category. Unavailable references contribute only to counts.',
    responses={404: {'description': 'Strategy version not found'}})
def get_strategy_usage(strategy_id: UUID, limit: int = Query(20, ge=1, le=50), db: Session = Depends(get_db)):
    try:
        return strategy_usage(db, strategy_id, limit=limit)
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc


def _transition(db, identity, action, payload, key):
    try:
        result = journal.change(db, identity, action, payload, key)
        db.commit()
        return result
    except LookupError as exc:
        db.rollback()
        raise HTTPException(404, detail=str(exc)) from exc
    except (StrategyCreateConflictError, IntegrityError) as exc:
        db.rollback()
        raise HTTPException(409, detail="concurrent_change" if isinstance(exc, IntegrityError) else str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(422, detail=str(exc)) from exc
    except ResearchError as exc:
        db.rollback()
        raise HTTPException(exc.status, detail=exc.payload()) from exc


VersionKey = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)]
Browser = [Depends(require_browser)]


@router.get("/{strategy_id}/history", response_model=HistoryOut)
def version_history(strategy_id: UUID, db: Session = Depends(get_db)):
    try:
        return journal.Family(db, journal.get_version(db, strategy_id)).history()
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc


@router.post("/{strategy_id}/merge-preview", response_model=PreviewOut, dependencies=Browser)
def preview_merge(strategy_id: UUID, payload: PreviewInput, request: Request, db: Session = Depends(get_db)):
    try:
        target = journal.get_version(db, strategy_id)
        preview = journal.Family(db, target).preview(payload.branch)
        if payload.ai:
            from src.services.strategy_merge_advice import advise
            language = "Chinese" if "zh" in request.headers.get("accept-language", "") else "English"
            return advise(preview, target.strategy_type, language)
        return preview
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except StrategyCreateConflictError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc


@router.post("/{strategy_id}/versions", response_model=StrategyOut, dependencies=Browser, status_code=201)
def create_version(strategy_id: UUID, payload: StrategyVersionCreate, idempotency_key: VersionKey, db: Session = Depends(get_db)):
    return _transition(db, strategy_id, "commit", payload, idempotency_key)


@router.post("/{strategy_id}/refs", response_model=dict[str, bool], dependencies=Browser)
def create_reference(strategy_id: UUID, payload: RefInput, idempotency_key: VersionKey, db: Session = Depends(get_db)):
    return _transition(db, strategy_id, "refs", payload, idempotency_key)


@router.post("/{strategy_id}/upgrade", response_model=StrategyOut, dependencies=Browser)
def upgrade_version(strategy_id: UUID, payload: UpgradeInput, idempotency_key: VersionKey, db: Session = Depends(get_db)):
    return _transition(db, strategy_id, "upgrade", payload, idempotency_key)


@router.post("/{strategy_id}/revert", response_model=StrategyOut, dependencies=Browser)
def revert_version(strategy_id: UUID, payload: RevertInput, idempotency_key: VersionKey, db: Session = Depends(get_db)):
    return _transition(db, strategy_id, "revert", payload, idempotency_key)


@router.post("/{strategy_id}/merge", response_model=StrategyOut, dependencies=Browser)
def merge_version(strategy_id: UUID, payload: MergeInput, idempotency_key: VersionKey, db: Session = Depends(get_db)):
    return _transition(db, strategy_id, "merge", payload, idempotency_key)


@router.post("/{strategy_id}/admit", response_model=StrategyOut, dependencies=Browser)
def admit_version(strategy_id: UUID, payload: AdmitInput, idempotency_key: VersionKey, db: Session = Depends(get_db)):
    return _transition(db, strategy_id, "admit", payload, idempotency_key)


@router.post("/{strategy_id}/verify", response_model=ReplayOut, dependencies=Browser)
def verify_version(strategy_id: UUID, payload: RunInput, idempotency_key: VersionKey, db: Session = Depends(get_db)):
    return _transition(db, strategy_id, "verify", payload, idempotency_key)


@router.post("/{strategy_id}/replay", response_model=ReplayOut, dependencies=Browser)
def replay_version(strategy_id: UUID, payload: RunInput, idempotency_key: VersionKey, db: Session = Depends(get_db)):
    return _transition(db, strategy_id, "replay", payload, idempotency_key)


@router.post("/{strategy_id}/set-current", response_model=StrategyOut, dependencies=Browser)
def select_current_version(strategy_id: UUID, payload: ReleaseInput, idempotency_key: VersionKey, db: Session = Depends(get_db)):
    return _transition(db, strategy_id, "publish", payload, idempotency_key)


@router.patch("/{strategy_id}/status", response_model=StrategyOut)
def update_strategy_status(strategy_id: UUID, payload: StrategyStatusUpdate, db: Session = Depends(get_db)):
    strategy = db.get(Strategy, strategy_id)
    if strategy is None:
        raise HTTPException(404, detail="strategy not found")
    if payload.status == 'active':
        try:
            require_strategy_algorithm(strategy)
        except ValueError as exc:
            raise HTTPException(409, detail=str(exc)) from exc
    strategy.status = payload.status
    db.commit()
    return _to_strategy_out(strategy)


def _has_version_references(db, strategy):
    from src.models.tables import StrategyVersionEvent
    if db.scalar(select(StrategyVersionEvent.id).where(
            (StrategyVersionEvent.strategy_id == strategy.id) |
            (StrategyVersionEvent.second_parent_id == strategy.id)).limit(1)):
        return True
    from src.research.project_asset_models import ProjectStrategyLink
    if db.scalar(select(ProjectStrategyLink.strategy_id).where(ProjectStrategyLink.strategy_id == strategy.id).limit(1)):
        return True
    for model, column in ((Strategy, Strategy.parent_strategy_id), (StrategyRun, StrategyRun.strategy_id),
            (ResearchTopic, ResearchTopic.baseline_strategy_id),
            (StrategyAllocation, StrategyAllocation.strategy_id), (Signal, Signal.strategy_id),
            (Transaction, Transaction.strategy_id), (ExperimentCandidate, ExperimentCandidate.promoted_strategy_id),
            (SignalScanStrategyRun, SignalScanStrategyRun.strategy_id)):
        if db.scalar(select(model.id).where(column == strategy.id).limit(1)):
            return True
    identity = str(strategy.id)
    if db.scalar(select(ResearchTopic.id).where(ResearchTopic.source['id'].as_string() == identity).limit(1)):
        return True
    from src.research.task_drafts import references_strategy
    if references_strategy(db, identity):
        return True
    for context in db.scalars(select(ResearchTopic.creation_context)):
        if any(item.get('strategy_snapshot', {}).get('id') == identity for item in context.get('subjects', [])):
            return True
    for spec in db.scalars(select(ResearchPlan.spec)):
        if any(str(item.get('strategy_id')) == identity for item in [*spec.get('members', []), *spec.get('definitions', [])]):
            return True
    if db.scalar(select(ResearchPlan.id).where(ResearchPlan.snapshot['strategy']['id'].as_string() == identity).limit(1)):
        return True
    for plan in db.scalars(select(SignalScanPlan)):
        if plan.version_policy == 'current':
            if strategy.is_current and any(item.get('strategy_key') == strategy.strategy_key for item in plan.strategies):
                return True
        elif any(item.get('strategy_id') == identity for item in plan.strategies):
            return True
    return False


@router.delete("/{strategy_id}", response_model=StrategyDeleteOut)
def delete_strategy(
    strategy_id: UUID,
    close_positions: bool = Query(
        default=False,
        description="If true, first flatten any matching Alpaca positions before deleting the strategy",
    ),
    db: Session = Depends(get_db),
):
    obj = db.get(Strategy, strategy_id)
    if not obj:
        raise HTTPException(status_code=404, detail="strategy not found")

    if _has_version_references(db, obj):
        raise HTTPException(409, detail="strategy_version_referenced: Archive versions with research, runs, descendants or execution references")
    if obj.is_current and db.scalar(select(Strategy.id).where(Strategy.strategy_key == obj.strategy_key, Strategy.id != obj.id).limit(1)):
        raise HTTPException(409, detail="strategy_current_version: Select another current version before deleting")

    try:
        broker_positions = inspect_strategy_delete_broker_positions(db, strategy_id)
    except AlpacaClientError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"could not verify Alpaca positions before deleting strategy: {exc}",
        ) from exc

    unsafe_positions = [item for item in broker_positions if not item.can_close]
    if unsafe_positions:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=build_strategy_delete_manual_reconcile_message(
                strategy_name=obj.name,
                broker_positions=unsafe_positions,
            ),
        )

    if broker_positions and not close_positions:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=build_strategy_delete_position_close_message(
                strategy_name=obj.name,
                broker_positions=broker_positions,
            ),
        )

    if broker_positions:
        try:
            close_strategy_delete_broker_positions(
                db,
                strategy_id,
                broker_positions=broker_positions,
            )
        except AlpacaClientError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"failed to close Alpaca positions before deleting strategy: {exc}",
            ) from exc
        except StrategyDeleteCloseError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc

    delete_summary = _build_delete_summary(db, strategy_id)
    strategy_name = obj.name

    try:
        db.delete(obj)
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"delete strategy failed: {str(exc)}",
        ) from exc

    return StrategyDeleteOut(
        strategy_id=strategy_id,
        strategy_name=strategy_name,
        **delete_summary,
    )
