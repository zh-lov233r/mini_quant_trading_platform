# Research Operations

[中文](research-operations.zh-CN.md) | [Documentation index](README.md)

## Schema and startup

This repository has no Alembic workflow. `research_schema.py` prints the sanitized database target and missing tables by default. `--sql` produces the checked-in `research_topics.sql`. Only explicit `--apply` creates missing tables and the approved-plan immutability trigger. It removes no fields or data. The Docker bootstrap skips this file.

For [version history](strategy-versions.md) and [evidence retention](research-experiments.md), verify that the base strategy, run and experiment tables exist first. Review the additive `strategy_version_events` and `research_retention` tables before enabling the updated API. Neither table backfills a historical algorithm or grants approval. Stop writers and workers, verify the exact local target and row impact, and take private, matching backups of the database, replay archive and frozen research files before an authorized apply. Rehearse recovery in isolation. Restore the matching set together if rollback is needed.

At the repository root with `PYTHONPATH=backend`, run `python -m backend.utils.preview_replay_retention` to inspect the native archive. Every live run and existing replay report protects its manifest and shared files. The inventory reports detached digests and bytes only. Queued jobs, running jobs or pending reviews block the report. Restore missing dependencies before reassessing. This command has no deletion mode.

On a fresh database, initialize the base Quant schema first, then install the research tables and the research-topic foreign key using the separately reviewed `remove_agentops_schema.sql`. On an existing database, stop old research producers, drain native jobs, inspect exact lineage, back up, retire old records, create the additive tables and explicitly remove the old identity column. No startup task performs the destructive change. The identity-removal script refuses nonempty legacy experiments.

```bash
make research-schema
make research-schema RESEARCH_SCHEMA_ARGS=--sql
# After target/count/backup review:
make research-schema RESEARCH_SCHEMA_ARGS=--apply
# Separately review/apply backend/utils/remove_agentops_schema.sql after retirement.
PAPER_TRADING_SCHEDULER_ENABLED=false PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false make dev-backend
make backtest-worker-manager
make research-worker
```

`make dev` includes the research worker. Docker Compose has a separate `research-worker` service; install its schema before starting it. Web liveness is not schema readiness. Missing research schema returns a structured 503 from the topic API. Missing AI access does not prevent the core Quant platform from operating. Do not start another research worker against the same database: the PostgreSQL ownership lock permits one controller/producer process. `RESEARCH_WORKER_CONCURRENCY` controls its trial submission concurrency (default 2); native execution remains controlled by the existing backtest worker manager. SIGTERM waits for safe producer shutdown; durable jobs and task versions support restart. For an execution-code update, stop new submissions, let active jobs commit, verify the durable queue has no queued/running jobs, and wait for the on-demand backtest worker and its process pool to exit before resuming the producer. A process pool can serve multiple jobs: a new job ID does not prove that new code was loaded. Check the new worker identity and stored output; do not retry completed work or change attempt counts to deploy code.

The controller runs one tick at a time in a worker thread with its own database session. Long approval-input rechecks do not block the existing two-second heartbeat loop or signal-study coroutine. Trial preparation already uses the trial worker’s thread boundary. Shutdown waits for an in-flight controller transaction; it does not overlap or replay that tick.

Signal Center has its own worker, storage and controls. Do not include it in research restarts, cleanup, context or evidence. Always keep both Paper scheduler flags false for local research verification.

## Signal computation, runner upgrades and recovery

Independent signal studies run as durable `ResearchStep` work under the existing research worker; there is no additional signal-research service or Signal Center dependency. Approval requires the local daily market calendar, including closed dates and actual UTC open/close times, existing daily bars/features and one unambiguous benchmark identity. The platform freezes data, algorithm/parameter identities and calendar boundaries before observation. Global seals cover warmup and declared auxiliary context as well as report windows. No market download is performed by a candidate.

Registered native observations require the same installed build, ABI, kernel and algorithm revision as approval. Custom observations additionally require an artifact built with `capabilities=["observe_market"]` and `observation_contract=1`, using a trusted runner that includes the fixed `observe` operation. An older runner lacking this operation must be replaced for new approvals; never edit an already frozen wheel or its manifest. Build a separate image tag when validating an upgrade, then configure the same image in the backend that approves work and the engineering worker that executes it:

```bash
docker build -f backend/engineering.Dockerfile -t quant-engineering-runner:signal-observe .
docker image inspect quant-engineering-runner:signal-observe --format '{{.Id}}'
# Use the inspected immutable sha256 digest as QUANT_ENGINEERING_IMAGE for acceptance.
# Confirm the test database and isolated Quant profile before starting supervised services:
QUANT_ENGINEERING_IMAGE=sha256:REVIEWED_IMAGE_DIGEST \
  PAPER_TRADING_SCHEDULER_ENABLED=false PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false make dev
```

