# Strategy versions

[中文](strategy-versions.zh-CN.md)

A strategy family uses a stable `strategy_key`. Each version has its own UUID, immutable normalized parameters, algorithm revision and optional parent version. Creating a family requires an unused name; matching a name never creates another version implicitly.

## Find a family in the library

Open `/strategies` to browse all families, 20 per page by default. Each row shows the current version, number of versions, lifecycle and algorithm availability. Search by family key or a current or historical name, or filter by category and research origin. The results identify matching versions. Open a version to inspect its own rules, evidence and fixed references. Research plans with the same display name can have distinct family keys.

The version detail page derives origin from research records. A draft created to execute a research plan links to its topic and plan. A formally adopted version links to the verification evidence visible to the reader. Other versions show that there is no verified research origin. Versions in the same family can have different origins. The history identifies missing parent or algorithm information and shows the recorded category for each version, including families with mixed historical categories.

## Create and select versions

**Create version** saves the next draft in the family with the selected version as its parent. **Copy as independent strategy** preloads its parameters and starts a new family at v1 with its own evidence. Copying historical rules validates the new draft against the currently installed algorithm.

**Set current** previews the signal plans that follow the family and shows which are enabled or paused. After confirmation, the library shows the selected version. A following plan resolves and freezes that version the next time it queues a scan. Already queued scans, fixed plans, backtests, frozen research and Paper allocations keep their recorded version UUIDs. Open usage to inspect fixed references separately from following plans. See [Signal Center](signal-center.md).

Expand **Compare with parent** to inspect saved parameter and algorithm-revision differences for a derived version. Its evidence panel links the research and verification records behind adoption. Recent manual backtests in the strategy detail view exclude runs overlapping sealed research windows before pagination.

Lifecycle status is editable separately for each version. Renaming changes the display name of every version in the family without changing its key. Versions referenced by research, runs, scans, allocations, transactions or descendants cannot be deleted; archive them instead. A current version with siblings must be replaced as current before deletion.

## Algorithm availability

Ordinary execution requires a saved algorithm revision matching the installed catalog. If the identity is unknown or unavailable, history still shows the original rules. Choose an upgrade within the family, inspect the new algorithm and parameter differences, validate and confirm the draft. The proposed support/resistance r13 parameters still omit `signal.min_line_span_sessions`, retired in r12. Review other unrecognized fields before continuing. The original UUID, algorithm identity, evidence and current selection survive the upgrade. If the original build and frozen inputs are available, follow the [independent replay guide](backtest-performance.md) to rerun the original backtest.

Support/resistance r13 corrects split and reverse split units on unadjusted bars. The open rebases existing zones, price and volume history, pending instructions and exit levels while retaining the original signal record. Replay observes the effective date of each zone version. Already adjusted prices need no second adjustment. Geometry caches from an older revision are ineligible. Upgrading does not activate the strategy.

### Trend and momentum breakout r2

After rebuilding and loading the native kernel, choose **Upgrade to family draft** in the strategy's version history. Existing records and the published selection stay intact until you act. You can also send `{"message":"Review r2"}` to `POST /api/strategies/{strategy_id}/upgrade` with the idempotency key described below.

- `trend` retires the unused `signal.atr_multiplier`. When you omit `params`, the upgrade removes only this field from the proposed draft. Remove it yourself when submitting edited parameters. Validation rejects unknown signal fields. Review `risk.stop_loss_atr`, `risk.take_profit_atr` and `risk.stop_loss_pct`. ATR stops and targets still use the current day's ATR14. Trading rules are unchanged.
- `momentum_breakout` keeps the same parameters. A valid day-T close and entry cost suffice for fixed stop and profit exits. With a valid close, a break below SMA20 or a 20-day return meeting the exit condition can independently trigger a sale, even if the other indicator or volume data is missing. Entries still require all confirmations. Missing indicators and unavailable raw scores appear as null. Prices still use forward-adjusted values when available and otherwise use unadjusted values. Backtests attempt fills at the next available session open.

Backtest and verify the new draft, then separately confirm admission and publication as described below. Upgrading cannot start order submission.

## From research to publication

