# 研究实验

[English](research-experiments.md) | [文档索引](README.zh-CN.md)

Quant 持有研究状态和确定性证据；Codex 通过 [STDIO MCP adapter](quant-mcp.zh-CN.md) 提出方案并分析完成的结果。信号中心是平台独立模块，其扫描、报告、邮件、保留规则、页面和 worker 均不参与研究。

## 用户流程

1. 在 `/research` 输入自然语言问题，或从 Strategy、Backtest 详情的研究入口创建。保存来源身份及版本；来源失效时明确提示，不重建历史证据。
2. 复制研究指令给 Codex。Codex 调用 `get_research_context`，校验具体方案并保存。保存不会执行。
3. 在 `/research/[topicId]` 审阅策略、日期、显式篮子或历史股票池规则、参数范围、目标指标、成本场景、总试验和轮数预算，批准当前版本。
4. 独立 research worker 冻结并提交实验至现有持久回测队列。`/research/experiments/[experimentId]` 显示试验进度及证据。
5. 每轮结束后等待外部 Codex 分析。可在已批准参数范围和剩余预算内继续，或提交引用本研究证据的结论。AI 认证失败或不可用时保留全部结果，AI 任务进入 blocked。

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
