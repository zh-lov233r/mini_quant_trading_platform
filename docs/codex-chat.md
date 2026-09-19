# Codex research chat

[中文](codex-chat.zh-CN.md) · [Research](research-experiments.md) · [Operations](research-operations.md)

Quant's Topic page supports local Codex conversations, model/effort selection, approval and automatic round analysis. Quant owns plans, frozen scope, deterministic calculations and evidence. The independent Signal Center and broker are outside this integration. AgentOps is retired.

The discussion heading always shows the current conversation state: ready to chat, waiting, connecting, replying, completed, stopped, reply failed, cancelled or execution needing reconciliation. It stays current while older messages are displayed; the workspace AI state is available with a collapsed sidebar or closed drawer. Read failures show status unavailable rather than presenting an old completed state as current progress. `GET /api/research/topics/{topic_id}/chat` adds nullable `current_turn` (`id`, `status`, `error_code`), prioritizing executing or uncertain turns, then queued turns, then the latest finished turn. This projection only reads persisted state; it never starts work or changes execution behavior.

## Setup and sign-in

Use the official installed Codex CLI with App Server support (verified with 0.153.0). No OpenAI API key is required. `account/login/start` uses the official ChatGPT sign-in flow; subscription access follows the signed-in account's Codex allowance. See [App Server](https://learn.chatgpt.com/docs/app-server) and [authentication](https://learn.chatgpt.com/docs/auth).

1. Run `make codex-schema` to inspect the exact database and six new tables. Back up the target schema before deployment. Run `make codex-schema CODEX_SCHEMA_ARGS=--apply` after reviewing the additive SQL in `backend/utils/codex_chat.sql`. There is no Alembic workflow or startup migration. Existing research/backtest/market data is not deleted.
2. Run `make dev` to start the local platform including the supervised Codex worker. For an already running or partial stack, use `make codex-worker`; both entry points restart the worker two seconds after exit. Stop the owning terminal when stopping the platform. FastAPI startup alone never launches Codex. Keep `PAPER_TRADING_SCHEDULER_ENABLED=false` and `PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false` for local validation.
3. Open a Topic, select **Sign in with ChatGPT**, and follow the official sign-in link. Sign in once with your own account. Closing the page does not stop approved work.
4. Select a model and reasoning effort, save settings, and send a question. Ask Codex to validate and save a plan, then review and approve the plan and AI settings in Quant.

Persisted conversation state refreshes every five seconds while the page is visible. Account, model and history data load only with expanded discussion; hidden pages pause polling. Worker status and manual startup instructions are not displayed. Startup and idle shutdown run in the background; sign-in and **Refresh account & models** submit tasks to the scheduler. Schema, binary or database failures still require fixing the underlying error; supervision does not bypass these requirements.

Codex execution starts on demand for sign-in, sign-out, account/model refresh, user chat, and eligible analysis within approved scope. The lightweight scheduling loop checks the idle queue every two seconds; opening a page or reading status does not start execution. After 60 seconds without work, App Server closes while the scheduler stays ready. A pending official sign-in has a ten-minute window protected from idle shutdown; normal idle shutdown applies afterward, and sign-in can be requested again. With no cached models, sign in or select **Refresh account & models** first. Offline authentication, pauses, allowance limits, missing approval and uncertain execution retain their existing boundaries. `GET /api/research/codex/status` retains its contract: `available` means the scheduler can accept work, including when execution is idle. Execution-process state is internal only.

`QUANT_CODEX_BINARY` optionally selects the installed official binary. `QUANT_CODEX_HOME` defaults to `~/Library/Application Support/Quant/codex`, isolated from desktop Codex; its private profile owns credentials and threads. Do not copy desktop credentials, API keys, `.env`, or repository instructions into it. `FRONTEND_ORIGIN` must match the local UI origin (default `http://localhost:3000`); research browser requests require loopback access, a signed HttpOnly cookie and CSRF protection. Use the same hostname for frontend and API cookies. App Server uses STDIO, not a public network listener.

## Models and execution

Models and supported efforts come from `model/list`, including pagination and defaults. Switching models preserves a supported effort; otherwise the UI selects and announces the new model's recommendation. Each queued user message freezes its configuration. Each completed turn records the effective model, effort and returned token usage; missing usage is unknown. Token counts do not determine subscription allowance percentages.

Approval confirms the research plan, model, effort, automatic-turn limit (default maximum rounds + 2), and per-turn timeout (default 900 seconds). A model/effort change pauses future automatic calls; confirm the new settings to resume. Changes to AI budgets require approval of a new research plan. Started calls retain their configuration. A missing model blocks execution without substitution.

One Codex turn runs globally. User chat and automatic analysis are counted separately. An AITask receives one automatic attempt per version; failed calls are not automatically retried. Official allowance exhaustion pauses dispatch until the reported window resets. Authentication and quota failures never trigger API-key fallback, credit purchases or reset redemption.

