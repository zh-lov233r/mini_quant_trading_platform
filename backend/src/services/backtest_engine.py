from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import json
import math
import statistics
import sys
from time import perf_counter
from typing import Any, Callable, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

import quant_kernel

from src.models.tables import Strategy, StrategyRun
from src.services.backtest_universe_service import (
    normalize_point_in_time_policy,
    resolve_backtest_universe,
    resolve_point_in_time_universe,
)
from src.services.backtest_worker_config import (
    resolve_backtest_intra_run_threads,
    resolve_effective_backtest_intra_run_threads,
    strategy_thread_count,
)
from src.services.columnar_market_data_loader import (
    MarketDatasetPipeline,
    annual_chunk_manifests,
    close_market_dataset,
)
from src.services.support_resistance_risk_service import load_support_risk_context
from src.services.backtest_benchmark_service import benchmark_metrics, equity_statistics, load_benchmark_input
from src.services.execution_profile_service import bind_profile_calendar, load_profile_market, profile_regime, require_profile_us_instruments
from src.services.market_data_maintenance_service import acquire_market_data_read_lock, ValidationScope
from src.services.merger_settlement_service import CASH_REASON, CORPORATE_EXIT_REASONS
from src.services.native_result_repository import (
    NativePersistenceCancelledError,
    persist_native_result,
)
from src.services.native_support_state import NativeSupportHistory, NativeSupportState
from src.services.native_replay import NativeArchive, bind_reused_inputs
from src.services.prepared_dataset_service import (
    PREPARED_DATASET_SCHEMA_VERSION,
    PREPARED_INTEGER_INDEX,
    PreparedDatasetCache,
    build_prepared_dataset_manifest,
    prepared_dataset_key,
)
from src.services.stock_basket_service import (
    DEFAULT_COMMON_STOCK_BASKET_NAME,
    load_default_common_stock_symbols,
)
from src.services.strategy_registry import (
    build_runtime_payload,
    build_strategy_catalog,
    extract_description,
    strategy_data_requirements,
)
from src.services.support_resistance_persistence_service import (
    SupportResistancePersistenceCancelledError,
    find_reusable_materialization,
    hydrate_state_from_materialization,
    persist_support_resistance_run,
)

PERSIST_LEVELS = {"summary", "trades", "full"}
PersistLevel = Literal["summary", "trades", "full"]
MAX_PREVIEW_POINTS = 1_500
UTC = timezone.utc


class BacktestCancelledError(RuntimeError):
    pass


SPLIT_PRICE_COVERAGE_SQL = """
SELECT event.instrument_id, event.ex_date, i.ticker_canonical AS symbol,
       count(bars.instrument_id) AS bar_count,
       count(bars.open_fa) + count(bars.high_fa) + count(bars.low_fa) + count(bars.close_fa) AS adjusted_value_count
FROM jsonb_to_recordset(CAST(:events AS jsonb)) AS event(instrument_id bigint, ex_date date)
JOIN instruments i ON i.id=event.instrument_id
LEFT JOIN eod_bars bars ON bars.instrument_id=event.instrument_id AND bars.dt_ny BETWEEN :start_date AND event.ex_date
GROUP BY event.instrument_id,event.ex_date,i.ticker_canonical
ORDER BY event.ex_date,event.instrument_id
"""

@dataclass(slots=True)
class BacktestResult:
    """Compact summary returned to callers after one backtest run finishes."""

    run_id: str
    strategy_id: str
    status: str
    initial_cash: float
    final_equity: float
    total_return: float
    max_drawdown: float
    signal_count: int
    trade_count: int
    total_fees: float
    total_slippage: float


@dataclass(slots=True)
class BacktestCostConfig:
    """Execution-cost assumptions applied to every simulated trade."""

    commission_bps: float
    commission_min: float
    slippage_bps: float


def _normalize_persist_level(value: str | None) -> PersistLevel:
    normalized = str(value or "full").strip().lower()
    if normalized not in PERSIST_LEVELS:
        raise ValueError("persist_level must be one of: summary, trades, full")
    return normalized  # type: ignore[return-value]


def _available_details(persist_level: PersistLevel) -> list[str]:
    details = ["summary", "equity"]
    if persist_level in {"trades", "full"}:
        details.append("transactions")
    if persist_level == "full":
        details.extend(["signals", "positions", "support_resistance_events"])
    return details


def _peak_rss_mb() -> float:
    if sys.platform == "win32":
        import psutil
        return psutil.Process().memory_info().peak_wset / (1024.0 * 1024.0)
    import resource
    peak = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    # macOS reports bytes; Linux reports KiB.
    return peak / (1024.0 * 1024.0) if sys.platform == "darwin" else peak / 1024.0


def _finalize_engine_performance(
    performance: dict[str, Any],
    *,
    engine_total_ms: float,
    setup_wall_ms: float,
    loop_wall_ms: float,
    finalization_wall_ms: float,
    streaming_data: bool,
) -> None:
    data_ms = sum(
        float(performance.get(key) or 0.0)
        for key in ("sql_execute_ms", "sql_fetch_ms", "row_decode_ms", "day_grouping_ms")
    )
    loop_subphases_ms = sum(
        float(performance.get(key) or 0.0)
        for key in (
            "history_state_ms",
            "signal_generation_ms",
            "execution_simulation_ms",
            "detail_build_ms",
        )
    )
    finalization_subphases_ms = sum(
        float(performance.get(key) or 0.0)
        for key in (
            "persist_details_ms",
            "persist_summary_ms",
            "response_serialization_ms",
        )
    )
    performance["setup_ms"] = round(
        max(setup_wall_ms - (0.0 if streaming_data else data_ms), 0.0),
        3,
    )
    performance["portfolio_loop_ms"] = round(
        max(loop_wall_ms - (data_ms if streaming_data else 0.0) - loop_subphases_ms, 0.0),
        3,
    )
    performance["finalization_ms"] = round(
        max(finalization_wall_ms - finalization_subphases_ms, 0.0),
        3,
    )
    performance["engine_total_ms"] = round(engine_total_ms, 3)
    performance["total_ms"] = round(engine_total_ms, 3)
    performance["data_prepare_ms"] = round(data_ms, 3)
    rows_loaded = int(performance.get("rows_loaded") or 0)
    trading_days = int(performance.get("trading_days") or 0)
    signals = int(performance.get("signals_generated") or 0)
    trades = int(performance.get("trades_generated") or 0)
    seconds = engine_total_ms / 1000.0
    performance["rows_per_second"] = round(rows_loaded / seconds, 3) if seconds > 0 else 0.0
    performance["trading_days_per_second"] = round(trading_days / seconds, 3) if seconds > 0 else 0.0
    performance["signals_per_second"] = round(signals / seconds, 3) if seconds > 0 else 0.0
    performance["trades_per_second"] = round(trades / seconds, 3) if seconds > 0 else 0.0
    performance["microseconds_per_input_row"] = (
        round(engine_total_ms * 1000.0 / rows_loaded, 3) if rows_loaded else None
    )

    exclusive_phase_keys = (
        "setup_ms",
        "sql_execute_ms",
        "sql_fetch_ms",
        "row_decode_ms",
        "day_grouping_ms",
        "history_state_ms",
        "signal_generation_ms",
        "execution_simulation_ms",
        "detail_build_ms",
        "portfolio_loop_ms",
        "persist_details_ms",
        "persist_summary_ms",
        "response_serialization_ms",
        "finalization_ms",
    )
    accounted_ms = sum(float(performance.get(key) or 0.0) for key in exclusive_phase_keys)
    performance["unaccounted_ms"] = round(engine_total_ms - accounted_ms, 3)
    performance["phase_percent"] = {
        key: round(float(performance.get(key) or 0.0) / engine_total_ms * 100.0, 3)
        if engine_total_ms > 0
        else 0.0
        for key in exclusive_phase_keys
    }


