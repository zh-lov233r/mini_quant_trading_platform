from __future__ import annotations

import hashlib

from . import _native
from ._native import (
    ABI_VERSION,
    BacktestCancelledError,
    BacktestSession,
    BUILD_ID,
    EVENT_RISK_POLICY_VERSION,
    DayResult,
    KERNEL_VERSION,
    KernelResult,
    PortfolioSignals,
    catalog,
    consume_exact_batch,
    create_backtest_session,
    daily_returns,
    evaluate_day,
    observe_market,
    opening_budget_scale,
    observation_history_length,
    normalize_strategy,
    run_backtest,
    support_resistance,
)

# Pin the loaded binary identity for the entire worker lifetime, including after a rebuild.
with open(_native.__file__, "rb") as _binary:
    BINARY_SHA256 = hashlib.file_digest(_binary, "sha256").hexdigest()

__all__ = [
    "BINARY_SHA256",
    "ABI_VERSION",
    "BacktestCancelledError",
    "BacktestSession",
    "BUILD_ID",
    "EVENT_RISK_POLICY_VERSION",
    "DayResult",
    "KERNEL_VERSION",
    "KernelResult",
    "PortfolioSignals",
    "catalog",
    "consume_exact_batch",
    "create_backtest_session",
    "evaluate_day",
    "observe_market",
    "opening_budget_scale",
    "observation_history_length",
    "normalize_strategy",
    "run_backtest",
    "support_resistance",
]
