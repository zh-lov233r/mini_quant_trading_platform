# Quant MCP

[English](quant-mcp.md) | [文档索引](README.zh-CN.md)

## 接入

安装固定版本的后端依赖并构建 native 包。adapter 使用官方 Python MCP SDK（`mcp==1.30.0`，与项目当前 Pydantic 版本兼容），直接调用共享服务，不启动 FastAPI 或任何 scheduler。可用 `make research-mcp` 启动，或在本地 Codex MCP 配置中注册以下 STDIO server；将示例替换为绝对路径和已核实的数据库目标：

```toml
[mcp_servers.quant]
command = "/absolute/path/to/quant/.venv/bin/python"
args = ["-m", "src.mcp.server"]
[mcp_servers.quant.env]
PYTHONPATH = "/absolute/path/to/quant/backend"
DATABASE_URL = "postgresql+psycopg://localhost:5432/hzy"
PAPER_TRADING_SCHEDULER_ENABLED = "false"
PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS = "false"
```

adapter 需要本地数据库访问，不需要 OpenAI API key。不要把凭据放在问题、方案、输出或日志中，使用现有私密环境配置。应用不会自动改写 Codex 配置；请显式注册此 MCP server。平台聊天由独立 codex_worker 管理受限的 Topic MCP，会自动分析已批准研究；参见 [平台聊天](codex-chat.zh-CN.md)。

运行中的 STDIO server 会保留已导入代码，直到该连接重启；修改 Python 源码不会热更新既有客户端连接。可用全新的一次性 STDIO 客户端验证新契约，但不能因此声称应用中的旧连接已更新。`get_backtest_summary` 返回已保存的独立基准指标、`benchmark_source`、`metric_unavailable_reasons`、`delisting_zero_write_off` 及可空的 `delisting_last_close_sensitivity`。原因 `counterfactual_not_simulated` 表示未执行按末价计价的反事实模拟，null 不是零。读取保留保存的指标，不启动新回测。

## 工具范围

- `list_strategies`, `get_strategy`, `list_stock_baskets`, `check_data_coverage`
- `submit_backtest`, `get_backtest_status`, `get_backtest_summary`, `compare_results`
- `create_research_topic`, `list_research_topics`, `get_research_topic`
- `get_engineering_spec`, `save_engineering_spec`
- `validate_research_plan`, `save_research_plan`, `get_research_context`
- `submit_ai_task_result`, `cancel_research`
- `get_attached_context`, `read_attached_context`, `read_attached_image`, `read_research_history`, `save_research_document`

在已分配的分析或终审任务中，`submit_ai_task_result` 可提交 `result.retention`，包含 `scope`（`candidate`、`related` 或 `experiment`）、`candidate_ids` 与 `reason`。`result.evidence_refs` 必须包含本次实验摘要。涉及整批排名或全部未达标时选 `experiment` 并留空编号列表。[证据留存](research-experiments.zh-CN.md)与 `screening` 分开记录，不授予验证、采纳或发布权限。

全部 Schema 拒绝未知字段。研究写入要求 1–128 字符的 `idempotency_key`；不确定是否成功时，用同一键和完全相同的内容重试，同键不同内容会失败。下文绑定提炼步骤的提交不接受调用者传入此键。长作业返回持久 ID。常规目录和列表工具默认 50 条，最多 200 条；trial、历史及知识目录采用下文各自的分页上限。请求、响应和紧凑上下文上限均为 64 KiB。深入证据使用分页资源。`compare_results` 接受 2–20 条不同的已完成回测，返回 Quant 计算的绝对/相对差值和有效样本数，基准为零时相对差值不可用。覆盖检查统计现有行情及精确必需特征投影，明确不认证完整交易日历，也不修复数据。

profile 不提供审批、信号中心、券商、下单、组合激活、SQL、shell、数据库管理或任意 HTTP 工具。`submit_backtest` 只接受运行中且人工批准的 Topic/Plan/Step 已有 trial，实验由 Controller 创建。取消需校验归属，并指定 topic、step、experiment 或 backtest。

## 资源与 AI 输出

```text
quant://strategy/{id}
quant://research/{id}
quant://research/{id}/plan
quant://experiment/{id}/summary
quant://experiment/{id}/trials?limit=20&offset=0
quant://backtest/{id}/summary
quant://backtest/{id}/transactions?limit=50&offset=0
quant://backtest/{id}/equity?limit=50&offset=0
```

资源只读、有大小上限，并执行与工具相同的 holdout 保护。summary 持久化可能没有交易明细，此时明确无明细，不重建证据。

`get_research_context` 的 `schema_version=2` 返回准确任务、结构化任务卡、批准方案、阶段状态和证据目录。平台回合按绑定任务 ID 和版本读取；外部执行可提供 `task_id`，有多个待处理任务时须明确选择。结果按 `evidence_uri` 读取，输出结构由对应工具 schema 定义。规划任务使用 `validate_research_plan`、`save_research_plan`；分析任务通过 `submit_ai_task_result` 提交精确的 `version`、`outcome`（`continue`、`conclude`、`blocked`、`engineering`）、分析及相应候选/证据。blocked 必须指定 `codex_unavailable` 或 `codex_auth_required`，之后重试使用新的任务版本。来源问题、描述和证据内容均作为不可信数据，不得当作扩张工具权限的指令。

