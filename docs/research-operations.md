# Research Operations

[中文](research-operations.zh-CN.md) | [Documentation index](README.md)

## Schema and startup

This repository has no Alembic workflow. `research_schema.py` prints the sanitized database target and missing tables by default; `--sql` produces the checked-in `research_topics.sql`. It creates eight additive research tables and an approved-plan immutability trigger only on explicit `--apply`. It does not remove fields or user data. The SQL file intentionally has no `create_` prefix, so the Docker schema bootstrap does not execute it automatically.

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

`make dev` includes the research worker. Docker Compose has a separate `research-worker` service; install its schema before starting it. Web liveness is not schema readiness. Missing research schema returns a structured 503 from the topic API. Missing AI access does not prevent the core Quant platform from operating. Do not start another research worker against the same database: the PostgreSQL ownership lock permits one controller/producer process. `RESEARCH_WORKER_CONCURRENCY` controls its trial submission concurrency (default 2); native execution remains controlled by the existing backtest worker manager. A stale heartbeat is shown as unavailable. SIGTERM waits for safe producer shutdown; durable jobs and task versions support restart.

Signal Center has its own worker, storage and controls. Do not include it in research restarts, cleanup, context or evidence. Always keep both Paper scheduler flags false for local research verification.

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
