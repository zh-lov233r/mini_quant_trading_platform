# Quant Trading System Documentation

[中文](README.zh-CN.md)

This index contains the maintained documentation for developers and local operators. Dated delivery reports and validation records are historical evidence and are intentionally excluded.

## Start Here

- [Project center and Paper deployments](project-center.md): independent strategy references, deployment drafts, ownership, overview and explicit schema upgrade.
- [Shared knowledge library](knowledge-library.md): lessons and documents, automatic extraction, human review, budgets and cross-project references.

- [Project README](../README.md): capabilities, setup, commands, and the main UI and API surfaces.
- [Frontend design language](frontend-design.md): shared tokens, controls, density, chart exceptions and browser acceptance.
- [Signal Center: US/A-share daily market buy signals, immutable charts and operations](signal-center.md)
- [System architecture](architecture.md): subsystem boundaries, data flow, execution timing, and safety invariants.
- [Research experiments](research-experiments.md): research projects, project AI and summaries, research workspace, candidate comparison, evidence lineage, trial lifecycle, reports and recovery.
- [Portfolio backtests](portfolio-backtests.md) — shared capital, risk, fee attribution and replay.
- [Strategy development](research-development.md): dual entry points, approved engineering, isolated artifacts and human adoption.
- [Strategy versions](strategy-versions.md): immutable rules, explicit family history, current selection and algorithm availability.
- [Backtest performance and worker operations](backtest-performance.md): shared native-kernel boundaries, typed COPY persistence, durable jobs, benchmark gates, and recovery.
- [Tushare A-share data](tushare-a-share-data.md): Shanghai, Shenzhen, and Beijing identities, daily bars, adjustments, features, backtest basket, and safe import workflow.
- [Stock basket screening](stock-basket-screening.md): paginated selection, industry/market-cap filters, manual snapshots and approved database rollout.
- [BUY signal strength](signal-strength.md): category-specific 0–100 formulas, threshold ranking, day-T-close/next-valid-session-open timing, and audit fields.
- [Bottom-reversal strategies](bottom-reversal-strategies.md): five pattern categories, cumulative staged targets, audit fields, and safety boundaries.
- [Support and resistance strategy](support-resistance-strategy.md): native causal Pivot/ATR zones and regimes, entry/exit rules, typed sparse persistence, cache invalidation, and database rollout.
- [Support/resistance effectiveness study](support-resistance-effectiveness.md): pre-registered dynamic-universe validation, parent/child orchestration, acceptance gates, and bilingual report delivery.

- [MCP setup and contracts](quant-mcp.md)
- [Corporate-action resolution](corporate-action-resolution.md): immutable vendor observations, reviewed economic events, fingerprints, dry-run and protected recovery.
- [Official event evidence and research risk controls](event-risk.md): reviewed clinical/regulatory events, historical coverage, frozen as-of evidence and explicit schema rollout.
- [Schema rollout and retirement](research-operations.md)

## Sources of Truth

- Runtime behavior: `backend/src/`, `frontend/src/`, and focused tests under `backend/tests/`.
- Public API contract: `apps/openapi.yaml`, backend schemas and routes, and frontend API types.
- Local commands: `Makefile`.
- Agent contribution rules: `AGENTS.md`.

If a guide disagrees with implementation or tests, treat implementation and tests as authoritative and update the guide in the same change.

- [Platform Codex chat, model selection and automatic analysis](codex-chat.md)
