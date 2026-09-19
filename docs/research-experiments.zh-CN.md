# 研究实验

[English](research-experiments.md) | [文档索引](README.zh-CN.md)

Quant 持有研究状态和确定性证据；Codex 通过 [STDIO MCP adapter](quant-mcp.zh-CN.md) 提出方案并分析完成的结果。信号中心是平台独立模块，其扫描、报告、邮件、保留规则、页面和 worker 均不参与研究。

## 用户流程

1. 在 `/research` 输入自然语言问题，或从 Strategy、Backtest 详情的研究入口创建。保存来源身份及版本；来源失效时明确提示，不重建历史证据。
2. 在平台聊天区登录并选择模型/强度，或显式切换到外部 Codex 后复制研究指令。Codex 调用 `get_research_context`，校验具体方案并保存。保存不会执行。
3. 在 `/research/[topicId]` 审阅策略、日期、显式篮子或历史股票池规则、参数范围、目标指标、成本场景、总试验和轮数预算，批准当前版本。
4. 独立 research worker 冻结并提交实验至现有持久回测队列。`/research/experiments/[experimentId]` 显示试验进度及证据。
5. 每轮结束后由平台 Codex 自动分析；外部模式等待外部 Codex 回写。可在已批准参数范围和剩余预算内继续，或提交引用本研究证据的结论。AI 认证失败或不可用时保留全部结果，AI 任务进入 blocked。

## 工作台与审阅

研究主线为 **提出问题 → 拟定方案 → 审批 → 实验与分析（可多轮）→ 保存结论 → 汇入项目认识**。项目卡片显示待处理、进行中数量和更新时间；项目概览先显示最多三个待处理课题、三个推进中课题和三条保存结论，再显示当前摘要版本。目标、背景和范围默认折叠，各组可查看全部。计数与列表使用同一持久状态投影：待拟定、审批、用户修订、外部交接、受阻／状态不明和暂停分析需要处理；正常计算、AI 排队与分析归入正在推进。

课题页集中显示问题、来源、所属项目、方案版本、四阶段条和一个主要操作。修订、受阻、工程审批和取消单独标明，不显示为重新拟定；一轮计算完成不等于研究完成。概览展示最新保存分析、当前实验和下一步。方案审阅与审批继续冻结既有范围、成本和预算，归属、历史与取消置于次要区域。

实验页提供 **进度、结果、候选比较、运行明细**。首次进入时，非终态打开进度，终态打开结果；显式 URL 和用户选择优先，轮询完成后不自动切页。本轮实际安排的排队／运行／成功／失败／取消计数，与原方案已安排／剩余／留出预算、AI 状态和用户操作分别展示，不猜测剩余时间。结果只读与任务、Step 精确关联的已保存分析；不能确认轮次时显示分析时间。`outcome=conclude` 在正式课题结论保存前仍是阶段分析。无分析时明确提示；指标保留样本窗口、成本及交易样本数，缺失不显示为零。已安排步骤与尚未批准的 AI 建议分开显示。

实验首屏先读工作台投影，元数据、候选、运行明细和报告章节在打开对应页签或章节时读取，列表每页 20 条。后台刷新保留页签、筛选、比较与输入；隐藏页面暂停轮询，终态可手动刷新。分析分页和报告章节失败时可局部重试。项目 → 课题 → 实验 → 回测携带返回 URL，保留页签、轮次、样本、成本、分页和候选选择；返回目的地必须符合持久记录中的归属。

新增或扩展的工作台接口只读：