1. One sequence of version numbers spans the family. New families begin at unpublished v1, which can be backtested manually. Existing current selections remain intact. The first admission establishes `main`. Branches advance on commit, tags stay pinned and the version tree identifies both parents of a merge.
2. Select two versions and their runs. Review windows, universes, benchmarks, capital, costs and input digests. When conditions differ or are missing, avoid attributing a performance difference to the rules alone. Access checks hide sealed periods. See [research experiments](research-experiments.md) for authorized verification after research and dynamic retention.
3. Select formal verification on a completed manual backtest with an intact archive. Confirm the specific inputs, build, costs and window of that run. The system independently computes and compares the ledgers. Replay alone grants no admission eligibility. Formal research adoption requires a traceable verification job with matching rules and build. Failed validation leaves a draft. Missing materials require a fresh backtest on an executable draft.
4. For divergent branches, preview changes from the common ancestor. One-sided edits merge automatically. Resolve competing values individually. Optional AI advice explains a suggestion from the three values. The server rechecks branch heads and ancestry and saves a two-parent draft requiring independent verification. A non-divergent branch can advance `main` directly upon admission.
5. Confirm admission after verification. For publication, separately review the following plans and supply a reason. A changed selection or following plan requires a fresh preview. Republish a previously admitted, still executable and verified version to switch back. To restore older rules on the main line, create a new revert from an ancestor and verify again. The journal records local browser attribution, time and origin. These operations cannot start order submission.

## API

- `GET /api/strategies/families` accepts `q` for names and keys, `strategy_type`, `status`, `origin`, `limit` and `offset`. Origin values are `all`, `research`, `adopted` and `unknown`. Filters must match the same version. The version total includes all versions of matching families.
- `GET /api/strategies/{strategy_id}/usage` returns the selected version’s origin, total and unavailable counts for each fixed-reference category, and up to 20 visible items per category by default. It lists every signal plan following the family.
- `GET /api/strategies?current_only=true`: current versions; omitting the filter returns individual versions.
- `GET /api/strategies/{strategy_id}/versions`: family history, newest first.
- `GET /api/strategies/{strategy_id}/history` returns versions, events, branches, tags, visible runs, valid verification, previously admitted versions and a publication token for this target. The following actions use POST under the same strategy path with a local browser session and CSRF check. Writes require an `Idempotency-Key` and matching retries reuse the result. Preview needs no key. Conflicting changes return 409 and invalid parameters return 422.
- `refs` accepts `{"kind":"branch","name":"risk"}` or a tag. Call `versions` on the branch head with full `params` and optional `branch`, `message` and `description`. Send `message` and optional reviewed parameters to `upgrade`.
- Call `merge-preview` on the main head with e.g. `{"branch":"risk","ai":false}`. For `merge`, send the branch, `source_id`, `base_id`, `message` and `choices` mapping each conflict path to `ours` or `theirs`. Send `source_id` and `message` to `revert`.
- `verify` and `replay` take a `run_id`. Call `admit` with `{"expected_main_id":null,"message":"First admission"}` initially, then supply the expected main UUID. Send the latest `preview_token` and a `message` to `set-current`.
- `PATCH /api/strategies/{strategy_id}/status`: `{ "status": "draft|active|archived" }`.
- `PATCH /api/strategies/{strategy_id}`: renames the family.

The old `PATCH /config` endpoint is removed. Strategy responses include `parent_strategy_id`, `algorithm_revision`, `is_current` and `execution_unavailable_reason` (`null`, `algorithm_revision_unknown` or `algorithm_revision_unavailable`). A draft or current selection does not authorize Paper orders or portfolio activation.

## Schema and validation

From the repository root with `PYTHONPATH=backend`, review `python -m backend.utils.research_schema --sql` and `python -m backend.utils.research_dual_path_schema --sql` for the new `strategy_version_events` and `research_retention` tables and the change to the `strategies.is_current` default. Missing flags become false. Follow the operations guide for read-only preflight, target and row counts, available storage, backups and an isolated recovery rehearsal of the database and matching archives. Deploy the backend, workers and frontend together after the authorized schema update.

The additive schema adds the parent UUID, nullable algorithm revision and current marker, with one current version per family. Review the local database target and row counts before the explicit schema upgrade; back up first and follow [schema operations](research-operations.md). Existing UUIDs and parameter snapshots remain unchanged. Do not invent algorithm identities for old records. There is no Alembic workflow and no automatic schema update on page load.

[Family service tests](../backend/tests/test_strategy_families.py) cover grouping and provenance. The [isolated PostgreSQL acceptance suite](../backend/tests/test_strategy_family_postgres.py) uses a dedicated local test database, deterministic prices and the native engine to check concurrency, fixed references, parameter snapshots and fills at the next session’s open. Browser regressions cover family filters, the switch preview and links to historical proposals.

To exercise the real report links in both languages, point the test frontend at the same isolated database through its API. Set `QUANT_UI_TEST_URL` to that frontend and `STRATEGY_FAMILY_TEST_EVIDENCE` to the native suite’s `family-acceptance-evidence.json`. Run `node --test frontend/tests/strategy-native-report.browser.cjs` from the repository root with the existing Playwright runtime. The browser opens the four saved reports from their respective versions using read-only requests.

## Project references

Multiple projects can reference exact strategy versions. Manual purposes, research sources, adoption and Paper deployments remain distinct; unlinking a manual reference retains assets and derived evidence. Usage links to projects and deployments. Switching the current version does not upgrade existing Paper configurations. See [project center](project-center.md).
