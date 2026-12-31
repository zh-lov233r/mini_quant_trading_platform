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
4. `eod_bars` 的 `*_fa` 列保存前复权 OHLC。单个复权值缺失时沿用对应的 `*_u` 未复权值。
5. `daily_features` 保存策略规则使用的特征。

每日 catch-up 依次检查缺失 EOD、同步公司行动、刷新复权价格并刷新特征。scheduler 的完整性门禁要求目标日期的每条 EOD 都有对应 daily feature，之后才允许执行组合。

复权与未复权价格不能随意互换。任何价格来源变更都必须追踪对信号、成交、持仓、P&L 和基准曲线的影响。

### 除权日缺少报价

经审核的拆股、反拆和送股按相邻两根已有行情之间的区间连乘。[复权程序](../backend/utils/backfill_adjusted_prices.py)将前一根行情之后、后一根行情当日及之前的股数事件计入同一次价格换算。前复权调整缺口前的价格，后复权从后一根行情开始调整。不会补造 K 线。发生在首根报价当日及之前、或末根报价之后的事件没有可跨越的已观测区间。持仓换股仍保留原除权日。原价和原始成交量不变。

如任一事件在除权日缺少报价，且该区间包含现金分派，暂停并复核前收与分派单位。同一天有报价的拆股与分红沿用原审核口径。调度门禁和下单时序保持不变。刷新存量数据前，先按已有只读流程核对受影响证券和日期，遵循下文的备份、授权、特征重算与缓存失效要求。

### 已核实的美股复权修正

[复权程序](../backend/utils/backfill_adjusted_prices.py)和 [Windows 恢复预览](../backend/utils/recover_windows_market.py)均在通过公司行动审核后，才对下列美元计价证券做特殊处理。供应商事件、原始行情、证券身份、持仓和券商记录保持原样。

| 库内股份类别 FIGI | 适用范围与依据 | 价格处理 |
| --- | --- | --- |
| FISV `BBG001S5R6Q4` | 2021-10-04，[Frank's International](https://www.sec.gov/Archives/edgar/data/1575828/000119312521289897/d181309dex991.htm) | 排除来源全为 FI 的六股合一事件。 |
| `BBG005ZVDK57` | [Barrick GOLD](https://www.barrick.com/English/news/news-details/2019/Barrick-to-Announce-Q4-2018-Results-on-February-13-Preliminary-Q4-Production-Results-on-January-21/default.aspx) 自 2019-01-02 至 2025-05-08，截止[更名为 B](https://www.barrick.com/English/news/news-details/2025/barrick-Is-now-B-on-the-NYSE/default.aspx)前一日 | 保留 GOLD 现金分红。按事件来源排除 [AMRK](https://www.sec.gov/Archives/edgar/data/1591588/000095017023002032/amrk-20221231.htm) 现金分红及 2022-06-07 每股送一股。其他分派或混合来源须停下复核。程序不会跨证券身份自动拼接行情。 |
| HON `BBG001S5X1N1` | 2026-06-29，[分派 HONA](https://www.sec.gov/Archives/edgar/data/773840/000077384026000080/hon-20260615.htm) 及[反向拆股](https://investor.honeywell.com/reverse-stock-split) | 每股旧 HON 获得 0.5 股 HONA（`BBG020QYV2Q7`），按未复权开盘价 230 美元折算，随后 HON 两股合一。 |
| CTVA `BBG00BN969D0` | 2026-10-01，[分派 VYLR](https://www.sec.gov/Archives/edgar/data/30554/000119312526391369/d71834d8k.htm) | 每股旧 CTVA 获得一股 VYLR（`BBG024W5VJF0`），按未复权开盘价 66 美元折算。 |

分拆按本地子公司除权日 `open_u` 估算现金等价，仅用于历史复权。开盘前无法观测该价格，计算也未模拟继续持有子公司股票。设前一交易日未复权收盘价为 `P`，HON 和 CTVA 的因子分别为 `2 × (P − 115) / P` 和 `(P − 66) / P`。前复权将事件日前的价格乘以因子。完整模式还将事件日起的价格除以因子，用于后复权。行情跨越事件日时，程序核对母子公司当日有效的主代码与 FIGI、当日日线、子公司开盘价及同日公司行动，若有变化须重新复核。先用 `--dry-run` 核对影响，再按下文维护要求重算价格及相关特征。

### 上市日与日线指标

[日特征生成程序](../backend/utils/backfill_daily_features.py)为每根日线保留一行。已知 `instruments.listed_at` 时，从上市日或之后的第一根日线开始，重新累计收益率、均线、RSI、ATR、流动性等各项指标。信号中心排除上市前的历史行情和指标前值。增量计算读取截至所选结束日的完整历史，仅写入指定区间。200 日均线需要同一段历史的 200 个收盘价。5、10 或 20 日窗口内收盘价全部相同时，标准差为零，相应 Z 分数存为 `NULL`。成交额使用未复权收盘价与成交量计算。

部署代码不会改写已存特征或冻结的研究输入。仅修改计算方式不会让 `--repair-stale` 判定已有记录过期。刷新历史前，先只读核对数据库、证券 ID、日期和行数，取得授权并备份受影响数据。在排他维护窗口内使派生缓存失效，从最早受影响日期重算至最新日线，检查覆盖率并抽查指标后再发布。回退时恢复对应的备份与代码。此变更无需迁移数据库结构，不访问券商，下一交易日成交规则保持不变。

## 策略与回测时序

可复用的策略定义和参数归一化位于 strategy registry。信号生成属于 strategy engine，使回测和 paper trading 共用相同规则。

日线时序模型为：

```text
T 日数据收盘 -> 生成 T 日信号 -> 下一有效交易日（T+1）开盘 -> 以该日开盘价成交
```

这里的 `T+1` 指下一有效交易日，不是下一个自然日；成交基准是该交易日的开盘价，绝不是 T+1 收盘价。

信号不能使用其时间戳之后才可获得的数据。run、日期、symbol、信号和成交必须保持确定性顺序。成本、滑点、佣金、缺失交易日、公司行动、非活跃证券以及部分或碎股成交都属于执行正确性问题。

回测持久化 `StrategyRun`、`Signal`、`Transaction` 和 `PortfolioSnapshot` 证据。研究实验的 trial 创建普通回测 run，而不是维护第二套执行引擎。

`support_resistance` handler 增加了与 paper signal 共用的因果状态检测器：T 日只评估 T-1 冻结的已确认 Pivot/ATR 区域。共享稀疏 materialization 只保存区域成员、角色或状态变化，运行关联和事件单独保存，因此删除某次运行不会删除其他运行引用的缓存证据。冻结研究缓存键含已验证输入的指纹。常规回测和模拟交易依靠维护流程使缓存失效。修正复权价格或日特征时，须在维护窗口内将已存区域与预处理输入缓存标为失效，再重新使用。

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
