# Stock basket screening

[中文](stock-basket-screening.zh-CN.md) | [Documentation index](README.md)

## Editing

Open `/stock-baskets`, then Create or Edit on a user basket row. There is no full-list ticker textarea. Search a local ticker/company name or add one ticker directly; unknown/unverified tickers are labelled and never trigger market-data downloads. Codes are uppercased and deduplicated. Selected stocks support code search, 20-row pagination, individual removal and current-page checkbox removal.

Screening supports current active common stocks from the local A-share and US masters. Choose a market before industry or cap filtering. Tushare industry labels and US SIC labels are independent taxonomies. Cap fields use **CNY 100 million** for A shares and **USD 100 million** for US stocks, with no FX conversion. Blank bounds mean no cap filter; both bounds are inclusive. Missing caps are excluded only when a bound is present; the missing count is computed after market/name/industry filtering, before cap bounds. Dates and retrieval times are shown; unknown dates stay unknown.

Add individually or resolve all matches and confirm the newly resolved count. This appends, never replaces existing members. Save commits the whole draft via the existing basket API; closing discards it. Both system baskets are read-only. Custom screens do not rerun on a schedule. Current industry/cap snapshots are **not** historical point-in-time universes and may cause selection/survivorship bias in retrospective research. No backtest timing, execution rule, strategy copy or broker state changes.

## API and storage

Strategy creation (`/strategies/new`, including clones) configures trading logic only and does not load or select a stock scope. Every new manual backtest must choose a saved basket; the backend rejects submissions without either that static basket or an explicit historical dynamic-universe policy. The run records the resolved membership, so later basket edits do not rewrite historical results. Existing strategy-level universe values remain readable as historical configuration but are not the default for new manual backtests.

- `GET /api/stock-screening/stocks`: `query`, `market=US|CN`, `industry`, `min_cap`, `max_cap`, `limit` (20 default, 100 maximum), `offset`. API cap bounds are base currency units, not hundreds of millions. Returns `items`, `total`, `missing_market_cap`, ordered by ticker and instrument ID.
- `GET /api/stock-screening/industries?market=CN`: sorted local industry labels.
- `POST /api/stock-screening/symbols`: read-only resolution of all symbols using the same filters (no pagination); no basket write or vendor call.

Example: `{"market":"CN","industry":"银行","min_cap":10000000000}` selects banks with at least CNY 10 billion. Invalid ranges and cap/industry filters without a market return 422. Missing schema returns 503 with an operator message; manual ticker editing still works. Search is debounced 300 ms; stale requests are aborted/ignored. Only current pages are mounted in the DOM, never thousands of hidden inputs or tags.

`instrument_market_caps` stores one latest snapshot per stable `instrument_id`: positive `NUMERIC(24,4)` amount, currency, source, nullable data date, retrieval timestamp and raw response. Basket `symbols` storage is unchanged. Massive `market_cap` uses the vendor's amount and currency; existing `vendor_payload.ticker_overview` can seed it using the original `sic_asof` retrieval time and an unknown data date. Tushare `daily_basic.total_mv` is in ten-thousand CNY and is multiplied by 10,000. Vendor ticker/FIGI, currency, positive finite amounts and requested dates are checked before writes. Historical/cached reruns cannot replace a newer snapshot; identical payload reruns do not update timestamps.

