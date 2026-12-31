# Quant Trading System 文档

[English](README.md)

本索引只包含面向开发者和本地运维者的长期维护文档。带日期的交付报告与验证记录属于历史证据，因此不在这里导航。

## 从这里开始

- [项目中心与 Paper 部署](project-center.zh-CN.md)：独立策略引用、部署草稿、归属、概览及显式结构升级。
- [共享知识库](knowledge-library.zh-CN.md)：经验与文档、自动提炼、人工审核、预算及跨项目引用。

- [项目 README](../README.zh-CN.md)：功能、安装、命令以及主要 UI 和 API 入口。
- [前端设计规范](frontend-design.zh-CN.md)：公共变量、控件、密度、图表例外和浏览器验收。
- [信号中心：美股／A 股每日全市场买入信号、不可变图表与运维](signal-center.zh-CN.md)
- [系统架构](architecture.zh-CN.md)：子系统边界、数据流、执行时序和安全不变量。
- [研究实验](research-experiments.zh-CN.md)：研究项目、项目 AI 与摘要、研究工作台、候选比较、证据来源、trial 生命周期、报告和恢复。
- [组合回测](portfolio-backtests.zh-CN.md) — 共享资金、风控、费用归属与复盘。
- [策略研发](research-development.zh-CN.md)：双入口、审批研发、隔离产物和人工采纳。
- [策略版本](strategy-versions.zh-CN.md)：不可变规则、显式版本历史、当前版本选择与算法可用性。
- [回测性能与 worker 运维](backtest-performance.zh-CN.md)：共享原生内核边界、typed COPY 持久化、durable job、benchmark 门槛和恢复。
- [Tushare A 股数据](tushare-a-share-data.zh-CN.md)：沪深北证券主数据、日线、复权、特征、回测股票池和安全导入流程。
- [股票池筛选](stock-basket-screening.zh-CN.md)：分页选择、行业 / 市值筛选、手动快照和授权数据库部署。
- [BUY 信号强度](signal-strength.zh-CN.md)：各大类 0–100 公式、阈值排名、T 日收盘/下一有效交易日开盘时序和审计字段。
- [底部反转策略](bottom-reversal-strategies.zh-CN.md)：五类形态、三阶段累计目标、审计字段与安全边界。
- [支撑线与压力线策略](support-resistance-strategy.zh-CN.md)：原生因果 Pivot/ATR 区域与状态、入场退出、typed 稀疏持久化、缓存失效和数据库上线。
- [支撑/压力区策略有效性研究](support-resistance-effectiveness.zh-CN.md)：预注册动态股票池验证、父子编排、判定门槛和双语报告交付。

- [MCP 接入与契约](quant-mcp.zh-CN.md)
- [公司行动核定](corporate-action-resolution.zh-CN.md)：保留厂商原始记录、核定经济事件、来源指纹、只读预检与受保护恢复。
- [官方事件证据与研究风控](event-risk.zh-CN.md)：临床/监管事件审核、历史覆盖、按时点冻结证据与显式结构部署。
- [Schema 上线与退役](research-operations.zh-CN.md)

## 事实来源

- 运行行为：`backend/src/`、`frontend/src/` 和 `backend/tests/` 下的聚焦测试。
- 公共 API 契约：`apps/openapi.yaml`、后端 schema/route 和前端 API 类型。
- 本地命令：`Makefile`。
- Agent 贡献规则：`AGENTS.md`。

如果指南与实现或测试不一致，应以实现和测试为准，并在同一变更中修正文档。

- [平台 Codex 对话、模型选择与自动分析](codex-chat.zh-CN.md)
