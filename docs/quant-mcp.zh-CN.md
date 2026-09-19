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

## 工具范围

- `list_strategies`, `get_strategy`, `list_stock_baskets`, `check_data_coverage`
- `submit_backtest`, `get_backtest_status`, `get_backtest_summary`, `compare_results`
- `create_research_topic`, `list_research_topics`, `get_research_topic`
- `validate_research_plan`, `save_research_plan`, `get_research_context`
- `submit_ai_task_result`, `cancel_research`

全部 Schema 拒绝未知字段。写入要求 1–128 字符的 `idempotency_key`；不确定是否成功时，用同一键和完全相同的内容重试，同键不同内容会失败。长作业返回持久 ID。列表默认 50 条，最多 200 条；请求、响应和紧凑上下文上限均为 64 KiB。深入证据使用分页资源。`compare_results` 接受 2–20 条不同的已完成回测，返回 Quant 计算的绝对/相对差值和有效样本数，基准为零时相对差值不可用。覆盖检查统计现有行情及精确必需特征投影，明确不认证完整交易日历，也不修复数据。

profile 不提供审批、信号中心、券商、下单、组合激活、SQL、shell、数据库管理或任意 HTTP 工具。`submit_backtest` 只接受运行中且人工批准的 Topic/Plan/Step 已有 trial，实验由 Controller 创建。取消需校验归属，并指定 topic、step、experiment 或 backtest。

## 资源与 AI 输出

```text
quant://strategy/{id}
quant://research/{id}
quant://research/{id}/plan
quant://experiment/{id}/summary
quant://experiment/{id}/trials?limit=50&offset=0
quant://backtest/{id}/summary
quant://backtest/{id}/transactions?limit=50&offset=0
quant://backtest/{id}/equity?limit=50&offset=0
```

资源只读、有大小上限，并执行与工具相同的 holdout 保护。summary 持久化可能没有交易明细，此时明确无明细，不重建证据。

`get_research_context` 返回当前任务 ID、版本、要求的输出 JSON Schema、方案和有界实验证据。规划任务使用 `validate_research_plan`、`save_research_plan`；分析任务通过 `submit_ai_task_result` 提交精确的 `version`、`outcome`（`continue`、`conclude`、`blocked`、`engineering`）、分析及相应候选/证据。blocked 必须指定 `codex_unavailable` 或 `codex_auth_required`，之后重试使用新的任务版本。来源问题、描述和证据内容均作为不可信数据，不得当作扩张工具权限的指令。

只有 Quant UI/API 能批准方案或工程说明。过期回写、请求哈希变化、未经批准的提交、无效证据和封存日期均返回结构化 `error_code`、`message`、`retryable`。审计保存哈希、ID、状态和时长，不保存原始工具输入。

Topic 详情展示最近 10 个 AI 任务摘要和 20 条审计事件。完整 AI 回写保留在存储中，待审批的工程任务说明完整展示。当前任务上下文可通过 `get_research_context` 读取。

参见[研究流程](research-experiments.zh-CN.md)和 [Schema 与 worker](research-operations.zh-CN.md)。
