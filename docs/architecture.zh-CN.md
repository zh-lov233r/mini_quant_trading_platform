# 系统架构

[English](architecture.md) | [文档索引](README.zh-CN.md)

正式策略目录直接来自原生 descriptor，统一使用 `StrategyType` 契约；创建、克隆、proposal、研究与执行入口拒绝未支持类型和非法参数，不再保存策略就绪标记。新原生模块必须完成实现、测试、重建、部署与注册后才能进入目录。策略生命周期、研究证据、数据完整性和券商权限保持各自含义。

本次契约移除 `custom` 与 `engine_ready`，不需要删除数据库列或改变算法 revision。连接现有数据库升级前，应在只读事务中检查未支持策略及关联的运行、信号、交易、快照、allocation、研究、待执行任务和冻结扫描计划。旧类型或不兼容任务快照会阻塞该数据库升级，清理需另行明确授权；仅归档不足以解决。没有自动迁移或清理，也没有 Alembic 工作流。后续授权清理前先备份确切范围，恢复时使用该备份及匹配代码；不得重置行情或调用可能联动券商平仓的策略删除入口。

## 系统边界

系统由 FastAPI、Next.js Pages Router 和 PostgreSQL 构成。Quant 保存研究状态，外部 Codex 使用 STDIO MCP。信号中心保持独立。

```text
Massive -> 日线行情 -> 复权价格 -> daily features
                                 -> 策略信号
                                 -> 回测运行与报告
                                 -> paper 组合 -> Alpaca paper 订单

Codex -> STDIO MCP -> Topic / 已批准 Plan / Step -> 实验
      <- 有界 native 证据 -> 引用证据的结论
```

后端负责领域行为和持久化，FastAPI route 保持精简。前端 HTTP 访问集中在 `frontend/src/api/`，共享请求和响应结构位于 `frontend/src/types/`。

## 市场数据与特征流

1. Instrument 独立于展示 symbol 标识证券身份。
2. `eod_bars` 保存未复权的日线市场观测。
3. 公司行动进入复权价格计算。
4. `adjusted_prices` 保存明确选择的复权 OHLC。
5. `daily_features` 保存策略规则使用的特征。

每日 catch-up 依次检查缺失 EOD、同步公司行动、刷新复权价格并刷新特征。scheduler 的完整性门禁要求目标日期的每条 EOD 都有对应 daily feature，之后才允许执行组合。

复权与未复权价格不能随意互换。任何价格来源变更都必须追踪对信号、成交、持仓、P&L 和基准曲线的影响。

## 策略与回测时序

可复用的策略定义和参数归一化位于 strategy registry。信号生成属于 strategy engine，使回测和 paper trading 共用相同规则。

日线时序模型为：

```text
T 日数据收盘 -> 生成 T 日信号 -> 下一有效交易日（T+1）开盘 -> 以该日开盘价成交
```

这里的 `T+1` 指下一有效交易日，不是下一个自然日；成交基准是该交易日的开盘价，绝不是 T+1 收盘价。

信号不能使用其时间戳之后才可获得的数据。run、日期、symbol、信号和成交必须保持确定性顺序。成本、滑点、佣金、缺失交易日、公司行动、非活跃证券以及部分或碎股成交都属于执行正确性问题。

回测持久化 `StrategyRun`、`Signal`、`Transaction` 和 `PortfolioSnapshot` 证据。研究实验的 trial 创建普通回测 run，而不是维护第二套执行引擎。

`support_resistance` handler 增加了与 paper signal 共用的因果状态检测器：T 日只评估 T-1 冻结的已确认 Pivot/ATR 区域。共享稀疏 materialization 只保存区域成员、角色或状态变化，运行关联和事件单独保存，因此删除某次运行不会删除其他运行引用的缓存证据。源数据版本指纹会阻止复权价格或日特征修正后静默复用陈旧区域。

## Paper Trading 与 Scheduler

一个 `PaperTradingAccount` 可以拥有多个 `StrategyPortfolio`。每个 portfolio 通过一个或多个 `StrategyAllocation` 关联策略和资金设置。

scheduler 的执行步骤是：

1. 使用 `America/New_York` 推导美国交易日期。
2. 等待 daily-feature 完整性门禁。
3. 等待 `PAPER_TRADING_SCHEDULER_RUN_TIME_NY`。
4. 选择 active portfolio 和 `auto_run_enabled=true` 的 allocation。
5. 保持 `portfolio + trade_date + trigger` 以及券商 client-order ID 的幂等性。

Alpaca paper 订单仍会修改远端订单、持仓和 buying power。除非明确需要该外部操作，本地开发和研究调试必须把 scheduler 启用和订单提交都设为 `false`。

## 研究与 MCP



`ResearchTopic -> ResearchPlan(revision) -> ResearchStep -> ResearchExperiment -> ExperimentRound -> ExperimentCandidate -> ExperimentTrial -> StrategyRun`。每个规划或分析请求对应版本化 `AITask`；结论、证据引用、操作幂等和审计记录均保存在 PostgreSQL。

批准时冻结规范化策略参数、策略与 native 算法版本、篮子成员（或明确的历史选择规则）、日期和预算。已批准方案不可修改，数据库触发器也会阻止改写。参数、范围或预算变化需在活动计算结束或取消后创建新方案版本并重新批准。native 算法变化会阻止执行，直至重新审批。

写操作需要幂等键，并在结果相同的事务中保存规范化请求哈希。同键不同内容会失败。Topic 锁串行化审批、AI 回写、取消和预算扩展。过期版本或已取消任务不能回写。作业在计算前立即返回持久 ID，客户端断开不会取消计算。


## 契约与 Schema 变更

API 变更必须追踪完整链路：

```text
database/model -> service -> FastAPI schema/route -> apps/openapi.yaml
-> frontend type -> frontend API client -> page/component
```

本仓库没有 Alembic 工作流。schema 变更必须同步 ORM model 和建表 SQL，并在 apply 前记录目标数据库、兼容性、rollout、备份和恢复风险。
