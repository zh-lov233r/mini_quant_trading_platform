# Codex 研究聊天

[English](codex-chat.md) · [研究](research-experiments.zh-CN.md) · [运维](research-operations.zh-CN.md)

Quant 的 Topic 页面支持本机 Codex 对话、模型与强度选择、审批及自动轮次分析。方案、冻结范围、确定性计算和证据由 Quant 持有。独立信号中心和 broker 不在接入范围内；AgentOps 已退役。

讨论标题旁常驻显示当前对话状态：等待对话、等待处理、正在连接、正在回复、已完成、已停止、回复失败、已取消或执行状态待核对。查看更早的消息时仍显示当前状态，侧栏收起或抽屉关闭后可在工作台查看 AI 状态；读取失败时显示状态暂不可用，不把历史完成状态当成当前进度。`GET /api/research/topics/{topic_id}/chat` 新增可空的 `current_turn`（`id`、`status`、`error_code`）：优先返回执行中或待核对的调用，再返回排队调用，最后返回最近结束的调用。此投影只读取已保存的状态，不启动任务或改变执行行为。

## 安装与登录

使用支持 App Server 的官方 Codex CLI，本次验证版本为 0.153.0。不需要 OpenAI API Key。`account/login/start` 使用官方 ChatGPT 登录流程，套餐访问遵循登录账号的 Codex 额度。参见 [App Server](https://learn.chatgpt.com/docs/app-server) 和[认证](https://learn.chatgpt.com/docs/auth)。

1. 执行 `make codex-schema`，核对数据库及 6 张新表。部署前备份目标数据库结构，审查 `backend/utils/codex_chat.sql` 后执行 `make codex-schema CODEX_SCHEMA_ARGS=--apply`。没有 Alembic 或启动时迁移；不会删除既有研究、回测或行情数据。
2. 使用 `make dev` 启动包含 Codex worker 守护流程的本地平台。平台已运行或采用部分启动方式时，单独运行 `make codex-worker`；两种入口均在 worker 退出 2 秒后重启。停止平台时停止所属终端。仅 FastAPI startup 不启动 Codex。本地验证保持 `PAPER_TRADING_SCHEDULER_ENABLED=false` 和 `PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false`。
3. 打开 Topic，点击“登录 ChatGPT”，通过官方登录链接使用自己的账号登录一次。关闭页面不会停止已批准的工作。
4. 选择模型及推理强度，保存设置并发送问题。让 Codex 验证和保存方案，再在 Quant 中审查并批准方案及 AI 设置。

页面可见时，每 5 秒刷新持久对话状态；账号、模型和历史仅在讨论展开时读取，隐藏页面暂停轮询。不展示 worker 状态或手动启动提示；启动和空闲退出由后台处理，登录与“刷新账号与模型”会向调度循环提交任务。Schema、二进制或数据库故障仍需处理原始错误，自动重启不会绕过这些前提。

Codex 执行进程按需启动：登录、退出、刷新账号与模型、用户对话、已批准范围内的待分析任务都会被调度。轻量调度循环每 2 秒检查一次空闲队列；打开页面或只读查询状态不会启动执行进程。无任务 60 秒后关闭 App Server，调度循环继续待命。官方登录设有 10 分钟等待窗口，期间不会被空闲回收；窗口结束后按空闲规则回收，可重新发起登录。首次没有缓存模型时，先登录或点击“刷新账号与模型”。离线、暂停、额度不足、未批准和状态不明的研究不会因此越过原有执行约束。`GET /api/research/codex/status` 保持原有契约：`available` 表示调度循环可接受任务，执行进程空闲时也可为 true。执行进程状态仅供内部使用。

`QUANT_CODEX_BINARY` 可指定已安装的官方二进制。`QUANT_CODEX_HOME` 默认 `~/Library/Application Support/Quant/codex`，与桌面 Codex 隔离，专属配置保存凭据和会话。不要向其中复制桌面凭据、API Key、`.env` 或仓库指令。`FRONTEND_ORIGIN` 必须匹配本机 UI 来源，默认 `http://localhost:3000`；浏览器研究请求要求回环地址、签名 HttpOnly Cookie 和 CSRF 校验。前后端 Cookie 使用相同主机名。App Server 使用 STDIO，不开放公网监听。

## 模型与执行

模型、可用强度、分页及默认值来自 `model/list`。切换模型时保留仍受支持的强度，否则选择新模型推荐档位并明确提示。每条用户消息入队时冻结配置；每轮记录实际模型、强度及接口返回的 token 用量，缺失时显示未知。Token 数量不能换算为套餐额度百分比。

审批确认研究方案、模型、强度、自动调用上限（默认最大研究轮数＋2）和单次超时（默认 900 秒）。修改模型或强度后暂停后续自动调用，确认新设置后恢复。修改 AI 预算需要审批新研究方案。已经启动的调用保留原配置；模型失效时阻塞，不替换模型。

全平台同时执行一个 Codex turn，主动聊天与自动分析分别计数。每个 AITask 版本自动尝试一次，失败不自动重试。官方额度耗尽时暂停派发，等待返回的窗口恢复；认证及额度失败不会触发 API Key 回退、购买额度或使用重置券。

“停止当前回复”中断 Codex，“暂停 AI 推进”暂停后续自动分析，研究取消沿用现有 native 安全计算边界。AI 失败保留结果。平台和外部 Codex 切换会作废旧执行身份并暂停自动推进。工程问题仍生成需要审批的独立 worktree 任务说明，不自动执行代码、合并或部署。

## 持久化、恢复与接口

6 张增量表保存会话、服务层不可变的配置版本、执行轮次、有序事件、worker 状态和受限本机控制命令。`codex_worker` 持有 PostgreSQL advisory lock `761840393`，重启前应确认旧进程已停止。恢复先核对已记录的 thread/turn ID；派发状态无法确认时标记 `uncertain` 并阻塞新派发，避免重复调用。对状态不明的轮次点击“停止当前回复”，会仅重启所管理的 App Server、作废旧 MCP 执行代次，并将该轮标记为已中断，不重新提交。恢复时必须保留独立 Codex 配置，单独恢复 Quant 数据库无法重建远端会话执行。

HTTP 接口位于 `/api/research`，提供 `/browser-session`、`/codex/status`、`/codex/models`、`/codex/commands`，以及 Topic 的 `/chat` 设置、消息、SSE 事件、控制及方案审批。OpenAPI 是契约。POST 请求要求 `Idempotency-Key`，消息提交立即返回持久 ID。SSE 支持 `Last-Event-ID` 和有限批次，历史每页最多 20 轮，模型每页最多 100 项；浏览器刷新不会重新提交消息。

平台 MCP 绑定 Topic、执行代次和活动 turn，不包含审批、取消、任意计算提交、shell、SQL、broker 或信号中心工具。普通聊天不能回写自动分析 AITask。Holdout 和证据检查仍由共享 Quant 服务执行。浏览器不能转发任意 App Server RPC；额外权限请求被拒绝。

## 恢复备份

本次本机 PostgreSQL 5432 的 `hzy/public` 部署前结构备份位于 `data/backups/codex-chat-20260908/`，通过 `pg_restore --list` 验证。恢复时先还原到独立数据库，保留当前聊天表和配置作为证据；任何破坏性替换前重新核对目标。仅停止 `codex_worker` 不影响 Quant 确定性计算和独立信号中心。

## 研究页面布局

课题和实验共用所属课题会话，项目保持独立会话。可用工作区宽度达到 1200px 时使用约 380px 的可收起侧栏；其余尺寸使用 Radix 抽屉，窄屏首次进入默认关闭。桌面拟定、修订、分析阶段默认展开，手动选择按会话保存在当前浏览器会话中。抽屉约束焦点、支持 Escape，关闭后恢复触发按钮焦点。

单一聊天控制器持有数据和 SSE；切页签、收起、改变宽度不会增加连接或发送请求。未发送输入按课题／项目身份保存在 sessionStorage；课题与其实验往返保留，不同会话隔离。浏览和打开讨论不调用模型或安排实验；本机身份初始化仍使用已有 `/browser-session`。展开「研究设置与账号」进行登录和模型／预算配置，审批继续使用真实 driver 和配置版本。

「停止 AI 回复」仅停止当前会话回复与未派发消息；「取消实验」「取消课题」使用各自既有范围和确认流程。暂停的自动分析可在主要操作或讨论中恢复，正常排队和分析时仅提示查看进展。研究状态、阶段分析及正式结论的区别见[研究工作台](research-experiments.zh-CN.md)。

回复下方的 Token 用量以带分组分隔符的数字展示总计、输入、输出，并单列输入中的缓存命中和输出中的推理用量；缓存写入非零时单列。最近一次模型调用与截至该回复的对话累计分开展示，累计明细默认折叠。一条回复可能包含多次模型调用，最近调用不等于整条回复用量，也不使用累计值填补缺失值。缺失或无效数字显示为 —，有效的零保留为 0；不重复相加缓存或推理子项，不从 Token 数估算套餐额度、费用或上下文占用率。原始用量 JSON 和后端采集保持不变。

## 项目会话

项目与课题各拥有独立会话。`codex_conversations` 显式记录唯一的项目或课题归属，配置、调用与事件通过 `conversation_id` 关联；原有记录 ID 和远端会话身份在升级时保留。项目采用平台模式和手动调用，不提供外部执行切换、研究审批或自动推进控制；停止回复同时取消该会话尚未派发的消息。课题自动分析继续使用原方案和预算。

项目使用独立的 MCP 许可：`get_project_context`、`list_project_topics`、`get_project_evidence`、`create_research_topic`、`save_project_summary`。所有请求绑定可信会话、执行代次和活动 turn。项目只能创建本项目待拟定课题并保存自己的摘要，不能读取其他项目、写入课题方案或提交课题 AITask 结果。摘要引用记录 URI、归属和读取时的指纹；未读取的引用会被拒绝。

调用的 `context_manifest` 保存当次项目背景版本与实际读取来源。会话恢复检查背景、归属及封存状态，变化时创建新的远端上下文，历史本机记录仍保留。来源失效或封存后，不向浏览器重播受影响项目调用的正文；摘要同样重新校验。项目设置不会替换课题已批准配置。结构升级步骤见[研究运维](research-operations.zh-CN.md#研究项目结构升级)。