Use the Linux architecture supported by the approved compiler/wheel; an existing amd64 image on an ARM host needs an explicit `--platform linux/amd64` when deriving a test image. `make engineering-image` builds the default `quant-engineering-runner:1`; it does not select a separately named test image. If Docker cannot resolve a tag but can inspect its local immutable image ID, configure that verified ID explicitly. Existing approvals retain their recorded image digest. The trusted image installs platform dependencies at image-build time; candidate build/test/observe containers remain offline and cannot add dependencies.

`QUANT_ENGINEERING_ROOT` must match across backend, engineering and research workers. Its `signal-studies/{step_id}` directories retain frozen arrays, sidecars, payload and published `result.json`; preserve them alongside database evidence. Candidate observation containers receive only the approved prefix through T, never the full future-label dataset. The platform checks output identity and computes labels after the container returns. The published JSON is capped at 128 MiB. The evidence API verifies exact topic/step ownership, completion, opened windows, managed location and SHA-256 before returning at most 100 events per page; it never returns a host path.

Each claimed attempt reserves its full prefix and statistical-cell allocation. Progress records calls before dispatch and statistics before inference. A completed atomic receipt is recovered only when attempt ID, frozen payload/data identity, phase and window match. Otherwise the step becomes uncertain and retains its reservation; restarting the worker does not replay it. Explicit browser retry first reconciles any old container, charges an uncertain prior attempt's full reservation, then requires enough remaining budget for the new attempt while preserving unopened holdout reserves. Failures retain actual recorded usage; cancellation preserves already published evidence. Do not delete receipts, modify counters or manually reset a running attempt to bypass reconciliation. A new approved revision is needed to expand scope or budgets.

Focused tests use only temporary files and an in-memory database, without an application database, model or Docker daemon; the opt-in container test actually builds and observes a custom native category and checks parity on a physical prefix:

```bash
PYTHONPATH=backend:. PAPER_TRADING_SCHEDULER_ENABLED=false PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false \
  .venv/bin/python -m unittest backend.tests.test_signal_research backend.tests.test_signal_jobs
QUANT_RUN_ENGINEERING_DOCKER=1 QUANT_ENGINEERING_IMAGE=sha256:REVIEWED_IMAGE_DIGEST \
  PYTHONPATH=backend:. PAPER_TRADING_SCHEDULER_ENABLED=false PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false \
  .venv/bin/python -m unittest backend.tests.test_engineering_container.EngineeringContainerAcceptance.test_unregistered_observation_build_and_physical_prefix_parity
```

