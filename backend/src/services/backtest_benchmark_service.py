"""Frozen benchmark inputs and the daily statistics shared by backtest runtimes."""
from datetime import UTC, date, datetime
import hashlib
import json
import math
import statistics
from zoneinfo import ZoneInfo

from sqlalchemy import text

from src.services.backtest_universe_service import resolve_backtest_universe


class BenchmarkDataError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def load_benchmark_input(db, symbol, start_date, end_date, *, windows=None,
        expected_dates=None, instrument_id=None):
    """Read strict adjusted closes without filling gaps or adding tradable members."""
    symbol = str(symbol).strip().upper()
    windows = sorted(set(windows or [(start_date, end_date)]))
    if not symbol or any(not start_date <= first <= last <= end_date for first, last in windows):
        raise BenchmarkDataError("benchmark_data_invalid", "Benchmark windows must be within the requested range")
    if instrument_id is None:
        resolved = resolve_backtest_universe(db, [symbol], start_date=start_date, end_date=end_date)
        if len(resolved.instrument_ids) != 1:
            raise BenchmarkDataError("benchmark_identity_ambiguous", "Benchmark must resolve to exactly one instrument")
        instrument_id = resolved.instrument_ids[0]
    closes = {}
    for first, last in windows:
        rows = db.execute(text("""
            SELECT dt_ny, close_fa FROM eod_bars
            WHERE instrument_id = :instrument_id AND dt_ny BETWEEN :start_date AND :end_date
            ORDER BY dt_ny
        """), {"instrument_id": instrument_id, "start_date": first, "end_date": last}).mappings()
        for row in rows:
            value = row["close_fa"]
            if value is None or not math.isfinite(float(value)) or float(value) <= 0:
                raise BenchmarkDataError("benchmark_data_invalid", f"Benchmark adjusted close is invalid on {row['dt_ny']}")
            closes[row["dt_ny"].isoformat()] = float(value)
    if not closes:
        raise BenchmarkDataError("benchmark_data_incomplete", "Benchmark has no adjusted closes in the requested windows")
    result = {"symbol": symbol, "instrument_id": int(instrument_id),
        "source": "eod_bars.close_fa", "price_basis": "forward_adjusted_close",
        "date_range": [start_date.isoformat(), end_date.isoformat()],
        "windows": [[first.isoformat(), last.isoformat()] for first, last in windows],
        "closes": [[day, value] for day, value in sorted(closes.items())]}
    result["data_sha256"] = hashlib.sha256(json.dumps(result, sort_keys=True, separators=(",", ":"),
        allow_nan=False).encode()).hexdigest()
    if expected_dates is not None:
        validate_benchmark_coverage(result, expected_dates)
    return result


def validate_benchmark_coverage(benchmark, expected_dates):
    available = {date.fromisoformat(day) for day, _ in benchmark["closes"]}
    missing = sorted(set(expected_dates) - available)
    if missing:
        raise BenchmarkDataError("benchmark_data_incomplete",
            f"Benchmark is missing {len(missing)} required sessions; first missing date: {missing[0]}")


def equity_statistics(equity_points, initial_cash):
    """Preserve the platform's population-deviation, 252-session metric definitions."""
    returns = [(current / previous) - 1.0 for previous, current in zip(equity_points, equity_points[1:]) if previous > 0]
    reasons = {}
    sharpe = sortino = None
    if len(returns) > 1:
        deviation = statistics.pstdev(returns)
        if deviation > 0:
            sharpe = statistics.mean(returns) / deviation * math.sqrt(252)
        else:
            reasons["sharpe"] = "zero_return_variance"
        downside = [value for value in returns if value < 0]
        if len(downside) > 1:
            downside_deviation = statistics.pstdev(downside)
            if downside_deviation > 0:
                sortino = statistics.mean(returns) / downside_deviation * math.sqrt(252)
            else:
                reasons["sortino"] = "zero_downside_variance"
        else:
            reasons["sortino"] = "insufficient_downside_observations"
    else:
        reasons.update(sharpe="insufficient_return_observations", sortino="insufficient_return_observations")
    annualized_return = None
    if equity_points and equity_points[-1] <= 0:
        reasons["annualized_return"] = "nonpositive_terminal_equity"
    elif equity_points and initial_cash > 0:
        annualized_return = (equity_points[-1] / initial_cash) ** (252 / max(len(equity_points) - 1, 1)) - 1
    else:
        reasons["annualized_return"] = "no_equity_observations"
    return {"annualized_return": annualized_return, "sharpe": sharpe, "sortino": sortino,
        "metric_unavailable_reasons": reasons}


def benchmark_metrics(benchmark, result, initial_cash):
    """Return formal metrics and per-snapshot values from the same frozen closes."""
    timestamps = [datetime.fromtimestamp(int(value) / 1_000_000, UTC) for value in result.equity["timestamp_us"]]
    dates = [ts.astimezone(ZoneInfo("America/New_York")).date() for ts in timestamps]
    if not dates:
        raise BenchmarkDataError("benchmark_data_incomplete", "Benchmark comparison requires strategy equity sessions")
    validate_benchmark_coverage(benchmark, dates)
    close_by_date = dict(benchmark["closes"])
    closes = [float(close_by_date[day.isoformat()]) for day in dates]
    if any(not math.isfinite(value) or value <= 0 for value in closes):
        raise BenchmarkDataError("benchmark_data_invalid", "Frozen benchmark closes must be finite and positive")
    equity = [float(initial_cash) * close / closes[0] for close in closes]
    stats = equity_statistics(equity, initial_cash)
    peak = float(initial_cash)
    max_drawdown = 0.0
    curve, snapshots = [], {}
    symbol = benchmark["symbol"]
    for ts, close, value, strategy_equity in zip(timestamps, closes, equity, result.equity["equity"], strict=True):
        peak = max(peak, value)
        max_drawdown = max(max_drawdown, (peak - value) / peak)
        rate = value / initial_cash - 1
        curve.append({"ts": ts.isoformat(), "symbol": symbol, "close": close, "equity": value, "return": rate})
        snapshots[int(ts.timestamp() * 1_000_000)] = {"benchmark_symbol": symbol,
            "benchmark_close": close, "benchmark_equity": value, "benchmark_return": rate,
            "benchmark_excess_return": float(strategy_equity) / initial_cash - 1 - rate}
    total_return = equity[-1] / initial_cash - 1
    metrics = {"benchmark_symbol": symbol, "benchmark_points": len(curve),
        "benchmark_initial_close": closes[0], "benchmark_final_close": closes[-1],
        "benchmark_final_equity": equity[-1], "benchmark_total_return": total_return,
        "benchmark_annualized_return": stats["annualized_return"], "benchmark_sharpe": stats["sharpe"],
        "benchmark_max_drawdown": max_drawdown,
        "excess_return": float(result.summary["total_return"]) - total_return,
        "benchmark_source": {key: value for key, value in benchmark.items() if key != "closes"},
        "comparison_curves": {symbol: curve},
        "metric_unavailable_reasons": {"benchmark_" + key: value for key, value in
            stats["metric_unavailable_reasons"].items() if key != "sortino"}}
    return metrics, snapshots
