# Signal Center

[中文](signal-center.zh-CN.md) · [Documentation index](README.md)

New families have no current version before first publication. Verification, admission to `main` and tagging preserve the current selection. Preview following plans in [Strategy versions](strategy-versions.md) and confirm publication or republication separately. A changed selection or plan requires a fresh preview. Retries of queued jobs and fixed plans use their original snapshots. Publication does not enable tasks, portfolios or orders.

## Workflows

Open `/signals` in the default **Manual scan** mode, choose one market, a universe (full market or basket) and multiple saved strategy instances. Check **Create scheduled task** to configure a daily task; uncheck it to return to a one-off scan. Switching modes preserves common inputs and translates strategy selection between instance IDs and current family identities. A strategy-type filter changes visible choices without clearing selections; the selected count covers all types. An explicit historical session is optional when a valid market completion marker exists. Scanning freezes the basket's instrument identities, strategy versions, normalized parameters and algorithm revisions. The page confirms that a manual scan was submitted, then leaves processing to the worker. It does not show scan history, progress, results, or a manual report action. A manual scan never creates a report or sends email automatically.

A daily task stores its name, market, universe, strategy selection, report language, recipients and retention sessions. New tasks default to the full market, current strategy families and 20 complete trading sessions, and remain disabled until enabled. US and A-share tasks scan, publish and email independently. Existing basket/fixed-version tasks retain their selection and retention settings when edited. Enabling authorizes automatic scanning, publication, email and configured retention. The operator switches below must also be enabled. Pausing prevents new scans; queued/running work finishes using its frozen configuration. Editing affects future runs. Recovery selects only the latest valid completed session; the unique task/session key prevents repeat reports after restarts or data revisions. No cron configuration or historical catch-up is provided.

The page provides latest US/CN report entries and task/market/session filters. Reports default to **one row per stock with a passing bullish observation**, with strategy/version hits and event counts. Search, strategy filtering and stock deduplication occur before server pagination (50 stocks per page), ordered by frozen symbol and instrument ID. Expand a stock, then select an independent strategy signal to view its evidence. The **All observations** audit view also retains bearish, neutral and threshold-filtered observations. Reports show successful empty results, incomplete coverage and failures separately; only complete success may say “No buy signals”. Scores are not compared across strategy instances. URL selection and immutable charts remain available. Windows are 60/120/250 sessions, initially 120; older data is bounded by the stored slice. Same-instrument strategy, language and layer changes preserve the chart view. A missing volume stays missing. Expired links return HTTP 410 instead of showing current quotes. Hidden workspace tabs pause page polling; backend jobs continue.

Full-market membership uses local common-stock (`CS`) instrument identities for the selected market that are valid on the signal date; it excludes ETFs, indices and options. Listing/delisting boundaries and market identity are checked before freezing members. Instruments without quotes stay in the denominator as uncovered. Current-family plans resolve the explicitly current, nonarchived version at enqueue and freeze its ID, parameters, version and algorithm revision. Saving a new version alone does not make it current. Retries keep the frozen selection. Missing current versions, archived strategies and unavailable algorithms block the task with a reason; they never fall back to an older version. Fixed-version plans keep their saved snapshot.

The Signal Center uses a flat section layout with lightweight dividers, searchable basket selection and status badges. Strategy choices reuse the strategy library card shell: category gradient, top accent strip, border, typography and category color, with a compact multi-select layout. Selected cards strengthen their own category color; unsupported strategies remain disabled. The rest of the page avoids nested card surfaces. Manual and scheduled forms have a visible active mode; empty lists explain the next step. Controls support keyboard focus and mobile touch sizes.

`GET /api/signal-scans/{identity}/instruments/{instrument_id}/chart` requires `strategy_run_id` and `signal_id`, accepts `limit` and `before`, and validates their scan/instrument ownership. It returns the same chart shape as report charts, with `scan_id` and a null `report_id`; report charts include both IDs. Unfinished scans return 409; purged scan content returns 410. Reads hold a shared scan lock against retention cleanup and never fall back to current market data.

