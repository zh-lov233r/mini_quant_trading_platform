"""Shared submission boundary: freeze inputs before durable queueing."""
import copy
from typing import Any
from src.models.tables import Strategy, StockBasket, StrategyRun
from src.services.backtest_job_service import enqueue_backtest_job
from src.services.strategy_registry import require_strategy_algorithm
from src.services.market_data_maintenance_service import MarketDataMaintenanceError
US_COMPARISON_SYMBOLS = ("SPY", "QQQ")
A_SHARE_COMPARISON_SYMBOLS = ("000001.SH", "399001.SZ")

class SubmissionError(ValueError):
    def __init__(self, status_code, detail):
        self.status_code, self.detail = status_code, detail
        super().__init__(str(detail))

def _normalize_symbols(symbols: list[str | None]) -> list[str]:
    normalized_symbols: list[str] = []
    seen: set[str] = set()
    for symbol in symbols:
        normalized_symbol = str(symbol or "").strip().upper()
        if not normalized_symbol or normalized_symbol in seen:
            continue
        seen.add(normalized_symbol)
        normalized_symbols.append(normalized_symbol)
    return normalized_symbols


def _symbols_are_a_share(symbols: list[Any]) -> bool:
    normalized = _normalize_symbols([str(symbol) for symbol in symbols])
    return bool(normalized) and all(
        symbol.endswith((".SH", ".SZ", ".BJ")) for symbol in normalized
    )


def submit_manual_backtest(db, payload):
    strategy = db.get(Strategy, payload.strategy_id)
    if strategy is None:
        raise SubmissionError(status_code=404, detail="strategy not found")
    if (
        strategy.strategy_type == "support_resistance"
        and str(((strategy.params or {}).get("metadata") or {}).get("algorithm_version"))
        != "pivot-slope-regime-v3"
    ):
        raise SubmissionError(
            status_code=409,
            detail={
                "code": "historical_strategy_read_only",
                "message": "pivot-slope-atr-v2 is retained for audit and cannot start a new backtest",
            },
        )
    try:
        require_strategy_algorithm(strategy)
    except ValueError as exc:
        raise SubmissionError(status_code=409, detail=str(exc)) from exc
    if payload.end_date < payload.start_date:
        raise SubmissionError(status_code=422, detail="end_date must be on or after start_date")
    if (payload.basket_id is None) == (payload.universe_policy is None):
        raise SubmissionError(
            status_code=422,
            detail="exactly one of basket_id or universe_policy is required",
        )
    basket = None
    basket_symbols = None
    basket_metadata = None
    if payload.basket_id is not None:
        basket = db.get(StockBasket, payload.basket_id)
        if basket is None:
            raise SubmissionError(status_code=404, detail="stock basket not found")
        basket_symbols = list(basket.symbols or [])
        if not basket_symbols:
            raise SubmissionError(status_code=422, detail="stock basket is empty")
        basket_metadata = {
            "id": str(basket.id),
            "name": basket.name,
            "description": basket.description,
            "status": basket.status,
            "symbol_count": len(basket_symbols),
        }

    requested_benchmark = _normalize_symbols([payload.benchmark_symbol])
    benchmark_symbol = requested_benchmark[0] if requested_benchmark else None
    strategy_symbols = list(((strategy.params or {}).get("universe") or {}).get("symbols") or [])
    if _symbols_are_a_share(basket_symbols or strategy_symbols) and benchmark_symbol in {
        None,
        *US_COMPARISON_SYMBOLS,
    }:
        benchmark_symbol = A_SHARE_COMPARISON_SYMBOLS[0]

    from src.research.service import guard_window
    from sqlalchemy import inspect
    if inspect(db.bind).has_table("research_plans"):
        guard_window(db, payload.start_date, payload.end_date)
    frozen_params = copy.deepcopy(strategy.params)
    run = StrategyRun(
        strategy_id=strategy.id,
        strategy_version=strategy.version,
        mode="backtest",
        status="queued",
        window_start=payload.start_date,
        window_end=payload.end_date,
        initial_cash=payload.initial_cash,
        benchmark_symbol=benchmark_symbol,
        config_snapshot={
            **frozen_params,
            "submit_payload": {
                "basket_id": str(payload.basket_id) if payload.basket_id else None,
                "basket_name": basket.name if basket is not None else None,
                "universe_policy": (
                    payload.universe_policy.model_dump(mode="json", by_alias=True)
                    if payload.universe_policy
                    else None
                ),
                "commission_bps": payload.commission_bps,
                "commission_min": payload.commission_min,
                "slippage_bps": payload.slippage_bps,
            },
            "run_options": {"persist_level": payload.persist_level},
        },
    )
    db.add(run)
    db.flush()
    try:
        enqueue_backtest_job(
            db,
            run=run,
            source="manual",
            payload={
                "strategy_id": str(strategy.id),
                "runtime_params_override": frozen_params,
                "expected_algorithm_revision": strategy.algorithm_revision,
                "start_date": payload.start_date.isoformat(),
                "end_date": payload.end_date.isoformat(),
                "initial_cash": payload.initial_cash,
                "benchmark_symbol": benchmark_symbol,
                "commission_bps": payload.commission_bps,
                "commission_min": payload.commission_min,
                "slippage_bps": payload.slippage_bps,
                "universe_symbols": basket_symbols,
                "universe_metadata": basket_metadata,
                "universe_policy": (
                    payload.universe_policy.model_dump(mode="json", by_alias=True)
                    if payload.universe_policy
                    else None
                ),
                "persist_level": payload.persist_level,
            },
        )
    except MarketDataMaintenanceError as exc:
        db.rollback()
        raise SubmissionError(
            status_code=409,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc
    return run, strategy.name