- 课题 `summary` 补充 `round_progress`、`ai_state`、`needs_attention` 和 `progressing`；详情补充 `latest_analysis` 和 `conclusion_unavailable_reason`。
- 项目列表／详情补充 `attention_count`、`progressing_count`；详情包含 `previews.attention`、`previews.progressing` 和 `previews.conclusions`，每组最多三条，浏览器不逐课题请求。
- `GET /api/research/experiments/{experiment_id}/workspace` 返回所属课题／项目、原方案版本及预算、本轮计数、AI 状态、最新关联分析、已安排后续步骤和最近事件，不读取完整报告、不创建调用。
- `GET /api/research/topics/{topic_id}/tasks/{task_id}/analysis?offset=0&limit=2000` 分页读取保存文本。预览最多 1000 字，分页接受 1–2000 字，返回 `next_offset`、证据引用、`is_final` 和 `unavailable_reason`，不返回内部上下文清单。每页重新检查任务归属及当前证据可见性；失效或封存时隐藏文本与引用，课题证据卡保留不可用标记。

本次工作台更新不改变 Schema 或数据、不新增依赖；前端、后端和 OpenAPI 一同部署，无需迁移或启动写入。审批、AI 调度、取消及交易行为沿用既有服务。共享侧栏／抽屉与会话操作见 [Codex 讨论布局](codex-chat.zh-CN.md#研究页面布局)。




审批使用可读的策略/版本、范围/窗口、参数、目标、成本和终止条件表格，以上一批准版本作为比较基准，突出范围和预算变化；冻结成员指纹可识别数量相同但成员不同的变化，并提供前 20 项股票预览。预算由 Quant 按当前方案计算：已安排包含所有持久 Trial，包括取消和失败记录；完成/失败/取消是其中子集。holdout 预留不重复包含已在 holdout 实验中安排的试验。可继续安排为 `max(0, 总上限 - 已安排 - holdout 预留)`。截止时间从批准开始，包含等待 Codex 的时间；保存方案不等于安排试验或批准。

方案仍由 Codex 修改。输入修改意见后通过平台聊天发送；外部模式可复制指令，不提供方案编辑器。计算时等待本轮结束；分析时先安全结束当前 Step，保留已有结果，再发送或复制修订指令。取消整个研究是独立确认操作。审批重试保留相同幂等键；冲突时重新加载当前版本供审阅。工程审批展示完整待审批任务说明。交接区提供研究和任务身份，不推断 Codex 是否在线。

Strategy 和 Backtest 页面展示由该来源直接发起的研究。研究生成的回测还通过持久 Trial/Experiment 关系返回所属 Topic。新建来源保存名称及版本；旧引用缺少保存名称时展示原 ID，不重建历史名称。可见的活动研究/实验每五秒刷新，隐藏页面暂停，终态保留手动刷新；列表除「已完成」筛选外持续轮询以发现新研究。

### 只读 HTTP 展示接口

- `GET /api/research/topics?view=attention&q=volume&limit=20&offset=0` 返回 `items`、`total`、`limit`、`offset` 和 `owner_topic`。可选 `source_type=strategy|backtest` 与 `source_id` 必须同时提供。搜索对标题/问题进行不区分大小写的字面匹配，上限 200 字符；limit 为 1–200。
- 每条列表项和 `GET /api/research/topics/{topicId}` 包含 `summary`：当前阶段、保存来源、任务/Step/实验 ID、轮次、下一步操作、受阻原因及当前方案预算，不推断 Codex 连接状态。详情另提供最近 40 条可读事件，标明方案版本及实验轮次。
- `GET /api/research/topics/{topicId}/plans?limit=10&offset=0` 按版本倒序返回历史、总数及 `previous_approved`（当前方案之前的批准版本），limit 为 1–20，保存方案以可读表格展示。

这些改动读取已有表，不需要 Schema 上线、执行规则变更、新 MCP 工具/权限、信号中心集成或新 UI 依赖。创建、审批、取消和实验操作继续使用现有接口。完整契约见 [OpenAPI](../apps/openapi.yaml)。

## 阅读大型报告

实验页只加载报告的执行摘要。**阅读完整报告**按需打开已保存的章节，以可读字段和每页 20 条记录展示。嵌套证据单独打开，长文本分页读取且不丢失内容；实验规格与数据清单附录使用同一阅读方式。收起报告会卸载内容并取消未完成请求。报告不再序列化为隐藏的 JSON 块，阅读器也不自行轮询；已有 PDF／Markdown 文件仍可下载。

`ExperimentOut.report` 现为摘要（状态、判定、适用范围说明、生成时间、停止原因、执行数量及最佳记录的身份／收益率），完整候选证据保留在已保存的报告中。`GET /api/research/experiments/{experiment_id}/report/sections?source=report&path=sampleGeneralization&offset=0&limit=20` 返回一个章节。`source` 也支持 `spec` 和 `manifest`；多次传入 `path` 可读取嵌套字段或数组索引。每页限制 1–50 条，每条最多预览 12 个字段、每个字段最多预览 300 字符；打开详细记录可查看所有字段。文本章节每页返回 `limit × 100` 字符，使用 `next_offset` 读取下一页。每次请求重新检查实验可见性及封存证据；404 表示章节不存在，409 表示报告尚未生成。已有 `/report` 接口仍提供完整机器可读导出，浏览器阅读器不请求该接口。

这是一项只读展示变更：已保存的报告、指标、研究执行和数据库 Schema 保持不变，无需迁移、数据重写或新增依赖。后端和前端应一同部署。

## 持久化与审批

`ResearchTopic -> ResearchPlan(revision) -> ResearchStep -> ResearchExperiment -> ExperimentRound -> ExperimentCandidate -> ExperimentTrial -> StrategyRun`。每个规划或分析请求对应版本化 `AITask`；结论、证据引用、操作幂等和审计记录均保存在 PostgreSQL。

批准时冻结规范化策略参数、策略与 native 算法版本、篮子成员（或明确的历史选择规则）、日期和预算。已批准方案不可修改，数据库触发器也会阻止改写。参数、范围或预算变化需在活动计算结束或取消后创建新方案版本并重新批准。native 算法变化会阻止执行，直至重新审批。

写操作需要幂等键，并在结果相同的事务中保存规范化请求哈希。同键不同内容会失败。Topic 锁串行化审批、AI 回写、取消和预算扩展。过期版本或已取消任务不能回写。作业在计算前立即返回持久 ID，客户端断开不会取消计算。

## 确定性计算与验证

当前 native 目录定义受支持参数和必需特征。每个候选按确定顺序展开为样本内、样本外及各成本场景。Quant 规范化和去重候选，计算持久指标和稳定 Pareto 排名，比较结果包含样本数。缺失指标明确不可用，Codex 不重新计算权威指标。

已批准 `search_policy.maxTrials` 包含 holdout 预留试验。`maxRounds` 限制自适应轮数，`stop_policy` 约束时长和/或目标指标。时长从方案批准开始，包含等待 AI 的时间，由开发与 holdout 共用；过期预算不能提交下一次计算。不再集成 token 计费或 token 预算。T 收盘信号、下一有效交易日开盘成交、调整/未调整价格、共享现金、成本和公司行动保持原引擎语义。

可选 `sealed_holdout` 必须晚于开发窗口。Quant 冻结 Pareto champion 前，MCP profile 会跨 Topic 拒绝重叠覆盖检查、结果读取、统计、上下文证据和计算提交。手动回测提交服务同样检查封存窗口。取消研究不会解封数据。holdout 只运行冻结候选，分析不能再开启自适应轮次。这是本地研究 profile 的约束，不是面向数据库管理员的访问控制。

## Worker、恢复与工程交接

`make research-worker` 承载 Controller 和原有试验生产者；Web startup 不执行研究。worker 获取 PostgreSQL 所有权锁，恢复遗留试验并持久化心跳。现有 backtest worker manager 执行排队 native 计算。取消复用引擎安全边界，不强杀 native 计算；取消单条回测只停止对应作业，已完成证据保留。

工程结果必须带证据和具体任务说明，由 UI 单独批准交接。Codex 随后使用独立 `codex/` worktree，提供差异和回归证据，按需取得合并/部署授权。研究 Codex 可自动分析；工程流程不会自动修改代码、创建 PR、合并或部署。算法或研究范围改变后需新建并批准方案。

参见 [MCP 接入与契约](quant-mcp.zh-CN.md)、[Schema 上线与退役](research-operations.zh-CN.md)。不需要 OpenAI API Key、OpenAI API 客户端或 Qwen。平台聊天需要独立 codex_worker，外部模式不需要。

- [平台 Codex 对话、模型选择与自动分析](codex-chat.zh-CN.md)

## 研究工作台与证据导航

`/` 进入 `/research`。侧栏分为研究（研究工作台、策略库、回测工作台）、观察与执行（信号中心、Paper Trading）和工具（股票池、任务中心、运行总览）；原 `/dashboard` 保留。全局入口创建研究，策略库保留手工创建策略。

研究首页默认展示项目。「全部课题」与「未归属课题」提供服务端搜索、待处理／推进中筛选和每页 20 条分页；空结果保留当前筛选。保存结论摘录最多 240 字，策略／回测来源共用创建表单。

课题页提供「概览、方案、实验与比较、结论、活动」，首次页签随阶段选择，显式 URL 与手动选择优先且不被轮询覆盖。工作台主线见上文，共享讨论布局见 Codex 指南。

同一实验内可跨轮次选择 2–4 个候选并排比较。首列仅为可切换的视觉参照；指标与 Pareto 排名均读取后端保存值。参数与该实验冻结的 `baseParams` 比较，Trial 按样本、真实窗口、成本场景及成本配置分行；不同条件不合并，缺失不显示为零。URL 保存 `round`、`candidates`、`sample`、`cost` 和 `compare=1`。回测链接携带返回位置，但只允许返回服务端确认归属的实验。回测顶部通过持久关系显示课题、原方案版本、轮次、候选和成本，不采用课题当前方案替代历史身份。

策略库每页 20 条，当前页证据批量读取。生命周期与研究证据分别显示；「从此来源发起的研究」与「产生此策略的候选来源」不同。共享证据服务选择同策略、同版本、已完成的手动回测，比较交易规则而非运行股票池。来源候选缺少版本或算法证据时显示未知；参数或算法变化显示历史来源。只有同版本手动回测及已保存算法身份同时支持时才显示条件匹配。来源验证完成不等于当前版本已验证。策略详情将最近回测置于高级配置之前。

新增只读契约：

- `GET /api/research/topics` 的每条结果含可空 `conclusion_preview: {text, created_at}`；无结论或引用封存证据时为空。
- `GET /api/backtests/{run_id}/summary` 含可空 `research_context`，由 Trial → Experiment → Step → Plan 及 Topic 关系生成；验证回测也通过候选的持久引用及可用来源 Trial 找回上下文；手动运行无所属课题时为空。
- `GET /api/strategies/evidence?strategy_id=<uuid>&strategy_id=<uuid>` 一次接受 1–50 个策略 ID，返回 `items`；不存在的 ID 不返回伪造条目。结果含版本证据、`source_match`、来源课题/候选及可用验证回测链接。

实验详情、轮次、候选、试验和报告读取执行封存检查，封存结果返回 `403 sealed_holdout`。结论预览和策略证据不提供封存结果内容或链接；缺失来源明确不可用。这些界面改动不新增表、不改变 Schema、不回填、不触发计算或外部操作。无需数据库迁移；已有聊天功能所需表仍按其独立运维指南部署。中断研究、审批和订单边界保持原行为。

### 隔离浏览器验收

使用现有 Playwright 运行时（必要时设置 `NODE_PATH` 指向已安装的模块目录），无需增加项目依赖。先在 `frontend` 构建并启动专用前端端口，再在另一终端运行：

```bash
cd frontend
NEXT_DIST_DIR=.next-research-final npm run build
NEXT_DIST_DIR=.next-research-final npx next start -p 3100
# Another terminal, from frontend:
node tests/research-workspace.browser.cjs
```

脚本拦截全部 API 请求，使用隔离固定数据验证 1440/1024/390px、导航、审批、比较返回与错误状态；不启动 backend、research worker 或 Codex worker。`QUANT_UI_TEST_URL` 默认 `http://localhost:3100`，`QUANT_UI_TEST_OUTPUT` 默认 `/tmp/quant-research-ui-qa`。截图与测试汇总保存到输出目录。

研究方案的 `parameter_space` 保留整数、小数、布尔值和字符串的原始标量类型。SR 的 `signal.pivot_left_bars` 与 `signal.pivot_right_bars` 等整数参数应提交整数数组，例如 `[1,2,3,5,8]`；校验与保存不会将其统一转换为浮点数。小数、布尔值或数字字符串不能替代整数参数。候选 `overrides` 使用点号参数路径与单个标量值，例如 `{"signal.pivot_left_bars":3,"signal.pivot_right_bars":3}`。

## 研究项目

研究首页 `/research` 默认展示项目；“全部课题”和“未归属课题”保留跨项目入口。项目管理长期目标、背景和范围，课题分别拟定方案、审批、计算和保存结论。一个课题最多属于一个项目，历史课题默认未归属。

项目详情 `/research/projects/[projectId]` 提供概览、课题、结论与证据、讨论。项目内创建课题自动带入归属，其他创建入口提供项目选择；课题页支持加入、移出、转移及返回项目。归属变化保留课题、聊天和实验身份；相关 AI 有排队、执行中或待核对调用时拒绝归属修改。归档保留全部记录，禁止新课题及项目 AI 请求，不取消已有课题计算；项目当前 AI 调用必须先结束。恢复后可继续使用。

项目讨论复用平台账号与聊天，但模型配置独立。项目 AI 可在用户对话中创建待拟定课题，记录创建来源；不会自动调用新课题 AI、审批方案或安排实验。课题 AI 每次调用获得当前项目目标、背景和范围并保存版本，不自动读取其他课题结论；背景更新不修改冻结方案。

点击“总结项目”或在讨论中明确要求总结后，AI 读取证据并保存新的摘要版本。摘要区分已有发现、证据不足与矛盾、待验证问题、下一步和覆盖范围；每项发现必须引用本次调用已读取的来源。普通讨论不更新摘要。保存失败保留前一版本，历史版本可设为当前；来源或背景变化标记需要更新，不自动调用 AI。

项目聚合和摘要持续检查证据归属与封存；不可见来源的摘要正文及相关项目聊天回复不展示。跨实验结果仅提供带条件的引用，不合并排名或重新计算权威指标。项目、课题、方案、实验之间不共享审批权限。

项目接口以 `/api/research/projects` 开头，提供管理、`/{projectId}/evidence`、`/summaries`、`/summaries/current`、`/summarize` 和 `/chat`。课题创建支持可空 `project_id`，列表支持 `project_id` 或 `unassigned=true`，`PATCH /api/research/topics/{topicId}/project` 接收新归属和 `previous_project_id`，冲突返回 `409`。创建课题及项目写操作要求本机浏览器会话、CSRF 和 `Idempotency-Key`。完整字段见 [OpenAPI](../apps/openapi.yaml)。

本功能需要显式结构升级，见[研究运维](research-operations.zh-CN.md#研究项目结构升级)。隔离浏览器验收使用 `node tests/research-projects.browser.cjs`，沿用上文运行时及 `QUANT_UI_TEST_URL`；默认产物目录 `/tmp/quant-project-ui-qa`。它拦截所有 API 请求，覆盖项目创建、课题归属、讨论与摘要、归档恢复、错误状态、中英文和 1440/1024/390px，不执行真实研究。
