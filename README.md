# Quant Trading System

[中文文档](README.zh-CN.md)

[Strategy versions](docs/strategy-versions.md) share a family sequence across branches, three-way merges, tags and reverts. Formally verified drafts need human admission to `main` and a separate publication decision to switch following plans. Review the new tables, current flag default and replay archives in [schema operations](docs/research-operations.md) before upgrading.

- [Signal Center: US/A-share daily market buy signals, snapshot charts, email and retention](docs/signal-center.md)

Signal Center defaults to a manual scan; check **Create scheduled task** for daily operation. Filter scan strategies by type and choose recorded email addresses or enter new ones.

Daily signal tasks follow the selected strategy families' explicitly current versions and freeze their parameters at enqueue. After each market's validated close data is ready, results group passing bullish signals into one row per stock with independent strategy evidence and frozen K-line charts. New tasks default to 20 complete trading sessions of retention. Existing fixed-version/basket tasks keep their settings. Data maintenance, valid strategy algorithm identities, worker and SMTP configuration are prerequisites; this feature does not place orders.

A full-stack quant trading system for equity strategy research and execution, covering strategy definition, feature data preparation, backtesting, paper trading, portfolio allocation, and scheduled Alpaca paper-order execution.

The repository currently has two main parts:

- `backend`: FastAPI + SQLAlchemy + PostgreSQL for strategies, backtests, market data, paper accounts, portfolio allocation, and scheduling
- `frontend`: Next.js UI for strategy management, backtest inspection, basket management, portfolio configuration, and paper trading workflows

The formal catalog contains only implemented, tested, deployed, and natively registered strategy categories. New algorithms stay in development/research until registration; stored-only JSON/DSL placeholders are no longer strategy types. Existing categories still support advanced JSON parameter editing. Registration does not establish effectiveness or profitability; successful parameter validation does not establish market-data completeness or Paper Trading permission. Draft/active/archived lifecycle semantics remain separate from input validation.

## Core Features

The project center connects research, independent strategy-version references, Paper deployments and lessons. New Portfolios always save as non-running drafts; shared knowledge requires human review before automatic research retrieval. See [project center and deployments](docs/project-center.md) and [shared knowledge](docs/knowledge-library.md). Existing databases require an explicit upgrade; page reads do not alter schemas.

- Strategy management
  - Create, inspect, update, and archive strategies
  - Start from a guided `/strategies/new` hub: hand-configure an existing engine strategy in five steps, or hand off to Agent research for an existing category or new algorithm
  - Manual creation validates and normalizes the payload before persistence and always saves a `draft`; it does not activate a portfolio, create an allocation, start scheduling, or submit an order
  - **Copy as independent strategy** preloads parameters, locks the source type and saves a v1 draft in a new family. Use **Create version** to adjust parameters within the same family.
  - Expose a strategy catalog and normalized runtime payloads; the shared C++ descriptor registry is the single source for defaults, JSON Schema, required features, history windows, validation, and algorithm revisions
  - Current strategy types include `trend`, `mean_reversion`, `momentum_breakout`, `island_reversal`, `double_bottom`, `head_shoulders_bottom`, `rounded_bottom`, `v_reversal`, `support_resistance`
  - The five bottom-reversal categories use cumulative 20% / 50% / 100% staged entries; see [Bottom-reversal strategies](docs/bottom-reversal-strategies.md)
  - All nine registered strategies execute only through the shared C++ kernel
  - `momentum_breakout` uses existing forward-adjusted-when-available daily close, SMA20, 20-day return, and volume features; day-T close signals fill at the next valid session (T+1) open

- Market data and feature engineering
  - Maintain instruments, EOD bars, adjusted prices, and daily features
  - Backfill historical and missing market data from Massive
  - Idempotently import Shanghai, Shenzhen, and Beijing A-share daily bars, adjustment factors, broad-market indices, and backtest features from Tushare into PostgreSQL; see [Tushare A-share data](docs/tushare-a-share-data.md)
  - Run the daily catch-up inside an exclusive maintenance window that drains backtests/research, invalidates derived caches before writes, and stays blocked after failure

- Backtesting
  - Generate signals from strategy parameters plus `daily_features`
  - Queue manual and research runs in PostgreSQL and execute them with an independent worker
  - Choose `summary`, `trades`, or `full` persistence; manual runs default to `full`
  - Plan the read-only correctness/screening funnel with `make benchmark-backtests BENCHMARK_ARGS="plan"`; write benchmarks require explicit `--apply` and the safety gates in the performance guide
  - Resolve stable instrument identity and stream calendar-year, full-universe v6 PreparedDataset chunks through a depth-one producer/consumer pipeline for manual, research, and verification runs; warm hits open directly and corrupt caches rebuild atomically
  - Load summary, downsampled equity, signals, and transactions through incremental APIs
  - Execute every strategy run through the stateful in-process C++20 `BacktestSession`; typed details, shared Support/Resistance lifecycle events, run decision events, links, and the final summary publish in one database transaction
  - Rank same-strategy BUY signals by a frozen day-T strength score before next-valid-session (T+1) open fills; see [Signal strength](docs/signal-strength.md)

- Paper trading
  - Support multiple Alpaca paper accounts
  - Support multiple strategy portfolios under one paper account
  - Support strategy allocation, capital base, fractional trading, and auto-run flags
  - Support single-strategy and multi-strategy paper trading
  - Convert Paper history into an in-memory PreparedDataset v6 and call native `evaluate_day(dataset_day, strategy, portfolio_state)`, sharing the same rules and canonical metadata as backtests; broker queries, idempotent orders, sleeve isolation, and next-valid-session-open quote validation remain in Python
  - Support real paper-order submission to Alpaca

- Daily scheduler
  - Automatically starts the paper-trading scheduler when the backend boots
  - Runs only after `daily_features` are fully materialized for the target trade date
  - Runs only active allocations with `auto_run_enabled=true`
  - Can run in dry-run mode or submit real Alpaca paper orders

- Agent-assisted strategy research
  - Includes `support_resistance` research with frozen support-bounce zones, channel/risk filters, and qualifying repeated entries after exit in the same zone
  - Separates stock phases from four-regime classification. Close breaks or structural conflicts reset the whole phase.
  - [Detector revision 16](docs/support-resistance-strategy.md) sizes new zones using the time-weighted median ATR14 of member pivots. Bounce confirmation and trade risk still use signal-day ATR14.

Research now uses Quant-owned Topics, approved immutable Plans, an independent research worker and platform or external Codex analysis over STDIO MCP. Signal Center remains independent. See [Research](docs/research-experiments.md), [MCP](docs/quant-mcp.md), and [rollout](docs/research-operations.md).