Sources: [Massive ticker overview](https://massive.com/docs/rest/stocks/tickers/ticker-overview), [Tushare daily_basic](https://tushare.pro/document/2?doc_id=32). Tushare currently requires daily_basic access (documented minimum 2,000 points); availability is not assumed. Missing data, permissions or failed requests preserve existing snapshots and report failures. No estimates are substituted.

## Manual rollout and refresh

No Alembic or startup auto-DDL is used. Confirm the exact host/database, candidate counts and backup path before schema application or enrichment. Commands below are examples from the repository root; replace dates with the intended completed market date. `plan` uses a read-only transaction, never contacts vendors and works before schema installation.

```bash
PYTHONPATH=backend .venv/bin/python backend/utils/refresh_stock_market_caps.py plan --market US --cached
PYTHONPATH=backend .venv/bin/python backend/utils/refresh_stock_market_caps.py plan --market CN --date 2026-09-02
```

After explicit approval for the resolved local database (example `hzy`), create a backup before applying the additive SQL:

```bash
pg_dump --host=localhost --dbname=hzy --schema-only --format=custom --file=stock-screening-schema-before.dump
psql --host=localhost --dbname=hzy --set=ON_ERROR_STOP=1 --file=backend/utils/create_instrument_market_caps.sql
PYTHONPATH=backend .venv/bin/python backend/utils/refresh_stock_market_caps.py apply --market US --cached
PYTHONPATH=backend .venv/bin/python backend/utils/refresh_stock_market_caps.py apply --market CN --date 2026-09-02
PYTHONPATH=backend .venv/bin/python backend/utils/refresh_stock_market_caps.py apply --market US --date 2026-09-02
```

The command reads `.env` without printing credentials. Live US refresh requires `MASSIVE_API_KEY`, CN requires `TUSHARE_TOKEN`. Cached US import needs no vendor credentials. Refresh writes only `instrument_market_caps`, serializes concurrent cap refreshes with a database advisory lock and rechecks master identity under a row lock. It never changes master data, raw market history, basket members, caches or schedulers. No automatic refresh is installed. Rerun the same approved command, optionally with `--symbols AAPL MSFT` or `--symbols 600000.SH`, to retry failures; successful rows survive partial failures. Zero CN rows for a non-trading/unavailable date fail without changing snapshots.

Before later refreshes, back up the snapshot table as well. Recovery is limited to this new table: restore its prior contents from the backup in a reviewed transaction, or leave an initially empty/new table unused and revert the UI/API deployment. Do not reset or restore unrelated market-data tables. Destructive recovery needs separate approval. If a backend restart is needed, explicitly set `PAPER_TRADING_SCHEDULER_ENABLED=false`, `PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false`, and `RESEARCH_WORKER_ENABLED=false` before startup.

Live US requests default to a 12-second interval (5/minute); use `--request-interval` only to match a verified account quota. Cached imports make no requests. Plan output includes validated reusable-cache counts; refresh reports progress every 100 candidates.

## Verification

Run `PYTHONPATH=backend .venv/bin/python -m unittest backend.tests.test_stock_screening backend.tests.test_stock_baskets_api`, plus frontend `npm test`, `npm run lint` and an isolated `NEXT_DIST_DIR` production build. `make check-data CHECK_DATA_ARGS="--strict --json"` remains read-only. Browser acceptance covers 5,555 symbols, description focus/typing, search, pagination, bulk confirmation, cancellation and save/reopen, keyboard/mobile layout and console errors.

For isolated browser acceptance, run `backend/tests/serve_stock_basket_fixture.py` with `PYTHONPATH=backend` using the repository Python. Build with `NEXT_PUBLIC_API_BASE_URL=http://localhost:18080 NEXT_DIST_DIR=.next-codex-basket-qa npm run build` from `frontend`, then serve with `NEXT_DIST_DIR=.next-codex-basket-qa npx next start -p 3103`. The fixture uses only disposable in-memory SQLite records; it has no real database, vendor calls, workers or broker routes. Stop both processes after testing.

## Market publication and evidence

Both system baskets are read-only. After market validation, the maintenance process locks baskets in ID order and publishes the active US common shares or Tushare A shares, automatic changes, signal readiness and completion in one transaction. Failure rolls that publication back. An unchanged rerun creates no audit row. Startup, listing and standalone A-share imports never publish membership.

A custom basket keeps its ID, status and order. Only a reviewed, effective, continuous rename with a unique instrument and share class qualifies. A duplicate keeps its first position. An old SAVA holding in a list can become FLNA while historical prices still belong to SAVA on the relevant dates. Reused, inactive or ambiguous codes require verification before paper trading or scans. System baskets use the unique primary owner on the session date. Historical runs and frozen research retain their inputs.

Open the change history on a basket card or read `GET /api/stock-baskets/{basket_id}/history`. The response separates automatic changes, unresolved symbols and confirmed halts. Inspect both the source and effective date of each step. Send the last read `updated_at` as `expected_updated_at` on PUT. On HTTP 409, reload and compare before editing again.

### Data review and recovery

1. Before starting services, set `PAPER_TRADING_SCHEDULER_ENABLED=false` and `PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false`. On Windows check the five `Quant-Market-*` jobs, their exit codes and the matching market logs. Compare the scheduled market cutoff with the latest complete local session.
2. Preview the target database, IDs, dates, affected counts, source evidence and row fingerprints. Verify issuer, class, exchange, effective date and unadjusted OHLCV. Retain conflicting events for review. Back up instruments, symbol history, events, actions, bars, features, readiness, baskets and both new tables when present. Verify checksums and restore in isolation, including required functions and extensions.
3. There is no Alembic workflow. After authorization, apply `backend/utils/create_market_lifecycle.sql` after instruments and stock baskets exist, before replacing the API and workers. Allow readers SELECT on both tables. The publisher needs basket writes, audit INSERT and identity sequence access. Limit review writes to authorized reviewers. Record evidence, instrument, share class and inclusive validity in `market_lifecycle_reviews`. Keep `stock_basket_changes` append-only. Roll back code and static assets together. Preserve new records and reconcile committed changes against the backup before separately authorizing a restore.
4. Under the maintenance lock, reject a changed preimage. Rebuild affected adjusted prices and features with warm-up, invalidate stale caches and check readiness. Run `python -m backend.utils.check_market_data_quality --strict --json`. Investigate warnings separately from failures. Never force readiness or invent a missing bar.

A halt can have trades on its first day. A later real bar clears the open halt warning. Sparse trading alone does not establish a delisting. Ordinary delistings keep existing valuation rules. A selected instrument overlapping an unresolved merger window blocks the whole backtest even without a position. The window identifies possible impact, not a settlement date. Verify consideration, currency, effective date and eligible prices before resubmitting. Never use a future open. Existing verified settlements on the Windows runtime, ATR D, adjusted signals and next available session open execution remain unchanged.

## Reused symbols and stock mergers

Manual baskets resolve tickers over the requested window. If another security has a reviewed primary interval for a ticker, its current owner must also have an overlapping interval to qualify. A window spanning two owners may include both. Backtests also load warm-up history, which may include an earlier owner. System baskets still use the owner on the session date. Custom baskets do not follow a merger as a rename.

- [DRAD began using STRR on 2021-01-04](https://www.sec.gov/Archives/edgar/data/707388/000092189520003281/ex991to8k09271004_12282020.htm). The old share class `BBG001SFBBM2` last traded on 2025-08-21.
- The [2025-08-22 merger notice](https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2025-434) specifies 0.23 HSON shares per old common share. The surviving share class `BBG001SGFTT0` [started using STRR on 2025-09-05](https://www.sec.gov/Archives/edgar/data/1210708/000121070825000081/pressreleaseofhudsonglobal.htm). Neither security used STRR in the intervening sessions.

Older inactive snapshots cannot reopen a reviewed interval ending at delisting. Imports preserve manual rejections marked `reviewed_identity:`. Archive and verify the original rows before repair, rebuild adjusted prices and daily features separately by security and retain historical fills. Leave OTC sessions and dates outside data entitlements out of exchange history. Gaps can shorten the warm-up sample. ATR option D, signal timing and next-session open fills remain unchanged.

The lifecycle check in this source tree blocks runs containing unsupported mergers. A runtime with the corresponding stock settlement support is required for this window. Keep the merger record in place.

### Cash acquisitions and stock exchanges retaining a ticker

- [MCW](https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2026-321) last traded on 2026-05-18. The cash acquisition closed before the May 19 open at USD 7 per common share. May 20 is the suspension date.
- [NG](https://www.sec.gov/Archives/edgar/data/1173420/000110465926133121/tm2630730d9_8k12b.htm) last traded on XASE on 2026-12-01. On December 2 the new shares began trading on XNYS under the same symbol following a one-for-one exchange. Warm up each identity independently. An earlier vendor listing date cannot move a reviewed share-class start backward. Check daily ticker uniqueness across exchanges.

This checkout still blocks unsupported mergers. Settlement requires the local runtime with the corresponding reviewed terms and settlement engine.
