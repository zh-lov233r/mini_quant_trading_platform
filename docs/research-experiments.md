# Research Experiments

[中文](research-experiments.zh-CN.md) | [Documentation index](README.md)

Quant owns research state and deterministic evidence. Codex proposes plans and analyzes completed results through the [STDIO MCP adapter](quant-mcp.md). Signal Center is an independent platform module: its scans, reports, mail, retention, pages and worker do not participate in research.

## User workflow

1. Create a natural-language question at `/research`, or use the research action on a Strategy or Backtest detail page. Source identity and version are saved; missing sources are displayed as unavailable without rebuilding evidence.
2. Discuss the question with platform Codex (or copy the instruction in external mode). Codex calls `get_research_context`, validates a concrete plan and saves it. Saving never executes it.
3. Review strategy, dates, explicit basket or historical universe policy, parameter space, objectives, cost scenarios and total trial/round budgets at `/research/[topicId]`. Approve the current revision in this UI.
4. The independent research worker freezes and submits experiments to the existing durable backtest queue. `/research/experiments/[experimentId]` shows trial progress and evidence.
5. After each round, the configured platform Codex analyzes automatically within approval, or waits for external analysis when that driver is selected. Continue with candidates inside the approved space and remaining budget, or submit a conclusion with topic-owned evidence references. AI authentication failure or unavailability preserves every result and leaves a blocked AI task.

## Workspace and review

The workflow is **question → plan → approval → experiments and analysis (multiple rounds) → saved conclusion → project understanding**. Project cards show attention/in-progress counts and update time. Project Overview starts with up to three topics needing action, three progressing topics and three saved conclusion excerpts, followed by the current versioned project summary. Goal, background and scope are collapsed initially. Each group links to its full list. Counts and lists use the same persisted-state projection: drafts, approval, requested revisions, external handoffs, blocked/uncertain calls and paused analysis need attention; normal computation, queued AI and analysis are in progress.

A topic places the question, original source, project, plan version, four-stage indicator and one contextual primary action together. Revision, blocked, engineering approval and cancellation retain explicit labels instead of appearing as a new initial plan. Computing a round does not finish the research. Overview shows the latest saved analysis, current experiments and next actions. Plan review and approval still freeze the existing scope, costs and budget. Membership, history and cancellation are secondary controls.

Experiments provide **Progress, Results, Candidate comparison and Trial details**. First visits open Progress for nonterminal experiments and Results for terminal experiments; explicit URL tabs and subsequent choices win, including after polling completes an experiment. Progress separates the latest round's actual queued/running/succeeded/failed/cancelled trial counts from the original plan's allocated/remaining/holdout budget, AI state and required action. No estimated completion time is invented. Results show saved analysis associated with the exact task and Step; when round ownership is unavailable, the analysis timestamp is shown. An `outcome=conclude` proposal is still stage analysis until a formal topic conclusion exists. Missing analysis is explicit. Metrics retain sample window, costs and trade count; missing values display as unavailable. Scheduled steps are separate from unapproved AI suggestions.

Experiment first paint requests the workspace projection; metadata, candidates, trial details and report chapters load when their tab or section opens. Lists use 20 rows per page. Background refresh preserves the selected tab, filters, comparison and input; hidden pages pause polling and terminal pages have manual refresh. Failed analysis pages/sections have local retry. Project → topic → experiment → backtest links preserve the return URL, including tabs, round, sample, costs, pagination and candidate selection, and validate the persisted owner before accepting a return destination.

The workspace APIs are read-only:

- Topic `summary` adds `round_progress`, `ai_state`, `needs_attention` and `progressing`; topic detail adds `latest_analysis` and `conclusion_unavailable_reason`.
- Project list/detail adds `attention_count` and `progressing_count`; detail includes `previews.attention`, `previews.progressing` and `previews.conclusions`, each with at most three entries and no per-topic browser requests.
- `GET /api/research/experiments/{experiment_id}/workspace` returns topic/project identity, the experiment's original plan version and budget, current-round counts, AI state, latest linked analysis, scheduled next steps and recent events. It does not load the full report or create a call.
- `GET /api/research/topics/{topic_id}/tasks/{task_id}/analysis?offset=0&limit=2000` pages saved text. Previews are capped at 1,000 characters; pages accept 1–2,000 characters and return `next_offset`, evidence references, `is_final` and `unavailable_reason`, without internal context manifests. Task ownership and current evidence visibility are rechecked for every page. Invalid or sealed evidence hides the text and references; topic evidence cards retain an unavailable marker.