Exhaustive search offers automatic routing, CPU only, and CPU/GPU ledger verification. Automatic routing currently uses CPU. Verification adapts account batches to the workload. CUDA retains the current market and indicator chunk in VRAM and generates batched signals for nine US and A-share strategies. The CPU maintains historical patterns and support/resistance zones. CUDA keeps balances and positions across sessions and replays blocks of orders. The engine checks each signal row, fill, daily valuation and drawdown, then compares the full native ledger. CPU results remain authoritative. Rebuild the local native package as described in [exact backtests and device verification](docs/backtest-performance.md).

Batch research supports exhaustive search and GPU screening. The default review multiplier is 8. Screening considers training returns, rolling performance, drawdown and signal group coverage. For eligible small mean-reversion grids, exploration combines event frequency, 20-session excess and rolling performance. The other eight strategies select by training return, quality and differences within each window. Small mean-reversion grids give additional review coverage to high- and low-frequency signal groups. All nine strategies can refine ordering with non-overlapping input and target windows inside training. For US training periods starting in 2024 or later, separate top-K and outright winner estimates use strategy and market regime at the training cutoff. Cross-year mean reversion in a range also spreads selections across parameter values. Benchmarks track unique winners at review and selection. Historical confidence and local parameter stability are diagnostics only. The benchmark also compares a simulated shortlist. Only approved formal trials determine ranking. See [screening rules and CPU, RAM and GPU profiling](docs/research-experiments.md).

## Tech Stack

- Backend
  - FastAPI
  - SQLAlchemy 2.x
  - PostgreSQL
  - C++20 / pybind11 / NumPy buffer protocol
  - Requests / Psycopg 3

- Frontend
  - Next.js 15
  - React 18
  - TypeScript
  - Axios

- Broker / Data
  - Alpaca paper trading API
  - Massive market data
  - Tushare A-share daily bars, adjustment factors, Shanghai Composite, and Shenzhen Component

## Project Structure

```text
.
├── backend/
│   ├── src/
│   │   ├── api/          # FastAPI routers
│   │   ├── core/         # DB, config, and app wiring
│   │   ├── models/       # ORM tables
│   │   └── services/     # Strategy engine, backtests, paper trading, scheduler, etc.
│   ├── tests/            # Backend unit tests currently in the repo
│   ├── utils/            # Schema setup, backfills, feature refresh, repair scripts
│   ├── requirements.txt
│   └── Dockerfile
├── frontend/
│   ├── src/components/   # Shared UI components
│   ├── src/pages/        # Next.js pages
│   ├── package.json
│   └── Dockerfile
├── apps/openapi.yaml     # API spec / reference document
├── docs/                 # Architecture, research, and integration guides
├── data/                 # Local data files
├── logs/                 # Backfill and scheduled-task logs
├── docker-compose.yml
├── Makefile
├── README.md
└── README.zh-CN.md
```

## Frontend Pages

