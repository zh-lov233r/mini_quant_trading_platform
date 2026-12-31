# Support and Resistance Strategy

[中文](support-resistance-strategy.zh-CN.md) | [Documentation index](README.md)

`support_resistance` is a long-only daily strategy implemented exclusively by the shared C++ kernel. Backtests and Paper use the same detector, signals and risk rules. Creating a strategy never enables scheduling or authorizes broker actions.

## Frozen zones and phases

- Confirm Pivots after 3 right-hand bars (3 left-hand bars by default). Extreme ties within 0.05 candidate ATR choose the earliest bar.
- By default, two confirmed pivots of the same kind on different sessions can form a candidate line. With two points, the slope is their price difference divided by the difference in session indices. The minimum pivot count can be raised. There is no additional spacing requirement. For example, lows on sessions 4 and 9 with four right-hand confirmation bars can form a zone at the close of session 13. The first eligible signal close is session 14. Candidates must still pass the slope, residual and zone-conflict checks. Only pivots in the current phase and the detection window (120 sessions by default) are eligible. Multi-point fits use weighted Theil–Sen.
- Rank candidates deterministically by member count, recency weight, residual, price distance and Pivot keys. Keep up to 3 zones per source kind (configurable 1–5); existing zones consume slots and cannot be replaced.
- Each final member contributes its daily ATR14 on the pivot date. The fit weights each value by `0.5^(age_in_sessions / decay_half_life)` at confirmation. The half-life must be a positive whole number of sessions and defaults to 60. The weighted median supplies the same ATR scale for slope filtering and zone sizing. With two pivots, the newer one determines the median.
- The API stores this scale in `atr_width`. The half-width is the larger of `zone_half_width_atr × atr_width` and the largest absolute member price residual. At the default multiplier of 0.5, a scale of 3.5 and a residual of 1.2 give a half-width of 1.75. A residual of 2.5 raises it to 2.5.
- Confirmation freezes membership, anchor, slope, ATR scale, width and role. Only projection along the slope continues. Rising prices do not turn resistance into support. The regime classifier also uses the frozen scale to judge boundary direction, so regime labels and trade dates can change.
- All zones, including opposite roles, must remain disjoint. Reject a candidate whose band touches or crosses an existing band anywhere in their shared fitting/effective history. Do not move or narrow existing zones.
- Before each day's signal decisions, invalid geometry, projected touching/crossing, or a close strictly below support's lower edge / above resistance's upper edge ends the entire phase. Reasons are respectively `invalid_geometry`, `zone_conflict`, `close_break`.
- Equality is not a close break. A wick crossing the boundary then closing back is a touch, not a phase break. Touch episodes increment only when a bar enters an intersecting state.
- Break day T starts the new phase; every old zone ends on the preceding actual session. No old-zone BUY is allowed on T. New fits use only confirmed Pivots whose extremum dates are T or later. Insufficient evidence means waiting, not borrowing old members.

The classifier measures boundary direction over a fixed ten-session projection. Zones formed from pivots less than ten sessions apart also participate. Phase identity is independent of the uptrend/downtrend/range/transition classifier. Missing structural evidence is transition. Classifier evidence uses only current-phase confirmed Pivots; frozen members remain available for audit after leaving the candidate lookback window.

## Signals, repeat trading and execution

Bounce confirmation, proximity scoring and initial risk calculations use signal-day ATR14. The position keeps this value as `entry_atr`. For example, a signal-day ATR14 of 8 requires a default bounce of 2 above the upper edge even when the zone's ATR scale is 3.5.

A zone confirmed at the T close is first eligible for a signal on T+1. Signals use forward-adjusted OHLC where available, otherwise unadjusted OHLC. Fills remain at the next valid session open; SELL-first, shared cash, costs, corporate actions and deterministic sorting are unchanged.

Only `support_bounce` entries remain: previous close above a frozen support upper edge, current low touching it, and close recovering at least 0.25 ATR above it. The frozen support slope must be non-negative; a negative slope keeps the candidate in audit with `falling_support_zone` but cannot enter. Uptrend/range permit entry; downtrend/transition do not. Direct breakout and breakout-retest switches, triggers and consumers are removed; other strategies' retest rules are unchanged.