def _research_metrics_from_simulation(
    *,
    equity_points: list[float],
    drawdown_points: list[float],
    notional_by_symbol: dict[str, float],
    net_cash_flow_by_symbol: dict[str, float],
    ending_positions: dict[str, dict[str, Any]],
    initial_cash: float,
) -> dict[str, Any]:
    current_duration = 0
    max_duration = 0
    for drawdown in drawdown_points:
        if drawdown > 0:
            current_duration += 1
            max_duration = max(max_duration, current_duration)
        else:
            current_duration = 0

    total_notional = sum(notional_by_symbol.values())
    average_equity = statistics.mean(equity_points) if equity_points else None
    turnover = total_notional / average_equity if average_equity and average_equity > 0 else None
    activity = (
        {symbol: value / total_notional for symbol, value in sorted(notional_by_symbol.items())}
        if total_notional > 0
        else {}
    )
    symbols_with_pnl = sorted(set(net_cash_flow_by_symbol) | set(ending_positions))
    pnl_by_symbol = {
        symbol: net_cash_flow_by_symbol.get(symbol, 0.0)
        + float((ending_positions.get(symbol) or {}).get("market_value") or 0.0)
        for symbol in symbols_with_pnl
    }
    total_absolute_pnl = sum(abs(value) for value in pnl_by_symbol.values())
    return {
        **equity_statistics(equity_points, initial_cash),
        "max_drawdown_duration_sessions": max_duration,
        "turnover": turnover,
        "symbol_activity_share": activity,
        "activity_concentration": max(activity.values()) if activity else None,
        "symbol_return_contribution": {
            symbol: pnl / initial_cash for symbol, pnl in pnl_by_symbol.items() if initial_cash > 0
        },
        "pnl_concentration": (
            max(abs(value) for value in pnl_by_symbol.values()) / total_absolute_pnl
            if total_absolute_pnl > 0
            else None
        ),
    }