Business pages support a top workspace tab strip: navigation and detail links open or reuse tabs, switching preserves inputs, filters and scroll positions, and reload restores the tab list with lazy page loading. Closing unsaved work requires confirmation. Hidden tabs pause polling; closing a tab does not cancel backend tasks. Tighter outer spacing gives tables and charts the available width and conversations the remaining height. See the [frontend design guide](docs/frontend-design.md#workspace-tabs-and-available-space) for behavior and draft recovery limits.

Each project in the research sidebar expands independently. Browsing the tree keeps the current conversation open. **Recent conversations** below the tree lists visits across projects in the order you opened them in this browser. The upper-right control toggles details. **Add context** supports removal and combined strategy-category, added-status, version and creation-date filters. Removing material leaves past messages and approved tasks intact.

**New conversation** starts independently by default. **New conversation in this project** assigns it immediately. **All conversations** filters by project, independent status and research state. Search covers project names, titles, questions and visible chat text. Archived records are hidden by default. **Locate current** returns to the open entry. Promotion keeps its identity and history. Overview, evidence, activity and conclusions load on demand with pagination and retry.

The standalone [design preview](http://localhost:3000/design-preview) demonstrates a dense research terminal, interactive controls, and loading/empty/error states in Chinese and English. It uses fixed sample data: searches, sorting, selection, and new sample topics stay in page memory and reset on refresh. It makes no business API calls, starts no research or orders, and omits global market-data widgets. It shares the production tokens and controls documented in the [frontend design guide](docs/frontend-design.md).

The frontend currently includes:

- `/` Home shows recent research, recent runs grouped by experiment, pending reviews and active tasks. Research and verification runs open a topic split. Manual runs open the backtest workspace. Home shows the last activity time and a labeled status icon for each research item. The active task list refreshes every 5 seconds while busy and every 30 seconds while idle. Returning to the page refreshes it immediately. In the task center at `/backtest-tasks`, actions remain visible when scrolling horizontally. Open More actions to delete an eligible task and confirm the deletion.
- `/dashboard`
- `/strategies` lists [strategy families and versions](docs/strategy-versions.md). Search historical names or filter by category and research origin. Each row shows the current version and version count. Open a version to inspect its evidence, fixed references and the signal plans affected by a current-version switch.
- `/strategies/new`
- `/strategies/[strategyId]`
- `/backtests`
- `/backtest-tasks`
- `/backtests/[runId]`
- `/stock-baskets`
- `/strategy-allocations`
- `/paper-trading`
- `/paper-trading/portfolios/[portfolioId]`
- `/research`
- `/research/[topicId]`
- `/research/experiments/[experimentId]`

All business pages use the [dense terminal design language](docs/frontend-design.md). Customize the primary navigation by ordering, pinning, hiding or restoring entries. Its icon rail keeps every visible destination. Research and backtests each have a collapsible, resizable directory. Open Manage manual runs to search or delete manual runs. Strategy and paper trading panels stack as the content area narrows. In short windows, scroll down to reach research messages and controls. There is no fixed right context rail. Page-specific configuration, creation, identity, and risk details open through clearly labeled, keyboard-accessible dialogs, which become full-screen below 768px. Important progress, validation, broker warnings remain visible in the main page. All short enum and pagination selectors use one dark, cyan-accented Radix option panel instead of an operating-system menu, with consistent keyboard, hover, focus, invalid, disabled, and mobile states. Strategy, basket, and portfolio entity selectors in Backtests and Paper Trading remain searchable and keyboard navigable while retaining the existing request values. The dashboard omits the duplicated risk/action and daily TODO cards; new backtests start from the upper-right workbench action, while strategy-library and strategy-detail backtest links open the same dialog with the current registered strategy preselected. The result list supports strategy or basket search plus strategy-category and run-status filters. It shows 10 runs per page by default with selectable page sizes and centered previous/next controls, and each result table row uses the category label with a small color dot. Terminal manual runs can be deleted individually after confirmation; the dialog closes immediately, deletion continues in the background, and a viewport-fixed upper-center notification appears only after success or failure before fading out automatically. Queued and running runs remain protected, while research and verification runs are managed only from their owning experiment. Strategy creation keeps category labels and uses cyan for selection. Backtest detail loads market-appropriate comparison curves independently from the compact summary and equity payloads: A-share runs use Shanghai Composite and Shenzhen Component, while other runs use SPY and QQQ. It removes the raw summary-metric list and limits latest positions to quantity, average cost, closing price, and market value. Dense tables support sorting, filtering, column visibility, resizing, and explicit client/server pagination; they preserve semantic tables for smaller results and virtualize only result sets of 200 rows or more. Detail-page columns collapse to a single column on narrow screens, and compact metric cards stack when their container becomes too narrow so labels, monetary values, and technical fields remain fully readable. Development and production builds use separate Next.js output directories so a verification build cannot invalidate the active development server.

Position lifecycles use New York trading dates. Open rows distinguish period-end valuation from actual sell fills. SR audit data loads directly for the visible candle window, independently of initial signal pagination; identical completed requests are reused and candles remain interactive while loading. The lifecycle chart does not draw regime backgrounds or entry channels.

Backtest detail uses three sibling sections: Backtest Overview, Equity Curve, and Backtest Review Workbench. Each section has a single outer surface; the four primary metrics share one row, while metadata, curve statistics, lifecycle details, and ending positions use spacing and separators instead of nested cards. Latest Snapshot remains collapsed initially. The overview stays readable while the equity curve loads, fails, or has too few points. Metrics wrap on phones, and wide tables scroll within their own area.

Backtest detail groups per-symbol PnL, signal-strength ranking, lifecycles, transactions, and latest positions into one review workbench with tab navigation and opens on Lifecycles first. The lifecycle tab starts directly with one integrated metrics/filter/count toolbar; it omits the repeated section heading and explanatory note. Its content area scrolls independently while preserving each module's existing filters, sorting, pagination, and expansion controls; only clicking the lifecycle summary row (or pressing Enter / Space while it is focused) toggles expansion. Detail text, chart interactions, whitespace and dragging never collapse it. When you change the number of trading days shown before entry or after a closed trade’s exit, the lifecycle chart stays visible and the workbench keeps its scroll position. Once candles for the selected range are ready, the time axis fits the available dates and the price axis fits the candles’ highs and lows. While that range stays selected, chart updates preserve your manual zoom. Lifecycle charts place every colored event dot and buy/sell arrow in the price pane gutters, with dashed leaders to the corresponding candles so neither candles nor volume bars are obscured; adjacent labels automatically switch sides or lanes to avoid overlap.

SR lifecycle charts default to zones explicitly linked to the trade: its frozen entry zone and channel boundaries, plus matched exit evidence (exit-regime boundaries only for downtrend exits). “Show all zones” reveals the current window's remaining zones without guessing missing associations. Faint dashed segments are explicitly retrospective fits from the earliest member Pivot to confirmation; solid segments are immutable active geometry and stop at phase end. Geometry is clipped to the chosen window and never stitched across phases. Hover highlights one zone and its fixed Pivots/recorded touches; click pins details, Escape or blank space clears them, and the zone selector supports keyboard/touch and ambiguous-edge switching. Off-window Pivots are listed by date only. Hover neither fetches data nor recreates the chart or resets zoom. See [SR strategy and safe cleanup](docs/support-resistance-strategy.md) for timing, repeated trading, cache revisions, and exact-ID backup/restore requirements.

Backtest deletion uses the same accessible workspace dialog as the rest of the platform, with an explicit retained-data warning and separate cancel/danger actions instead of the browser's native confirmation box.

Workspace controls and floating surfaces use 120ms feedback, with no card lift or staggered page entrance. Loading feedback remains available. Reduced motion disables animation and smooth scrolling. Dialogs restore focus and page scrolling, and action notices retain their existing lifetime. All business workspaces, including research and its Portal content, share the root dark palette and semantic status colors. Charts and legends share teal strategy equity, blue/orange benchmarks, green/pink buy/sell fills, and blue/amber buy/sell signals; strategy-category identities remain unchanged. Equity and candlestick charts scroll the page until clicked, tapped, or focused and selected with Enter/Space; Escape, clicking or focusing outside the chart, or browser-window blur restores page scrolling while retaining its viewport. This presentation migration does not change requests, financial calculations or trading permissions.

Saved baskets support editing names, descriptions, symbols and status (`PUT /api/stock-baskets/{basket_id}`) while preserving identity and historical backtest snapshots. Each editable basket row has an Edit action. Creation and editing use short ticker/company search, single-ticker addition, market/industry/market-cap screening and a 20-row selected list; the complete ticker textarea no longer exists. Bulk matches require explicit confirmation and append with deduplication. Closing without saving discards the draft; description input does not rerender the memoized selector. Both system baskets are read-only. Create a separate basket to customize membership. See [Stock basket screening](docs/stock-basket-screening.md) for data units, manual refresh and approved schema rollout. Strategy creation and cloning configure trading logic only and do not select a stock scope. The definition and review steps omit the redundant Stock Scope and Initial Status cards; the payload still saves a Draft and each manual backtest still requires a basket. Every new manual backtest must choose a saved basket; the selected membership is copied into the run snapshot. In the start-backtest dialog, cards in the same row align their controls, and selecting a basket updates the editable benchmark to `000001.SH` for A-shares or `SPY` for US stocks. The backtest workbench filters results and basket choices by A-share / US market; result market is resolved from the run snapshot, not the current basket name. Task-center total duration runs from execution start through persistence completion, excluding queue wait; missing timestamps display a dash rather than an estimate. The market viewer entry sits at the sidebar bottom (icon-only when collapsed, bottom-left on mobile), with its panel opening from the workspace left edge.

Percentage parameters display and accept percentages (enter 10 for 10%, 0.5 for 0.5%) while persistence retains fractional ratios. Number and percentage fields may remain blank while being edited and report validation instead of immediately replacing a cleared value with zero. Return metrics retain necessary decimal precision; ATR, volume multiples, bps and raw JSON remain unconverted. Overview strategy evidence/backtest activity and research category choices reuse strategy-library colors. SR Pivot annotations appear only for the hovered or pinned zone and represent retrospective fitting evidence, not signals available on the extremum date.

The display changes do not alter execution timing or broker state. Stock screening additionally requires the explicitly approved `instrument_market_caps` table; other display changes require no schema update. There is no Alembic workflow and no database reset is performed.

## Backend API Modules

The main route groups currently include:

- `/api/strategies`
- `/api/backtests`
- `/api/backtests/tasks`
- `/api/research/worker-status`
- `/api/market-data`
- `/api/stock-baskets`
- `/api/stock-baskets/{basket_id}/history`
- `/api/strategy-allocations`
- `/api/paper-accounts`
- `/api/strategy-portfolios`
- `/api/paper-trading`
- `/api/research`

System baskets update after market validation. Verified same-class renames update custom lists with an audit trail. Frozen snapshots remain intact. Unresolved mergers block affected runs. Install the additional tables before deployment and supply `expected_updated_at` on edits. See [publication, halts and recovery](docs/stock-basket-screening.md). The Windows prepared dataset cache reads immutable arrays so file mappings cannot prevent replacement. Install portalocker and Windows psutil from `backend/requirements.txt` in the repository environment.


Backtests are not executed by the Web process. Full-platform commands supervise a lightweight manager and restart it two seconds after an unexpected exit; the manager starts a spawn-based process worker only while durable queued jobs exist. `BACKTEST_WORKER_CONCURRENCY` accepts `1` through `4` and defaults to `2`. With `3` or `4`, the worker checks available memory before claiming another job. With `1` or `2`, capacity stays fixed. `BACKTEST_INTRA_RUN_THREADS` accepts `1` through `16` and defaults to `4`, subject to the CPU limit. This setting is a ceiling. For up to 512 instruments in the input manifest, trend, mean reversion, momentum breakout and V reversal use one thread per run. Trading days remain serial. The reusable native thread pool evaluates same-day instruments in parallel when the row threshold is met. Both settings require a backend/manager restart after changes. `GET /api/backtests/worker-status` reports automation health, process capacity, current `available_slots` and configured/effective per-run threads. The task center displays “processes × threads/run.” The list page and task center show structured phase, percentage, and finalization item progress; backtest details omit the top execution-progress panel, and Latest Snapshot within Backtest Overview starts collapsed and can be expanded by clicking its heading or using the keyboard. The `/backtest-tasks` workbench combines manual runs, research trials, and verification jobs without replacing either queue; its paired research/backtest health cards distinguish work that has not entered the durable queue from work paused after enqueue. Failed manual and verification runs can be retried there as new queued runs while retaining the failed record. Terminal manual runs can also be deleted individually; research and verification evidence remains experiment-owned and can only be deleted from the experiment page. Approved SR research runs can share frozen zone and regime timelines on Windows and Linux. A change to the native binary invalidates the old cache key automatically. See [Backtest performance and worker operations](docs/backtest-performance.md).

Health endpoints:

- `/`
- `/healthz`
- `/readyz` (full-platform readiness; requires a live backtest manager leader)

The repository also includes an API spec file: [apps/openapi.yaml](apps/openapi.yaml)

## Local Development

### Prerequisites

Recommended local dependencies:

- Python 3.12-ish
- Node.js 18+
- PostgreSQL 16

### 1. Create the Python virtual environment

The `Makefile` assumes a root-level `.venv/bin/python`, so local development is easiest if you follow that layout:

```bash
python -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
.venv/bin/pip install -e backend/native
```

When upgrading, refresh `backend/requirements.txt` dependencies and rebuild the native kernel before restarting the backend and manager. The requirements include `psutil` for worker capacity checks and, on Windows, `pywin32` for SR cache locks. The last command builds the local C++20/pybind11 strategy-kernel wheel. Docker builds the same wheel in a separate builder stage and keeps the compiler out of the runtime image.

### 2. Install frontend dependencies

```bash
cd frontend
npm install
```

### 3. Configure environment variables

The project auto-loads the root `.env`.

Typical local variables include:

```env
DATABASE_URL=postgresql+psycopg://user:password@localhost:5432/dbname
SQLALCHEMY_DATABASE_URL=postgresql+psycopg://user:password@localhost:5432/dbname
FRONTEND_ORIGIN=http://localhost:3000

MASSIVE_API_KEY=
TUSHARE_TOKEN=

ALPACA_API_KEY=
ALPACA_SECRET_KEY=
ALPACA_BASE_URL=https://paper-api.alpaca.markets
```

Notes:

- `DATABASE_URL` / `SQLALCHEMY_DATABASE_URL` are used by the backend
- `TUSHARE_TOKEN` is read only by the A-share import command and must never be committed
- Alpaca features can use `ALPACA_API_KEY` / `ALPACA_SECRET_KEY`
- Paper accounts can also map credentials to custom env var names such as `ALPACA_API_KEY_MAIN`

### 4. Initialize the database

Before the first startup, you can manually run:

```bash
.venv/bin/python backend/utils/create_db.py
```

This script runs all `create_*.sql` files in `backend/utils/` and creates the required schema.

### 5. Start the development environment

`make dev` starts backend, frontend, research and Codex workers, the Signal Center worker, and the on-demand backtest manager. A lightweight Codex scheduling loop starts execution for login, account refresh, chat or approved analysis tasks, then closes the execution process after 60 idle seconds. The scheduling loop restarts two seconds after exit; partial-stack users can run `make codex-worker` separately. Worker startup and idle shutdown stay in the background; the Topic chat shows account and conversation controls without worker status. The full-platform target forces both paper scheduling and order submission off:

```bash
make dev
```

Start the complete local platform:

```bash
make dev
```

Start backend only (partial stack; no automatic queue consumption, and set paper safety variables explicitly if needed):

```bash
make dev-backend
```

Start frontend only:

```bash
make dev-frontend
```

Default URLs:

- frontend: `http://localhost:3000`
- backend: `http://localhost:8000`

## Docker

You can also run the full local stack with Docker Compose:

- `frontend`: Next.js, default `http://localhost:3000`
- `backend`: FastAPI, default `http://localhost:8000`
- `backtest-worker-manager`: lightweight queue manager; worker child exists only while jobs are eligible
- `db`: PostgreSQL 16, default `localhost:5432`

### 1. Prepare Docker environment variables

```bash
cp .env.docker.example .env.docker
```

It is recommended to keep Docker config separate from the local `.env`.

At minimum, confirm these values exist or use their defaults:

```env
POSTGRES_DB=quant
POSTGRES_USER=quant
POSTGRES_PASSWORD=quantpass
POSTGRES_PORT=5432
FRONTEND_ORIGIN=http://localhost:3000
NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
```

If you want Massive or Alpaca integration, also set:

```env
MASSIVE_API_KEY=
ALPACA_API_KEY=
ALPACA_SECRET_KEY=
ALPACA_BASE_URL=https://paper-api.alpaca.markets
```

### 2. Start

```bash
make docker-up
```

Or directly:

```bash
docker compose --env-file .env.docker up --build -d
```

### 3. View logs

```bash
make docker-logs
```

### 4. Stop

```bash
make docker-down
```

### 5. Docker runtime notes

- The backend container runs `python utils/create_db.py` before starting the app
- The frontend waits for a healthy manager leader; an idle manager is healthy without a worker child
- The backend and manager force paper scheduling and order submission off
- `./data` is mounted to `/app/data`
- `./logs` is mounted to `/app/logs`
- If you change `NEXT_PUBLIC_API_BASE_URL`, rebuild the frontend image

## Common Commands

```bash
make help
make dev
make dev-agent-all
make dev-agent-safe
make dev-backend
make dev-frontend
make backtest-worker-manager
make backfill-daily
make import-a-share A_SHARE_ARGS="plan --start-date 2024-01-01 --end-date 2024-12-31"
make check-data
make docker-build
make docker-up
make docker-down
make docker-logs
```

## Data Preparation and Backfills

`backend/utils/` contains the project’s data scripts. Common ones include:

- `create_db.py`
  - Initialize the database schema

- `run_daily_market_backfill.py`
  - Main daily market-data catch-up entrypoint
  - Runs security master → SIC/ticker events → EOD gaps → VWAP → corporate actions → adjusted prices → short interest → `daily_features` → read-only integrity gate

- `backfill_missing_eod_from_massive.py`
  - Fill missing daily bars from Massive

- `backfill_vwap_from_massive.py`
  - Fill only null, unadjusted `eod_bars.vwap` values with point-in-time symbol mapping; OHLCV is never overwritten

- `backfill_sic_from_massive.py`
  - Store the current (or final delisted-date) SIC snapshot and namespaced Massive ticker-overview payload

- `backfill_short_interest_from_massive.py`
  - Store Massive/FINRA biweekly settlement facts without forward-filling them into daily features

- `backfill_ticker_events_from_massive.py`
  - Store experimental ticker-change events and apply only fully validated, conflict-free symbol intervals

- `backfill_adjusted_prices.py`
  - Refresh adjusted OHLC fields

- `backfill_daily_features.py`
  - Recompute and upsert `daily_features` from `eod_bars`

- `import_tushare_a_share.py`
  - Import Shanghai, Shenzhen, and Beijing A-share identities, unadjusted daily bars, forward/backward-adjusted OHLC, broad-market indices, and `daily_features`
  - Publish `All A Shares (Tushare)` only after market maintenance validation
  - A-share results compare against Shanghai Composite and Shenzhen Component instead of SPY and QQQ

- `check_market_data_quality.py`
  - Read-only checks for price/feature gaps, invalid VWAP/short-interest values, ticker-event consistency, duplicate identities, symbol-history overlaps, stale instruments, and partial latest sessions

Apply `backend/utils/create_stock_enrichment.sql` before the first enrichment run. It is additive and idempotent, but this repository has no Alembic migration workflow; back up and verify the target database before applying it. The schema adds SIC snapshot columns, `stock_short_interest`, `security_ticker_events`, and per-instrument vendor sync state.

Massive VWAP is stored unadjusted (`adjusted=false`). The current plan boundary begins on 2016-08-29; older null VWAP remains an expected warning. SIC is a snapshot, not point-in-time industry history. Short interest is keyed by settlement date and is not treated as known on every daily bar because the endpoint does not provide a reliable publication timestamp. Ticker Events is experimental: raw events are always auditable, while incomplete chains, FIGI/exchange mismatches, ticker reuse, and interval conflicts remain `unresolved` and never trigger a guessed repair.

The Tushare A-share flow requires a `plan` run before an explicit `apply`. Apply runs use the same exclusive maintenance window as the daily Massive pipeline; they do not start the backend, paper scheduler, or any broker operation. See [Tushare A-share data](docs/tushare-a-share-data.md) for commands, field semantics, recovery, and backtest limitations.

Run the daily backfill flow through Make:

```bash
make backfill-daily
```

Pass extra arguments like this:

```bash
make backfill-daily BACKFILL_ARGS="--start-date 2026-04-01 --end-date 2026-04-10"
```

Preview the resolved range and vendor coverage without writing to the database:

```bash
make backfill-daily BACKFILL_ARGS="--dry-run"
```

Refresh all SIC and ticker-event references, or selectively skip datasets:

```bash
make backfill-daily BACKFILL_ARGS="--full-reference-refresh --dry-run"
make backfill-daily BACKFILL_ARGS="--skip-sic --skip-ticker-events --skip-vwap --skip-short-interest"
```

The dry run fetches provider coverage for the selected enrichment datasets but does not write facts or identity intervals; security-master sync is skipped because its standalone script has no dry-run mode. All writes are idempotent. Recovery after a failure is to fix the reported cause and rerun the same range—do not delete or rebuild history. Ticker-event repairs retain before/after interval snapshots in `security_ticker_events`.

If the requested range contains only weekend dates, the EOD gap-fill step succeeds without fetching or writing bars. The daily maintenance pipeline continues its remaining steps and final quality gate; an empty weekend range does not itself mark maintenance as failed.

The default US catch-up always rechecks at least the last 14 calendar days, even when newer rows exist, and refreshes existing vendor bars as well as missing rows. An explicit range remains exact for vendor requests. Coverage watermarks are US-only. Earlier gaps and vendor corrections outside this window require an explicit historical range.

Adjustment repair audits complete US price histories and writes only inconsistent rows, including rows before the requested ingestion range when a dividend or split changes their basis. Tushare-owned prices are excluded. The feature step uses `--market US --repair-stale`: it rebuilds the full history of each instrument with missing features or `daily_features.asof < eod_bars.asof`, including recovery after an interrupted repair. This can update derived data outside the vendor-request window. Preview adjustment impact with `.venv/bin/python backend/utils/backfill_adjusted_prices.py --dry-run`; back up `eod_bars`, `daily_features`, reference/action tables and maintenance/readiness state before applying a repair. Repairs reuse the existing schema, require no migration, and never reset history or alter broker state.

US backward adjustment anchors at the first stored ex-action raw quote (`bwd_factor=1`); first-day actions have no preceding stored return interval. Importing earlier history changes this anchor and requires complete rebuilding. Forward prices and current FA-based strategy timing are unaffected by this normalization. Interior invalid dividend factors still block maintenance. Source review, reviewed listed-share scope and unsupported legacy entitlements remain explicit in the [corporate-action guide](docs/corporate-action-resolution.md).

Quality JSON reports `markets.US` and `markets.CN` separately, with per-market counts, baselines and trusted-calendar freshness checks. `--market US` or `--market CN` scopes these checks; structural integrity checks remain global. US-only VWAP entitlement, SIC and short-interest warnings are not applied to CN checks. Missing calendar coverage is explicit, rather than inferred from another market.

After a successful full pipeline, readiness revalidates previously published sessions and the latest available market day, including weekend runs. Publication requires completed price/feature rows, fresh features, and at least 99% coverage of the expected common-stock/benchmark population (securities observed in the prior 30 calendar days plus recent listings, excluding not-yet-listed and already-delisted securities). The remaining missing count is recorded as `missing_unclassified`: missing bars are not assumed to be suspensions. This threshold is a market readiness gate, not a guarantee that every basket member has bars; per-scan coverage checks still apply. A failed or partial pipeline does not republish readiness.

Massive reference, EOD and enrichment requests retry DNS/network timeouts, incomplete HTTP response bodies, HTTP 429 and temporary 5xx errors up to five attempts with 1/2/4/8-second delays. An incomplete response is discarded and the GET is retried from the start; exhausting retries reports the error type without response bytes. Authentication errors fail immediately. Maintenance errors retain the market, requested range, failed step and sanitized child error; credentials and URL API keys are redacted. Correct the reported cause and rerun through the maintenance entry point; do not manually force `ready`.

Run the integrity gate directly. Critical failures always return a non-zero exit status; warnings are informational unless `--strict` is used:

```bash
make check-data
make check-data CHECK_DATA_ARGS="--strict --json"
```

`--skip-quality-check` is allowed only with `--dry-run`; write runs always execute the final gate. `--strict-quality-check` makes pipeline warnings blocking. The normal installed task uses the default critical-failure-only policy.

The installed macOS LaunchAgent runs daily at 20:15 local time and writes to `logs/daily-market-backfill.log` and `logs/daily-market-backfill.err.log`. Inspect its status with `launchctl print "gui/$(id -u)/com.quant.daily-market-backfill"`. Its schedule and installed paths are unchanged by the backfill scripts. A write run enters the singleton `draining` state, rejects new backtest/research work, waits for existing work, takes the exclusive database advisory lock, invalidates derived caches, and then updates source tables. Every child receives the same maintenance-owner token and both Paper scheduler controls remain explicitly disabled. A failed pipeline or quality gate leaves the state `failed` and blocks strategy work until a later successful rerun.

### Reviewed security-identity repair

`backend/utils/repair_market_identity.py` repairs an explicitly reviewed symbol-history chain and replays frozen local **unadjusted** quotes without downloading data. It defaults to a read-only transaction:

```bash
PYTHONPATH=backend:. .venv/bin/python backend/utils/repair_market_identity.py --manifest /path/to/reviewed-identity-repair.json
```

The manifest binds `target` (database, schema, address, port), `evidence` (reason and retained references), and `instruments`. Each instrument specifies `instrument_id`, `expected_identity` (share-class FIGI and CIK), the complete `before_intervals` from `SELECT * ... ORDER BY id`, the complete desired `after_intervals`, and explicit `delete_interval_ids`. After rows contain `id` (existing ID or null for insertion), `exchange`, `mic`, `symbol`, `currency`, `valid_from`, `valid_to`, `is_primary`, `valid_from_precision`, `source`, and `vendor_payload`. Retained and deleted IDs must partition the before image; at most one erroneous alias can be explicitly deleted. Such deletion requires separate user authorization for its exact ID and impact.

Optional `raw_bars` binds a local JSON array through `path`, `sha256`, `identity_evidence` (path/hash of retained vendor identity and unadjusted-source verification), `date_range`, `before_sha256`, `expected_counts` (inserted/updated/unchanged), and `expected_residual_dates`. Each quote contains `symbol`, timezone-aware `ts_utc`, raw OHLC fields, `volume`, `vwap`, and `trades`. Quotes must match the corrected primary ticker on their New York date and pass OHLCV checks. Obtain the raw before digest with the tool's `digest(read_raw_bars(...))`; complete symbol rows use `read_intervals(...)`. The top-level `expected_counts` requires `symbol_updated`, `symbol_inserted`, `symbol_deleted`, `raw_inserted`, `raw_updated`, and `raw_unchanged`. A changed before image, identity, source hash, or row count rejects the plan. Nonempty residual old-price dates produce `BLOCKED`; the tool cannot apply a partial repair that leaves them unreplaced.

After exact-target/row-impact review, explicit authorization, and a market-data backup, apply only inside the official active maintenance window:

```bash
PYTHONPATH=backend:. .venv/bin/python backend/utils/repair_market_identity.py --manifest /path/to/reviewed-identity-repair.json --apply --expected-database hzy --backup /private/path/identity-before.json
```

Apply requires the maintenance-owner token, relocks and revalidates the scoped rows/files, and writes a new exclusive mode-0600 before-image backup before mutation. Metadata and staged raw-price upserts share one transaction. Changed quotes have FA/BA values and factors cleared for rebuilding; no EOD, corporate-action, feature, or research rows are deleted. Raw vendor corporate-action observations remain unchanged. Rebuild affected complete adjustment/feature histories and pass the full quality gate before finishing maintenance; the repair itself never marks data ready or changes broker state. There is no schema change or Alembic migration. Restore the backup to an isolated database before considering a separately authorized rollback of the original database.

If correct historical replacements are unavailable, this tool must remain blocked. A separate quarantine needs explicit authorization for the exact database, instrument, dates and row counts, plus complete retained before images and a market-data backup. Remove only the authorized misattributed active rows and their dependent features inside maintenance, record the newly supported history start, and rebuild before readiness. An approved narrower stored-history scope does not certify the missing earlier history; research and backtest coverage checks must continue to expose it.

## Paper Trading and Scheduler

### Execution and fill lifecycle

Paper signals continue to share native strategy rules with backtests: generate signals after session T closes and freeze the next valid trading session using Alpaca's calendar. All BUY/SELL intents execute in that session's 09:30–09:35 New York opening window. Late data may recover within that window; unsubmitted intents expire afterward and are never carried into another session. Generic buys use fresh-quote limit orders to bound reserved cash; sells retain market orders. Record actual broker fill prices and times independently; they are not assumed to equal backtest opening prices. SR BUY retains frozen channels, fresh quotes, sizing at the worst permitted limit, and fill-violation auditing.

Every entry point shares an account lock, account-wide fill reconciliation, eligibility checks and position checks. Persist each immutable order request before submitting it. Recover uncertain submissions by exact client_order_id lookup; failed lookups and a temporary 404 for an already frozen request remain unresolved, block account submissions and never trigger automatic resubmission. Book only actual partial fills; cancellation requests remain pending until the broker confirms a terminal state. Unfilled buys reserve cash and position slots; opposing outstanding orders cannot interleave. Unresolved intents and unexplained exposure cannot be bypassed through deletion, renaming or broker identity changes.

Manual entry points are `/api/paper-trading/run` and `/api/paper-trading/run-multi`; `submit_orders` defaults to `false`. Execution requires active accounts, portfolios, strategies and allocations; automatic intents additionally require `auto_run_enabled=true`. Daily feature completeness gating is unchanged. Real execution for the same account, portfolio, strategy and signal date reuses durable intents. Dry-runs do not consume real execution eligibility, and one strategy's failure does not permanently skip the remaining strategies.

### Independent reconciliation and UI states

The Paper Trading workspace restores the last selected account after loading the account list. Switching accounts or portfolios clears both order submission options, previous run feedback and reconciliation previews. Late responses from the prior selection do not replace the current view. Submitting orders requires confirming the paper account, portfolio, strategy mode and trading date. Switching selections does not place or cancel any orders.

- `POST /api/paper-accounts/{account_id}/reconcile` with `{"apply": false}` previews changes; `{"apply": true}` persists broker facts locally. Both modes only read the broker: no submission, cancellation or liquidation.
- Workspace GET remains read-only. “Broker data fetched” and “Ledger synchronized” are distinct; `ledger_sync` exposes last success, unresolved counts, differences and errors.
- Reconciliation includes existing orders in inactive/archived portfolios and compares the union of local and broker symbols, treating missing broker positions as zero. External-order differences require attribution review; they are not automatically imported, offset or liquidated.
- Run lifecycle `completed` means evaluation finished. Separate `execution_status` values are `waiting_open`, `pending`, `closed`, `attention`, and `expired`. `execution_counts` and portfolio `latest_execution_counts` expose waiting, unconfirmed, filled, failed and expired counts. Execution errors are returned separately for manual and scheduled work; historical equity snapshots are never overwritten with current prices.

### Runtime switches

```env
PAPER_TRADING_RECONCILIATION_ENABLED=false
PAPER_TRADING_SCHEDULER_ENABLED=false
PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false
PAPER_TRADING_SCHEDULER_RUN_TIME_NY=23:30
PAPER_TRADING_SCHEDULER_POLL_SECONDS=60
PAPER_TRADING_SCHEDULER_CONTINUE_ON_ERROR=true
PAPER_TRADING_OPEN_ENTRY_CUTOFF_NY=09:35
PAPER_TRADING_OPEN_QUOTE_MAX_AGE_SECONDS=15
```

All three switches default off. Enabling only RECONCILIATION keeps existing orders synchronized while new submissions remain disabled. `make dev` keeps scheduling and submission disabled; real Paper execution requires separate authorization and explicit startup configuration. Authorized SR cancellations are execution actions and cannot be triggered by reconciliation alone.

### Schema deployment, backup and acceptance

There is no Alembic workflow. The additive schema introduces broker identity/reconciliation state on accounts, account/order identity on signals, account identity on transactions, uniqueness constraints and deletion protection. New databases receive the same `create_zzzzzzzz_paper_execution.sql` through `create_db.py`. For existing databases, disable Paper switches and stop Paper work, run read-only preflight, then apply with a backup:

```bash
PYTHONPATH=backend:. .venv/bin/python -m backend.utils.paper_execution_schema
PYTHONPATH=backend:. .venv/bin/python -m backend.utils.paper_execution_schema --apply --expected-database hzy --backup /absolute/path/paper-before.dump
```

These commands use the process DATABASE_URL; load `.env` through the existing startup environment without printing credentials. `pg_dump` / `pg_restore` must be on PATH. The tool checks the target database, public schema, active Paper runs and row counts; it produces a mode-0600 custom-format backup, SHA-256 and manifest, without deleting data. For localhost/hzy, review exact accounts, orders and derived snapshot effects before invoking reconciliation. To roll back, disable submission and background reconciliation first and preserve all sent intents and broker facts. Restore affected tables from the manifest only after confirming no new broker actions and stopping writes; never roll back code by discarding outstanding orders.

Acceptance order: broker-mocked unit tests → isolated PostgreSQL lock/uniqueness/cascade tests → bilingual browser acceptance → backed-up account reconciliation → explicit Paper authorization identifying account, versions, limits, window and cancellation rules → two consecutive valid trading cycles. New-order allowance is zero until limits are specified. Paper fills are not proof of live-trading safety or profitability.

```bash
PYTHONPATH=backend PAPER_TEST_DATABASE_URL=postgresql+psycopg://localhost/quant_paper_execution_test .venv/bin/python -m unittest discover -s backend/tests -p 'test_paper*.py'
node --test frontend/tests/paper-reconciliation.browser.cjs
```

## Data Model Overview

The main model relationships currently look like this:

```text
Strategy
  -> StrategyRun
    -> Signal
    -> Transaction
    -> PortfolioSnapshot

PaperTradingAccount
  -> StrategyPortfolio
    -> StrategyAllocation
      -> Strategy
```

This separation makes it easier to:

- attach one strategy to multiple portfolios
- manage multiple portfolios under one paper account
- support both backtesting and paper trading in the same system

## Dashboard: research and operations

`/dashboard` loads a local read-only summary through one `GET /api/dashboard/overview` request. It refreshes every 30 seconds while visible and supports manual refresh. A failed refresh preserves the last successful data and timestamp; changing language does not refetch business data. The endpoint never initializes missing records, creates tasks, runs schedulers, or contacts brokers.

- System observations distinguish healthy, degraded, failed, unknown, and disabled. Maintenance `ready` only means the execution gate is open; it does not establish latest-session data completeness. Broker connectivity is always unchecked. Scheduler status observes the loop in the current Web process, separately from historical strategy execution results.
- Running/queued backtests come from the durable queue. Awaiting research dispatch counts only queued trials with no linked backtest run. Counts are not limited by list pagination or the latest 50 runs. Alerts group related problems, sort by severity, and link to existing workspaces for all actions.
- Evidence covers the 10 most recently updated strategies and selects the latest completed manual backtest with the same strategy ID and version, excluding research and verification parameter overrides. Rules, risk, and execution parameters are also compared to distinguish historical records and research overrides. Metadata is excluded; each run resolves its own universe, so consult its details for universe and window. Mismatched configurations hide metrics and show a change label. Return, Sharpe, drawdown, and trade count reuse existing metrics without recalculation or rankings across different scopes.
- Experiments, evaluated candidates (with a Pareto rank), candidates with completed full verification, promoted strategies, and strategies configured for Paper are counted separately. Units differ and may overlap. Completed verification and historical promotion lineage are not general effectiveness or profitability conclusions.
- Paper covers active paper accounts and active portfolios, showing up to 10 portfolios. Auto-run eligibility follows scheduler selection: active account, portfolio, strategy and allocation, with allocation auto-run enabled; non-executable configurations are alerted separately. Latest strategy runs distinguish dry-run from order-submission mode and do not represent whole-portfolio results. Real-time orders, account equity, daily PnL and equity charts are deferred, starting with a separate single-account integration.
- Recent activity merges bounded sources, returning up to 20 events and displaying 10; a run is never duplicated as a job. Empty counts are `0`, unavailable values are `null` and display as `—`. Alerts and activity use stable codes with localized presentation.

The backend uses a fixed number of batch and window queries, without per-account overview calls or transaction, signal, or equity details. Current strategy parameters are still read and validated for parameter errors, so their cost grows with strategy count; fixed query counts do not imply constant latency. Database/program errors fail the request; malformed JSON affects only the associated evidence. No database schema, trading, or backtest semantics change, and no migration is required. Roll back through code versions rather than a parallel Dashboard implementation.

## Research workspace

Independent and project conversations both support the full research workflow. Move independent work into an active project during discussion or after topic creation. Projects sort by persisted activity including chat, edits, approvals and execution, using stable IDs to break ties. AI establishes a topic and proposes a plan. Human approval precedes execution and analysis. Adoption is a separate decision. No improvement or insufficient evidence can also conclude a topic. Projects prioritize attention, progressing topics and latest conclusions. Topics show the stage and primary action. Experiments separate Progress, Results, Candidate comparison and Trial details. Round counts are separate from the overall plan budget. Browsing reads saved analysis without invoking models or computation.

Use the project tree, independent conversations or recent history to open a discussion. Topic stages appear as tabs. On narrow screens the tab strip scrolls horizontally and the navigation opens from the menu. Switching stages preserves unsent input. Evidence links preserve filters/comparison, and full reports load by paginated chapter. Deploy the explicit additive [research upgrade](docs/research-operations.md) after target preflight and backup. Strategy edits save immutable Draft versions; adoption, current-version selection, merge, deployment and trading activation are separate actions. See [Strategy development](docs/research-development.md), [Strategy versions](docs/strategy-versions.md), [Research experiments](docs/research-experiments.md) and [Codex chat](docs/codex-chat.md).

## Tests and validation

Run these commands from the repository root. `--durations 15` reports slow cases without a separate profiler. PostgreSQL and real STDIO integration cases are opt-in and report skips when their isolated environment is absent. Do not point test database variables at the working research database.

```bash
PYTHONPATH=backend PAPER_TRADING_SCHEDULER_ENABLED=false PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false RESEARCH_WORKER_ENABLED=false .venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py' --durations 15
.venv/bin/python -m compileall -q backend/src backend/utils backend/tests
npm --prefix frontend test
npm --prefix frontend run lint
NEXT_DIST_DIR=.next-codex-validation npm --prefix frontend run build
```

### Isolated integration tests

From the repository root, activate the backend Python environment with the native `quant_kernel` installed. Put PostgreSQL server tools (`initdb` and `pg_ctl`, tested with PostgreSQL 17) on `PATH` and run as a regular user. For browser coverage, install the frontend dependencies, make Playwright available to Node (set `NODE_PATH` if necessary) and use Chrome or set `QUANT_UI_BROWSER=msedge` for Edge.

```bash
npm --prefix frontend run build
python backend/utils/run_isolated_tests.py --browser
```

Omit `--browser` to run just the PostgreSQL and STDIO tests without a frontend build. Use the same `NEXT_DIST_DIR` for both commands if overriding the default `.next`. The runner creates a temporary loopback PostgreSQL cluster, initializes test databases and uses synthetic market data. It ignores the normal database URLs and disables trading jobs. The browser step starts temporary API and web servers, sets `STRATEGY_FAMILY_TEST_EVIDENCE` from the native run and checks both languages against those reports. Services and temporary data are removed on exit. Run this in addition to the regular suites, which still skip cases without their prerequisites.

The four [engineering container tests](docs/research-operations.md) need a real Linux Docker engine, `QUANT_RUN_ENGINEERING_DOCKER=1` and `QUANT_ENGINEERING_IMAGE` set to the reviewed image digest. For frozen support/resistance parity, also set `QUANT_ENGINEERING_TEST_WHEEL` to a frozen Linux wheel with an adjacent `manifest.json`. With those variables set, run `python -m unittest discover -s backend/tests -p 'test_engineering_container.py' -v` from the repository root with `PYTHONPATH` set to `backend`.

### Browser suites

With the frontend already running, `npm --prefix frontend run test:browser` runs all browser suites serially and fails if any suite fails. The default URL is `http://localhost:3000`; override it with `QUANT_UI_TEST_URL`. An existing Playwright runtime and Chrome are required: set `NODE_PATH` to the runtime's `node_modules` if it is outside the project. Report fixtures use the repository `.venv`. Start the frontend separately. The default browser suites intercept API requests. To also read real reports from an isolated native acceptance run, set `STRATEGY_FAMILY_TEST_EVIDENCE` as described in [Strategy versions](docs/strategy-versions.md). The bilingual route suite covers 1440, 1024, 390, 320 and 667px widths. Screenshots and results default to `/tmp/quant-*-ui-qa`.

Keep approval, evidence visibility, trading timing and native determinism tests. Avoid duplicate SQL assertions, native string-conversion tests, and copies of navigation constants. Browser checks wait for visible results or responses rather than fixed delays. Mock browser acceptance does not replace PostgreSQL upgrade/concurrency or authenticated AI acceptance.

## Documentation

Start with the [documentation index](docs/README.md). The maintained guides cover:

- [System architecture](docs/architecture.md)
- [Research experiments](docs/research-experiments.md)
- [Portfolio backtests](docs/portfolio-backtests.md) — configure independent sleeves or a shared account, compare funding and risk rules and replay the ledger at `/research/portfolios`.
- [Support/resistance effectiveness study](docs/support-resistance-effectiveness.md)
- [Support and resistance strategy](docs/support-resistance-strategy.md)

The dated delivery and validation reports under `docs/` are historical evidence. They are intentionally not part of the maintained documentation navigation and must not be used as substitutes for the guides above.

- [Platform Codex chat, model selection and automatic analysis](docs/codex-chat.md)

The platform opens Home at `/`. Start a discussion at `/research`. Sending the first message saves the draft and calls AI. Once the question is clear, AI creates the topic and drafts a plan. Browsing invokes no model. Experiments and engineering still require approval, and sending a message submits no orders. The strategy library separates lifecycle from traceable evidence. Operations overview remains at `/dashboard`. See the [research workspace guide](docs/research-experiments.md).

Projects organize long-term goals, topics and traceable summaries and provide project-level AI discussion. **Continue research** creates a new conversation linked to the original conclusion. Independent work stays independent, and project work stays in its project. Deploy the explicit `project-schema` and `research-task-draft-schema` upgrades. See [research projects](docs/research-experiments.md#research-projects) and [upgrade and recovery](docs/research-operations.md#research-project-schema-upgrade).

## Local Windows market maintenance and upgrades

From a configured Windows application root, run `python -m backend.utils.windows_market Check US` or `python -m backend.utils.windows_market Check CN`. This entry point targets only local `127.0.0.1:5433/hzy`. It relies on the deployed `db.cmd` and can start the database. It leaves trading services stopped. Use `Probe` for provider access, `Daily` for incremental updates, `Catchup` for gaps and `Audit` for a full check. Supply provider credentials through the local environment only.

For US recovery, start with `python -m backend.utils.recover_windows_market FOLDER --start YYYY-MM-DD --end YYYY-MM-DD`. Verify the database, symbols, dates, row counts and backup, then obtain approval before adding `--apply`. Merging code leaves the existing database unchanged. This project has no Alembic workflow. Before deployment, back up the database, test restoration, review project membership and conversation schemas in [Research operations](docs/research-operations.md) and check the market identity and corporate action SQL. If the upgrade fails, restore the corresponding database backup and previous application version.

Rebuild the native kernel before using detector 16 and regime logic 4. Explicitly set `PAPER_TRADING_SCHEDULER_ENABLED` and `PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS` to `false` before testing or starting services. Set `QUANT_UI_BROWSER=msedge` to run browser tests with local Edge.