This workbench update changes no schema or data and adds no dependencies. Deploy frontend, backend and OpenAPI together; no migration or startup writes are needed. It retains existing approval, AI scheduling, cancellation and trading behavior. See [Codex discussion layout](codex-chat.md#research-page-layout) for the shared sidebar/drawer and conversation controls.




Plan approval uses readable strategy/version, scope/window, parameter, objective, cost and stop-condition tables. The previous approved revision supplies the comparison baseline; scope and budget changes are highlighted. A frozen membership fingerprint detects different members with the same count, alongside a preview of the first 20 stocks. Budget counts come from Quant for the current plan only: allocated counts every persisted trial, including cancelled or failed attempts; completed/failed/cancelled are subsets. Holdout reserve excludes trials already allocated to a holdout experiment. Available allocation is `max(0, total - allocated - holdout reserve)`. The deadline starts at approval and includes time waiting for Codex. Saving a proposal is not an allocation or approval.

Codex remains the plan author. Send revision feedback through platform chat, or copy its instruction in external mode; there is no plan editor. During computation, wait for the round to finish. During analysis, safely end the current Step first, preserving completed results, then send or copy the revision instruction. Cancelling the entire topic is a separate confirmed action. Approval retries retain the same key; a conflict reloads the current version for review. Engineering approval shows the full pending task description. Handoff details identify the topic and task and do not claim that Codex is online.

Strategy and Backtest pages show their directly initiated research. A research-generated backtest also links to its owning topic through persisted trial/experiment relations. Newly created sources save names and versions; older references without saved names show their recorded ID, never a reconstructed historical name. Visible active topic/experiment pages refresh every five seconds; hidden pages pause and terminal pages retain manual refresh. Lists keep polling for newly created work except the Completed filter.

### Read-only HTTP projections

- `GET /api/research/topics?view=attention&q=volume&limit=20&offset=0` returns `items`, `total`, `limit`, `offset` and `owner_topic`. Optional `source_type=strategy|backtest` and `source_id` must be supplied together. Search is case-insensitive literal text in title/question, capped at 200 characters; limit is 1–200.
- Each list item and `GET /api/research/topics/{topicId}` includes `summary`: current phase, saved source, task/Step/experiment IDs, round, next action, blocking reason and current-plan budget. No Codex connectivity is inferred. Details also provide the latest 40 readable events, including plan revisions and experiment rounds.
- `GET /api/research/topics/{topicId}/plans?limit=10&offset=0` returns descending revisions, total and `previous_approved`, the approved revision preceding the current plan. Limit is 1–20. Saved plan details use readable tables.

These additions read existing tables. No schema rollout, execution-rule change, new MCP tool/permission, Signal Center integration or UI dependency is required. Existing create, approve, cancel and experiment APIs remain the mutation boundaries. See [OpenAPI](../apps/openapi.yaml) for the complete contract.

## Reading large reports

The experiment page loads an execution summary. **Read full report** opens saved chapters on demand, with readable field labels and 20 records per page. Nested evidence opens separately; long text is paginated without losing content. Specification and data-manifest appendices use the same reader. Closing the reader unmounts its content and cancels pending requests. Reports are not serialized into a hidden JSON block or fetched by the report reader's own polling loop. Existing PDF/Markdown artifacts remain available.

`ExperimentOut.report` is now a summary (status, decision, disclaimer, generation time, termination reason, counts and the best trial's identity/return); full candidate evidence remains in the saved report. `GET /api/research/experiments/{experiment_id}/report/sections?source=report&path=sampleGeneralization&offset=0&limit=20` returns one section. `source` also accepts `spec` and `manifest`; repeat `path` for nested keys or array indices. Limits are 1–50 entries, with at most 12 preview fields per row and 300 characters per preview. Text sections return `limit × 100` characters; use `next_offset` for the next page. Open a row to read every field. Every request rechecks experiment visibility, including sealed evidence; 404 means an absent section, 409 means a report is not ready. The existing `/report` endpoint remains the full machine-readable export; the browser reader does not request it.

This is a read-only presentation change: saved reports, metrics, research execution and database schema are unchanged. No migration, data rewrite, or additional dependencies are required. Deploy backend and frontend together.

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

An engineering result requires cited evidence and a concrete task description. The UI separately approves the handoff. Codex then uses a separate `codex/` worktree, presents its diff and regression evidence, and obtains any needed merge/deployment authorization. Research Codex can analyze automatically; engineering does not automatically edit code, create PRs, merge or deploy. Any changed algorithm or research scope requires a new approved plan.

See [MCP setup and contracts](quant-mcp.md) and [schema rollout and retirement](research-operations.md). No OpenAI API key, OpenAI API client or Qwen is required. Platform chat requires the independent codex_worker; external mode does not.

- [Platform Codex chat, model selection and automatic analysis](codex-chat.md)

## Research workspace and evidence navigation

`/` opens `/research`. The sidebar groups Research (research workspace, strategies, backtests), Observe & Execute (Signal Center, Paper Trading), and Tools (stock baskets, task center, operations overview); `/dashboard` remains available. The global action creates research; the strategy library retains manual strategy creation.

The research home defaults to projects. All topics and Unassigned topics expose server-side search, attention/progress filters and 20-row pagination; empty results retain the current filter. Saved conclusion excerpts are at most 240 characters. Strategy/backtest sources share the creation form.

Topics expose Overview, Plan, Experiments & Comparison, Conclusion, and Activity. Initial tabs follow the phase; explicit URL tabs and manual choices take precedence over polling. See the workbench flow above and the shared discussion layout in the Codex guide.

Select 2–4 candidates across rounds within one experiment for side-by-side comparison. The first column is a switchable visual reference; metrics and Pareto ranks come from saved backend results. Parameters are compared with that experiment's frozen `baseParams`. Trials align by sample, actual window, cost scenario and cost configuration; different conditions remain separate and missing values are not zero. The URL stores `round`, `candidates`, `sample`, `cost` and `compare=1`. Backtest links carry a return location restricted to the server-confirmed owning experiment. The backtest header resolves topic, original plan revision, round, candidate and cost through persistent relationships, never substituting the topic's current plan for historical identity.

The strategy library shows 20 rows per page and reads evidence in a batch for the visible page. Lifecycle and research evidence are separate; research launched from a source differs from the candidate that produced a strategy. The shared service selects completed manual backtests for the same strategy/version and compares trading rules separately from run scope. Candidate provenance without version or algorithm evidence is unknown; changed rules or algorithms indicate historical provenance. Matching requires both current-version manual evidence and saved algorithm identity. A completed source verification does not validate the current version. Strategy details place recent backtests ahead of advanced configuration.

New read-only contracts:

- Each `GET /api/research/topics` item includes nullable `conclusion_preview: {text, created_at}`; it is null without a conclusion or when referenced evidence is sealed.
- `GET /api/backtests/{run_id}/summary` includes nullable `research_context`, derived from Trial → Experiment → Step → Plan and Topic ownership; verification runs also resolve their persisted candidate reference and source Trial when available; manual runs without a parent topic return null.
- `GET /api/strategies/evidence?strategy_id=<uuid>&strategy_id=<uuid>` accepts 1–50 strategy IDs and returns `items`; nonexistent IDs are omitted. Results include version evidence, `source_match`, source topic/candidate and available verification links.

Experiment details, rounds, candidates, trials and reports enforce seals and return `403 sealed_holdout` for protected results. Conclusion previews and strategy evidence expose neither sealed result content nor links; missing sources are explicit. This UI change creates no tables, changes no schema, backfills nothing and triggers no computation or external operation. No database migration is required; existing chat tables still follow their separate operations guide. Cancellation, approvals and order boundaries retain their behavior.

### Isolated browser acceptance

Use an existing Playwright runtime (set `NODE_PATH` to its installed modules if needed); no project dependency is added. Build and start a dedicated frontend port from `frontend`, then run the browser script in another terminal:

```bash
cd frontend
NEXT_DIST_DIR=.next-research-final npm run build
NEXT_DIST_DIR=.next-research-final npx next start -p 3100
# Another terminal, from frontend:
node tests/research-workspace.browser.cjs
```

The script intercepts all API requests and uses isolated fixtures to verify 1440/1024/390px layouts, navigation, approval, comparison return and error states. It starts no backend, research worker or Codex worker. `QUANT_UI_TEST_URL` defaults to `http://localhost:3100`; `QUANT_UI_TEST_OUTPUT` defaults to `/tmp/quant-research-ui-qa`. Screenshots and the test summary are saved there.

Plan `parameter_space` preserves integer, fractional, boolean and string scalar types. Integer parameters such as SR `signal.pivot_left_bars` and `signal.pivot_right_bars` accept integer arrays such as `[1,2,3,5,8]`; validation and persistence do not convert them all to floats. Fractional values, booleans and numeric strings cannot replace integer parameters. Candidate `overrides` use dotted parameter paths and individual scalar values, for example `{"signal.pivot_left_bars":3,"signal.pivot_right_bars":3}`.

## Research projects

The research home `/research` now defaults to projects; All topics and Unassigned topics retain cross-project access. Projects manage long-term goals, background and scope, while topics independently draft plans, approve, compute and conclude. A topic belongs to at most one project; existing topics remain unassigned.

Project details at `/research/projects/[projectId]` provide Overview, Topics, Conclusions & evidence, and Discussion. Creating a topic inside a project sets membership; other creation entries offer a project selector. Topics support joining, leaving, transferring and returning to their project. Membership changes preserve topic, chat and experiment identities; queued, active or uncertain related AI calls block scope changes. Archiving retains all records and blocks new topics and project AI requests, without cancelling existing topic computation; the project's current AI calls must finish first. Restoring enables new work again.

Project discussion shares the platform account and chat implementation, with independent model settings. During user conversations, project AI can create a topic awaiting planning and record its origin; it does not call the new topic's AI, approve plans or schedule experiments. Each topic AI turn receives the current project goal, background and scope with its recorded revision, without other topics' conclusions. Background edits do not alter frozen plans.

Click Summarize project or explicitly request a summary in discussion to have AI read evidence and save a new summary version. Summaries distinguish findings, uncertainty and contradictions, open questions, next steps and coverage; every finding cites a source actually read in that turn. Ordinary discussion does not update summaries. Failed saves preserve the previous version; historical versions can become current. Source or background changes mark summaries stale without automatically calling AI.

Project aggregation and summaries continuously check evidence membership and seals; summaries and related project chat replies with unavailable sources are hidden. Cross-experiment results retain their conditions and references, without merged rankings or recomputation of authoritative metrics. Projects, topics, plans and experiments do not share approval permissions.

Project endpoints under `/api/research/projects` provide management, `/{projectId}/evidence`, `/summaries`, `/summaries/current`, `/summarize` and `/chat`. Topic creation accepts nullable `project_id`; listings accept `project_id` or `unassigned=true`. `PATCH /api/research/topics/{topicId}/project` takes the target and `previous_project_id`, returning `409` on conflicts. Topic creation and project writes require the local browser session, CSRF and `Idempotency-Key`. See [OpenAPI](../apps/openapi.yaml) for complete fields.

This feature requires explicit schema deployment; see [research operations](research-operations.md#research-project-schema-upgrade). Isolated browser acceptance runs with `node tests/research-projects.browser.cjs`, using the runtime and `QUANT_UI_TEST_URL` described above; its default output directory is `/tmp/quant-project-ui-qa`. All API requests are intercepted. It covers project creation, topic membership, discussion and summaries, archive/restore, errors, both languages and 1440/1024/390px without executing research.
