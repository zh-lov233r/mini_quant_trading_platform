SHELL := /bin/zsh

ROOT_DIR := $(CURDIR)
BACKEND_DIR := $(ROOT_DIR)/backend
FRONTEND_DIR := $(ROOT_DIR)/frontend
PYTHON := $(ROOT_DIR)/.venv/bin/python
SUPERVISE_CODEX_WORKER = mkdir -p "$(ROOT_DIR)/logs"; while true; do (cd "$(BACKEND_DIR)" && PAPER_TRADING_SCHEDULER_ENABLED=false PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false "$(PYTHON)" -m src.workers.codex_worker); exit_code=$$?; echo "$$(date -u '+%Y-%m-%dT%H:%M:%SZ') Codex worker exited (code $$exit_code); restarting in 2 seconds." | tee -a "$(ROOT_DIR)/logs/codex-worker.log" >&2; sleep 2; done
SUPERVISE_SIGNAL_WORKER = while true; do (cd "$(BACKEND_DIR)" && PAPER_TRADING_SCHEDULER_ENABLED=false PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false "$(PYTHON)" -m src.workers.signal_worker); sleep 2; done
SUPERVISE_BACKTEST_MANAGER = while true; do (cd "$(BACKEND_DIR)" && PAPER_TRADING_SCHEDULER_ENABLED=false PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false "$(PYTHON)" -m src.workers.backtest_worker_manager $(BACKTEST_WORKER_MANAGER_ARGS)); exit_code=$$?; echo "Backtest worker manager exited (code $$exit_code); restarting in 2 seconds." >&2; sleep 2; done
SUPERVISE_ENGINEERING_WORKER = while true; do (cd "$(BACKEND_DIR)" && PAPER_TRADING_SCHEDULER_ENABLED=false PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false "$(PYTHON)" -m src.workers.engineering_worker); sleep 2; done

.PHONY: help dev dev-backend dev-frontend backtest-worker backtest-worker-manager benchmark-backtests backfill-daily import-a-share check-data explain-feature-query docker-build docker-up docker-down docker-logs

help:
	@echo "Available targets:"
	@echo "  make dev          Start backend, frontend, Codex/research workers, Signal Center worker and backtest manager"
	@echo "  make dev-backend  Start FastAPI backend only (partial stack; no automatic backtest worker)"
	@echo "  make dev-frontend Start Next.js frontend only (partial stack)"
	@echo "  make research-worker Run the independent research controller and trial producer"
	@echo "  make research-schema Review new research tables (RESEARCH_SCHEMA_ARGS=--apply after preflight)"
	@echo "  make research-mcp Start the STDIO MCP adapter"
	@echo "  make codex-worker Start and supervise local ChatGPT-backed Codex research chat"
	@echo "  make engineering-worker Run the approved isolated engineering queue"
	@echo "  make research-upgrade Preflight the dual-path schema (RESEARCH_UPGRADE_ARGS=--apply after preflight)"
	@echo "  make research-project-reset Preview research cleanup (explicit manifest and backup required to apply)"
	@echo "  make engineering-image Build the trusted offline engineering runner"
	@echo "  make codex-schema Review additive chat tables (CODEX_SCHEMA_ARGS=--apply after preflight)"
	@echo "  make project-center-schema Review project/Paper/knowledge upgrade (PROJECT_CENTER_SCHEMA_ARGS=--apply after backup and authorization)"
	@echo "  make signal-worker Run the independent Signal Center worker"
	@echo "  make signal-schema Preflight additive signal tables (SIGNAL_SCHEMA_ARGS=--apply after authorization)"
	@echo "  make signal-cleanup Preview expired report cleanup (SIGNAL_CLEANUP_ARGS=--apply to delete)"
	@echo "  make backtest-worker Run the independent durable backtest worker"
	@echo "  make backtest-worker-manager Run and supervise the manager (inherits BACKTEST_WORKER_CONCURRENCY and BACKTEST_INTRA_RUN_THREADS)"
	@echo "  make benchmark-backtests Plan or run the controlled benchmark funnel (BENCHMARK_ARGS='plan')"
	@echo "  make backfill-daily Run the daily market-data catch-up flow"
	@echo "  make import-a-share Plan or import Tushare A-share daily/index data (A_SHARE_ARGS='plan --start-date ... --end-date ...')"
	@echo "  make check-data     Run read-only market-data integrity checks"
	@echo "  make explain-feature-query Observe one real COPY shard (read-only; EXPLAIN_ARGS to override)"
	@echo "  make docker-build Build all Docker images"
	@echo "  make docker-up    Start the full Docker stack in background"
	@echo "  make docker-down  Stop the Docker stack"
	@echo "  make docker-logs  Tail Docker Compose logs"