A stock may trade repeatedly in the same unchanged zone. After a prior position is closed, another qualifying bounce can enter again. There is no once-per-zone flag. Existing holdings, strength, risk, market filters and the zone-specific stop cooldown still apply.

The optional market filter (`risk.market_filter_enabled`, off by default) requires the benchmark close to equal or exceed its 200-session simple moving average on the signal date. Missing values block new entries. The default benchmark is SPY (`risk.market_filter_symbol`). Both guided creation and version editing expose this filter for support and resistance. Double bottom has no such filter.

[BUY strength](signal-strength.md) weights reward/risk 25%, member count 15%, observed touches 10%, fitting quality 15%, support proximity 20% and volume ratio 15%. The default minimum is 50. These engineering defaults do not establish profitability.

The nearest frozen support upper edge at or below the close and resistance lower edge at or above the close define the channel. The inner edges must be strictly ordered. At the next valid open, project the frozen channel and recheck slippage-adjusted entry price, costs, reward/risk, risk budget, cash and position limits. Never widen the channel. Rejected entries do not mutate cash or holdings.

The candidate target is the nearest active zone lower edge strictly above the signal close. An active resistance lower edge exactly at the close takes precedence. In that case the target equals the close, reward/risk is zero and the candidate fails the risk check. Keep the rejection in the audit without placing a buy. A support edge at the same price does not have this effect. A strictly higher edge retains its actual distance, even for the smallest positive price gap. If there is no qualifying edge, the candidate uses the close plus `risk.take_profit_atr` times signal-day ATR (default 3 ATR). This fallback cannot replace a missing resistance edge in the entry channel. Changing it may leave every trade unchanged.

The initial stop is the strictest of the frozen support lower edge, 1.5 ATR and the 8% close-stop reference. Gross reward/risk defaults to 1.5 and execution repeats the gate after costs. Planned risk defaults to 0.5% of equity and nominal position cap defaults to 15%.

`risk.max_holding_days` must be a positive integer and defaults to 40. Backtests count the entry session as day 0. A position still open at the limit generates an exit signal at the close for execution at the next valid open.

Phase end does not force liquidation. Open positions retain the frozen initial stop and target. The stop may tighten as support rises. A prior close reaching `risk.break_even_at_r` times the initial risk above the entry price (default 1R) raises the stop to at least the entry price. Here 1R is the filled entry price minus the initial signal-day stop.

A close strictly below the stop triggers an exit for the next valid open. A stop at the entry price can still produce a loss. The close can already be below the stop, and overnight gaps, slippage and fees affect the final result. Realized losses can exceed the planned budget. A stop signal blocks re-entry to that zone for 5 subsequent sessions by default. Target, downtrend and maximum-holding exits still apply.

Posterior outcomes are descriptive only, not BUY ranking or calibrated confidence. One hypothetical pending outcome per instrument/setup does not limit actual repeat trades.

## Lifecycle chart

Default SR view contains candles, volume, support/resistance bands, BUY/SELL signals and fills. No standing Pivot/touch/audit markers, cyan channels or regime backgrounds/legends.

A light dashed retrospective segment runs from the first fitting Pivot to confirmation; it was not tradable at those historical dates. The solid effective segment retains immutable geometry and stops at phase end. Both clip to the current window without changing zoom or joining phases. Invalid historical projection is unavailable, never fabricated.

Trade-linked zones are selected by persisted entry/exit evidence; “Show all zones” reveals other zones in the current window. Hover highlights one actual sloped band and its fixed members/recorded touches. Offscreen Pivot dates remain in details without invented chart coordinates. Gutter labels and leaders avoid candles and volume. Click pins details, blank click/Escape clears, and the shared workspace selector supports keyboard and touch. Nearest centerline wins edge ambiguity; the selector can switch zones. Hover does not fetch data or recreate the chart.

## Persistence and cache

Strategy revision **12**, detector revision **16**, regime revision **4**, algorithm family `pivot-slope-regime-v3`. Prior strategy versions and runs retain their original identities. To run the two-pivot rule, create a new draft from the current SR template with the desired parameters. The new configuration removes `signal.min_line_span_sessions`. New runs use the new detector cache key.

