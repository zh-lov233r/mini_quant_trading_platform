# Research Experiments

[中文](research-experiments.zh-CN.md) | [Documentation index](README.md)

The backend stores `creation_origin` in each new topic’s `creation_context`. The standalone MCP tool `create_research_topic` records `codex`. Browser creation and platform draft promotion record `platform`. Direct service calls in a Codex session with `CODEX_THREAD_ID` record `codex` without storing the thread ID. Other direct calls record `direct`. This identifies the creation channel, not an authenticated person. Topic summaries and project navigation expose the origin. Older topics with a conversation draft display Platform. For older direct topics only, the frontend still honors confirmed IDs in `NEXT_PUBLIC_CODEX_TOPIC_IDS` (comma-separated public IDs visible in the browser). New MCP topics require no registration. No schema change is needed.

Research reports opens saved documents and notes in one row with a count. With no documents, the entry disappears and editable conversations still offer Create research note.

Quant owns research state and deterministic evidence. Codex proposes plans and analyzes completed results through the [STDIO MCP adapter](quant-mcp.md). Signal Center is an independent platform module: its scans, reports, mail, retention, pages and worker do not participate in research.

## User workflow

1. Choose **New conversation** at `/research` for independent work or **New conversation in this project** on a project row. No research type or version is required before the first message. Strategy and backtest entry points retain exact source identities.
2. AI clarifies ambiguities, searches local strategy types/configuration versions and visible backtests, then automatically establishes one focused topic and drafts its plan. The same research entry and conversation continue across this handoff. There is no task-confirmation button. Pending messages, changed configuration or uncertain calls block handoff with a recovery action.
3. Read-only diagnosis can save a reasoned conclusion without experiments. Strategy development, fixed multi-strategy comparison and signal research each show their own plan, rules, inputs and budgets for explicit human approval.
4. Approved development, computation and analysis advance automatically within scope. Pauses, failure and uncertain execution retain evidence and show the required action.
5. Review the answer and limitations. Keeping the original strategy, no improvement and insufficient evidence are valid conclusions. Adoption is separate; a signal report alone does not create a tradable strategy. A new question after completion starts a linked follow-up topic.

## Workspace and review

Home and **New conversation** share a composer. Check the destination, model, effort, account and timeout before sending. Up to five recent projects appear below. The left navigation provides access to more. Manage the account and timeout in Settings. Save configuration changes explicitly in an existing conversation. A blank timeout means unlimited.

The conversation has one research title and a compact stage/action bar. Enter inserts a newline; Ctrl/Cmd+Enter sends, except during IME composition. AI replies support Markdown, tables and code copying; user messages stay plain text. Reading history does not jump to new replies. Details and resizing retain the conversation and input. Stop AI reply is visible during generation; pausing automatic progression in Research actions is a separate command.

Before approval, review the question, objects/rules, sample/validation, budget, result persistence and full parameters. The sticky footer shows revision and explicit approval. Results present the conclusion before comparisons, statistics and evidence. No improvement, insufficient evidence and diagnosis without experiments are normal completed outcomes.

The workflow is **question → plan → approval → experiments and analysis (multiple rounds) → saved conclusion**. Independent conversations support every step. A project can additionally summarize its research findings. Project cards show attention and in-progress counts and update time. Project Overview starts with up to three topics needing action, three progressing topics and three saved conclusion excerpts, followed by the current versioned project summary. Goal, background and scope are collapsed initially. Each group links to its full list. Counts and lists use the same persisted state. Planning, approval, requested revisions, external handoffs, blocked or uncertain calls and paused analysis need attention. Normal computation, queued AI and analysis count as in progress.

A topic's server-derived `summary.guide` drives five stages, current content and one primary action: planning, approval, execution/analysis, conclusion and verification/adoption. Engineering drafts belong to approval and normal development to execution. Revision returns to planning/approval; pauses and failures explain the issue within the actual stage. Normal computation does not display a blocker action. Conclusions directly expose candidate review, verification and adoption without making adoption mandatory for no-improvement conclusions. Membership, history and cancellation remain secondary controls.