Notification fields on task and report pages support a searchable **Saved email addresses** selector plus direct entry of new addresses (comma separated). Suggestions combine saved task recipients and delivery history; selecting an existing address appends it without duplicates. Editing the input removes addresses. New addresses are recorded only when a task is saved or a delivery request is accepted; browsing suggestions never sends mail or creates an address-book record. Failed suggestion reads offer retry and leave manual input available.

## Detection and input boundaries

The nine built-in strategies use `quant_kernel.observe_market` and the same native predicates/state machines as daily evaluation and backtests. `custom` is rejected. No fake positions, broker state or hypothetical fills are passed into detection. Crossover/explicit confirmation anchors are discrete events; other matching predicates are daily conditions. Execution behavior remains T-close signals and next-valid-session open fills in the existing execution engine.

A buy signal requires native `direction=bullish` and `passes_signal_filters=true`. Existing technical rules and strength thresholds remain unchanged; a continuing condition can appear on each qualifying day. Holdings, buying power and position limits do not filter these results. Cross-market benchmark dependencies are rejected rather than replacing parameters or using information unavailable at the signal close. In particular, a CN task cannot use a US same-session benchmark filter. Signal Center does not submit orders or enable trading.

Scans read PostgreSQL in batches under the market-data read lock. PreparedDataset v5 arrays are reused across strategy instances for each instrument. Pattern warm-up uses native configuration; SR cold replays all available input through the selected session, with independent state per instance. Optional SR market filters require actual benchmark close/SMA data. Required-field, OHLC geometry and as-of-session checks distinguish missing/invalid data from a valid zero-signal result. Forward-adjusted OHLC is preferred per field, with the existing unadjusted fallback explicitly recorded.

The scan manifest records frozen membership and actual input boundaries per instrument. Confirmation timestamps use trusted market-session close times; when those are unavailable, confirmation precision is the session date rather than the vendor bar timestamp. Only instruments with observations get chart assets: the latest **up to 1,000 actual available sessions**, indicators and native structural evidence. This is a reproducible report/chart slice, not a complete archival copy of every scan input. Historical basket membership is not inferred. Prior-report comparisons require the same instrument membership, strategy identities, versions, parameters and revisions, with complete coverage; otherwise the document states why comparison is unavailable.

## Readiness and calendars

`signal_data_ready` is a committed market/session completion record containing a version and coverage counts. Full US daily maintenance publishes it only after bars, corporate actions, adjustments, features and quality checks. Full A-share imports publish after adjustment/features and validation. Partial imports, skipped features/quality checks and failed flows cannot publish full-market readiness. Maintenance invalidates old markers before changes. The scheduler additionally checks the maintenance gate and each scan validates its selected scope. Waiting is never a successful empty scan.

Automatic enqueue requires a trusted closed market session. The scan freezes the readiness generation and rechecks it under the market-data read lock before calculation. An invalid or changed generation fails with an explicit recalculation reason instead of silently reading newer data. A same-day revision does not enqueue a second daily report. Downloads remain the responsibility of the existing maintenance/import flow: a running worker alone does not establish daily operation. Check both markets' data pipelines, calendars, feature completeness, valid readiness markers, current strategy algorithm identities, SMTP and operator switches before enabling tasks.

