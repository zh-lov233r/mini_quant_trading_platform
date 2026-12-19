# Official event evidence and research risk controls

[中文](event-risk.zh-CN.md)

The event-risk registry records major clinical results and regulatory decisions against stable instrument IDs. It is separate from economic corporate actions such as splits and dividends. The registry and its research overlay do not change Paper portfolios, broker orders, reconciliation or scheduling.

## Register and review evidence

Open **Event risk** (`/event-risk`) to search by company symbol or event title, filter review status and event type, enter an event, import JSON drafts, and inspect revisions. Registration and import create `pending_review` records. Only the local browser's authenticated session, Origin and CSRF controls allow approval, rejection or withdrawal; these review operations are not MCP tools. Every mutation requires `Idempotency-Key`.

Each event keeps its instrument ID and event type. Editing creates another immutable content revision and requires `expected_revision`; it does not overwrite historical content. Revisions record:

- The expected earliest/latest dates and day, month or quarter precision. Month and quarter precision use the complete calendar month or quarter; they must not be silently narrowed to the later actual result date.
- Lifecycle `expected`, `resolved` or `cancelled`. Only `resolved` includes `actual_date`, supported by an already public confirmation.
- An official issuer or regulator HTTPS source, its publication time with timezone, an evidence excerpt and a source fingerprint.
- Independent collection, review and withdrawal timestamps. Review status is `pending_review`, `approved`, `rejected` or `withdrawn`; withdrawal retains the original review time and reason.

The interface displays publication, collection and review timestamps in UTC with an explicit timezone label.

`source_sha256` fingerprints the normalized source URL, authority, publication time and excerpt. It is not a claim that the full web document was downloaded or verified automatically. Reviewers must check the official source, timestamp, precision, identity and completeness themselves. No model approves evidence.

For example, an issuer's November 6 notice that results are expected in December must keep `2025-12-01` through `2025-12-31`. A December 11 results notice is a separate revision with its own publication time. A historical decision on December 1 cannot use the December 11 revision even if both were registered and reviewed later.

## Coverage is a separate reviewed claim

A coverage attestation asserts that official sources were checked for **both supported event types across the entire specified instrument/date interval**. It requires source evidence and a note and also starts pending review. Adjacent approved intervals may jointly cover a window. Registering a single event does not establish complete coverage.

The read-only coverage endpoint returns one state per requested instrument:

| State | Meaning |
| --- | --- |
| `unknown` | Reviewed attestations do not cover the full requested interval, even if some events are known. |
| `covered_no_event` | The interval is covered and there are no reviewed event records available by the window end. |
| `known_events` | The interval is covered and reviewed event evidence exists. |

`qualified` requires zero unknown instruments. Event revisions are retained even when announced before the backtest window or expected after it: their blackout can overlap the window. `event_count` counts known historical event identities, including resolved ones; it is not a count of currently active blackouts. A withdrawn attestation stops qualifying new snapshots. Existing frozen snapshots retain their exact evidence.

Full-universe comparison must wait for full-universe coverage. One verified ticker does not qualify thousands of instruments. Unknown coverage is neither silently treated as “no event” nor handled by dropping stocks from a frozen universe.

## Frozen native research overlay

Native research plans may specify `event_risk`; the adaptive experiment API uses `eventRisk`. This is separate from strategy parameters:

```json
{
  "version": "event-risk-v1",
  "entry_blackout_sessions": 5,
  "resume_after_complete_sessions": 2
}
```

These v1 values are fixed. Runtime-artifact plans do not accept the overlay. Ordinary backtests and plans without the field retain their existing behavior; Paper is not connected to this overlay.

Preflight requires qualified coverage and the official market-session calendar. Approval/queueing freezes the policy, all approved historical event revisions, coverage attestations, source fingerprints, session open/close times, compiled gates and hashes. Rejected and withdrawn records do not enter a new snapshot. Execution chooses the latest revision actually public at the decision timestamp; collection/review time is an audit boundary, not historical information availability. A later registry change cannot rewrite a running research snapshot.

The policy blocks new entries/additions from five trading sessions before the earliest expected date. It also rejects an entry whose next-session execution would cross into that interval. Existing holdings exit before that window using the established signal-at-T-close / fill-at-next-valid-session-open timing; the liquidation preparation close also blocks new entries/additions. A late announcement can only cause a subsequent valid fill; it cannot fabricate an earlier liquidation. Resumption requires two complete trading sessions after a confirmed result. A pre-open publication can count that session; an intraday or post-close publication cannot. The second complete session's close may generate an entry for the next open. Passing an expected date without confirmation does not automatically release the block.