Experiments provide **Progress, Results, Candidate comparison and Trial details**. First visits open Progress for nonterminal experiments and Results for terminal experiments; explicit URL tabs and subsequent choices win, including after polling completes an experiment. Progress separates the latest round's actual queued/running/succeeded/failed/cancelled trial counts from the original plan's allocated/remaining/holdout budget, AI state and required action. Claim and completion changes enter the same transaction's aggregate before progress is saved, so counts do not lag one trial. No estimated completion time is invented. Results show saved analysis associated with the exact task and Step; when round ownership is unavailable, the analysis timestamp is shown. An `outcome=conclude` proposal is still stage analysis until a formal topic conclusion exists. Missing analysis is explicit. Metrics retain sample window, costs and trade count; missing values display as unavailable. Scheduled steps are separate from unapproved AI suggestions.

Experiment first paint requests the workspace projection; metadata, candidates, trial details and report chapters load when their tab or section opens. Lists use 20 rows per page. Background refresh preserves the selected tab, filters, comparison and input; hidden pages pause polling and terminal pages have manual refresh. Failed analysis pages/sections have local retry. Project → topic → experiment → backtest links preserve the return URL, including tabs, round, sample, costs, pagination and candidate selection, and validate the persisted owner before accepting a return destination.

The workspace APIs are read-only:

- Topic `summary` adds `round_progress`, `ai_state`, `needs_attention` and `progressing`; topic detail adds `latest_analysis` and `conclusion_unavailable_reason`.
- Project list/detail adds `attention_count` and `progressing_count`; detail includes `previews.attention`, `previews.progressing` and `previews.conclusions`, each with at most three entries and no per-topic browser requests.
- `GET /api/research/experiments/{experiment_id}/workspace` returns topic and project identity, the experiment's original plan version and budget, current-round counts, AI state, latest linked analysis, scheduled next steps and recent events. Independent research has `null` values for both `project_id` and `project_name`. This read does not load the full report or create a call.
- `GET /api/research/topics/{topic_id}/tasks/{task_id}/analysis?offset=0&limit=2000` pages saved text. Previews are capped at 1,000 characters; pages accept 1–2,000 characters and return `next_offset`, evidence references, `is_final` and `unavailable_reason`, without internal context manifests. Task ownership and current evidence visibility are rechecked for every page. Invalid or sealed evidence hides the text and references; topic evidence cards retain an unavailable marker.