Audit schema v2 adds `support_resistance_materialization_events`. Immutable lifecycle events (`touch`, `invalidation`, `phase_ended`, `regime_transition`, `entry_channel_started`, and `entry_channel_ended`) are stored once with zone/regime rows; candidates, selections, rejections, execution decisions, and score outcomes remain run-scoped. Zone keys include phase identity. Store one active geometry and a terminal record; never rewrite fitting evidence. Old materializations remain linked to historical runs but are excluded from v2 cache lookup. Cache replay must merge shared and run events into the same stable API ordering as a cold calculation.

Audit schema v3 stores price geometry as unconstrained PostgreSQL `NUMERIC`, retaining native ten-decimal quantization and finite, positive, ordered bounds. It supports verified extreme adjusted prices without clipping or excluding instruments; duplicate corporate actions must be resolved independently. Score and residual ranges remain unchanged. Apply [support_resistance_numeric_domain.sql](../backend/utils/support_resistance_numeric_domain.sql) to an existing database only after backup and quiescing writers; this alters column types without deleting records. Existing v2 materializations remain historical evidence and are excluded from new cache lookup.

`GET /api/backtests/{run_id}/support-resistance` returns clipped `geometry` and nullable `formation_geometry`, immutable members/phase metadata and recorded events. Source bars are queried on actual instrument sessions.

Use `?instrument_id=2376` to retrieve one security across ticker changes. The optional ID must be a positive integer. Adding `symbol` narrows the results to the stored group ticker, normally the last ticker in the materialized history. A ticker alone may match multiple identities. Zone versions, regime intervals and both event streams return `instrument_id` (nullable when the stored identity is unavailable). Their `symbol` is a group label and can differ from the ticker on the event date. A filter with no matching security returns empty arrays.

The backtest lifecycle view requests this audit by instrument ID when available. For a renamed security or a reused ticker, it avoids ambiguous ticker-based price bars. When an ID is available it can still show related phase-end evidence from the entry signal through exit or the end of the review period, even when a historical ticker returns no bars. Ordinary entries without an ID use the ticker filter. If the response mixes identities or disagrees with the requested ID, the view hides the ambiguous evidence and explains why. These lookups do not change the detector, orders, fills or returns.

The repository has no Alembic workflow. Apply `backend/utils/create_zzzzzz_support_resistance.sql` only after confirming the exact database, backing it up, and reviewing existing row counts; the application never runs this DDL automatically. Rebuild the native extension before restarting idle backend/workers:

```bash
.venv/bin/pip install --no-build-isolation --no-deps -e backend/native
```

Keep `PAPER_TRADING_SCHEDULER_ENABLED=false` and `PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false` during local backtest validation. Existing broker orders/positions are outside this workflow.

## Authorized old-result cleanup and recovery

The scoped cleanup target is local PostgreSQL `localhost:5432/hzy`, schema `public`. Before applying, freeze exact old run/materialization IDs and recheck statuses, references and row counts. Stop on active tasks or unexpected references; never cancel automatically or broaden the target.

Back up target rows, schema, dependency order, counts and checksums outside the repository; verify readability before deletion. In one controlled transaction, use terminal-run deletion (including explicit transactions) then remove only now-unreferenced frozen old materialization IDs and their zone/regime rows. Never truncate or reset the database.

Preserve strategies, baskets, raw data, daily features, other strategy results, Paper/live records, downloaded reports and broker state. New validation runs must not enter the frozen target list. Verify old IDs are absent/404 and retained objects unchanged.

Restore original IDs in dependency order from the retained backup. On any ID/reference conflict, stop and roll back; do not overwrite newer data. Schema definitions are recovery references, not permission to recreate/drop existing tables.

## Validation

```bash
PYTHONPATH=backend .venv/bin/python -m unittest backend.tests.test_support_resistance_review backend.tests.test_support_resistance_phases backend.tests.test_native_support_resistance backend.tests.test_support_resistance_strategy
PYTHONPATH=backend .venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py'
.venv/bin/python -m compileall -q backend/src backend/utils backend/tests
.venv/bin/python backend/utils/check_support_resistance_integrity.py --json
cd frontend && npm test && npm run lint && npm run build
```

Use an isolated `NEXT_DIST_DIR` when a dev server owns the frontend build directory. Validate desktop hover, touch, keyboard, zoom and console against new-rule runs, not fabricated historical trades. See [effectiveness study](support-resistance-effectiveness.md) for research methodology; old findings do not validate these rules.