A separate real-model acceptance needs an explicitly selected isolated database, available model/reasoning configuration, reviewed base commit and small approved engineering/signal budgets. Keep ordinary workspace records and runner tags intact. Small synthetic samples establish the model/build/observation/evidence workflow, not signal significance; expected insufficient-inference results are valid. Report mocked tests, installed-native computation, actual container execution and actual model calls separately. See [signal semantics and statistics](research-development.md#independent-signal-research).

## Scoped retirement and recovery

The approved local retirement target is loopback PostgreSQL port 5432, database `hzy`, schema `public`. Recheck it before applying; never infer the database from a saved report alone. Retired standalone deployment names are `agentops-postgres` and its exclusive `docker_agentops-postgres-data` volume. Preserve `coding_agent` source, Git history and credentials.

`retire_agentops.py` defaults to read-only. Its input is a reviewed map of explicit AgentOps tool-result backtest IDs to evidence locations, not a strategy-origin filter. It validates terminal runs, zero active jobs, known foreign-key dependencies and the exact expected counts. The current retirement requires all four old experiment tables to be empty; newly discovered experiment rows stop the operation for a new lineage review. It locks only affected Quant tables, creates/verifies a compressed scoped recovery backup, checks preflight drift, deletes exact linked details/runs and removes stale origin metadata from survivors in one transaction. It hashes complete surviving strategies and runs to detect unintended changes.

```bash
PYTHONPATH=backend .venv/bin/python backend/utils/retire_agentops.py \
  --database hzy --proof /private/backup/verified-backtest-ids.json \
  --manifest /private/backup/quant-delete-manifest.json
# After review, repeat the exact command with:
# --apply --backup-dir /private/backup
PYTHONPATH=backend .venv/bin/python backend/utils/restore_agentops_backup.py \
  --database quant_ai_retirement_restore_test --backup-dir /private/backup
# Restore is also dry-run unless --apply is supplied.
```

Backups contain a SHA-256 manifest and full affected rows, including run details and all retained strategy/run metadata needed for recovery. Verify recovery in a separate local database initialized with the saved schema before applying to the actual target. The restore utility validates checksums, table/column identity and the explicit local database; it never resets schemas. Restore into a matching schema with its shared dependencies present. Preserve both logical and exclusive-volume backups of standalone AgentOps before removing that specific stopped container and volume. Inventory workspace manifests, file ownership and symlinks before removing individual runtime directories; do not follow symlinks, delete source directories, sweep Docker volumes or touch remote PRs. Unverified ownership stops that part of cleanup.

## Verification

The opt-in integration tests enforce the exact disposable local database name and require explicit environment variables. Initialize its base/additive schema first. They create synthetic research records, exercise concurrent keys/approvals/submissions/AI callbacks, and run a real STDIO client through the installed native engine. They do not use vendor or broker APIs.

```bash
PYTHONPATH=backend:. .venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py'
RESEARCH_TEST_DATABASE_URL=postgresql+psycopg://localhost:5432/quant_ai_research_test \
  PYTHONPATH=backend:. .venv/bin/python -m unittest backend.tests.test_research_postgres
DATABASE_URL=postgresql+psycopg://localhost:5432/quant_ai_research_test RUN_RESEARCH_STDIO_TEST=1 \
  PYTHONPATH=backend:. .venv/bin/python -m unittest backend.tests.test_research_stdio
```

Run frontend tests, lint and an isolated production build as documented in the root README. Validate both languages, plan approval, waiting/blocked states, evidence, source loss and narrow screens in a rendered browser. Preserve verification logs and deletion/recovery manifests outside Git. See [research behavior](research-experiments.md) and [MCP profile](quant-mcp.md).

- [Platform Codex chat, model selection and automatic analysis](codex-chat.md)

## Research project schema upgrade

Projects add `research_projects` and `research_project_summaries`, topic membership and creation context, and rename chat configuration/turn/event `topic_id` to `conversation_id` referencing the conversation. Conversations explicitly belong to exactly one project or topic; turns add background and evidence manifests. Summary versions reject in-place updates; a project pointer selects the current summary. There is no Alembic or startup migration.

```bash
make project-schema                         # Read only: target, counts, active calls and expected impact
make project-schema PROJECT_SCHEMA_ARGS=--sql
# Verify backup/restore rehearsal, then stop the Codex worker and its supervisor loop:
make project-schema PROJECT_SCHEMA_ARGS=--apply
```

For a fresh installation, run the existing `research-schema` and `codex-schema` workflows before `project-schema`. Existing installations must use the project upgrade utility instead of just rerunning table-creation SQL. `--apply` locks the affected tables and worker ownership in one transaction; active calls or lock conflicts abort it. Repeated execution preserves existing records, IDs, configurations, messages, events and remote thread IDs without deleting topics, market data or backtests. Deploy the updated backend and Codex worker together after the schema change; old code cannot use the renamed columns.

Before deployment, inspect the actual database/schema, table counts, research and AI activity, and disabled Paper scheduling; back up schema and research/chat data. Restore to a new isolated database in pre-data, data, post-data order, verify two upgrade runs and equality of every original field, avoiding circular-FK failures in data-only restores. Read-only `GET /api/research/projects` and topic listings should succeed. Database identity backups do not contain platform login credentials; separately retain the existing isolated `QUANT_CODEX_HOME`.

The dry-run determines the current target; do not infer it from documentation. Record the actual target, backup path and verification results during deployment. Recovery should first restore the backup to an independent database with the old code. Obtain explicit authorization before replacing the current database; do not perform a destructive in-place restore. Start acceptance services with `PAPER_TRADING_SCHEDULER_ENABLED=false` and `PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false` explicitly set.

Run `backend.tests.test_project_postgres` with `PROJECT_TEST_DATABASE_URL=postgresql+psycopg://localhost:5432/quant_projects_upgrade_<suffix>` for concurrency checks; only dedicated local upgrade-test databases are accepted. These tests create isolated records without dispatching real AI. Separately verify real project discussion, topic creation and summary saving, confirming that no experiments or backtest jobs were added.

## Strategy versions and dual-path research upgrade

Run this upgrade after the base research, Codex and project schemas. It adds immutable strategy lineage and algorithm identity, one current version per family, explicit research kind and baseline snapshots, baseline candidate flags, and the engineering run, runtime artifact, verification and outcome tables. It also allows a blank per-turn Codex timeout; existing timeout values are preserved. Approved engineering specifications and runtime artifact contents are protected by database triggers. Artifacts have no automatic lifetime; status remains editable for explicit revocation.

```bash
make research-upgrade RESEARCH_UPGRADE_ARGS=--dry-run
make research-upgrade RESEARCH_UPGRADE_ARGS=--sql
# After reviewing the actual target and activity, stop the backend and worker supervisors.
# Replace the database, schema and new backup path with the reviewed values:
make research-upgrade RESEARCH_UPGRADE_ARGS='--apply --expected-database DB_NAME --expected-schema public --backup /private/backup/research-upgrade.dump'
```

The default and `--dry-run` are read-only. They report the actual server/database/schema, affected row counts, pending or uncertain work, worker ownership and expected changes. Apply refuses a target mismatch or active work, acquires worker ownership and table locks, creates a private custom-format `pg_dump`, verifies it with `pg_restore --list`, and writes a SHA-256 JSON manifest before running transactional DDL. Both PostgreSQL client tools must be installed. Existing row counts are checked before commit. Each apply needs a new backup path. No records are deleted; market data, broker state and saved parameters remain unchanged.

Missing current markers become `FALSE` and new records default to `FALSE`. Existing explicit selections, UUID references and evidence survive the upgrade. Unknown algorithm revisions remain `NULL`. Historical rules remain readable. Execution requires a known available algorithm. Families without a current version require formal verification, human admission and publication. The research contract requires a non-null project and research kind. Use the explicit cleanup below for disposable legacy research.

The checked-in `research_dual_path.sql` matches `--sql` and is intentionally excluded from automatic bootstrap. Existing installations use the upgrade command instead of rerunning creation SQL. Deploy the backend, workers and frontend together after upgrading; there is no automatic startup migration or Alembic workflow. Before deployment, rehearse the upgrade and restore against an isolated database, including the immutable-rule triggers and a second upgrade. The scoped backup contains the changed tables, so restore into an isolated copy with the remaining base dependencies available. Preserve the archive and manifest; inspect a restored copy with the old code before seeking authorization for any replacement of the original database. Archive listing and row counts do not substitute for this restore rehearsal.

`backend.tests.test_research_dual_path_postgres` opts in only when both `DATABASE_URL` and `RESEARCH_DUAL_PATH_TEST_DATABASE_URL` select the same local `quant_ai_research_upgrade_<suffix>` database with the schemas installed. It appends synthetic records, exercises PostgreSQL triggers and concurrent version selection, and executes 13 real native computations through baseline, candidate, holdout, full verification and idempotent adoption. It uses one deterministic instrument with complete weekday bars/features; no real AI, vendor downloads or broker calls are involved. It does not reset or delete the test database. These checks establish workflow and reproducibility, not investment performance.

## Topic ownership constraints and explicit test-data cleanup

Every topic requires a storage owner and research kind. Independent conversations use dedicated internal projects. The historical cleanup below is separate from the conversation navigation upgrade. Fresh creation SQL has non-null columns; an existing disposable research workspace uses this explicitly authorized cleanup, which removes research records and applies both constraints in the same transaction. There is no startup migration, legacy-topic conversion or Alembic workflow.

```bash
make research-project-reset > /tmp/research-cleanup-manifest.json
# Stop backend writes and research/Codex/engineering/backtest worker supervisors first.
make research-project-reset RESEARCH_PROJECT_RESET_ARGS="--apply --manifest /tmp/research-cleanup-manifest.json --backup /absolute/private/path/research-before-cleanup.dump"
```

The default is read-only: it reports the exact database/schema, record IDs/counts and fingerprints, active work and worker locks. Review the manifest and deletion scope before apply. Apply requires idle workers, acquires ownership and table locks, rechecks the manifest, then makes a private custom-format archive with a SHA-256 manifest and validates it using `pg_restore --list`. Research backtests use the existing terminal-run deletion service, including explicit transaction cleanup. Other runs, strategies, baskets, accounts and trading configuration are fingerprint-checked and preserved. Source market data, shared SR materializations, account/session files and saved reports are not deleted. Unknown inbound references, adopted-strategy references, active calls or changed records block cleanup. Failures roll back; a fresh empty preflight can be applied repeatedly without further deletion.

The archive contains complete affected tables and their definitions. Restore only into a separate database with matching shared dependencies, verify the restored rows, then decide any recovery of the live database separately. Keep the archive and its manifest. Restart the backend and workers after completion, keeping `PAPER_TRADING_SCHEDULER_ENABLED=false` and `PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false`. Run creation acceptance in an isolated database so the cleared daily workspace remains empty.

The opt-in cleanup integration tests use `RESEARCH_PROJECT_RESET_TEST_DATABASE_URL` pointing to an empty local `quant_research_project_reset_*` database and cover rollback, preservation, repeat execution and drift/reference rejection.

## Conversation task draft upgrade

After the research, Codex, project and dual-path schemas are ready, explicitly add `research_task_drafts`. Each draft retains its original conversation route and stores the exact entry source, card revision, generating turn and promoted topic/first planning-turn references. Existing chat tables and execution state are reused. There is no Alembic or startup migration.

```bash
make research-task-draft-schema
make research-task-draft-schema RESEARCH_TASK_DRAFT_SCHEMA_ARGS=--sql
# Stop the idle Codex worker and its supervisor; verify the exact database and public schema:
make research-task-draft-schema RESEARCH_TASK_DRAFT_SCHEMA_ARGS='--apply --expected-database DB_NAME --backup /private/backup/task-drafts-before.dump'
```

The default is read-only, reporting the exact target, project/topic/chat counts, missing table and active calls. Apply requires no queued, running or uncertain calls, obtains Codex ownership and project scope locks, locks affected tables, and creates a mode-0600 custom-format backup verified with `pg_restore --list` and a SHA-256 manifest. The transaction only adds the required table and checks original counts before commit; rerunning creates no extra records. Use a new backup path for every apply. Validate restoration in an isolated database with matching dependencies before considering replacement of the current database.

Deploy backend, Codex worker and frontend together, preserving the platform login directory. Start and chat writes retain local session, CSRF, idempotency and ownership checks: `POST /api/research/projects/start` saves the first message/draft, and the task workspace API restores the draft-specific conversation. The scoped AI turn saves the structured card and automatically promotes it after resolving purpose and subjects; there is no manual `/confirm` action. Promotion does not approve computation. The `research-project-reset` manifest includes drafts; any deletion still needs separately authorized exact scope.

Use a dedicated isolated database for validation. Intake-only real-model acceptance ends at an unapproved plan with research/engineering/backtest workers stopped; both Paper scheduler flags remain false. A separately approved engineering acceptance follows the signal runner procedure above. Report real calls, database transaction checks and intercepted browser fixtures separately, without acceptance records in the daily research database.

The opt-in intake transaction test uses `RESEARCH_INTAKE_TEST_DATABASE_URL` pointing to a dedicated local `quant_research_chat_*` database with the current schema. Run `PYTHONPATH=backend:. .venv/bin/python -m unittest backend.tests.test_research_task_drafts.TaskDraftPostgresTests`. It covers concurrent first sends, automatic promotion with different request keys, and rollback when queuing fails. Keep its Codex worker stopped so synthetic queued turns cannot call a model.
## Conversation query and membership upgrade

1. Pause writes and workers and disable both paper scheduler switches. Run the read-only `make project-schema` and `make research-task-draft-schema` preflights. Record the actual database, schema, columns, project, draft, topic, chat and approval counts. Confirm there are no active calls. Review both scripts with the `--sql` commands above, including older renames, constraint replacements and column removals.
2. Confirm the target and impact, obtain deployment authorization and restore a backup in an isolated database to verify it. Use the explicit apply commands above for projects first, then task drafts. No reset is required. There is no Alembic or automatic startup upgrade. Existing projects default to `research_projects.is_independent=false`. The nullable foreign key `research_task_drafts.assigned_project_id` starts empty and records the selected public project. Topic ownership takes precedence after promotion.
3. Repeat the preflights to confirm no missing columns and verify counts, sample histories and approvals. Deploy API, workers and frontend together before resuming service. Missing columns return 503 with `research_schema_missing`. The page never creates tables. Roll back uncommitted failures. After commit, stop writes and restore the verified backup and matching binaries if recovery is needed.

A browser session can request `GET /api/research/conversations?q=双底&independent_only=true`. Specify `project_id` instead for one project. The two filters are mutually exclusive. Set `include_archived=true` to include archives. The query is limited to 200 characters and pages to 20 entries. Batch recent IDs with `entry_ids=draft:<UUID>&entry_ids=topic:<UUID>` in groups of up to 20 without search, a non-default status view or offset. The response uses `current_project_id=null` for independent conversations, `intake_project_id` for the original draft route and `snippet` only for visible message matches.

Omit `project_id` on start for an independent conversation. Supply `source_topic_id` to continue research, keeping the same project for project-owned work. Move a discussion with `PATCH /api/research/projects/{project_id}/drafts/{draft_id}/project`. After promotion use `PATCH /api/research/topics/{topic_id}/project`. Both require a browser session, CSRF and idempotency headers. Send `previous_project_id` (actual current owner ID) and `project_id` (destination project ID). On 409, refresh membership and check project availability and active calls.

## Conversation context and editable artifacts

Install the current backend requirements and deploy backend, Codex worker and frontend together after the explicit context upgrade. It adds `research_context_files`, `research_contexts`, `research_documents`, `research_document_revisions`, `research_turn_artifacts` and `research_approved_contexts`. Document revisions and approved context snapshots reject in-place updates. Existing messages and business reports are preserved; this upgrade neither clears research data nor runs automatically during startup. There is no Alembic workflow.

```bash
PYTHONPATH=backend:. .venv/bin/python -m backend.utils.research_context_schema
PYTHONPATH=backend:. .venv/bin/python -m backend.utils.research_context_schema --sql
# Stop backend writes and idle Codex/worker supervisors; review the exact target and counts.
PYTHONPATH=backend:. .venv/bin/python -m backend.utils.research_context_schema --apply --expected-database DB_NAME --backup /private/backup/context-before.dump
```

Apply requires the reviewed database and `public` schema, refuses queued/running/uncertain Codex calls, and locks worker ownership and affected tables. It verifies original row counts before committing additive DDL. Each apply requires a new backup path. Missing context tables return an explicit schema-readiness error; starting the app does not install them.

### Private storage and backup

`RESEARCH_CONTEXT_FILES_DIR` selects the private attachment directory; its default is `data/research-context` under the repository. Use the same directory for the backend and Codex worker; the worker passes it to the scoped MCP process. Give each isolated acceptance database its own temporary directory. Uploaded filenames never determine storage paths: UUID directories contain the original file, parsed content and selected rendered pages. Browser preview/download requests require the existing local session and origin checks; writes also require CSRF and idempotency keys. Valid session refreshes preserve temporary-upload ownership. Uploading alone creates neither a project nor a model call.

The upgrade writes a private custom-format database dump, verifies it with `pg_restore --list`, and saves its SHA-256 manifest as `context-before.dump.json`. It also creates `context-before.dump.files.tar.gz`, containing only recorded UUID file directories and an embedded file/hash/size manifest. The file backup verifies original hashes before archiving and rereads each archived original to verify its hash and size. Its path, archive SHA-256, file count and original byte total appear in the command result; retain that result alongside both backups. The existing research reset command also includes these tables and this companion file backup. It leaves private files on disk for separately reviewed orphan cleanup.

For recovery, first restore into an isolated database with matching shared dependencies and a separate private-file directory. Verify the database dump manifest, file archive checksum and embedded original hashes before restoring only its expected UUID paths. Restore the paired database/file snapshot together and check historical message references and artifact revisions. Do not overwrite a live directory or extract unexpected paths. The backup does not contain account credentials or the isolated `QUANT_CODEX_HOME`; retain those through the existing account-backup procedure.

### File processing limits

| Resource | Limit and behavior |
|---|---|
| Original uploads | 25 MiB per file; 200 MiB of retained originals per research, including files removed from active context |
| Documents and tables | PDF up to 300 pages; CSV/XLSX up to 1,000,000 cells; XLSX expanded ZIP data up to 128 MiB and 10,000 entries |
| Images | PNG/JPEG/WebP still images up to 40 million pixels; selected page renderings at most 2048px on their longest side |
| Model image input | At most 8 selected images/PDF pages per turn; explicit text-only models reject image input, unknown modalities are not silently replaced |
| Decoder process | 60 seconds of wall/CPU time, 512 MiB memory budget, bounded output; Linux applies address-space/data hard limits, while macOS checks RSS every 50ms and terminates excess usage because its address-space/data limits are unavailable |
| Content reads | At most 100 rows/lines and 64 KiB per response; oversized selections fail explicitly instead of silently truncating |

Parsing uses a dedicated child process with a reduced environment and resource limits; it is not the engineering Docker sandbox. It does not execute uploaded code, formulas, macros or external workbook links. Formula cells use saved cached values, with absent caches reported as missing. Uploading a scanned PDF does not perform automatic OCR or call the model: the user selects pages for visual reading. Parse failures preserve the original, expose a concrete error and allow an explicit idempotent retry. No host-execution fallback is involved.

Removing an attachment stops future active inclusion; immutable message snapshots and document sources remain. It does not erase text already seen by a remote conversation. External files are marked as user-provided references, not verified platform evidence. New attachments never expand approved execution objects, data or budgets. User/AI artifact edits create new revisions and reject stale base revisions; approved plans and formal reports keep their existing revision and approval controls.

### Temporary and orphan cleanup

Unbound uploads expire after 24 hours. Already-bound files are retained even after removal from active context. Rolled-back uploads and separately authorized research resets can leave orphan UUID directories; only directories without a database row and older than 24 hours qualify. This command does not run at startup or on a timer.

```bash
PYTHONPATH=backend:. .venv/bin/python -m backend.utils.research_context_file_cleanup > /tmp/research-files-manifest.json
# Review target/database/schema/storage_root and every expired/orphan ID first.
PYTHONPATH=backend:. .venv/bin/python -m backend.utils.research_context_file_cleanup --apply --manifest /tmp/research-files-manifest.json --expected-database DB_NAME
```

The default preflight does not change rows or files. Apply rechecks the exact target and ID/hash/size manifest under locks; changed contents stop the operation. Database removal commits before physical removal, so a filesystem failure cannot strand a retained database reference. Any remaining orphan requires a fresh reviewed preflight. Claimed files and directories with unknown or unsafe identities are not swept.

### Context acceptance

Run file, context and chat regressions with `PYTHONPATH=backend:. .venv/bin/python -m unittest backend.tests.test_research_context_files backend.tests.test_research_context backend.tests.test_context_chat`. Set `RESEARCH_CONTEXT_TEST_DATABASE_URL` only to a dedicated local test/upgrade database to include PostgreSQL concurrency, revision and rollback checks; those tests create and remove their own isolated schemas. Real-model acceptance uses a separate file directory and at most four user-triggered rounds, without approving experiments or engineering. Report real calls separately from intercepted browser fixtures and leave no acceptance records in the daily database. Keep `PAPER_TRADING_SCHEDULER_ENABLED=false` and `PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false` before starting any backend used for verification. See the [research guide](research-experiments.md) for attachment and artifact interaction.

## Reviewed market-data recovery for research

Use the [corporate-action resolution workflow](corporate-action-resolution.md) before rebuilding adjusted prices. Raw vendor observations are retained; corrections are immutable, fingerprint-bound economic-event reviews. Recheck the actual local database/schema, active jobs, exact instrument identities and affected row counts each time. Historical reports are not an apply manifest. Keep both Paper controls disabled. Install and validate the resolution schema, [readiness-scope fields](../backend/utils/market_data_readiness_scope.sql) and [SR numeric-domain DDL](../backend/utils/support_resistance_numeric_domain.sql) first in a separate local database, and retain a restricted targeted backup with its hash. Quiesce writers and explicitly install the readiness fields before starting updated ORM consumers or `MaintenanceWindow`; apply the remaining reviewed DDL and rebuilds within the official maintenance window. There is no Alembic or startup migration. Restore the backup to an isolated database before considering any restoration into the source database.

SR price, ATR, slope and event-price columns use unconstrained PostgreSQL `NUMERIC`. Persistence still rounds to ten decimal places and rejects non-finite, non-positive or incorrectly ordered geometry. Audit version 3 prevents older materializations from being reused. Scores and residuals keep their existing bounds. A verified extreme adjusted price is supported without clipping or removing its instrument.

Historical US calendar coverage must come from the official bounded calendar API, including exceptional closures and early closes. `backend.utils.signal_market_state.historical_us_calendar(start, end)` only reads and validates this data; `sync_us_calendar(database_url, start=start, end=end)` persists it when called by the protected maintenance workflow. Both bounds are required and must lie within the provider's 1970–2029 coverage. The existing upcoming-holiday path cannot certify past sessions. Calendar dates use `America/New_York`, while open/close timestamps remain timezone-aware. This calendar request does not submit or alter broker orders.

Adjustment dry-runs recalculate the selected instruments' complete history and report only changed rows. A cash distribution that cannot produce a finite positive factor fails instead of silently substituting 1. Feature rebuilds retain the existing full-history algorithm; logs report expected instrument/input/output counts and measured input loading, computation, persistence and total elapsed time. Each maintenance subprocess reports completion or failure and elapsed seconds. These measurements do not imply an incremental feature implementation.

The adjustment, daily maintenance and read-only quality tools default to `--validation-scope full`. Explicit `--validation-scope forward_only` recalculates only forward-adjusted OHLC and `fwd_factor`; it does not modify or certify backward-adjusted fields. It uses the general first-observation dependency rule, not a ticker exception. The selected-scope status and the unchanged `global_full` result appear together, including excluded source rows and their source fingerprint. Save the complete `check_market_data_quality.py --validation-scope forward_only --json` output as audit evidence; a passing selected result can coexist with `global_full.status=FAIL`.

Maintenance completion requires a successful report matching the requested scope. The singleton persists a compact report (up to 20 issue, warning and excluded-item samples with truncation counts); complete audit output remains external. `MaintenanceWindow(database_url, market="US", validation_scope="forward_only").succeed(validation_scope="forward_only", quality_report=report)` certifies only that scope after its normal drain, lock and checks. Such a run never publishes Signal readiness. Other workflows retain the full gate. The US history/flat-file importers and the CN importer now run the full quality gate before completing maintenance; a raw-only import can therefore remain blocked until adjustments and features are repaired. No tool manually resets readiness to bypass a failing report.

After rebuilding affected adjustments and features, invalidate derived caches and rerun the official data checks, the exact research preflight and schema integrity checks. Distinguish a global quality finding from a proven non-dependency of the requested price basis; disclose any unsupported price basis instead of declaring the entire database repaired. Preserve old failed experiments. Resume through a new plan and new frozen inputs, showing both the new allocation and topic-wide cumulative attempts. Never use a saved plan, a successful page read or an old coverage date as proof that approval/start gates passed.

A holdout blocked specifically by `sealed_holdout` before creating any experiment can use the browser's existing `POST /api/research/topics/{topic_id}/steps/{step_id}/retry` action after the seal defect is fixed. It requires the current approved plan, an unexpired original deadline and available holdout reservation, and rejects plans with a technical trial failure. The original error is retained in `output_manifest.blocked_attempts`; the controller then repeats its normal preflight and champion freeze. This action neither adds budget nor retries completed trials. Each topic's latest approved plan retains its seal while a replacement is only a draft. An approved replacement supersedes the older seal; another topic's effective seal remains enforced.

## Correcting an unavailable legacy metric

`delisting_last_close_sensitivity` is unavailable (`null`, reason `counterfactual_not_simulated`) until a separate counterfactual is implemented. The native result's zero write-off amount is not a last-close reinvestment simulation. This correction does not change trading rules, equity, ranking objectives or frozen data identity.

For reviewed historical runs that stored literal zero, use the [scoped repair tool](../backend/utils/repair_delisting_sensitivity.py). Specify the exact experiment and every completed run ID; failed/running or unrelated runs are rejected. The default is read-only and its JSON output is the review manifest:

```bash
PYTHONPATH=backend:. .venv/bin/python backend/utils/repair_delisting_sensitivity.py --experiment-id EXPERIMENT_UUID --run-id RUN_UUID > reviewed-sensitivity.json
# After exact target/row review, use a new private backup filename:
PYTHONPATH=backend:. .venv/bin/python backend/utils/repair_delisting_sensitivity.py --manifest reviewed-sensitivity.json --apply --expected-database DB_NAME --backup /private/backup/sensitivity-before.json
```

Apply rechecks the target and complete metric values under row locks, writes a non-overwriting mode-0600 backup with complete before/after JSON and SHA-256, then updates the run, linked trial and affected candidate copies in one transaction. Different nonzero values or unexpected experiment/round report copies stop the repair. Other metrics, ranks, parameters, raw market tables and failed evidence remain unchanged; no calculation is launched. After any drift, create and review a new dry-run manifest. A fresh dry-run after successful repair reports zero changes. A rollback must verify current after-hashes and restore only the recorded before-metrics in a reviewed transaction; the backup authorizes no row deletion or whole-database replacement.

## Frozen support/resistance audit identity

For reviewed completed native research runs whose audit metadata used a live universe or the entire development coverage, use [repair_frozen_research_identity.py](../backend/utils/repair_frozen_research_identity.py). It reads `DATABASE_URL` from the configured environment or repository `.env`; require the exact expected database, approved plan, experiment and every affected run ID. Default dry-run reads frozen integer/date/symbol columns, never prices or a sealed holdout, and reports proposed metadata edits plus hashes of all linked zone, regime and event rows.

```bash
PYTHONPATH=backend:. .venv/bin/python backend/utils/repair_frozen_research_identity.py --expected-database DB_NAME --plan-id PLAN_ID --experiment-id EXPERIMENT_UUID --run-id RUN_UUID --run-id OTHER_RUN_UUID > reviewed-frozen-identity.json
# Drain the affected computation, inspect the complete manifest, and use a new private backup path:
PYTHONPATH=backend:. .venv/bin/python backend/utils/repair_frozen_research_identity.py --expected-database DB_NAME --manifest reviewed-frozen-identity.json --apply --backup /private/backup/frozen-identity-before.json
```

Apply refuses active computation, foreign or unreviewed linked runs, mixed frozen hashes/windows, audit geometry outside the corrected range, cache-key collisions and review drift. It locks the affected metadata/audit tables with a five-second lock timeout, rechecks the complete review, writes a non-overwriting mode-0600 backup containing full before-rows and proposed fields, then changes only run/trial universe/cache metadata and materialization identity/coverage. Audit row hashes must remain identical before commit; returns, trades, parameters, ranks and market data are untouched. Run only in a drained window: table locks can temporarily block other writers. No schema change or recomputation is performed. A new dry-run after success reports zero changes. For recovery, inspect the backup SHA-256 and current proposed fields, then restore only those recorded fields from the full before-rows in a separately reviewed transaction; never overwrite unrelated later edits.

## Automatic-analysis token budget schema upgrade

The schema change adds `codex_configurations.max_auto_tokens BIGINT NULL` and a positive-value constraint. Existing configurations remain null. Configuration rows, messages, plans, market data and backtest records are retained. Selection policies and decisions use existing plan and step JSON fields. There is no Alembic workflow; startup and reads do not apply the upgrade.

Stop the Codex worker that will use the target database, review the sanitized target, schema, configuration row count and missing column, and back up configuration and related chat records. The default command is read-only; `--sql` prints the required SQL:

```bash
PYTHONPATH=backend .venv/bin/python backend/utils/codex_schema.py
PYTHONPATH=backend .venv/bin/python backend/utils/codex_schema.py --sql
```

After authorization for the exact database and expected impact, use the same entry point with `--apply`. Existing chat databases use the idempotent column and constraint addition in [codex_token_budget.sql](../backend/utils/codex_token_budget.sql). Verify the column, constraint, null values on existing configurations and isolated test results, then start matching backend, frontend and worker versions.

Rehearse recovery from the predeployment data and schema backups in an isolated database before restoring the verified target and application. The budget column can remain in the schema. Preserve historical usage and unknown values. The limit controls admission of subsequent automatic calls; an active turn may complete with an overrun. See [platform chat](codex-chat.md).

## Project center and knowledge schema upgrade

The [project center](project-center.md) adds version references, Portfolio project ownership and draft state, plus independent knowledge persistence. Use `make project-center-schema` to check the exact database, schema, port and counts read-only, then review `make project-center-schema PROJECT_CENTER_SCHEMA_ARGS=--sql`. Stop relevant workers, back up and rehearse recovery, and obtain this upgrade's authorization before `make project-center-schema PROJECT_CENTER_SCHEMA_ARGS=--apply`. The command uses `DATABASE_URL`. Reviewed static SQL is [project_center.sql](../backend/utils/project_center.sql).

The upgrade retains existing configurations and Portfolio states, leaves prior ownership null, and neither backfills historical returns nor publishes private attachments. New Portfolios are draft with draft allocations and auto-run disabled. Page reads do not call brokers; activation retains its separate explicit action. Missing structure reports the required upgrade; there is no startup migration or Alembic workflow. Verify backup restoration in isolation instead of deleting raw data or editing immutable knowledge content.