Deploy the dual-path workbench frontend, backend and OpenAPI together after the explicit additive [schema upgrade](research-operations.md). See [strategy development](research-development.md) for engineering, verification and adoption. See [Codex discussion layout](codex-chat.md#research-page-layout) for the workspace layout and conversation controls.




Plan approval uses readable strategy/version, scope/window, parameter, objective, cost and stop-condition tables. The previous approved revision supplies the comparison baseline; scope and budget changes are highlighted. A frozen membership fingerprint detects different members with the same count, alongside a preview of the first 20 stocks. Budget counts come from Quant for the current plan only: allocated counts every persisted trial, including cancelled or failed attempts; completed/failed/cancelled are subsets. Holdout reserve excludes trials already allocated to a holdout experiment. Available allocation is `max(0, total - allocated - holdout reserve - verification reserve)`. The deadline starts at research approval (or engineering experiment activation) and includes time waiting for analysis. Saving a proposal is not an allocation or approval.

Codex remains the trading-plan author. Send revision feedback through platform chat, or copy its instruction in external mode; there is no general plan editor. The current unapproved adaptive plan has a separate persistence-only selector that saves a new revision without changing trading rules. During computation, wait for the round to finish. During analysis, safely end the current Step first, preserving completed results, then send or copy the revision instruction. Cancelling the entire topic is a separate confirmed action. Approval retries retain the same key; a conflict reloads the current version for review. Engineering approval shows the full frozen rules, code scope, model and both engineering and experiment budgets.

Strategy and Backtest pages show their directly initiated research. A research-generated backtest also links to its owning topic through persisted trial/experiment relations. Newly created sources save names and versions; older references without saved names show their recorded ID, never a reconstructed historical name. Visible active topic/experiment pages refresh every five seconds; hidden pages pause and terminal pages retain manual refresh. Lists keep polling for newly created work except the Completed filter.

### Read-only HTTP projections

- `GET /api/research/topics?project_id={projectId}&view=attention&q=volume&limit=20&offset=0` returns `items`, `total`, `limit`, `offset` and `owner_topic`. Optional `source_type=strategy|backtest` and `source_id` must be supplied together. Search is case-insensitive literal text in title/question, capped at 200 characters; limit is 1–200.
- Each list item and `GET /api/research/topics/{topicId}` includes `summary`: current phase, saved source, task/Step/experiment IDs, round, next action, blocking reason and current-plan budget. Service readiness uses the persisted scheduler heartbeat. Details also provide the latest 40 readable events, including plan revisions and experiment rounds.
- `GET /api/research/topics/{topicId}/plans?limit=1&offset=0` returns descending revisions, total and `previous_approved`, the approved revision preceding the current plan. Limit is 1–20. The workbench requests one revision per page so long plans stay within the bounded response size, and advances by the returned page limit. Saved plan details use readable tables.

Workspace projections are read-only. Deploy the explicit dual-path schema before using the new engineering and adoption APIs; Signal Center remains independent. See [OpenAPI](../apps/openapi.yaml) for the complete contract.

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

The approved `search_policy.maxTrials` includes reserved holdout trials. `maxRounds` bounds adaptive rounds; `stop_policy` bounds duration and/or a target metric. Duration begins at plan approval, includes AI waiting, and is shared by development and holdout steps; expired budgets cannot submit another computation. Automatic-analysis token budgets are tracked separately from computational trial budgets. See [platform chat](codex-chat.md#automatic-analysis-token-budget). T-close signals and fills at the next valid session's open, adjusted/unadjusted price choices, shared cash, costs and corporate actions retain existing engine semantics.

Optional `sealed_holdout` must follow the development windows. Until Quant freezes a champion under the approved selection rule, the MCP profile blocks overlapping coverage checks, result reads, statistics, context evidence and submissions across all topics. The manual backtest submission service also checks seals. Cancelling a topic does not expose its sealed data. Holdout reserves run the frozen champion and original baseline; holdout analysis cannot start another adaptive round. This is a local research profile boundary, not database access control for administrators.

## Research paths and statistics

The five internal purposes are new strategy, improvement, diagnosis, signal effectiveness and strategy comparison. Users describe questions rather than selecting these classifications. Strategy identity is **strategy type → strategy configuration → configuration version**. A type is sufficient for discussion; execution freezes exact normalized parameters, version when applicable, and algorithm identity. Names never select the latest version implicitly.

Plans are `adaptive_backtest`, `strategy_comparison` or `signal_effectiveness`. A comparison freezes 2–8 members, a reference member, a shared universe/data snapshot, in/out-of-sample dates, initial cash and 2–5 cost scenarios including base. Every member runs an independent portfolio through the existing native backtest engine. There is no tuning within comparison; each member × window × cost consumes one backtest. Stored metrics and differences retain their conditions, failures and missing values. A changed member or budget requires a new approval; historical runs are reference evidence only.

Signal research uses native `observe_market`. Unregistered conditions require an approved isolated engineering artifact. Each candidate call receives physically truncated data ending on the observation day, never the full file with future labels. Quant validates events, computes labels separately, and saves immutable event evidence with a checksum. Signal research is independent of Signal Center.

The approved default protocol uses T-close information and the next valid session open; horizons are 1/5/10/20/40 sessions, with 20 primary and H=1 ending at entry-day close. Primary inference deduplicates each definition/parameters, instrument, direction and event type at 40-session spacing; all events retain descriptive statistics. Missing prices, history, terminal horizons and delisting remain separate reasons, never zero-filled or shortened. Benchmark and direction-adjusted excess **price** return are explicit; bearish scores are not executable short returns and cash dividends are not total-return accounting.

All instruments and hypotheses share moving calendar blocks (default length 80), 10,000 draws and a fixed seed. Each replicate uses total returns divided by event count, matching point-estimate weights. Reports provide approximate pointwise basic 95% intervals, centered two-sided tests and Holm correction over the frozen definition/parameter × direction × horizon family, including missing members, at 5%. See the official [time-series bootstrap](https://stat.ethz.ch/R-manual/R-devel/library/boot/html/tsboot.html) and [multiple-testing adjustment](https://stat.ethz.ch/R-manual/R-devel/library/stats/html/p.adjust.html) references.

At least 30 valid events, ten block lengths of observation and ten nonoverlapping event-bearing calendar segments are operational gates, not validity guarantees. Insufficient or degenerate data yield descriptive statistics and reasons. Development inference is exploratory; confirmatory evidence requires one frozen holdout evaluation. Backtests, observation prefix calls, statistical cells and engineering iterations have distinct approved counters; failures and retries cannot replenish budgets.

Topic detail lists saved study metadata. Expanding a report reads `GET /api/research/topics/{topic_id}/steps/{step_id}/study`; only the latest report opens initially, and failures can be retried locally without losing the conversation. The AI reads the current task's report through `quant://study/{step_id}/summary`. Reports include compact algorithm identities; complete frozen parameters remain in the approved plan. Event details load on demand from `GET /api/research/topics/{topic_id}/steps/{step_id}/signals?offset=0&limit=50` with ownership, seal and checksum checks. Uncertain observation steps require reconciliation and an explicit human retry; Docker or isolation failure never falls back to host candidate execution.

## Workers, recovery and engineering

`make research-worker` owns Controller transitions and the existing trial producer. Web startup does not execute research. The worker takes a PostgreSQL ownership lock, recovers orphaned trials and persists its heartbeat. The existing backtest worker manager executes queued native computations. Cancellation requests use safe engine boundaries; they never kill native computation. A single-backtest cancellation stops only that job; completed evidence remains.

The UI approves a bounded engineering specification; a separate executor implements it in a `codex/` worktree, builds and tests it, freezes an artifact and runs approved isolated experiments. Changed rules, scope or budgets require approval. Human adoption, merge and deployment remain separate; see [strategy development](research-development.md).

See [MCP setup and contracts](quant-mcp.md) and [schema rollout and retirement](research-operations.md). No OpenAI API key, OpenAI API client or Qwen is required. Platform chat requires the independent codex_worker; external mode does not.

- [Platform Codex chat, model selection and automatic analysis](codex-chat.md)

## Research workspace and evidence navigation

`/` opens `/research`. The sidebar groups Research (research workspace, strategies, backtests), Observe & Execute (Signal Center, Paper Trading), and Tools (stock baskets, task center, operations overview); `/dashboard` remains available. The global action creates research; the strategy library retains manual strategy creation.

Expand projects independently and page through them without changing the open conversation. Recent conversations follows the order in which you opened them in this browser. In All conversations, filter by project or independent conversations and search visible message text. Archived entries are hidden by default. Use Locate current to find the open entry.

Project and topic navigation stays on the left. Research chat, Purpose and objects, Plan, Experiments, Results and Activity share the main area below the tabs on desktop and mobile. Scroll the tabs horizontally on narrow screens. Strategy theme colors accompany readable labels and wrapping names; keyboard navigation remains available.

Opening a topic from the sidebar selects Research chat for new topics and revisions, Plan for approvals or engineering, Experiments for runs, analysis or cancellations, Results for completed topics and Activity for blocked topics or errors. Explicit links such as `?tab=discussion` and `?tab=evidence` take precedence. Status updates show the latest notice. Use the button beside it to switch views. Switching tabs preserves unsent chat text and the reading position.

Select 2–4 candidates across rounds within one experiment for side-by-side comparison. The first column is a switchable visual reference; metrics and Pareto ranks come from saved backend results. Parameters are compared with that experiment's frozen `baseParams`. Trials align by sample, actual window, cost scenario and cost configuration; different conditions remain separate and missing values are not zero. The URL stores `round`, `candidates`, `sample`, `cost` and `compare=1`. Backtest links carry a return location restricted to the server-confirmed owning experiment. The backtest header resolves topic, original plan revision, round, candidate and cost through persistent relationships, never substituting the topic's current plan for historical identity.

The strategy library shows 20 rows per page and reads evidence in a batch for the visible page. Lifecycle and research evidence are separate; research launched from a source differs from the candidate that produced a strategy. The shared service selects completed manual backtests for the same strategy/version and compares trading rules separately from run scope. Candidate provenance without version or algorithm evidence is unknown; changed rules or algorithms indicate historical provenance. Matching requires both current-version manual evidence and saved algorithm identity. A completed source verification does not validate the current version. Strategy details place recent backtests ahead of advanced configuration.

New read-only contracts:

- Each `GET /api/research/topics` item includes nullable `conclusion_preview: {text, created_at}`; it is null without a conclusion or when referenced evidence is sealed.
- `GET /api/backtests/{run_id}/summary` includes nullable `research_context`, derived from Trial → Experiment → Step → Plan and Topic ownership; verification runs also resolve their persisted candidate reference and source Trial when available; manual runs without a parent topic return null.
- `GET /api/strategies/evidence?strategy_id=<uuid>&strategy_id=<uuid>` accepts 1–50 strategy IDs and returns `items`; nonexistent IDs are omitted. Results include version evidence, `source_match`, source topic/candidate and available verification links.

Experiment details, rounds, candidates, trials and reports enforce seals and return `403 sealed_holdout` for protected results. Conclusion previews and strategy evidence expose neither sealed result content nor links; missing sources are explicit. These reads trigger no computation or external operation. The dual-path schema uses the explicit operations-guide upgrade. Cancellation, approvals and order boundaries retain their behavior.

### Isolated browser acceptance

Use an existing Playwright runtime (set `NODE_PATH` to its installed modules if needed); no project dependency is added. Build and start a dedicated frontend port from `frontend`, then run the browser script in another terminal:

```bash
cd frontend
NEXT_DIST_DIR=.next-research-final npm run build
NEXT_DIST_DIR=.next-research-final npx next start -p 3100
# Another terminal, from frontend:
QUANT_UI_TEST_URL=http://localhost:3100 QUANT_UI_TEST_OUTPUT=/tmp/quant-research-ui-qa npm run test:browser
```

The browser suite intercepts API requests and uses isolated fixtures for bilingual 1440/1024/390px layouts, navigation, approval, comparison return and error states. It starts no backend, research worker or Codex worker. The command explicitly sets the test port and screenshot directory. `research-appearance` also covers Markdown, IME, shortcuts, configuration saving, scroll preservation and theme isolation; `research-start` covers refresh and automatic topic creation. Daily data is used only for read-only page checks.

Plan `parameter_space` preserves integer, fractional, boolean and string scalar types. Integer parameters such as SR `signal.pivot_left_bars` and `signal.pivot_right_bars` accept integer arrays such as `[1,2,3,5,8]`; validation and persistence do not convert them all to floats. Fractional values, booleans and numeric strings cannot replace integer parameters. Candidate `overrides` use dotted parameter paths and individual scalar values, for example `{"signal.pivot_left_bars":3,"signal.pivot_right_bars":3}`.

## Research projects

Describe the question at `/research/new`. Opening the composer creates no record. Sending the first message saves a discussion draft. Each independent conversation has a dedicated internal project, isolated from others and omitted from project lists, statistics and selectors. Starting inside a project displays its name in the composer. Once the question and research objects are clear, AI creates the topic and drafts a plan. The draft and topic share one visible entry and continuous history. Project goals are edited separately.

**All conversations** searches across project names, conversation titles, research questions and visible chat text. Message matches include an excerpt. Filter by a specific project, independent conversations or status. Results default to most recent activity first. Searching by name also finds empty projects. **Recent conversations** below the project tree follows this browser’s opening order. For this list, `localStorage` saves only the last 20 entry IDs. The server supplies current titles, membership and status. Visits do not sync across devices. If browser storage is unavailable, use **All conversations**.

Use **Move to project** during independent discussion or after topic creation. A project topic can also change projects. The destination must be an active regular project. Related queued, active or uncertain AI calls block the move. Moving preserves original messages, configurations, materials, approvals and experiment identities. The server checks model context and evidence access against the new membership.

After completing independent research, **Continue research** opens a new independent conversation linked to the original conclusion. Project follow-ups stay in the same project. Both need their own approvals. Changes in source membership or sealed evidence trigger fresh access checks. Unavailable replies stay hidden.

Project details are at `/research/projects/[projectId]`. Archived projects and their conversations are hidden by default. Select **Include archived** in **All conversations** to search history or open settings from **Archived projects** to restore a project. Resolve pending project AI calls and active Paper deployments before archiving. Archiving blocks new research and project AI requests while preserving records and existing computation.

Project discussion shares the platform account, with draft-specific configurations. AI may save and automatically promote its active draft; this starts topic planning only. Topic turns receive current project background and its revision without importing other topics’ conclusions. Background edits do not change approved plans.

Click Summarize project or explicitly request a summary in discussion to have AI read evidence and save a new summary version. Summaries distinguish findings, uncertainty and contradictions, open questions, next steps and coverage; every finding cites a source actually read in that turn. Ordinary discussion does not update summaries. Failed saves preserve the previous version; historical versions can become current. Source or background changes mark summaries stale without automatically calling AI.

Project aggregation and summaries continuously check evidence membership and seals; summaries and related project chat replies with unavailable sources are hidden. Cross-experiment results retain their conditions and references, without merged rankings or recomputation of authoritative metrics. Projects, topics, plans and experiments do not share approval permissions.

Endpoints under `/api/research/projects` provide management, evidence, summaries and discussion. Creating a formal topic directly still requires non-null `project_id` and `research_kind`. Topic listings require `project_id` or a complete `source_type` and `source_id` pair. Start a conversation with `POST /api/research/projects/start`. Omit `project_id` for independent work.

Move an independent discussion via `PATCH /api/research/projects/{project_id}/drafts/{draft_id}/project`, retaining the original entry address. Once a topic exists, use `PATCH /api/research/topics/{topic_id}/project`. Both request bodies specify the target `project_id` and expected `previous_project_id`. For independent work the latter is the original project ID. Stale membership or simultaneous promotion returns `409`. Refresh and use the current state. Writes require the local browser session, CSRF and `Idempotency-Key`. See [OpenAPI](../apps/openapi.yaml) for complete fields.

This feature requires explicit schema deployment; see [research operations](research-operations.md#research-project-schema-upgrade). Isolated browser acceptance runs with `node tests/research-projects.browser.cjs`, using the runtime and `QUANT_UI_TEST_URL` described above; its default output directory is `/tmp/quant-project-ui-qa`. All API requests are intercepted. It covers project creation, topic membership, discussion and summaries, archive/restore, errors, both languages and 1440/1024/390px without executing research.

## Conversation context and editable artifacts

The context picker supports direct removal and server-side combined filters for strategy category, added status, applicable versions and creation dates. Attached files and historical revisions are listed separately; browsing never upgrades references automatically. Removal affects future turns only; failures require retrying or reloading materials. Historical turns, approved context snapshots and source records remain unchanged. Project navigation titles are read-only excerpts of visible key artifacts, not new formal summaries, and never trigger model calls.

Use **Add context** beside the research composer, or `@` to select a platform object. Upload text/code, Markdown, CSV, XLSX, PDF or PNG/JPEG/WebP images; choose an exact strategy version, backtest, or saved research output. References persist within this research, including the handoff from intake to a topic. They are not automatically shared with other research in the project. Uploading before the first message does not create a project or call a model.

Search and choose a material category in the compact picker; upload stays beside these controls. Each result shows its name, type, exact version when available and up to two lines of description. Strategy-type labels and attached-reference chips use the platform's corresponding category colors. The list omits raw JSON and internal IDs, but keeps failure and unavailable-source reasons. Add several materials without leaving the list: search, pagination and scroll position stay in place. The same reference/version shows **Added**; a different revision of the same object offers **Update reference**. Use the separate preview action for an added material, then return to the same list position. Failed additions show an error and remain retryable. Browsing and attaching materials do not call a model or run an experiment.

Context responses expose independent nullable display fields on `ContextItem`: `strategy_type`, `version` and `description` (at most 240 characters). The backend derives these after source-visibility checks, separately from the bounded summary, so summary truncation does not lose type/version labels. Missing information stays absent. This presentation change requires no database migration and does not alter reference identity, frozen turn/approval snapshots, AI context or evidence permissions. The full response contract is in [OpenAPI](../apps/openapi.yaml).

Preview a reference to inspect its version, parsing status, pages, sheets or rows. Select the image/PDF pages to read; scanned pages are read visually by the selected model, not automatically OCR-indexed. Unsupported image models must be changed explicitly. Limits are 25 MiB per file, 200 MiB original files per research, 300 PDF pages, one million spreadsheet cells, 40 million source-image pixels and eight images/pages per turn. Rendered images have a maximum 2048px edge. The parser has a 60-second and 512 MiB limit. Oversize or failed inputs need correction or removal; they are not silently declared fully read. Formulas, macros and code are never executed; missing spreadsheet formula cache values stay missing.

Removing a reference stops its active inclusion in later discussion; historical messages retain their references and this does not promise that a model forgets earlier content. Queued turns and retries use their frozen references. Approved automatic tasks retain the approval-time context, so an edited note cannot silently change approved scope, rules or budgets. User uploads are external reference material, not platform-certified evidence; attaching data does not authorize experiments or new data sources.

Artifacts appear as cards in replies and in the research artifact list. Documents use Markdown, tables use typed columns and cells, and code drafts remain plain text with a language label. AI and manual edits create immutable revisions. Old cards open the original revision, with newer revisions identified separately. A concurrent save preserves the editor buffer and asks you to reconcile the new revision. Own artifacts become current references after saving; cross-research references stay pinned until explicitly updated. Existing plans and experiment reports retain their original approval and evidence rules; create a linked research note to rewrite their narrative.

Each research can select up to 40 reference materials. Editable artifact content is limited to 48,000 UTF-8 bytes; tables additionally allow up to 50 columns and 1,000 rows. Larger documents should be split into related notes. On-demand text/table reads return at most 100 lines or rows with their original positions. Oversize saves fail explicitly and leave the existing revision unchanged.

## Reviewing readiness and recovery

Approval review puts frozen identity, windows, initial candidate changes, costs and budgets before the collapsed hypothesis and full technical payload. The saved execution protocol displays the actual Pareto-rank then parameter-hash selection order. Read-only preflight separately reports ready, warning and blocked checks, their measurement details, latest observed date and latest research-ready date. Instrument counts use stable identities; missing-feature counts can overlap. Parameter validity alone does not establish data readiness. Approval and dispatch recheck the server-side data gate.

The current plan’s hard budget is shown alongside cumulative allocations, completions, failures and cancellations across all topic plans. The displayed maximum adds only the current plan’s unused budget to already allocated attempts; it does not refund technical failures or combine obsolete unused budgets. The approval dialog separately shows planned initial trials plus holdout trials, already allocated attempts, their projected sum and the unscheduled verification reserve. Planned counts are not guaranteed execution counts; adaptive rounds remain bounded by maxTrials. Long before/after prose in revision differences is collapsed without hiding short budget or window changes. Approval refreshes both the current plan and its paged history. An approved step blocked before experiment creation displays its saved reason and step identity rather than asking for approval again.

Strategy references and source search show the recorded version, algorithm identity and current executability. Search results offer a compact, expandable comparison with current catalog defaults (up to six changed parameters, excluding descriptive metadata); full saved parameters remain in the material preview. Equal parameters do not establish equal algorithm identity. Unknown identities remain unknown and can be used as reference material. **New study using current rules** binds the registered category while retaining the old version as reference; it never rewrites the old identity or reuses old results as current-rule evidence.


## Maintenance validation scope

The maintenance singleton records `validation_scope` (`full` or `forward_only`) and the structured `quality_report`. `ready` means the owning maintenance run finished successfully for that recorded scope. A `forward_only` run can certify forward-adjusted research while `quality_report.global_full.status` remains `FAIL`; it does not certify backward-adjusted data. Dashboard shows this as degraded with an explicit limitation and exposes the retained report.

The persisted summary keeps statuses, failure counts, the source fingerprint and up to 20 entries per issue/exclusion list, with explicit truncation counts. Full quality output remains in the maintenance audit report. Repeated persistence preserves the truncation counts.

Ordinary backtests, verification, Paper and Signal consumers still require `full`. Only an approved adaptive plan with frozen inputs requests `forward_only`; its actual FA prices, warmup, feature seeds, benchmark and corporate-action dependencies are checked again. The worker selects this requirement from trusted research ownership and its prepared input, never from an HTTP bypass flag. Research preflight keeps the full-validation limitation visible as a warning. A failed selected-scope check still blocks execution.

There is no automatic schema migration. Before deploying these fields, back up and confirm the exact local database/schema, review [market_data_readiness_scope.sql](../backend/utils/market_data_readiness_scope.sql), then apply it explicitly with `psql -v ON_ERROR_STOP=1 -f backend/utils/market_data_readiness_scope.sql` against that reviewed connection. It adds only two columns to the existing maintenance singleton, with no raw-market-data changes. Existing initialization SQL includes the same fields. Restore/review in an isolated database before any rollback; startup does not install the columns.

## Workspace reads and unified project navigation

A strategy’s source-plan link opens the specific saved revision in its topic. The workspace requests `GET /api/research/topics/{topic_id}/plans?plan_id={plan_id}` and displays the matching plan for reading.

`GET /api/research/topics/{topic_id}` returns identity, conversation association, state, budgets, and current plan/step metadata without full creation snapshots or historical bodies. `GET /api/research/topics/{topic_id}/panels/{panel}` loads `overview`, `evidence`, `activity`, or `conclusion` on demand. Collections use `offset`/`limit`; conclusion text uses `text_offset` and the returned `next_text_offset`. Plan history and analysis bodies retain their existing dedicated resources. The global 64 KiB limit, MCP context, and evidence visibility rules remain unchanged.

`GET /api/research/conversations` reads discussions and topics using the local browser session. Specify a regular `project_id` or use `independent_only=true`, never both. Set `include_archived=true` to include archived history. The query supports `q` (up to 200 characters), `view=all|attention|running|completed`, `offset` and `limit` (default and maximum 20). The server checks visibility and removes duplicates before counting and pagination. Each `snippet` contains a matching excerpt of visible chat text or `null` when there is no message match.

Topics created from drafts retain `draft:<id>` as `entry_id`. Other topics use `topic:<id>`. Independent work has `null` for both `current_project_id` and `project_name`. Use `intake_project_id` to locate the original discussion. Repeated `entry_ids` refresh up to 20 entries at a time and cannot accompany search, a non-default status filter or an offset. Browsing and filtering do not start model work, experiments or trading.

Dynamic navigation titles extract meaningful short sentences from visible artifacts, skipping status codes and falling back to project objectives and formal names. Project settings manage formal names. Before deployment, upgrade project and task draft schemas as described in [research operations](research-operations.md#research-project-schema-upgrade). Existing projects retain their membership.

## Automatic selection for a fixed matrix

A single-round improvement study can set `selection_policy={"kind":"oos_cost_robustness","cost_scenarios":["base","stress"]}` in its plan. The policy requires `improve_strategy`, a frozen baseline with a known algorithm identity and `maxRounds=1`. The baseline is added automatically; initial candidates contain only modified configurations. Approval freezes the policy and ranking protocol together.

The program reads persisted out-of-sample trial metrics. A candidate must have strictly positive excess returns under both base and stress costs, with base-cost maximum drawdown no higher than the baseline. Qualifying candidates rank by descending stress excess return and ascending parameter hash. Missing, failed and non-finite values retain specific reasons. Insufficient evidence and complete but unqualified results have distinct outcomes. AI results cannot append candidates to this fixed matrix.

The discovery step saves condition checks, original values, candidate and trial/run identities, parameter hashes and selection time. A winner is frozen before the program advances the approved holdout; without a winner the holdout is cancelled. The model reads formal evidence for one final explanation. Technical failures still block computation and display their original error. Plan revisions, data gates, algorithm identity, input fingerprints, seals and computational budgets are checked against approved records. Selection is shown as a program decision, with the formal research conclusion recorded separately.

The model starts with the exact task and compact comparison table, reading transactions, equity and zone details on demand. Historical user revisions and references retain exact versions. Reference materials do not expand execution permission. See [platform chat](codex-chat.md) for automatic-analysis token budgets.

## Project assets and knowledge learning

Projects reference exact independent strategy versions and prepare non-running Paper drafts. The project overview aggregates complete persisted state. See [project center](project-center.md) and [shared knowledge](knowledge-library.md). New approvals disclose concluding extraction within the topic automatic budget; old approvals do not silently gain model calls. Extraction failures do not rewrite conclusions, and lessons require human review before subsequent research can use them.

## Adaptive research result persistence

Native adaptive backtest plans accept `persist_level: summary | trades | full` (default `summary`). The unapproved current plan displays these choices and their storage tradeoffs; saving only the level creates a new revision with unchanged trading scope and budget. Approve that revision through the existing flow. Approved plans and historical/source previews cannot be edited in place. Models can also propose the level through `save_research_plan`. Engineering runtime-artifact plans accept only `summary` and use their separate NPZ evidence path; the native persistence selector is read-only with this limitation explained. This option is not added to signal-effectiveness or fixed comparison plans.

`summary` retains official metrics, equity snapshots and aggregate counts, including holdings count, but omits per-fill, signal and per-symbol daily position records. `trades` adds fills. `full` retains the complete review details for per-stock lifecycle charts, including pre-entry and post-exit context; larger writes and storage are expected. Experiment `persistLevel`, job `persist_level`, and run `persist_level` / `available_details` preserve the selected identity. Native holdout and candidate verification remain `full`; runtime-artifact holdouts retain summary NPZ evidence. Full freezes signals, fills, positions and SR audit evidence, while lifecycle background candles are read from the local market-data API and may change after data revisions; they are not immutable candle snapshots.

The local browser endpoint `POST /api/research/topics/{topic_id}/plans/{plan_id}/persist-level` accepts only `{"persist_level":"full"}` (or the other two levels), requires the existing browser session, Origin, CSRF and idempotency key, and never approves or starts work. It checks the exact current unapproved adaptive version and retains its exact knowledge revisions, source fingerprints and read ranges; withdrawn or stale sources remain blocked. Changing persistence does not change signal timing, costs or returns, and cannot reconstruct omitted old details; rerunning old frozen inputs requires separate execution authorization and new run IDs.
