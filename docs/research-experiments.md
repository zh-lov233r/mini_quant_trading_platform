# Research Experiments

[中文](research-experiments.zh-CN.md) | [Documentation index](README.md)

Quant owns research state and deterministic evidence. Codex proposes plans and analyzes completed results through the [STDIO MCP adapter](quant-mcp.md). Signal Center is an independent platform module: its scans, reports, mail, retention, pages and worker do not participate in research.

## User workflow

1. Create a natural-language question at `/research`, or use the research action on a Strategy or Backtest detail page. Source identity and version are saved; missing sources are displayed as unavailable without rebuilding evidence.
2. Copy the topic instruction to Codex. Codex calls `get_research_context`, validates a concrete plan and saves it. Saving never executes it.
3. Review strategy, dates, explicit basket or historical universe policy, parameter space, objectives, cost scenarios and total trial/round budgets at `/research/[topicId]`. Approve the current revision in this UI.
4. The independent research worker freezes and submits experiments to the existing durable backtest queue. `/research/experiments/[experimentId]` shows trial progress and evidence.
5. After each round, the topic waits for external Codex analysis. Continue with candidates inside the approved space and remaining budget, or submit a conclusion with topic-owned evidence references. AI authentication failure or unavailability preserves every result and leaves a blocked AI task.

## Workspace and review

The list provides an inline question form, server-side literal search, Needs attention / Running / Completed / All filters and total-count pagination. Needs attention distinguishes planning, approval, external analysis, engineering approval and blocked work. List questions are capped at 240 characters; details retain the full question. Rows include saved source identity, phase, allocated/completed/failed trials and the next action without per-row detail requests.

Topic details show the question once, a five-stage indicator and the current decision. Overview, Plan, Experiments & evidence, and Activity tabs keep supporting information below it. Completed topics open with the conclusion and cited evidence; deleted or sealed references are explicitly unavailable. Experiment details select the latest round by default, preserve Quant's Pareto ranks, and compare stored out-of-sample metrics across cost scenarios. Percentages, ratios, sample counts and parameter labels are presentation only; the browser computes no research statistics.

Plan approval uses readable strategy/version, scope/window, parameter, objective, cost and stop-condition tables. The previous approved revision supplies the comparison baseline; scope and budget changes are highlighted. A frozen membership fingerprint detects different members with the same count, alongside a preview of the first 20 stocks. Budget counts come from Quant for the current plan only: allocated counts every persisted trial, including cancelled or failed attempts; completed/failed/cancelled are subsets. Holdout reserve excludes trials already allocated to a holdout experiment. Available allocation is `max(0, total - allocated - holdout reserve)`. The deadline starts at approval and includes time waiting for Codex. Saving a proposal is not an allocation or approval.

Codex remains the plan author. Enter revision feedback and copy its instruction; there is no plan editor. During computation, wait for the round to finish. During analysis, safely end the current Step first, preserving completed results, then copy the revision instruction. Cancelling the entire topic is a separate confirmed action. Approval retries retain the same key; a conflict reloads the current version for review. Engineering approval shows the full pending task description. Handoff details identify the topic and task and do not claim that Codex is online.

Strategy and Backtest pages show their directly initiated research. A research-generated backtest also links to its owning topic through persisted trial/experiment relations. Newly created sources save names and versions; older references without saved names show their recorded ID, never a reconstructed historical name. Visible active topic/experiment pages refresh every five seconds; hidden pages pause and terminal pages retain manual refresh. Lists keep polling for newly created work except the Completed filter.

### Read-only HTTP projections

- `GET /api/research/topics?view=attention&q=volume&limit=20&offset=0` returns `items`, `total`, `limit`, `offset` and `owner_topic`. Optional `source_type=strategy|backtest` and `source_id` must be supplied together. Search is case-insensitive literal text in title/question, capped at 200 characters; limit is 1–200.
- Each list item and `GET /api/research/topics/{topicId}` includes `summary`: current phase, saved source, task/Step/experiment IDs, round, next action, blocking reason and current-plan budget. No Codex connectivity is inferred. Details also provide the latest 40 readable events, including plan revisions and experiment rounds.
- `GET /api/research/topics/{topicId}/plans?limit=10&offset=0` returns descending revisions, total and `previous_approved`, the approved revision preceding the current plan. Limit is 1–20. JSON details remain an advanced inspection option.

These additions read existing tables. No schema rollout, execution-rule change, new MCP tool/permission, Signal Center integration or UI dependency is required. Existing create, approve, cancel and experiment APIs remain the mutation boundaries. See [OpenAPI](../apps/openapi.yaml) for the complete contract.

## Persistence and approval

`ResearchTopic -> ResearchPlan(revision) -> ResearchStep -> ResearchExperiment -> ExperimentRound -> ExperimentCandidate -> ExperimentTrial -> StrategyRun`. Each planning or analysis request is a versioned `AITask`; conclusions, evidence references, operation idempotency and audit records live in PostgreSQL.

Approval freezes normalized strategy parameters, strategy and native algorithm revisions, basket membership (or explicit historical selection policy), dates and budgets. Approved plans are immutable, including a database trigger. Parameter, scope or budget changes require a new plan revision and approval after active work is finished or cancelled. Native algorithm changes block execution until re-approval.

Write operations require an idempotency key and persist a canonical request hash in the same transaction as the result. Reusing a key with different inputs fails. Topic locks serialize approval, AI callbacks, cancellation and budget expansion. A stale task version or a cancelled task cannot write back. Jobs return their durable ID before computation; client disconnection does not cancel them.

## Deterministic computation and validation

The current native catalog defines supported parameters and required features. Each candidate expands deterministically into in-sample and out-of-sample windows across named cost scenarios. Quant normalizes and deduplicates candidates, computes stored metrics and stable Pareto ranks, and includes sample sizes in comparisons. Missing values stay unavailable; Codex does not recompute authoritative metrics.

The approved `search_policy.maxTrials` includes reserved holdout trials. `maxRounds` bounds adaptive rounds; `stop_policy` bounds duration and/or a target metric. Duration begins at plan approval, includes AI waiting, and is shared by development and holdout steps; expired budgets cannot submit another computation. There is no token billing or token budget integration. T-close signals and fills at the next valid session's open, adjusted/unadjusted price choices, shared cash, costs and corporate actions retain existing engine semantics.

Optional `sealed_holdout` must follow the development windows. Until Quant freezes a Pareto champion, the MCP profile blocks overlapping coverage checks, result reads, statistics, context evidence and submissions across all topics. The manual backtest submission service also checks seals. Cancelling a topic does not expose its sealed data. Holdout reserves run only the frozen champion; holdout analysis cannot start another adaptive round. This is a local research profile boundary, not database access control for administrators.

## Workers, recovery and engineering handoff

`make research-worker` owns Controller transitions and the existing trial producer. Web startup does not execute research. The worker takes a PostgreSQL ownership lock, recovers orphaned trials and persists its heartbeat. The existing backtest worker manager executes queued native computations. Cancellation requests use safe engine boundaries; they never kill native computation. A single-backtest cancellation stops only that job; completed evidence remains.

An engineering result requires cited evidence and a concrete task description. The UI separately approves the handoff. Codex then uses a separate `codex/` worktree, presents its diff and regression evidence, and obtains any needed merge/deployment authorization. This release does not automatically edit code, run Codex, create PRs, merge or deploy. Any changed algorithm or research scope requires a new approved plan.

See [MCP setup and contracts](quant-mcp.md) and [schema rollout and retirement](research-operations.md). No OpenAI API key, OpenAI API client, Qwen or automatic Codex worker is required.