dev:
	@trap 'kill 0' INT TERM EXIT; \
		$(SUPERVISE_BACKTEST_MANAGER) & \
		$(SUPERVISE_CODEX_WORKER) & \
		$(SUPERVISE_ENGINEERING_WORKER) & \
		(cd "$(BACKEND_DIR)" && PAPER_TRADING_SCHEDULER_ENABLED=false PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false "$(PYTHON)" -m src.workers.research_worker) & \
		$(SUPERVISE_SIGNAL_WORKER) & \
		cd "$(BACKEND_DIR)" && PAPER_TRADING_SCHEDULER_ENABLED=false PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false "$(PYTHON)" -m uvicorn src.main:app --reload --port 8000 & \
		cd "$(FRONTEND_DIR)" && npm run dev & \
		wait

dev-backend:
	@cd "$(BACKEND_DIR)" && "$(PYTHON)" -m uvicorn src.main:app --reload --port 8000

dev-frontend:
	@cd "$(FRONTEND_DIR)" && npm run dev

backtest-worker:
	@cd "$(BACKEND_DIR)" && PAPER_TRADING_SCHEDULER_ENABLED=false PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false "$(PYTHON)" -m src.workers.backtest_worker $(BACKTEST_WORKER_ARGS)

backtest-worker-manager:
	@$(SUPERVISE_BACKTEST_MANAGER)

benchmark-backtests:
	@cd "$(ROOT_DIR)" && "$(PYTHON)" backend/utils/benchmark_backtests.py $(or $(BENCHMARK_ARGS),plan)

backfill-daily:
	@cd "$(ROOT_DIR)" && "$(PYTHON)" backend/utils/run_daily_market_backfill.py $(BACKFILL_ARGS)

import-a-share:
	@cd "$(ROOT_DIR)" && "$(PYTHON)" backend/utils/import_tushare_a_share.py $(A_SHARE_ARGS)

check-data:
	@cd "$(ROOT_DIR)" && "$(PYTHON)" backend/utils/check_market_data_quality.py $(CHECK_DATA_ARGS)

explain-feature-query:
	@cd "$(ROOT_DIR)" && "$(PYTHON)" backend/utils/explain_backtest_feature_query.py $(or $(EXPLAIN_ARGS),--basket "All A Shares (Tushare)" --start 2025-01-01 --end 2026-07-31 --measure-copy)

docker-build:
	@docker compose --env-file .env.docker build

docker-up:
	@docker compose --env-file .env.docker up --build -d

docker-down:
	@docker compose --env-file .env.docker down

docker-logs:
	@docker compose --env-file .env.docker logs -f --tail=100

.PHONY: signal-worker signal-schema signal-cleanup
signal-worker:
	@$(SUPERVISE_SIGNAL_WORKER)
signal-schema:
	@"$(PYTHON)" backend/utils/signal_center_schema.py $(SIGNAL_SCHEMA_ARGS)
signal-cleanup:
	@"$(PYTHON)" backend/utils/cleanup_signal_reports.py $(SIGNAL_CLEANUP_ARGS)

.PHONY: research-worker research-schema research-mcp
research-worker:
	@cd "$(BACKEND_DIR)" && PAPER_TRADING_SCHEDULER_ENABLED=false PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false "$(PYTHON)" -m src.workers.research_worker
research-mcp:
	@cd "$(BACKEND_DIR)" && "$(PYTHON)" -m src.mcp.server
research-schema:
	@PYTHONPATH=backend "$(PYTHON)" backend/utils/research_schema.py $(RESEARCH_SCHEMA_ARGS)

.PHONY: codex-worker codex-schema
codex-worker:
	@$(SUPERVISE_CODEX_WORKER)
codex-schema:
	@PYTHONPATH=backend "$(PYTHON)" backend/utils/codex_schema.py $(CODEX_SCHEMA_ARGS)

.PHONY: project-schema research-project-reset
research-project-reset:
	@PYTHONPATH=backend:. "$(PYTHON)" -m backend.utils.research_project_reset $(RESEARCH_PROJECT_RESET_ARGS)

project-schema:
	@PYTHONPATH=backend "$(PYTHON)" backend/utils/project_schema.py $(PROJECT_SCHEMA_ARGS)

.PHONY: project-center-schema
project-center-schema:
	@PYTHONPATH=backend "$(PYTHON)" backend/utils/project_center_schema.py $(PROJECT_CENTER_SCHEMA_ARGS)

.PHONY: engineering-worker research-upgrade engineering-image
engineering-worker:
	@$(SUPERVISE_ENGINEERING_WORKER)
research-upgrade:
	@PYTHONPATH=backend "$(PYTHON)" backend/utils/research_dual_path_schema.py $(RESEARCH_UPGRADE_ARGS)
engineering-image:
	@docker build -f backend/engineering.Dockerfile -t quant-engineering-runner:1 .

.PHONY: research-task-draft-schema
research-task-draft-schema:
	@PYTHONPATH=backend:. "$(PYTHON)" backend/utils/research_task_draft_schema.py $(RESEARCH_TASK_DRAFT_SCHEMA_ARGS)