def _downsample_snapshots(
    rows: list[dict[str, Any]],
    max_points: int = MAX_PREVIEW_POINTS,
) -> list[dict[str, Any]]:
    """Deterministic min/max bucket preview preserving the first and last rows."""
    if len(rows) <= max_points:
        return rows
    if max_points < 3:
        return [rows[0], rows[-1]][:max_points]
    interior = rows[1:-1]
    bucket_count = max(1, (max_points - 2) // 2)
    bucket_size = max(1, math.ceil(len(interior) / bucket_count))
    selected: list[dict[str, Any]] = [rows[0]]
    for start in range(0, len(interior), bucket_size):
        bucket = interior[start : start + bucket_size]
        if not bucket:
            continue
        low = min(bucket, key=lambda item: (float(item["equity"]), item["ts"]))
        high = max(bucket, key=lambda item: (float(item["equity"]), item["ts"]))
        for item in sorted({id(low): low, id(high): high}.values(), key=lambda value: value["ts"]):
            if len(selected) < max_points - 1:
                selected.append(item)
    selected.append(rows[-1])
    return selected[: max_points - 1] + [rows[-1]] if len(selected) > max_points else selected


def _normalize_symbols(symbols: list[str | None] | None) -> list[str]:
    normalized_symbols: list[str] = []
    seen: set[str] = set()
    for symbol in symbols or []:
        normalized_symbol = str(symbol or "").strip().upper()
        if not normalized_symbol or normalized_symbol in seen:
            continue
        seen.add(normalized_symbol)
        normalized_symbols.append(normalized_symbol)
    return normalized_symbols




def _load_split_adjustments_by_date(
    db: Session,
    symbols: list[str],
    start_date: date,
    end_date: date,
    *,
    instrument_ids: list[int] | None = None,
) -> dict[date, dict[Any, float]]:
    """Load quantity adjustments only for price series that are entirely unadjusted."""
    from src.services.corporate_action_service import load_effective_actions, SPLIT_TYPES
    if instrument_ids is None:
        if not _normalize_symbols(symbols):
            return {}
        from src.services.backtest_universe_service import resolve_backtest_universe
        instrument_ids = resolve_backtest_universe(db, symbols, start_date=start_date, end_date=end_date).instrument_ids
        by_symbol = True
    else:
        by_symbol = False
    ids = sorted(set(instrument_ids))
    if not ids:
        return {}
    actions = [item for item in load_effective_actions(db, ids, start_date, end_date, flat_start=True)
        if item['action_type'] in SPLIT_TYPES]
    if not actions:
        return {}
    events = sorted({(item['instrument_id'], item['ex_date']) for item in actions})
    rows = db.execute(text(SPLIT_PRICE_COVERAGE_SQL), {'start_date': start_date,
        'events': json.dumps([{'instrument_id': identity, 'ex_date': day.isoformat()} for identity, day in events])}).mappings().all()
    coverage = {(row['instrument_id'], row['ex_date']): row for row in rows}
    adjustments_by_date: dict[date, dict[Any, float]] = {}
    for action in actions:
        trade_date = action['ex_date']
        row = coverage[(action['instrument_id'], trade_date)]
        symbol = str(row['symbol']).upper()
        bar_count = int(row['bar_count'])
        adjusted_count = int(row['adjusted_value_count'])
        if bar_count and adjusted_count == bar_count * 4:
            continue
        if adjusted_count:
            raise ValueError(f"mixed adjusted and unadjusted OHLC before {symbol} corporate action on {trade_date.isoformat()}")
        factor = float(action['split_to'] / action['split_from'])
        position_key = symbol if by_symbol else action['instrument_id']
        day = adjustments_by_date.setdefault(trade_date, {})
        day[position_key] = day.get(position_key, 1.0) * factor

    return adjustments_by_date


def _resolve_backtest_cost_config(
    runtime: dict[str, Any],
    *,
    commission_bps: float | None,
    commission_min: float | None,
    slippage_bps: float | None,
) -> BacktestCostConfig:
    """Resolve cost assumptions from runtime config, with call-site overrides first."""
    execution_cfg = runtime.get("params", {}).get("execution", {}) or {}
    backtest_cfg = execution_cfg.get("backtest", {}) or {}

    resolved_commission_bps = float(
        commission_bps
        if commission_bps is not None
        else backtest_cfg.get("commission_bps", 1.0)
    )
    resolved_commission_min = float(
        commission_min
        if commission_min is not None
        else backtest_cfg.get("commission_min", 1.0)
    )
    resolved_slippage_bps = float(
        slippage_bps
        if slippage_bps is not None
        else backtest_cfg.get("slippage_bps", 5.0)
    )

    if resolved_commission_bps < 0:
        raise ValueError("commission_bps must be non-negative")
    if resolved_commission_min < 0:
        raise ValueError("commission_min must be non-negative")
    if resolved_slippage_bps < 0:
        raise ValueError("slippage_bps must be non-negative")

    return BacktestCostConfig(
        commission_bps=resolved_commission_bps,
        commission_min=resolved_commission_min,
        slippage_bps=resolved_slippage_bps,
    )


def _split_adjustments(
    db: Session,
    *,
    instrument_ids: list[int],
    start_date: date,
    end_date: date,
) -> list[list[Any]]:
    values = _load_split_adjustments_by_date(
        db,
        [],
        start_date,
        end_date,
        instrument_ids=instrument_ids,
    )
    return [
        [trade_date.isoformat(), int(instrument_id), float(factor)]
        for trade_date, items in sorted(values.items())
        for instrument_id, factor in sorted(items.items())
    ]


def _support_hydration(
    db: Session,
    *,
    runtime: dict[str, Any],
    symbols: list[str],
    coverage_start: date,
    coverage_end: date,
) -> tuple[dict[str, Any], Any | None]:
    if runtime["strategy_type"] != "support_resistance":
        return {}, None
    materialization = find_reusable_materialization(
        db,
        runtime=runtime,
        symbols=symbols,
        coverage_start=coverage_start,
        coverage_end=coverage_end,
    )
    if materialization is None:
        return {}, None
    state = hydrate_state_from_materialization(db, materialization)
    return {
        symbol: {
            "zone_timeline": list(symbol_state.cached_zone_timeline),
            "regime_timeline": list(symbol_state.cached_regime_timeline),
            "lifecycle_events": [list(item) for item in sorted(symbol_state.cached_lifecycle_events)],
        }
        for symbol, symbol_state in state.symbols.items()
    }, materialization


def _coverage_start(strategy_type: str, start: date, policy: dict[str, Any] | None) -> date:
    # Stateless descriptors consume precomputed features, including exact prev_*.
    # Stateful warmup and PIT history eligibility retain the established window.
    return start - timedelta(days=400 if policy or strategy_data_requirements(strategy_type).history_length else 0)


def _load_prepared_dataset(
    db: Session,
    *,
    runtime: dict[str, Any],
    symbols: list[str],
    resolved_universe: Any,
    start_date: date,
    end_date: date,
    universe_policy: dict[str, Any] | None,
    supplied: dict[str, Any] | None,
    performance: dict[str, Any],
) -> tuple[MarketDatasetPipeline, dict[str, Any], dict[str, Any], Any | None]:
    if supplied and universe_policy and runtime["strategy_type"] == "support_resistance":
        # A multi-window snapshot may contain more names, never fewer than this test window.
        ids = supplied["manifest"]["instrument_ids"]
        missing = set(resolved_universe.instrument_ids).difference(ids)
        if missing or len(ids) != len(set(ids)):
            raise ValueError(f"SR universe coverage mismatch: missing {sorted(missing)}, duplicates {len(ids)-len(set(ids))}")
    if supplied and supplied.get("artifact_dataset_path"):
        from src.research.artifact_dataset import FrozenPipeline
        pipeline = FrozenPipeline(supplied, start_date, end_date, performance)
        return pipeline, dict(supplied["manifest"]), {}, None
    sql_read_ms = 0.0
    if supplied is None:
        manifest = build_prepared_dataset_manifest(
            strategy_type=runtime["strategy_type"],
            universe=resolved_universe.manifest(),
            instrument_ids=resolved_universe.instrument_ids,
            coverage_date_range=(_coverage_start(runtime["strategy_type"], start_date, universe_policy), end_date),
            requested_date_range=(start_date, end_date),
            universe_policy=universe_policy,
        )
    else:
        manifest = dict(supplied.get("manifest") or {})
        expected_key = str(supplied.get("key") or "")
        if prepared_dataset_key(manifest) != expected_key:
            raise ValueError("prepared dataset key does not match its manifest")
        request_range = list(manifest.get("requested_date_range") or [])
        if len(request_range) != 2:
            raise ValueError("prepared dataset request range is missing")
        if not (
            date.fromisoformat(str(request_range[0])) <= start_date
            and end_date <= date.fromisoformat(str(request_range[1]))
        ):
            raise ValueError("backtest window is outside the prepared dataset range")
    manifest_instrument_ids = sorted(int(value) for value in manifest.get("instrument_ids") or [])
    if not manifest_instrument_ids:
        raise ValueError("prepared dataset instrument set is empty")

    cache = PreparedDatasetCache()
    build_start = date.fromisoformat(str(manifest["date_range"][0]))
    build_end = date.fromisoformat(str(manifest["date_range"][1]))
    corporate_actions: list[list[Any]] = []
    if not all(cache.metadata(chunk) is not None for chunk in annual_chunk_manifests(manifest)):
        actions_started = perf_counter()
        corporate_actions = _split_adjustments(
            db, instrument_ids=manifest_instrument_ids, start_date=build_start, end_date=build_end,
        )
        sql_read_ms += (perf_counter() - actions_started) * 1000.0
    pipeline = MarketDatasetPipeline(
        db, cache, manifest, performance, corporate_actions
    )
    performance.update(
        sql_read_ms=round(
            sql_read_ms
            + float(performance.get("sql_read_ms", 0.0)),
            3,
        ),
        row_conversion_ms=round(
            float(performance.get("row_conversion_ms", 0.0)),
            3,
        ),
        array_write_ms=round(
            float(performance.get("array_write_ms", 0.0)), 3
        ),
    )
    try:
        hydration, materialization = _support_hydration(
            db,
            runtime=runtime,
            symbols=symbols,
            coverage_start=build_start,
            coverage_end=build_end,
        )
    except Exception:
        pipeline.close()
        raise
    return pipeline, manifest, hydration, materialization


def _validate_sr_timing(signals, trades) -> None:
    ny = ZoneInfo("America/New_York")
    emitted = set()
    for i, action in enumerate(signals["action"]):
        stamp = int(signals["timestamp_us"][i])
        session = int(signals["session_index"][i])
        instrument = int(signals["instrument_id"][i])
        emitted.add((session, instrument, stamp, int(action)))
        if action == 1:
            sr = json.loads(signals["metadata_json"][i])["support_resistance"]
            zone = sr["zone"]
            day = datetime.fromtimestamp(stamp / 1e6, ny).date()
            if not (date.fromisoformat(zone["last_pivot_date"]) < date.fromisoformat(zone["valid_from"])
                    <= date.fromisoformat(sr["signal_date"]) == day):
                raise ValueError(f"SR zone timing mismatch: instrument {instrument}, session {session}")

    for i, side in enumerate(trades["side"]):
        origin = int(trades["signal_session_index"][i])
        stamp = int(trades["signal_timestamp_us"][i])
        execution = int(trades["execution_timestamp_us"][i])
        instrument = int(trades["instrument_id"][i])
        if trades["reason"][i] in CORPORATE_EXIT_REASONS:
            if origin != -1 or side != -1 or stamp != execution:
                raise ValueError("SR invalid merger settlement")
            continue
        if ((origin, instrument, stamp, int(side)) not in emitted
                or origin + 1 != trades["session_index"][i]
                or datetime.fromtimestamp(stamp / 1e6, ny).date() >= datetime.fromtimestamp(execution / 1e6, ny).date()):
            raise ValueError(f"SR fill timing mismatch: instrument {instrument}, signal session {origin}")


def _native_support_state(
    result: Any, dataset: Any, check_cancel: Callable[[], None] | None = None,
) -> NativeSupportState:
    return NativeSupportState(result, dataset, check_cancel)


def _closed_batch_metrics(trades: dict[str, Any], reasons: dict[str, str]) -> dict[str, Any]:
    """Attribute each full exit to its entry batches, including costs and splits."""
    opened: dict[int, list[tuple[float, bool, float]]] = {}
    count = wins = 0
    profits = losses = 0.0
    for identity, side, qty, before, after, flow in zip(
        trades["instrument_id"], trades["side"], trades["quantity"],
        trades["position_quantity_before"], trades["position_quantity_after"],
        trades["net_cash_flow"], strict=True,
    ):
        key = int(identity)
        if side == 1:
            if before == 0:
                opened[key] = []
            opened[key].append((float(min(before, qty)) / float(after), before < qty, float(flow)))
            continue
        if side != -1 or after != 0 or key not in opened:
            raise ValueError("Expected a full exit for an open native position")
        # A later split changes quantities but preserves the fraction owned at
        # each addition. Undo the additions in reverse order on net proceeds.
        remaining = float(flow)
        for fraction, earlier_smaller, entry in reversed(opened.pop(key)):
            # Compute the smaller share directly to preserve tiny residual lots.
            small = remaining * fraction
            large = remaining - small
            proceeds, remaining = (large, small) if earlier_smaller else (small, large)
            pnl = entry + proceeds
            count += 1
            # Splitting a flat exit (e.g. 90 * 0.7) can create opposite
            # rounding errors. Scale the tolerance to this batch alone.
            if abs(pnl) <= 8 * sys.float_info.epsilon * max(abs(entry), abs(proceeds)):
                continue
            if pnl > 0:
                wins += 1
                profits += pnl
            else:
                losses -= pnl
    if not count:
        reasons["win_rate"] = reasons["profit_factor"] = "no_closed_trades"
    elif not losses:
        reasons["profit_factor"] = "no_losing_trades" if profits else "all_closed_trades_flat"
    return {
        "closed_batch_count": count,
        "win_rate": wins / count if count else None,
        "profit_factor": profits / losses if losses else None,
    }


def lifecycle_metrics(fills, equity_points):
    """Net P&L per instrument from first entry through liquidation, including adds and splits."""
    open_flows = {}
    wins, losses = [], []
    count = 0
    for instrument, cash_flow, remaining in fills:
        flows = open_flows.setdefault(instrument, [])
        flows.append(float(cash_flow))
        if remaining == 0:
            pnl = math.fsum(open_flows.pop(instrument))
            count += 1
            if abs(pnl) <= 8 * sys.float_info.epsilon * max(map(abs, flows)):
                continue
            (wins if pnl > 0 else losses).append(abs(pnl))
    utilization = []
    for value, exposure in equity_points:
        if value <= 0 or exposure is None:
            utilization = []
            break
        utilization.append(float(exposure) / float(value))
    return {
        "closed_lifecycle_count": count,
        "lifecycle_win_rate": len(wins) / count if count else None,
        "payoff_ratio": (math.fsum(wins) / len(wins)) / (math.fsum(losses) / len(losses)) if wins and losses else None,
        "capital_utilization": math.fsum(utilization) / len(utilization) if utilization else None,
    }


def _native_research_metrics(result: Any, initial_cash: float) -> dict[str, Any]:
    from collections import Counter

    symbols = list(result.symbols)
    trades = result.trades
    equity = result.equity
    latest: dict[int, str] = {}
    notionals: dict[int, float] = {}
    cash_flows: dict[int, float] = {}
    for instrument_id, symbol_id, notional, cash_flow, reason in zip(
        trades["instrument_id"],
        trades["symbol_id"],
        trades["gross_notional"],
        trades["net_cash_flow"],
        trades["reason"],
        strict=True,
    ):
        identity = int(instrument_id)
        latest[identity] = symbols[int(symbol_id)]
        if reason != CASH_REASON:
            notionals[identity] = notionals.get(identity, 0.0) + abs(float(notional))
        cash_flows[identity] = cash_flows.get(identity, 0.0) + float(cash_flow)

    # A holding can change ticker without trading. Preserve repeated keys until
    # distinct securities using the same ticker have been disambiguated.
    holdings = {}
    for symbol, fields in json.loads(equity["positions_json"][-1], object_pairs_hook=list):
        position = dict(fields)
        identity = int(position["instrument_id"])
        latest[identity] = symbol
        holdings[identity] = position
    counts = Counter(latest.values())
    labels = {key: symbol if counts[symbol] == 1 else f"{symbol}#{key}" for key, symbol in latest.items()}
    metrics = _research_metrics_from_simulation(
        equity_points=[float(value) for value in equity["equity"]],
        drawdown_points=[float(value) for value in equity["drawdown"]],
        notional_by_symbol={labels[k]: v for k, v in notionals.items()},
        net_cash_flow_by_symbol={labels[k]: v for k, v in cash_flows.items()},
        ending_positions={labels[k]: v for k, v in holdings.items()},
        initial_cash=initial_cash,
    )
    metrics.update(_closed_batch_metrics(trades, metrics["metric_unavailable_reasons"]))
    metrics.update(lifecycle_metrics(
        zip(trades["instrument_id"], trades["net_cash_flow"], trades["position_quantity_after"], strict=True),
        zip(equity["equity"], equity["gross_exposure"], strict=True),
    ))
    if not metrics["closed_lifecycle_count"]:
        metrics["metric_unavailable_reasons"]["lifecycle_win_rate"] = "no_closed_positions"
    if metrics["payoff_ratio"] is None:
        metrics["metric_unavailable_reasons"]["payoff_ratio"] = "missing_winning_or_losing_position"
    if metrics["capital_utilization"] is None:
        metrics["metric_unavailable_reasons"]["capital_utilization"] = "missing_or_nonpositive_equity"
    metrics["delisting_last_close_sensitivity"] = None
    metrics["metric_unavailable_reasons"]["delisting_last_close_sensitivity"] = "counterfactual_not_simulated"
    return metrics


def _native_universe_membership(result: Any, policy: dict[str, Any] | None) -> dict[str, Any] | None:
    values = result.universe_membership
    if policy is None or values is None:
        return None
    annual: dict[int, dict[str, Any]] = {}
    exclusion_columns = {
        "asset_type": "excluded_asset_type",
        "exchange": "excluded_exchange",
        "before_listing": "excluded_before_listing",
        "after_delisting": "excluded_after_delisting",
        "price": "excluded_price",
        "liquidity": "excluded_liquidity",
        "history": "excluded_history",
    }
    for index, ordinal in enumerate(values["date_ordinal"]):
        year = date.fromordinal(int(ordinal)).year
        eligible = int(values["eligible_count"][index])
        item = annual.setdefault(
            year,
            {
                "sessions": 0,
                "eligible_sum": 0,
                "eligible_min": None,
                "eligible_max": 0,
                "exclusions": {},
            },
        )
        item["sessions"] += 1
        item["eligible_sum"] += eligible
        item["eligible_min"] = (
            eligible
            if item["eligible_min"] is None
            else min(int(item["eligible_min"]), eligible)
        )
        item["eligible_max"] = max(int(item["eligible_max"]), eligible)
        for reason, column in exclusion_columns.items():
            count = int(values[column][index])
            if count:
                item["exclusions"][reason] = item["exclusions"].get(reason, 0) + count
    return {
        "policy": policy,
        "annual": {
            str(year): {
                **item,
                "eligible_average": item["eligible_sum"] / item["sessions"],
            }
            for year, item in sorted(annual.items())
        },
    }


def _completed_result(run):
    m = run.summary_metrics
    return BacktestResult(run_id=str(run.id), strategy_id=str(run.strategy_id), status=run.status,
        initial_cash=float(run.initial_cash), final_equity=float(m["final_equity"]),
        total_return=float(m["total_return"]), max_drawdown=float(m["max_drawdown"]),
        signal_count=int(m["signal_count"]), trade_count=int(m["trade_count"]),
        total_fees=float(m["total_fees"]), total_slippage=float(m["total_slippage"]))


def run_backtest(
    db: Session,
    strategy_id: UUID | str,
    start_date: date,
    end_date: date,
    *,
    initial_cash: float = 100_000.0,
    benchmark_symbol: str | None = None,
    commission_bps: float | None = None,
    commission_min: float | None = None,
    slippage_bps: float | None = None,
    universe_symbols: list[str] | None = None,
    universe_metadata: dict[str, Any] | None = None,
    universe_policy: dict[str, Any] | None = None,
    existing_run_id: UUID | str | None = None,
    runtime_params_override: dict[str, Any] | None = None,
    expected_algorithm_revision: str | int | None = None,
    persist_level: PersistLevel | str = "full",
    cancel_check: Callable[[], bool] | None = None,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
    prepared_dataset: dict[str, Any] | None = None,
    required_validation_scope: ValidationScope = "full",
    research_trial_id: UUID | None = None,
    event_risk_context: dict[str, Any] | None = None,
    exact_backend: str | None = None,
    exact_cuda: str | None = None,
    verification_group=None,
    account_index: int = 0,
) -> BacktestResult:
    from src.services.research_read_service import reserved_windows, window_sealed
    if window_sealed(reserved_windows(), start_date, end_date):
        raise ValueError("sealed_holdout")
    started = perf_counter()
    performance: dict[str, Any] = {}
    geometry = None
    configured_intra_run_threads = resolve_backtest_intra_run_threads()
    thread_budget = resolve_effective_backtest_intra_run_threads(
        configured_intra_run_threads
    )
    level = _normalize_persist_level(persist_level)
    strategy = db.get(Strategy, strategy_id)
    if strategy is None:
        raise ValueError("strategy not found")
    if end_date < start_date:
        raise ValueError("end_date must be on or after start_date")
    if initial_cash <= 0:
        raise ValueError("initial_cash must be positive")
    runtime = build_runtime_payload(strategy, params_override=runtime_params_override)

    universe_started = perf_counter()
    policy = normalize_point_in_time_policy(universe_policy) if universe_policy else None
    if universe_symbols is not None and policy is not None:
        raise ValueError("provide universe_symbols or universe_policy, not both")
    if policy is not None:
        runtime["params"]["universe"] = {
            **runtime["params"]["universe"],
            "symbols": [],
            "selection_mode": "point_in_time_liquid",
            "policy": policy,
        }
        # Research snapshots resolve members over the requested windows, then load warmup bars.
        frozen_sr = prepared_dataset and runtime["strategy_type"] == "support_resistance"
        resolved = resolve_point_in_time_universe(
            db, policy, start_date=start_date if frozen_sr else start_date - timedelta(days=400), end_date=end_date
        )
        symbols = [
            item.canonical_symbol or f"instrument-{item.instrument_id}"
            for item in resolved.instruments
        ]
    else:
        symbols = _normalize_symbols(
            universe_symbols if universe_symbols is not None else runtime["params"]["universe"].get("symbols")
        )
        if not symbols and runtime["params"]["universe"].get("selection_mode") == "all_common_stock":
            symbols = _normalize_symbols(load_default_common_stock_symbols(db))
            runtime["params"]["universe"]["default_label"] = DEFAULT_COMMON_STOCK_BASKET_NAME
        if not symbols:
            raise ValueError("backtest requires a non-empty universe")
        runtime["params"]["universe"]["symbols"] = symbols
        if universe_metadata:
            runtime["params"]["universe"]["basket"] = universe_metadata
            runtime["params"]["universe"]["selection_mode"] = "stock_basket"
        resolved = resolve_backtest_universe(
            db, symbols, start_date=start_date - timedelta(days=400), end_date=end_date
        )

    performance["universe_resolution_ms"] = round((perf_counter() - universe_started) * 1000.0, 3)
    cost = _resolve_backtest_cost_config(
        runtime,
        commission_bps=commission_bps,
        commission_min=commission_min,
        slippage_bps=slippage_bps,
    )
    descriptor = next(
        item for item in build_strategy_catalog() if item["strategy_type"] == strategy.strategy_type
    )
    if expected_algorithm_revision is not None and descriptor["algorithm_revision"] != expected_algorithm_revision:
        raise ValueError("approved native algorithm revision changed; approve a new research plan")
    config_snapshot = {
        **dict(runtime["params"]),
        "run_options": {
            "persist_level": level,
            "intra_run_threads": thread_budget,
            "universe_membership_semantics": resolved.membership_semantics,
            "survivorship_bias_warning": resolved.membership_semantics == "current_active_snapshot",
        },
        "universe_resolution": resolved.manifest(),
    }
    if existing_run_id is not None:
        run = db.get(StrategyRun, existing_run_id)
        if run is None:
            raise ValueError("backtest run not found")
        run.strategy_id = strategy.id
        # Queued runs retain the version frozen at submission.
        runtime["version"] = run.strategy_version
        run.mode = "backtest"
        run.status = "running"
        run.started_at = datetime.now(UTC)
        run.finished_at = None
        run.window_start = start_date
        run.window_end = end_date
        run.initial_cash = initial_cash
        run.final_equity = None
        run.benchmark_symbol = benchmark_symbol
        run.config_snapshot = config_snapshot
        run.summary_metrics = {}
        run.error_message = None
    else:
        run = StrategyRun(
            strategy_id=strategy.id,
            strategy_version=strategy.version,
            mode="backtest",
            status="running",
            started_at=datetime.now(UTC),
            window_start=start_date,
            window_end=end_date,
            initial_cash=initial_cash,
            benchmark_symbol=benchmark_symbol,
            config_snapshot=config_snapshot,
        )
        db.add(run)
    db.commit()
    db.refresh(run)

    try:
        acquire_market_data_read_lock(db, allow_draining=True, required_scope=required_validation_scope)
        if research_trial_id is not None:
            from src.models.tables import ExperimentTrial, ResearchExperiment
            trial = db.get(ExperimentTrial, research_trial_id)
            experiment = db.get(ResearchExperiment, trial.experiment_id) if trial else None
            expected_events = (experiment.run_manifest or {}).get('eventRiskContext') if experiment else None
            if expected_events != event_risk_context:
                raise ValueError('event risk context differs from the approved trial')
        if progress_callback:
            progress_callback({"phase": "preparing", "preparing_stage": "input_validation", "percent": 0.0})
        geometry_access = None
        if runtime["strategy_type"] == "support_resistance" and prepared_dataset and prepared_dataset.get("artifact_dataset_path"):
            from src.services.frozen_sr_geometry import FrozenGeometry, cache_enabled, cache_metrics, geometry_key
            performance["sr_geometry_cache"] = cache_metrics()
            if research_trial_id is not None and cache_enabled():
                from src.research.artifact_dataset import authorize_geometry_trial
                from src.research.artifact_runtime import storage_root
                def verify_geometry_access():
                    authorize_geometry_trial(db, research_trial_id, run.id, prepared_dataset,
                        start_date, end_date, runtime_params_override)
                verify_geometry_access()
                geometry_access = verify_geometry_access
        pipeline, manifest, support_hydration, reusable_materialization = _load_prepared_dataset(
            db,
            runtime=runtime,
            symbols=symbols,
            resolved_universe=resolved,
            start_date=start_date,
            end_date=end_date,
            universe_policy=policy,
            supplied=prepared_dataset,
            performance=performance,
        )
        # The frozen input may contain a different set of instruments than today's resolution.
        effective_intra_run_threads = strategy_thread_count(
            runtime["strategy_type"], len(manifest["instrument_ids"]), thread_budget
        )
        if effective_intra_run_threads != thread_budget:
            run.config_snapshot = {
                **run.config_snapshot,
                "run_options": {**run.config_snapshot["run_options"], "intra_run_threads": effective_intra_run_threads},
            }
        if event_risk_context is not None:
            from src.services.event_risk_execution import verify_event_risk_context, require_current_event_snapshot
            if getattr(quant_kernel, 'EVENT_RISK_POLICY_VERSION', None) != event_risk_context['policy']['version']:
                raise ValueError('loaded native kernel does not implement the approved event risk policy')
            verify_event_risk_context(event_risk_context, manifest['instrument_ids'], start_date, end_date)
            # Freeze verification is a short read; do not lock the registry for the entire run.
            with Session(db.get_bind()) as event_db:
                require_current_event_snapshot(event_db, event_risk_context)
            if research_trial_id is None:
                raise ValueError('event risk requires an approved research trial')
            if (trial is None or trial.backtest_run_id != run.id or experiment is None
                    or experiment.run_manifest.get('eventRiskContext') != event_risk_context
                    or experiment.spec.get('eventRisk') != event_risk_context['policy']):
                raise ValueError('event risk context differs from the approved trial')
            run.config_snapshot = {**run.config_snapshot, 'event_risk_context': event_risk_context}
        exploration = None
        kernel = {"version": quant_kernel.KERNEL_VERSION, "abi": quant_kernel.ABI_VERSION,
                  "binary_sha256": quant_kernel.BINARY_SHA256,
                  "build_id": quant_kernel.BUILD_ID, "dataset_schema": PREPARED_DATASET_SCHEMA_VERSION,
                  "strategy_revision": descriptor["algorithm_revision"]}
        if research_trial_id is not None and prepared_dataset and prepared_dataset.get("artifact_dataset_path"):
            from src.research.artifact_dataset import authorize_geometry_trial
            from src.services.parameter_archive import copy_run, execution_key, reserve
            authorize_geometry_trial(db, trial.id, run.id, prepared_dataset, start_date, end_date, runtime_params_override)
            key = execution_key(trial, experiment, kernel, level, run.strategy_version)
            if key and (
                    float(experiment.spec["initialCash"]), experiment.spec.get("benchmarkSymbol"),
                    experiment.spec.get("universePolicy")) == (float(initial_cash), benchmark_symbol, universe_policy) and (
                    cost.commission_bps, cost.commission_min, cost.slippage_bps) == tuple(
                    float(trial.cost_config.get(k, 0)) for k in ("commissionBps", "commissionMin", "slippageBps")):
                source, exploration = reserve(db, key, trial)
                if source:
                    pipeline.close()
                    authorize_geometry_trial(db, trial.id, run.id, prepared_dataset, start_date, end_date, runtime_params_override)
                    copy_run(db, source, run, exploration)
                    if exact_backend:
                        # Never inherit a prior GPU certification for a reused trial.
                        run.summary_metrics["performance"]["exact_execution"] = dict(
                            requested=exact_backend, actual="archive", accounts=1, reason="archive_hit")
                    if source.summary_metrics.get("replay_manifest"):
                        bind_reused_inputs(source, run, runtime)
                    if cancel_check and cancel_check():
                        raise BacktestCancelledError("backtest cancelled during result reuse")
                    db.commit()
                    return _completed_result(run)
        if geometry_access is not None:
            geometry = FrozenGeometry(storage_root() / "frozen-sr-geometry",
                geometry_key(pipeline, runtime, descriptor["algorithm_revision"]), performance["sr_geometry_cache"])
            def check_cache_cancel():
                if cancel_check is not None and cancel_check():
                    raise BacktestCancelledError("backtest cancelled while waiting for frozen SR geometry")
            geometry.acquire(check_cache_cancel, geometry_access)
        session_dates: list[date] = []
        support_history = NativeSupportHistory() if runtime["strategy_type"] == "support_resistance" else None
        chunk_compute_ms: list[dict[str, Any]] = []
        performance["chunk_compute_ms"] = chunk_compute_ms
        coverage_start = date.fromisoformat(str(manifest["date_range"][0]))
        coverage_end = date.fromisoformat(str(manifest["date_range"][1]))
        frozen_input_fingerprint = None
        if prepared_dataset and prepared_dataset.get('artifact_dataset_path'):
            from src.research.artifact_dataset import frozen_universe_resolution
            frozen_input_fingerprint = prepared_dataset['content_sha256']
            coverage_start, coverage_end = pipeline.start, pipeline.end
            run.config_snapshot = {**run.config_snapshot, 'universe_resolution':
                frozen_universe_resolution(manifest, frozen_input_fingerprint)}
        support_context: dict[str, Any] | None = None
        benchmark_input = None
        profile_states = None
        try:
            if profile_regime(runtime["params"]):
                if prepared_dataset and prepared_dataset.get("artifact_dataset_path"):
                    profile_states = pipeline.profile_market()
                else:
                    if window_sealed(reserved_windows(), start_date - timedelta(days=140), end_date):
                        raise ValueError("sealed_holdout")
                    require_profile_us_instruments(db, manifest["instrument_ids"])
                    profile_states = load_profile_market(db, start_date, end_date)
                runtime = bind_profile_calendar(runtime, profile_states)
                run.config_snapshot = {**run.config_snapshot, "profile_signal_dates": runtime["profile_signal_dates"]}
            if benchmark_symbol:
                benchmark_input = (pipeline.benchmark_input(benchmark_symbol)
                    if prepared_dataset and prepared_dataset.get("artifact_dataset_path")
                    else load_benchmark_input(db, benchmark_symbol, start_date, end_date))
            if runtime["strategy_type"] == "support_resistance":
                if prepared_dataset and prepared_dataset.get("artifact_dataset_path"):
                    context = pipeline.support_risk_context(runtime["params"]["risk"])
                else:
                    context = load_support_risk_context(
                        db, runtime["params"]["risk"], coverage_start, end_date
                    )
                support_context = context
                run.config_snapshot = {**run.config_snapshot, "support_risk_context": context}
        except Exception:
            pipeline.close()
            raise

        def control(completed: int, total: int) -> bool:
            cancelled = bool(cancel_check and cancel_check())
            if progress_callback is not None and not cancelled:
                trade_date = session_dates[min(max(completed - 1, 0), len(session_dates) - 1)]
                day_span = max((end_date - start_date).days, 1)
                elapsed_days = max((trade_date - start_date).days, 0)
                progress_callback(
                    {
                        "phase": "running",
                        "trade_date": trade_date.isoformat(),
                        "completed_days": completed,
                        "total_days": len(benchmark_input["closes"]) if benchmark_input else None,
                        "percent": round(min(elapsed_days / day_span, 1.0) * 85.0, 3),
                    }
                )
            return cancelled

        last_cancel_check = 0.0

        def check_finalization_cancel() -> None:
            nonlocal last_cancel_check
            now = perf_counter()
            if now - last_cancel_check < 0.25:
                return
            last_cancel_check = now
            if cancel_check is not None and cancel_check():
                raise SupportResistancePersistenceCancelledError(
                    "backtest cancellation requested during finalization"
                )

        def report_persistence(stage: str, completed: int, total: int) -> None:
            if progress_callback is not None:
                progress_callback({
                    "phase": "finalizing",
                    "trade_date": end_date.isoformat(),
                    "completed_days": len(session_dates),
                    "total_days": len(session_dates),
                    "percent": round(90.0 + 8.0 * completed / total, 3),
                    "finalizing_stage": stage,
                    "completed_items": completed,
                    "total_items": total,
                })

        def finalize_native(completed: int, total: int) -> bool:
            check_finalization_cancel()
            if progress_callback is not None:
                progress_callback({
                    "phase": "finalizing",
                    "trade_date": end_date.isoformat(),
                    "completed_days": len(session_dates),
                    "total_days": len(session_dates),
                    "percent": round(85.0 + 3.0 * completed / total, 3),
                    "finalizing_stage": "backtest_details",
                    "completed_items": completed,
                    "total_items": total,
                })
            return False

        try:
            if progress_callback:
                progress_callback({"phase": "preparing", "preparing_stage": "input_loading", "percent": 0.0})
            options = {
                "initial_cash": initial_cash,
                "commission_bps": cost.commission_bps,
                "commission_min": cost.commission_min,
                "slippage_bps": cost.slippage_bps,
                "thread_count": effective_intra_run_threads,
                "start_date": start_date,
                "end_date": end_date,
                **({'event_risk': event_risk_context} if event_risk_context is not None else {}),
            }
            archive = NativeArchive()
            archive_consume_ms = 0.0
            native_consume_ms = 0.0
            native_session = quant_kernel.create_backtest_session(runtime, options, control, finalize_native)
            candidate = None
            if exact_backend:
                from src.services.exact_batch import VerificationBatch, route
                selected, reason = route(exact_backend)
                if selected == "verify":
                    verification_group = verification_group or VerificationBatch(1)
                    candidate = quant_kernel.create_backtest_session(runtime, options)
                else:
                    performance["exact_execution"] = dict(requested=exact_backend, actual="cpu",
                                                          accounts=1, reason=reason)
            for chunk in pipeline:
                dataset = chunk.dataset
                if not session_dates and dataset.sidecar.get("merger_settlements"):
                    run.config_snapshot = {**run.config_snapshot, "merger_settlements": dataset.sidecar["merger_settlements"]}
                if geometry is not None and not geometry.writer:
                    dataset.sidecar = {**dict(dataset.sidecar), "frozen_sr_geometry": geometry.read}
                if support_hydration:
                    dataset.sidecar = {
                        **dict(dataset.sidecar),
                        "support_resistance_hydration": support_hydration,
                    }
                if support_context is not None:
                    dataset.sidecar = {
                        **dict(dataset.sidecar),
                        "support_risk_context": support_context,
                    }
                chunk_days = sorted({
                    date.fromordinal(int(value))
                    for value in dataset.integers[:, PREPARED_INTEGER_INDEX["dt_ordinal"]]
                    if start_date.toordinal() <= int(value) <= end_date.toordinal()
                })
                session_dates.extend(chunk_days)
                try:
                    if profile_states is not None and any(day.isoformat() not in profile_states for day in chunk_days):
                        raise ValueError("Execution profile is missing a required SPY session")
                    if progress_callback and int(dataset.integers[:, PREPARED_INTEGER_INDEX["dt_ordinal"]].min()) < start_date.toordinal():
                        progress_callback({"phase": "preparing", "preparing_stage": "warmup", "percent": 0.0})
                    archive_started = perf_counter()
                    archive.consume(dataset)
                    compute_started = perf_counter()
                    if candidate is None:
                        native_session.consume(dataset)
                    else:
                        verification_group.sync(account_index, candidate, archive.chunks[-1], dataset, exact_cuda,
                                                cpu_session=native_session)
                    compute_finished = perf_counter()
                    archive_consume_ms += (compute_started - archive_started) * 1000.0
                    native_consume_ms += (compute_finished - compute_started) * 1000.0
                    pipeline.record_compute(compute_started, compute_finished)
                    if support_history is not None:
                        support_history.consume(dataset)
                finally:
                    close_market_dataset(dataset)
                chunk_compute_ms.append({
                    "date_range": chunk.manifest["date_range"],
                    "compute_ms": round((compute_finished - compute_started) * 1000.0, 3),
                    "rows": len(dataset),
                })
            finish_started = perf_counter()
            native_result = native_session.finish()
            if candidate is not None:
                verification_group.sync(account_index, candidate, None, native_result)
                del candidate  # Release the second ledger before persistence builds its own buffers.
                performance["exact_execution"] = verification_group.evidence()
            finish_ms = (perf_counter() - finish_started) * 1000.0
            performance["replay_archive_consume_ms"] = round(archive_consume_ms, 3)
            performance["native_finish_ms"] = round(finish_ms, 3)
            performance["native_kernel_ms"] = round(native_consume_ms + finish_ms, 3)
        except quant_kernel.BacktestCancelledError as exc:
            raise BacktestCancelledError(str(exc)) from exc
        finally:
            pipeline.close()
        cache_status = (
            "warm"
            if performance.get("chunk_load_ms")
            and all(bool(item["cache_hit"]) for item in performance["chunk_load_ms"])
            else "cold"
        )
        if cancel_check is not None and cancel_check():
            raise BacktestCancelledError("backtest cancellation requested before persistence")
        if runtime["strategy_type"] == "support_resistance":
            _validate_sr_timing(native_result.signals, native_result.trades)
        if progress_callback is not None:
            progress_callback(
                {
                    "phase": "finalizing",
                    "trade_date": end_date.isoformat(),
                    "completed_days": len(session_dates),
                    "total_days": len(session_dates),
                    "percent": 88.0,
                    "finalizing_stage": "backtest_details",
                    "completed_items": None,
                    "total_items": None,
                }
            )
        benchmark_summary, benchmark_snapshots = (benchmark_metrics(benchmark_input, native_result, initial_cash)
            if benchmark_input else ({}, {}))
        persist_stats = persist_native_result(
            db,
            run_id=run.id,
            strategy_id=strategy.id,
            result=native_result,
            persist_level=level,
            cancel_check=cancel_check,
            performance=performance,
            snapshot_metrics=benchmark_snapshots,
        )
        materialization = reusable_materialization
        if frozen_input_fingerprint is not None:
            symbols = sorted(pipeline.loaded_symbols)
        if runtime["strategy_type"] == "support_resistance":
            assert support_history is not None
            native_state = _native_support_state(native_result, support_history, check_finalization_cancel)
            if geometry is not None and geometry.writer:
                geometry.stage(native_state, check_finalization_cancel)
            materialization = persist_support_resistance_run(
                db,
                run=run,
                runtime=runtime,
                state=native_state,
                symbols=symbols,
                coverage_start=coverage_start,
                coverage_end=coverage_end,
                research_input_fingerprint=frozen_input_fingerprint,
                frozen_geometry_key=geometry.key if geometry is not None else None,
                persist_run_events=level == "full",
                cancel_check=cancel_check,
                progress_callback=report_persistence,
                performance=performance,
            )
        summary = dict(native_result.summary)
        native_performance = dict(native_result.performance)
        research_metrics = _native_research_metrics(native_result, initial_cash)
        final_equity = float(summary["final_equity"])
        run.status = "completed"
        run.finished_at = datetime.now(UTC)
        run.final_equity = final_equity
        archive_started = perf_counter()
        replay_manifest = archive.finish(run.id, runtime, options, descriptor["algorithm_revision"],
                                         manifest, benchmark_input, native_result)
        performance["replay_archive_finish_ms"] = round((perf_counter() - archive_started) * 1000.0, 3)
        run.summary_metrics = {
            **summary,
            "replay_manifest": replay_manifest,
            "replay_input_sha256": archive.input_digest,
            "total_transaction_cost": float(summary["total_fees"]) + float(summary["total_slippage"]),
            "pending_signal_count": 0,
            "execution_lag": "next_session_open",
            "research_data_fingerprint": prepared_dataset.get('content_sha256') if prepared_dataset else None,
            **({'event_risk': {'context_sha256': event_risk_context['sha256'],
                'snapshot_sha256': event_risk_context['snapshot']['sha256'],
                'policy': event_risk_context['policy']}} if event_risk_context else {}),
            "universe_size": len(manifest['instrument_ids']) if frozen_input_fingerprint is not None else len(symbols),
            "symbols_loaded": sorted(symbols),
            "strategy_type": runtime["strategy_type"],
            "cost_model": {
                "commission_bps": cost.commission_bps,
                "commission_min": cost.commission_min,
                "slippage_bps": cost.slippage_bps,
            },
            "benchmark_symbol": str(benchmark_symbol).upper() if benchmark_symbol else None,
            "persist_level": level,
            "available_details": _available_details(level),
            "support_resistance_materialization_id": str(materialization.id) if materialization else None,
            "support_resistance_cache_key": materialization.cache_key if materialization else None,
            "universe_membership": _native_universe_membership(native_result, policy),
            "delisting_zero_write_off": float(summary["delisting_zero_write_off"]),
            "kernel": kernel,
            **({"exploration": exploration} if exploration else {}),
            "performance": {
                **performance,
                "configured_intra_run_threads": configured_intra_run_threads,
                "effective_intra_run_threads": effective_intra_run_threads,
                "intra_run_threads": int(native_performance["thread_count"]),
                "parallel_trading_days": int(native_performance["parallel_sessions"]),
                "serial_trading_days": int(native_performance["serial_sessions"]),
                "native_warmup_ms": round(float(native_performance["warmup_ms"]), 3),
                "native_signal_generation_ms": round(
                    float(native_performance["signal_generation_ms"]),
                    3,
                ),
                "prepared_dataset_status": cache_status,
                "prepared_dataset_key": prepared_dataset_key(manifest),
                "rows_loaded": int(performance.get("rows_loaded", 0)),
                "trading_days": int(summary["trading_days"]),
                "signals_generated": int(summary["signal_count"]),
                "trades_generated": int(summary["trade_count"]),
                "detail_rows_inserted": persist_stats.total,
                "peak_rss_mb": round(_peak_rss_mb(), 3),
                "engine_total_ms": round((perf_counter() - started) * 1000.0, 3),
            },
            **research_metrics,
            **benchmark_summary,
            "metric_unavailable_reasons": {**research_metrics["metric_unavailable_reasons"],
                **benchmark_summary.get("metric_unavailable_reasons", {})},
        }
        if progress_callback is not None:
            progress_callback(
                {
                    "phase": "finalizing",
                    "trade_date": end_date.isoformat(),
                    "completed_days": len(session_dates),
                    "total_days": len(session_dates),
                    "percent": 99.0,
                    "finalizing_stage": "committing",
                    "completed_items": None,
                    "total_items": None,
                }
            )
        check_finalization_cancel()
        db.commit()
        if geometry is not None:
            geometry.publish_after_commit(db, run)
        db.refresh(run)
        return _completed_result(run)
    except Exception as exc:
        db.rollback()
        persistence_cancelled = isinstance(
            exc,
            (
                NativePersistenceCancelledError,
                SupportResistancePersistenceCancelledError,
            ),
        )
        failed = db.get(StrategyRun, run.id)
        if failed is not None:
            failed.status = (
                "cancelled"
                if isinstance(exc, BacktestCancelledError) or persistence_cancelled
                else "failed"
            )
            failed.finished_at = datetime.now(UTC)
            failed.error_message = str(exc)
            db.commit()
        if persistence_cancelled:
            raise BacktestCancelledError(str(exc)) from exc
        raise
    finally:
        if geometry is not None:
            geometry.close()
