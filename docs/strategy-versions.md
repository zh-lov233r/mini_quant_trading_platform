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

Historical reads return saved rules without normalizing them against current defaults. A version can execute only when its recorded algorithm revision matches the installed native catalog. Unknown historical revisions are not inferred or backfilled from the current implementation. Unavailable versions retain their rules and evidence; old runtime environments are not maintained. Creating a parameter version requires an available source algorithm. Research and explicit algorithm adoption handle changes to the algorithm itself.

## API

- `GET /api/strategies/families` accepts `q` for names and keys, `strategy_type`, `status`, `origin`, `limit` and `offset`. Origin values are `all`, `research`, `adopted` and `unknown`. Filters must match the same version. The version total includes all versions of matching families.
- `GET /api/strategies/{strategy_id}/usage` returns the selected version’s origin, total and unavailable counts for each fixed-reference category, and up to 20 visible items per category by default. It lists every signal plan following the family.
- `GET /api/strategies?current_only=true`: current versions; omitting the filter returns individual versions.
- `GET /api/strategies/{strategy_id}/versions`: family history, newest first.
- `POST /api/strategies/{strategy_id}/versions`: `{ "params": {}, "description": "..." }`, with an `Idempotency-Key`; returns a new draft UUID or the original result for a matching retry.
- `POST /api/strategies/{strategy_id}/set-current`: explicitly selects the default family version.
- `PATCH /api/strategies/{strategy_id}/status`: `{ "status": "draft|active|archived" }`.
- `PATCH /api/strategies/{strategy_id}`: renames the family.

The old `PATCH /config` endpoint is removed. Strategy responses include `parent_strategy_id`, `algorithm_revision`, `is_current` and `execution_unavailable_reason` (`null`, `algorithm_revision_unknown` or `algorithm_revision_unavailable`). A draft or current selection does not authorize Paper orders or portfolio activation.

## Schema and validation

The library and usage views read the existing strategy, research and configuration tables. Deploy the backend and frontend together. Databases with the existing version schema need no migration for this update.

The additive schema adds the parent UUID, nullable algorithm revision and current marker, with one current version per family. Review the local database target and row counts before the explicit schema upgrade; back up first and follow [schema operations](research-operations.md). Existing UUIDs and parameter snapshots remain unchanged. Do not invent algorithm identities for old records. There is no Alembic workflow and no automatic schema update on page load.

[Family service tests](../backend/tests/test_strategy_families.py) cover grouping and provenance. The [isolated PostgreSQL acceptance suite](../backend/tests/test_strategy_family_postgres.py) uses a dedicated local test database, deterministic prices and the native engine to check concurrency, fixed references, parameter snapshots and fills at the next session’s open. Browser regressions cover family filters, the switch preview and links to historical proposals.

To exercise the real report links in both languages, point the test frontend at the same isolated database through its API. Set `QUANT_UI_TEST_URL` to that frontend and `STRATEGY_FAMILY_TEST_EVIDENCE` to the native suite’s `family-acceptance-evidence.json`. Run `node --test frontend/tests/strategy-native-report.browser.cjs` from the repository root with the existing Playwright runtime. The browser opens the four saved reports from their respective versions using read-only requests.

## Project references

Multiple projects can reference exact strategy versions. Manual purposes, research sources, adoption and Paper deployments remain distinct; unlinking a manual reference retains assets and derived evidence. Usage links to projects and deployments. Switching the current version does not upgrade existing Paper configurations. See [project center](project-center.md).