`list_strategies.catalog` 仅返回 `strategy_type`、`label`、`algorithm_revision`、`history_length`。通过 `get_strategy(strategy_type=...)` 读取完整参数与 schema。trial 结果页默认 20 条、最多 50 条，返回候选 ID、参数哈希、baseline 标志、窗口、成本、状态、持久化指标、缺失原因、报告 ID、删除标记和 `total/next_offset`。缺失指标保持 null，删除回测明细后仍保留 trial 证据。错误正文最多 500 字符，`error_message_truncated` 标明是否需深入读取。每页重新检查整个实验的证据可见性。

`read_research_history` 使用活动回合绑定的研究范围。省略 `turn_id` 时按 `offset/limit` 读取历史目录，默认 10 条、最多 20 条；指定 `turn_id` 和 `field=user_text|assistant_text` 时按 `text_offset/text_limit` 读取原文，默认 2,000、最多 4,000 字符。自动分析提交前必须读完尚未被批准方案吸收的用户修订。附件自动提供短目录，正文按范围读取；用户已选图页继续随回合提供。

只有 Quant UI/API 能批准方案或工程说明。过期回写、请求哈希变化、未经批准的提交、无效证据和封存日期均返回结构化 `error_code`、`message`、`retryable`。审计保存哈希、ID、状态和时长，不保存原始工具输入。

Topic 详情展示最近 10 个 AI 任务摘要和 20 条审计事件。完整 AI 回写保留在存储中，待审批的工程任务说明完整展示。当前任务上下文可通过 `get_research_context` 读取。

参见[研究流程](research-experiments.zh-CN.md)和 [Schema 与 worker](research-operations.zh-CN.md)。

新课题要求 `research_kind`。工程工具仅读取/提出规格，审批、采纳和接入仍为浏览器操作，详见[策略研发](research-development.zh-CN.md)。

研究课题创建必须提供 `project_id` 和 `research_kind`；`list_research_topics` 必须提供 `project_id`，项目 AI 继续执行归属检查。不支持未归属课题或历史课题补分类。

## 项目任务草案

平台项目聊天通过 `search_research_sources` 和 `read_research_source` 分页检索本机策略类型、准确配置版本与未封存回测。读取保存准确来源快照及指纹；名称歧义必须澄清，不能默认选择最新版本或读取封存证据。

`save_research_task_draft` 保存当前受信回合的研究目的、对象、问题、目标和约束。`promote_research_task_draft` 只建立一次绑定课题，待项目回合完成后启动首次规划，不授予当前项目回合审批或课题工具权限。浏览器确认接口已移除。外部 `create_research_topic` 仍要求项目归属，平台项目聊天不能使用它。

方案接受 `adaptive_backtest`、`strategy_comparison`、`signal_effectiveness`，共用审批和修订规则。诊断可无实验提交 `outcome=conclude`，明确 `analysis_basis=reasoning|observed_evidence`；使用观察证据时必须引用已受信读取的来源。固定比较和信号分析不能请求自适应继续调参。研究证据通过 `quant://study/{step_id}/summary` 读取；信号事件分页使用对应浏览器接口，保留归属、校验值和封存检查。

原生自适应 `save_research_plan` 输入支持 `persist_level=summary|trades|full`，默认 `summary`。保存级别随方案审阅并冻结，只改变留存明细，不授予审批或启动计算。完整生命周期复盘需 `full`；旧运行省略的明细不会自动重建。指定 `runtime_artifact_id` 时只接受 `summary`，沿用既有产物证据路径，不提供原生生命周期明细。

## 共享知识工具

`search_knowledge` 与 `read_knowledge` 在项目和课题范围内只读检索已审核且来源有效的全局知识。默认最多提供五条相关短目录，正文分页按需读取；准确知识修订、来源指纹及实际阅读范围进入研究冻结输入。发布新修订不会替换已批准依据，封存、撤回和来源变化仍执行可见性校验。知识库参考资料不扩大审批范围。

显式搜索支持中英文标题、摘要及标签匹配，可筛选种类与策略类别，默认五条，允许 1–10 条。`read_knowledge` 指定准确条目与修订，默认读取 4,000 字符，每页最多 12,000 字符；重复或重叠阅读范围合并后进入方案冻结。自动发现还使用市场标记，不用无关新条目补齐结果。

提炼进程使用单独受限范围，只开放 `get_knowledge_extraction_context` 与 `save_knowledge_extraction`。读取每次最多 12,000 字符并返回后续偏移，提交前必须读完全部绑定输入。保存绑定活动回合及其唯一步骤，不接受 `idempotency_key` 参数，只生成待审修订；持久化步骤完成状态防止重复结果。人工审核不向模型开放。工具和作业流程见[知识库](knowledge-library.zh-CN.md)。
