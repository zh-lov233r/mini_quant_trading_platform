# 研究实验

[English](research-experiments.md) | [文档索引](README.zh-CN.md)

Quant 持有研究状态和确定性证据；Codex 通过 [STDIO MCP adapter](quant-mcp.zh-CN.md) 提出方案并分析完成的结果。信号中心是平台独立模块，其扫描、报告、邮件、保留规则、页面和 worker 均不参与研究。

## 用户流程

1. 在 `/research` 输入自然语言问题，或从 Strategy、Backtest 详情的研究入口创建。保存来源身份及版本；来源失效时明确提示，不重建历史证据。
2. 复制研究指令给 Codex。Codex 调用 `get_research_context`，校验具体方案并保存。保存不会执行。
3. 在 `/research/[topicId]` 审阅策略、日期、显式篮子或历史股票池规则、参数范围、目标指标、成本场景、总试验和轮数预算，批准当前版本。
4. 独立 research worker 冻结并提交实验至现有持久回测队列。`/research/experiments/[experimentId]` 显示试验进度及证据。
5. 每轮结束后等待外部 Codex 分析。可在已批准参数范围和剩余预算内继续，或提交引用本研究证据的结论。AI 认证失败或不可用时保留全部结果，AI 任务进入 blocked。

## 工作台与审阅

列表提供内联问题输入、服务端字面搜索、「需要处理 / 计算中 / 已完成 / 全部」筛选及带总数的分页。「需要处理」区分拟定方案、待审批、外部分析、工程审批和受阻。列表问题最多显示 240 字，详情保留全文。每行显示保存的来源身份、阶段、已安排/完成/失败试验及下一步操作，不逐条请求详情。

详情只显示一次问题，以五阶段条和当前决策作为首屏重点，下方分为「概览、方案、实验与证据、活动」。完成研究默认展示结论和引用证据，已删除或封存引用明确不可用。实验详情默认选择最新轮次，保留 Quant 的 Pareto 排名，以已有样本外指标比较成本场景。百分比、比率、样本数及参数名称仅做展示，浏览器不计算研究统计。

审批使用可读的策略/版本、范围/窗口、参数、目标、成本和终止条件表格，以上一批准版本作为比较基准，突出范围和预算变化；冻结成员指纹可识别数量相同但成员不同的变化，并提供前 20 项股票预览。预算由 Quant 按当前方案计算：已安排包含所有持久 Trial，包括取消和失败记录；完成/失败/取消是其中子集。holdout 预留不重复包含已在 holdout 实验中安排的试验。可继续安排为 `max(0, 总上限 - 已安排 - holdout 预留)`。截止时间从批准开始，包含等待 Codex 的时间；保存方案不等于安排试验或批准。

方案仍由 Codex 修改。输入修改意见后复制指令，不提供方案编辑器。计算时等待本轮结束；分析时先安全结束当前 Step，保留已有结果，再复制修订指令。取消整个研究是独立确认操作。审批重试保留相同幂等键；冲突时重新加载当前版本供审阅。工程审批展示完整待审批任务说明。交接区提供研究和任务身份，不推断 Codex 是否在线。

Strategy 和 Backtest 页面展示由该来源直接发起的研究。研究生成的回测还通过持久 Trial/Experiment 关系返回所属 Topic。新建来源保存名称及版本；旧引用缺少保存名称时展示原 ID，不重建历史名称。可见的活动研究/实验每五秒刷新，隐藏页面暂停，终态保留手动刷新；列表除「已完成」筛选外持续轮询以发现新研究。

### 只读 HTTP 展示接口

- `GET /api/research/topics?view=attention&q=volume&limit=20&offset=0` 返回 `items`、`total`、`limit`、`offset` 和 `owner_topic`。可选 `source_type=strategy|backtest` 与 `source_id` 必须同时提供。搜索对标题/问题进行不区分大小写的字面匹配，上限 200 字符；limit 为 1–200。
- 每条列表项和 `GET /api/research/topics/{topicId}` 包含 `summary`：当前阶段、保存来源、任务/Step/实验 ID、轮次、下一步操作、受阻原因及当前方案预算，不推断 Codex 连接状态。详情另提供最近 40 条可读事件，标明方案版本及实验轮次。
- `GET /api/research/topics/{topicId}/plans?limit=10&offset=0` 按版本倒序返回历史、总数及 `previous_approved`（当前方案之前的批准版本），limit 为 1–20。JSON 仅用于高级检查。

这些改动读取已有表，不需要 Schema 上线、执行规则变更、新 MCP 工具/权限、信号中心集成或新 UI 依赖。创建、审批、取消和实验操作继续使用现有接口。完整契约见 [OpenAPI](../apps/openapi.yaml)。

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

工程结果必须带证据和具体任务说明，由 UI 单独批准交接。Codex 随后使用独立 `codex/` worktree，提供差异和回归证据，按需取得合并/部署授权。本次不会自动修改代码、运行 Codex、创建 PR、合并或部署。算法或研究范围改变后需新建并批准方案。

参见 [MCP 接入与契约](quant-mcp.zh-CN.md)、[Schema 上线与退役](research-operations.zh-CN.md)。不需要 OpenAI API key、OpenAI API 客户端、Qwen 或自动 Codex worker。
