# System Architecture

[中文](architecture.zh-CN.md) | [Documentation index](README.md)

The formal strategy catalog comes directly from native descriptors. There is one supported `StrategyType` contract; all creation, cloning, proposal, research, and execution boundaries reject unsupported types and invalid parameters. There is no persistent strategy readiness flag. New native modules must be implemented, tested, rebuilt, deployed, and registered before catalog inclusion. Strategy lifecycle status, research evidence, data completeness, and broker permissions keep their separate meanings.

This contract change removes `custom` and `engine_ready`; no database column or algorithm revision changes are required. Before adopting it against an existing database, use a read-only transaction to check unsupported strategies and their runs, signals, transactions, snapshots, allocations, research, pending jobs, and frozen scan plans. Unsupported records or incompatible task snapshots block that database upgrade until a separately authorized cleanup. Archiving alone is insufficient. There is no automatic migration or cleanup, and no Alembic workflow. Preserve a scoped backup before any later authorized cleanup; recover by restoring that backup and its matching code. Do not reset market data or invoke strategy deletion that can close broker positions.

## System Boundaries

The system has a FastAPI backend, a Next.js Pages Router frontend, and PostgreSQL persistence. Massive supplies market data. Alpaca is used only for paper-trading accounts and paper orders. Quant owns durable research; external Codex uses a narrow STDIO MCP profile. Signal Center remains independent.

```text
Massive -> EOD bars -> adjusted prices -> daily features
                                      -> strategy signals
                                      -> backtest runs and reports
                                      -> paper portfolios -> Alpaca paper orders

Codex -> STDIO MCP -> Topic / approved Plan / Step -> experiments
      <- bounded native evidence -> cited conclusion
```

The backend owns domain behavior and persistence. FastAPI routes stay thin. Frontend HTTP access lives under `frontend/src/api/`, while shared request and response shapes live under `frontend/src/types/`.

## Market Data and Feature Flow

1. Instruments identify securities independently of a display symbol.
2. `eod_bars` stores daily unadjusted market observations.
3. Corporate actions feed adjusted-price calculation.
4. `adjusted_prices` stores deliberately adjusted OHLC values.
5. `daily_features` stores the features consumed by strategy rules.

The daily catch-up pipeline checks missing EOD rows, synchronizes corporate actions, refreshes adjusted prices, and then refreshes features. The scheduler completeness gate requires every target-date EOD row to have a matching daily-feature row before any portfolio execution can start.

Adjusted and unadjusted prices are not interchangeable. A price-source change must be traced through signals, fills, positions, P&L, and benchmark curves.

## Strategy and Backtest Timing

Reusable strategy definitions and parameter normalization live in the strategy registry. Signal generation belongs in the strategy engine so backtests and paper trading share the same rules.

The daily timing model is:

```text
day T data closes -> day T signal is generated -> next valid session (T+1) opens -> fill at that session's open
```

Here `T+1` means the next valid market session, not the next calendar day. The fill reference is that session's opening price; it is never the T+1 close.

A signal must never use data that was unavailable at its signal timestamp. Runs, dates, symbols, signals, and fills must remain deterministically ordered. Costs, slippage, commissions, missing sessions, corporate actions, inactive instruments, and partial or fractional fills are part of execution correctness.

Backtests persist `StrategyRun`, `Signal`, `Transaction`, and `PortfolioSnapshot` evidence. Research experiments create ordinary backtest runs for their trials rather than maintaining a second execution engine.

The `support_resistance` handler adds a causal stateful detector shared with paper signals. It evaluates T against T-1-frozen confirmed-Pivot/ATR zones. Sparse shared materializations store only zone membership, role, or status changes; run links and events remain separate so deleting a run does not delete cache evidence used by another run. Source revision fingerprints prevent adjusted-price or daily-feature corrections from silently reusing stale zones.

## Paper Trading and Scheduler

A `PaperTradingAccount` can own multiple `StrategyPortfolio` records. Each portfolio has one or more `StrategyAllocation` records that refer to strategies and capital settings.

The scheduler:

1. Uses `America/New_York` to resolve the intended US trade date.
2. Waits for the daily-feature completeness gate.
3. Waits until `PAPER_TRADING_SCHEDULER_RUN_TIME_NY`.
4. Selects active portfolios and allocations with `auto_run_enabled=true`.
5. Preserves idempotency for `portfolio + trade_date + trigger` and broker client-order IDs.

Alpaca paper orders still mutate remote order, position, and buying-power state. Local development and research development must set both scheduler enablement and order submission to `false` unless that external action is explicitly intended.

## Research and MCP



`ResearchTopic -> ResearchPlan(revision) -> ResearchStep -> ResearchExperiment -> ExperimentRound -> ExperimentCandidate -> ExperimentTrial -> StrategyRun`. Each planning or analysis request is a versioned `AITask`; conclusions, evidence references, operation idempotency and audit records live in PostgreSQL.

Approval freezes normalized strategy parameters, strategy and native algorithm revisions, basket membership (or explicit historical selection policy), dates and budgets. Approved plans are immutable, including a database trigger. Parameter, scope or budget changes require a new plan revision and approval after active work is finished or cancelled. Native algorithm changes block execution until re-approval.

Write operations require an idempotency key and persist a canonical request hash in the same transaction as the result. Reusing a key with different inputs fails. Topic locks serialize approval, AI callbacks, cancellation and budget expansion. A stale task version or a cancelled task cannot write back. Jobs return their durable ID before computation; client disconnection does not cancel them.


## Contract and Schema Changes

API work must follow the complete path:

```text
database/model -> service -> FastAPI schema/route -> apps/openapi.yaml
-> frontend type -> frontend API client -> page/component
```

This repository has no Alembic workflow. Schema changes must keep ORM models and creation SQL aligned and must document target database, compatibility, rollout, backup, and recovery risks before an apply operation.
