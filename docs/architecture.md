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
4. `eod_bars` stores forward-adjusted OHLC in the `*_fa` columns. A missing adjusted value falls back to its `*_u` counterpart.
5. `daily_features` stores the features consumed by strategy rules.

The daily catch-up pipeline checks missing EOD rows, synchronizes corporate actions, refreshes adjusted prices, and then refreshes features. The scheduler completeness gate requires every target-date EOD row to have a matching daily-feature row before any portfolio execution can start.

Adjusted and unadjusted prices are not interchangeable. A price-source change must be traced through signals, fills, positions, P&L, and benchmark curves.

### Missing ex-date quotes

For reviewed splits, reverse splits and stock dividends, the [price writer](../backend/utils/backfill_adjusted_prices.py) compounds share factors in each interval between observed quotes. An action strictly after the earlier quote and through the later quote affects the forward prices before the gap and backward prices from the later quote onward. This creates no synthetic bar. Actions at or before the first quote, or after the latest quote, have no observed crossing. Position changes retain their original ex-date. The calculation leaves raw prices and volume unchanged.

If an action lacks an ex-date quote and that interval contains a cash distribution, stop for review of the prior close and distribution units. Directly observed same-day split and dividend events retain their reviewed treatment. No scheduler gate or order timing changes. Before refreshing stored data, audit affected instruments and dates with the existing read-only controls. Follow the backup, authorization, feature refresh and cache invalidation requirements below.

### Reviewed US price adjustments

The [price writer](../backend/utils/backfill_adjusted_prices.py) and [Windows recovery preview](../backend/utils/recover_windows_market.py) apply the following USD exceptions **after** the corporate-action review gate. They leave vendor actions, raw bars, instrument identities, positions and broker records intact.

| Stored share-class FIGI | Scope and evidence | Price treatment |
| --- | --- | --- |
| FISV `BBG001S5R6Q4` | 2021-10-04, [Frank's International](https://www.sec.gov/Archives/edgar/data/1575828/000119312521289897/d181309dex991.htm) | Exclude the 6-to-1 reverse split sourced solely from FI. |
| `BBG005ZVDK57` | [Barrick GOLD](https://www.barrick.com/English/news/news-details/2019/Barrick-to-Announce-Q4-2018-Results-on-February-13-Preliminary-Q4-Production-Results-on-January-21/default.aspx) from 2019-01-02 through 2025-05-08, before the [change to B](https://www.barrick.com/English/news/news-details/2025/barrick-Is-now-B-on-the-NYSE/default.aspx) | Keep GOLD cash dividends. Exclude [AMRK](https://www.sec.gov/Archives/edgar/data/1591588/000095017023002032/amrk-20221231.htm) cash dividends and the 2022-06-07 stock dividend (1 to 2) by source. Stop on other distributions or mixed sources. No automatic stitching across identities. |
| HON `BBG001S5X1N1` | 2026-06-29, [HONA distribution](https://www.sec.gov/Archives/edgar/data/773840/000077384026000080/hon-20260615.htm) and [reverse split](https://investor.honeywell.com/reverse-stock-split) | Use 0.5 HONA (`BBG020QYV2Q7`) at the raw USD 230 open per old HON share, then combine two old shares into one. |
| CTVA `BBG00BN969D0` | 2026-10-01, [VYLR distribution](https://www.sec.gov/Archives/edgar/data/30554/000119312526391369/d71834d8k.htm) | Use one VYLR (`BBG024W5VJF0`) at the raw USD 66 open per old CTVA share. |

The spin-off value is a historical cash-equivalent estimate using the child's local ex-date `open_u`. It cannot be observed before that open and does not model keeping the child shares. With prior raw close `P`, the factors are `2 × (P − 115) / P` for HON and `(P − 66) / P` for CTVA. Forward prices multiply earlier bars by this factor. Full mode also divides prices from the event onward by it for backward adjustment. For a series spanning the event, check both securities' dated primary symbols and FIGIs, ex-date bars, child opening price and concurrent actions. Changes require review before proceeding. Audit with `--dry-run` and follow the refresh controls below before rebuilding prices and dependent features.

### Listing dates and daily indicators

The [daily feature writer](../backend/utils/backfill_daily_features.py) keeps a row for each bar. When `instruments.listed_at` is known, the first bar on or after that date starts a new history for returns, moving averages, RSI, ATR, liquidity and other rolling calculations. Signal Center excludes earlier history and previous indicator values. An incremental calculation reads the full prefix through the requested end date and writes only the requested range. A 200-day SMA needs 200 closes from the same segment. A constant 5-, 10- or 20-close window has zero dispersion, so its Z-score is `NULL`. Dollar volume uses unadjusted close and volume.

Deploying code leaves stored features and frozen research inputs unchanged. A calculation change alone does not mark rows stale for `--repair-stale`. Before a historical refresh, verify the database, instrument IDs, dates and row counts read-only, obtain authorization and back up the affected data. Use the exclusive maintenance window to invalidate derived caches and rebuild through the latest bar from the first affected date. Check coverage and sample indicators before publishing. To recover, restore the matching backup and code. This requires no schema migration, broker access or change to next-session fills.

## Strategy and Backtest Timing

Reusable strategy definitions and parameter normalization live in the strategy registry. Signal generation belongs in the strategy engine so backtests and paper trading share the same rules.

The daily timing model is:

```text
day T data closes -> day T signal is generated -> next valid session (T+1) opens -> fill at that session's open
```

Here `T+1` means the next valid market session, not the next calendar day. The fill reference is that session's opening price; it is never the T+1 close.

A signal must never use data that was unavailable at its signal timestamp. Runs, dates, symbols, signals, and fills must remain deterministically ordered. Costs, slippage, commissions, missing sessions, corporate actions, inactive instruments, and partial or fractional fills are part of execution correctness.

Backtests persist `StrategyRun`, `Signal`, `Transaction`, and `PortfolioSnapshot` evidence. Research experiments create ordinary backtest runs for their trials rather than maintaining a second execution engine.

The `support_resistance` handler adds a causal stateful detector shared with paper signals. It evaluates T against T-1-frozen confirmed-Pivot/ATR zones. Sparse shared materializations store only zone membership, role, or status changes; run links and events remain separate so deleting a run does not delete cache evidence used by another run. Frozen research keys include a verified input fingerprint. Ordinary backtests and paper signals rely on maintenance invalidation. When adjusted prices or daily features change, use the maintenance window to invalidate stored zones and the prepared input cache before reuse.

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