`signal_market_sessions` persists dates, opening/closing timestamps, source and retrieval time. A-share imports use [Tushare trade_cal](https://tushare.pro/document/2?doc_id=26). US maintenance persists forward calendar coverage from [Massive upcoming holidays](https://massive.com/docs/rest/stocks/market-operations/market-holidays), including early closes; it never uses that forward endpoint to invent missing historical dates. Calendar errors leave reports retained until trusted coverage is available. Vendor calls are not made by Dashboard or chart reads.

## Publication, delivery and retention

A fixed ReportDocument is immutable after publication. HTML, JSON, complete CSV and PDF render from it. CSV includes filtered observations and structural evidence. Creating a new report creates a new identity. Retrying a failed export fills missing formats from the same document without rescanning. The body commits independently before email is queued. HTML, JSON, CSV and PDF use the separate `signal_report_render_jobs` queue. Report details expose export progress through `render_status`, `render_error` and `render_errors`. Rendering tries at most three times, then supports manual retries of missing formats. A render failure never unpublishes the body or rescans.

Report assets live outside quote/cache directories in `SIGNAL_REPORT_STORAGE_DIR`, shared by API and worker. JSON/gzip snapshots and exports are content-addressed, atomically written and checked before serving. Back up this directory together with the signal database tables.

SMTP uses STARTTLS with certificate validation and environment-only credentials. Each market's email includes its session, distinct buy-stock and signal counts, frozen strategy versions, coverage, report link and retention notice, not chart history. Successful zero-signal reports are sent too; partial coverage or calculation failures are explicit in the subject/summary. Reports and deliveries have separate states, so mail failure does not unpublish a report. Confirmed temporary rejection can retry up to three attempts. A timeout/disconnect after DATA begins is `unknown`; restart recovery preserves that ambiguity and never automatically resends. Only confirmed `failed` deliveries expose retry. Automated tests mock SMTP.

New scheduled tasks default to **20 complete market trading sessions**, including their result/chart snapshots. Counting starts at the next session whose opening is strictly after publication; expiry is the configured session's close. Existing tasks and published reports retain their own setting (including older three-session tasks). Weekends, holidays, early closes, timezones and delayed publication use persisted calendar timestamps. Missing dates yield `calendar_incomplete` and delay cleanup. Manual reports have no default expiry.

Cleanup first publishes an expired tombstone, then removes exports and exclusive observations/snapshots in retryable steps. Shared data referenced by manual or other active reports remains. Running jobs, active delivery and locked asset reads are protected. Task identity, session, result counts, report expiry state and delivery summaries remain for audit/idempotency. Already downloaded bytes can finish streaming.

Maintenance must specify US or CN and invalidates readiness only for that market; partial imports preserve the other market. The global draining gate still blocks new scans during maintenance.

## Schema and deployment

When tables or required plan columns are missing, Signal endpoints return 503 with `signal_schema_missing`; `/readyz` reports the missing schema. Dashboard preserves the other sections and explicitly marks Signal Center as not installed instead of showing successful empty results. Maintenance checks the schema before changing its gate.

There is no Alembic workflow. The schema tool creates missing `signal_*` tables and incrementally adds `signal_scan_plans.universe_mode` (existing rows: `basket`) and `version_policy` (existing rows: `fixed`), permits a null basket for full-market plans, and installs matching constraints. It does not rewrite strategy snapshots, retention settings, reports or market data. **Preflight the exact target and obtain authorization before applying to an existing database.** Back up existing signal tables and asset storage before rollout. Stop API/worker/ingestion during schema deployment; retain market-data backups. Rollback means stop the new worker and restore a matching code/database/assets backup, not dropping user tables blindly.

```bash
# Read-only target/table counts. DATABASE_URL comes from the operator environment.
make signal-schema
# Review generated additive DDL without connecting.
make signal-schema SIGNAL_SCHEMA_ARGS="--sql"
# Only after target review and authorization:
make signal-schema SIGNAL_SCHEMA_ARGS="--apply"
.venv/bin/pip install --no-build-isolation --no-deps -e backend/native
# Start the dedicated worker (also supervised by make dev/dev-agent-safe/dev-agent-all).
make signal-worker
# Cleanup is dry-run unless --apply is supplied.
make signal-cleanup
```

Reviewed SQL: [`create_signal_center.sql`](../backend/utils/create_signal_center.sql). `make signal-cleanup SIGNAL_CLEANUP_ARGS="--apply"` performs the configured expiry deletion and requires the operator's intended cleanup scope. Keep automatic cleanup disabled during development.

| Environment variable | Default / purpose |
| --- | --- |
| `SIGNAL_SCAN_SCHEDULER_ENABLED` | `false`; allow ready-session task scheduling |
| `SIGNAL_REPORT_DELIVERY_ENABLED` | `false`; allow SMTP, also required when enabling a task |
| `SIGNAL_REPORT_RETENTION_ENABLED` | `false`; allow worker cleanup |
| `SIGNAL_REPORT_STORAGE_DIR` | repository `data/signal-reports`; persistent shared directory |
| `SIGNAL_REPORT_PUBLIC_URL` | `http://localhost:3000`; externally reachable report base URL |
| `SIGNAL_SMTP_HOST`, `SIGNAL_SMTP_FROM` | required for email |
| `SIGNAL_SMTP_PORT` | `587`, STARTTLS |
| `SIGNAL_SMTP_USER`, `SIGNAL_SMTP_PASSWORD` | optional server authentication, environment only |

Docker runs `signal-worker` using the same persistent `/app/data/signal-reports` mount as the backend. Local Make supervision restarts the worker after failure. PostgreSQL provides SKIP LOCKED claims, 120-second leases, 20-second heartbeats and at most three attempts. Each pass claims at most one scan, publication, email and export job, giving every stage a turn even when scans keep arriving. All four job stages recover independently. In safe development startup, disable Paper submission/scheduling and all three automatic Signal switches; manual scan/report jobs still execute. No Redis or Celery is needed.

## API and validation

[OpenAPI](../apps/openapi.yaml) is authoritative. Routes cover `/api/signal-scan-plans` (create/list/update/enable), `/api/signal-scans` (enqueue/status/observations/manual report) and `/api/signal-reports` (list/detail/stocks/observations/chart/export/render retry/delivery/retry). Enqueue calls accept `Idempotency-Key`. Plans support `universe_mode=market|basket` and `version_policy=current|fixed`: current selection requires `strategy_keys`, fixed selection requires `strategy_ids`, and only basket mode accepts/requires `basket_id`. Report list filters are `market`, `session_date` and `plan_id`; `available=true` selects published, unexpired reports for the latest-market entries. `GET /api/signal-reports/{identity}/stocks` accepts `q`, `strategy_run_id`, `limit` (default 50) and `offset`, and returns distinct stocks plus per-strategy hit summaries. Observation paging uses `limit`, `offset`, `strategy_run_id`, `instrument_id`, `q`, `direction=bullish|bearish|neutral`, `passes=true|false|all`, and `group=strategy|instrument`. `buy_signal_count` and `buy_stock_count` are explicit new summary fields; existing observation counters retain their meaning. Chart queries require the report, instrument, strategy subtask and signal to belong together.

`GET /api/signal-recipients?q=&limit=20` returns `{ "items": ["name@example.com"] }`. It deduplicates task and delivery recipients before case-insensitive substring search and stable ordering; `q` is at most 100 characters and `limit` is 1–100. Address identity remains exact and case-sensitive, matching existing send/save validation. This is a read-only endpoint and requires no schema upgrade.

`GET /api/dashboard/overview` adds `signal_reports`: latest five published, unexpired summaries, delivery counts and bounded aggregate state. Waiting data, failed/incomplete scans, report failures and mail exceptions also appear in existing alerts. Dashboard reads never run scans, render, send mail, clean assets or load chart history.

```bash
PYTHONPATH=backend:. .venv/bin/python -m unittest backend.tests.test_signal_center backend.tests.test_signal_daily_market backend.tests.test_signal_buy_reports backend.tests.test_signal_daily_api
# Supply only a separately initialized disposable PostgreSQL test database:
SIGNAL_TEST_DATABASE_URL=postgresql+psycopg://127.0.0.1:55441/quant_signal_test \
  PYTHONPATH=backend:. .venv/bin/python -m unittest backend.tests.test_signal_center_postgres
.venv/bin/python -m compileall -q backend/src backend/utils backend/tests
cd frontend
npm test
npm run lint
NEXT_DIST_DIR=.next-signal-center-build npm run build
```

The PostgreSQL test expects the current base schema plus market bar/features tables and writes synthetic data. Do not point it at an existing user database. Browser acceptance should verify manual submission feedback without scan-history requests, strategy-card category/selection states, report deep links, fast selection, zoom/layer/language preservation, mobile/keyboard use and expired links with mail/trading/cleanup disabled.