Prices, commissions, slippage, sizing, the strategy's other parameters and the frozen market input remain unchanged. No unavailable stop price is invented for overnight gaps. The run retains `config_snapshot.event_risk_context`; its typed `summary.event_risk` includes policy/context hashes, coverage status/counts and blocked-entry/exit-signal counts (`null` when unavailable). `GET /api/backtests/{run_id}/event-risk?limit=20&offset=0` pages the exact frozen revisions, including their official sources; it follows the run's existing evidence visibility rules, never queries the current registry, and returns 404 when the overlay was not enabled. These frozen revisions intentionally omit the registry's present-day `current_revision` field. Compare a baseline and overlay under identical windows, universe, data and costs. See [research experiments](research-experiments.md) and [backtest review](backtest-performance.md).

## API contract

All routes are under `/api/event-risk` and use local browser identity. Reads never create tables, fetch web pages, call models or contact a broker.

| Route | Behavior |
| --- | --- |
| `GET /events` | Paginated current revisions; `q` searches title/symbol, with `instrument_id`, `event_type` and `status` filters. |
| `POST /events` | Create one pending event. |
| `POST /events/import` | Atomically import `{ "events": [...] }`, at most 100 pending events. |
| `GET /events/{event_id}` | Read all historical revisions. |
| `PUT /events/{event_id}` | Add content revision with `expected_revision`. |
| `POST /events/{event_id}/revisions/{revision}/review` | `decision` is `approve`, `reject` or `withdraw`; requires `expected_status` and `reason`. |
| `GET /coverage` | Read coverage using repeated `instrument_ids`, `date_start`, `date_end`. |
| `GET /coverage/attestations` | Paginated attestations, filterable by instrument/status. |
| `POST /coverage/attestations` | Create pending complete-interval coverage evidence. |
| `POST /coverage/attestations/{attestation_id}/review` | Explicit human review with status conflict checking. |

Lists default to 20 records and accept `limit` up to 100 plus `offset`. Missing schema returns `event_risk_schema_missing` (503); incomplete execution coverage returns `event_coverage_incomplete` (409). Conflicting edits, reviews and reused idempotency keys return 409. See [OpenAPI](../apps/openapi.yaml) for exact required/nullable fields. Server callers use `src.event_risk.service.freeze_snapshot(db, instrument_ids, start, end)` and receive a deterministic schema-v1 snapshot; coverage is mandatory by default.

## Explicit schema rollout and recovery

There is no Alembic workflow. The additive schema creates `event_risk_events`, `event_risk_revisions`, `event_risk_coverage` and `event_risk_operations`, plus immutable-content triggers for revisions and attestations. No existing market, research or Paper rows are modified. Nothing installs this schema at startup or when opening a page.

First validate against an isolated PostgreSQL database with the `instruments` base table. The utility defaults to a read-only preflight, verifies the exact database and `public` schema, and reports affected tables and counts:

```bash
DATABASE_URL=postgresql+psycopg://localhost:5432/quant_event_risk_test_20261123 \
  .venv/bin/python backend/utils/event_risk_schema.py \
  --expected-database quant_event_risk_test_20261123
```

For the everyday database, first inspect the exact target and counts, back up the schema and affected data/dependencies, verify restoration in isolation, and obtain the applicable structure-upgrade authorization. Only then apply explicitly:

```bash
.venv/bin/python backend/utils/event_risk_schema.py --expected-database hzy
.venv/bin/python backend/utils/event_risk_schema.py --expected-database hzy --apply
```

The target must match the configured connection; specifying a name does not switch databases. `DATABASE_URL` takes precedence over `.env`. The apply runs transactionally with an advisory lock, a five-second lock timeout and before/after row-count checks. It is repeatable. [event_risk.sql](../backend/utils/event_risk.sql) is generated from the same ORM and trigger definitions. On failure the transaction rolls back; restore from the verified backup only under the relevant data-change authorization. Never drop existing tables as a routine retry, and never approve imported records as part of deployment.

Focused validation:

```bash
PYTHONPATH=backend \
  EVENT_RISK_TEST_DATABASE_URL=postgresql+psycopg://localhost:5432/quant_event_risk_test_20261123 \
  .venv/bin/python -m unittest backend.tests.test_event_risk_registry -v
```

The integration test verifies the named local isolated target, repeated application and immutable UPDATE/DELETE behavior; its evidence writes roll back. Omitting the test URL skips the PostgreSQL case explicitly. Models, market suppliers and brokers are not called.