**Stop current reply** interrupts Codex, **Pause AI advancement** pauses future automatic analysis, and research cancellation uses the existing safe native-computation boundary. Results survive AI failure. Switching between platform and external Codex invalidates the former execution identity and pauses automatic advancement. Engineering requests remain approval-based descriptions for separate worktrees; no automatic code execution, merge or deployment occurs.

## Persistence, recovery and interfaces

Six additive tables persist conversations, immutable-by-service configuration versions, turns, ordered events, worker state and bounded local control commands. `codex_worker` holds PostgreSQL advisory lock `761840393`; restart it only after the previous process has stopped. It reconciles recorded thread/turn IDs before advancing. An unconfirmed dispatch becomes `uncertain` and blocks new dispatch rather than risking a duplicate call. For an uncertain turn, **Stop current reply** restarts only the owned App Server, revokes its MCP generation and marks the unconfirmed turn interrupted without resubmitting it. Preserve the private Codex profile when recovering: database state alone cannot reconstruct remote thread execution.

The HTTP surface under `/api/research` exposes `/browser-session`, `/codex/status`, `/codex/models`, `/codex/commands`, and Topic `/chat` settings, messages, SSE events, controls and plan approval. OpenAPI is the contract. POST requests require `Idempotency-Key`; message creation returns a durable ID immediately. SSE supports `Last-Event-ID` and bounded batches; history pages are limited to 20 turns and model pages to 100 entries. A browser refresh does not resubmit messages.

The platform MCP profile is bound to Topic, generation and active turn. It excludes approval, cancellation, arbitrary computation submission, shell, SQL, broker and Signal Center tools. Manual chats cannot submit an assigned automatic AITask. Holdout and evidence checks remain in shared Quant services. App Server cannot forward arbitrary RPC through the browser; unexpected permission requests are denied.

## Recovery backup

The local `hzy/public` rollout on PostgreSQL port 5432 stores its pre-change schema archive under `data/backups/codex-chat-20260908/`. Verify archives with `pg_restore --list`. For recovery, restore into a separate database first, retain current chat tables/profile as evidence, and review the exact target before any destructive replacement. Stopping only `codex_worker` leaves deterministic Quant computation and the independent Signal Center operational.

## Research page layout

Topic and experiment pages use the owning topic conversation; project conversations remain separate. At 1,200px of available workspace width, discussion uses a collapsible sidebar of about 380px. Narrower layouts use a Radix drawer, initially closed. Desktop planning, revision and analysis default to expanded; manual choices persist per conversation in the browser session. The drawer traps focus, supports Escape and restores trigger focus when closed.

One chat controller holds state and SSE. Tabs, collapse and width changes do not add connections or send messages. Unsent text is stored in sessionStorage by topic/project identity: it survives topic–experiment navigation and stays isolated between conversations. Reading or opening discussion does not invoke AI or schedule experiments; local identity still initializes through `/browser-session`. Open Research settings & account for sign-in and model/budget configuration. Approval retains the actual driver and configuration revision.

Stop AI reply stops only the current conversation reply and undispatched messages; Cancel experiment and Cancel topic retain their existing scopes and confirmations. Paused analysis has a resume action, while normal queued/running AI offers progress viewing. See the [research workspace](research-experiments.md) for research stages and the distinction between stage analysis and saved conclusions.

Token usage below each reply displays grouped counts for total, input and output, with cached input and reasoning output shown as subsets; nonzero cache writes appear separately. The latest model call is separate from conversation totals as of that reply, with cumulative details collapsed by default. One reply can contain multiple model calls: the latest call is not the entire reply usage, and cumulative values never fill missing latest-call values. Missing or invalid counts display as — and valid zero remains 0. Cached and reasoning subsets are not added again; tokens are not converted into allowance, charges or context occupancy. Stored usage JSON and backend collection remain unchanged.

## Project conversations

Projects and topics each own independent conversations. `codex_conversations` explicitly identifies exactly one project or topic; configurations, turns and events reference `conversation_id`. Upgrades preserve existing record IDs and remote conversation identities. Projects use platform mode and manual calls, without external-driver switching, research approval or automatic progression controls. Stopping a reply also cancels undispatched messages in that conversation. Topic automatic analysis retains its original plan and budget.

Projects have a separate MCP allowlist: `get_project_context`, `list_project_topics`, `get_project_evidence`, `create_research_topic`, and `save_project_summary`. Every request is bound to a trusted conversation, generation and active turn. Projects can create their own topics awaiting planning and save their own summaries; they cannot read other projects, write topic plans or submit topic AITask results. Summary references record the URI, ownership and read-time fingerprint; unread citations are rejected.

Each turn's `context_manifest` records its project background revision and sources actually read. Conversation resume checks background, membership and seals, starting fresh remote context when these change while preserving local history. Unavailable or sealed sources prevent affected project reply text from being replayed to the browser; summaries are revalidated too. Project settings never replace approved topic configurations. See [research operations](research-operations.md#research-project-schema-upgrade) for deployment.
