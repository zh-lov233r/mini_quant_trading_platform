from __future__ import annotations

from typing import Any

from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.models.tables import Strategy
from src.services.strategy_registry import (
    build_strategy_catalog,
    require_strategy_algorithm,
    get_trend_engine_supported_windows,
    json_signature,
    normalize_strategy_params,
)


class StrategyCreateConflictError(RuntimeError):
    pass


class StrategyNameConflictError(StrategyCreateConflictError):
    pass


def load_feature_support(db: Session) -> dict[str, dict[str, list[int]]]:
    rows = db.execute(
        text(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = 'daily_features'
            """
        )
    ).all()
    available = {str(row[0]).strip().lower() for row in rows}
    supported = get_trend_engine_supported_windows()
    return {
        "trend": {
            "ema_windows": [window for window in supported["ema"] if f"ema_{window}" in available],
            "sma_windows": [window for window in supported["sma"] if f"sma_{window}" in available],
        }
    }


def validate_strategy_params(
    db: Session,
    *,
    strategy_type: str,
    params: dict[str, Any],
    description: str | None,
) -> dict[str, Any]:
    normalized = normalize_strategy_params(strategy_type, params, description)
    if strategy_type != "trend":
        return normalized

    support = load_feature_support(db)["trend"]
    signal = normalized.get("signal") or {}
    for label, indicator in (
        ("fast indicator", signal.get("fast_indicator") or {}),
        ("slow indicator", signal.get("slow_indicator") or {}),
    ):
        kind = str(indicator.get("kind") or "").strip().lower()
        window = indicator.get("window")
        if kind not in {"ema", "sma"}:
            raise ValueError(f"unsupported {label} kind: {kind or 'empty'}")
        if not isinstance(window, int):
            raise ValueError(f"invalid {label} window")
        windows = support["ema_windows"] if kind == "ema" else support["sma_windows"]
        if window not in windows:
            available = ", ".join(str(item) for item in windows) or "none"
            raise ValueError(f"unsupported {label} {kind.upper()}{window}; available windows: {available}")
    return normalized


def _matches_create_request(strategy, *, name, strategy_type, status, normalized_params):
    return (strategy.name == name and strategy.strategy_type == strategy_type
            and strategy.status == status and json_signature(strategy.params) == json_signature(normalized_params))


def _save(db, strategy, *, commit):
    db.add(strategy)
    try:
        db.flush()
        if commit:
            db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise StrategyCreateConflictError("Strategy changed concurrently; reload and retry") from exc
    return strategy


def create_strategy_version(
    db: Session, *, name: str, strategy_type: str, params: dict[str, Any],
    description: str | None, status: str, idempotency_key: str | None, commit: bool = True,
) -> Strategy:
    """Create a new family. Existing families require an explicit source UUID."""
    normalized = validate_strategy_params(db, strategy_type=strategy_type, params=params, description=description)
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("strategy name cannot be empty")
    if idempotency_key:
        existing = db.execute(select(Strategy).where(Strategy.idempotency_key == idempotency_key)).scalars().first()
        if existing is not None:
            if _matches_create_request(existing, name=clean_name, strategy_type=strategy_type,
                                       status=status, normalized_params=normalized):
                return existing
            raise StrategyCreateConflictError("idempotency key was already used with a different strategy request")
    if db.scalar(select(Strategy.id).where(or_(Strategy.name == clean_name, Strategy.strategy_key == clean_name)).limit(1)):
        raise StrategyNameConflictError("Strategy name already exists; create a version from its strategy ID")
    revision = next(item['algorithm_revision'] for item in build_strategy_catalog() if item['strategy_type'] == strategy_type)
    return _save(db, Strategy(strategy_key=clean_name, name=clean_name, strategy_type=strategy_type,
        params=normalized, status=status, version=1, algorithm_revision=revision, is_current=False,
        idempotency_key=idempotency_key), commit=commit)


def create_independent_strategy(
    db: Session, *, name: str, strategy_type: str, params: dict[str, Any],
    description: str | None, idempotency_key: str | None, commit: bool = True,
) -> Strategy:
    return create_strategy_version(db, name=name, strategy_type=strategy_type, params=params,
        description=description, status='draft', idempotency_key=idempotency_key, commit=commit)


def _lock_family(db, strategy):
    # Lock the stable first version so derivation and current selection serialize per family.
    db.scalar(select(Strategy).where(Strategy.strategy_key == strategy.strategy_key)
        .order_by(Strategy.version).limit(1).with_for_update())


def derive_strategy_version(
    db: Session, source_id, *, params: dict[str, Any], description: str | None,
    idempotency_key: str, commit: bool = True, verified_algorithm_revision: int | None = None,
) -> Strategy:
    source = db.get(Strategy, source_id)
    if source is None:
        raise ValueError('strategy not found')
    _lock_family(db, source)
    revision = source.algorithm_revision
    if verified_algorithm_revision is None:
        require_strategy_algorithm(source)
    else:
        # Only artifact integration and an explicit draft upgrade can select the installed revision.
        installed = next(item['algorithm_revision'] for item in build_strategy_catalog()
                         if item['strategy_type'] == source.strategy_type)
        if verified_algorithm_revision != installed:
            raise ValueError('verified algorithm revision is not installed')
        revision = verified_algorithm_revision
    normalized = validate_strategy_params(db, strategy_type=source.strategy_type, params=params, description=description)
    existing = db.scalar(select(Strategy).where(Strategy.idempotency_key == idempotency_key))
    if existing is not None:
        if (existing.parent_strategy_id == source.id and existing.algorithm_revision == revision
                and json_signature(existing.params) == json_signature(normalized)):
            return existing
        raise StrategyCreateConflictError('idempotency key was already used with a different strategy version')
    version = db.scalar(select(func.max(Strategy.version)).where(Strategy.strategy_key == source.strategy_key)) + 1
    return _save(db, Strategy(strategy_key=source.strategy_key, name=source.name,
        strategy_type=source.strategy_type, params=normalized, status='draft', version=version,
        parent_strategy_id=source.id, algorithm_revision=revision, is_current=False,
        idempotency_key=idempotency_key), commit=commit)


def set_current_strategy(db: Session, strategy_id, *, commit: bool = True) -> Strategy:
    strategy = db.get(Strategy, strategy_id)
    if strategy is None:
        raise ValueError('strategy not found')
    _lock_family(db, strategy)
    db.execute(Strategy.__table__.update().where(Strategy.strategy_key == strategy.strategy_key)
        .values(is_current=False))
    db.flush()
    db.refresh(strategy)
    strategy.is_current = True
    return _save(db, strategy, commit=commit)
