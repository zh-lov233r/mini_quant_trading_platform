# 项目中心与 Paper 部署

[English](project-center.md) | [文档索引](README.zh-CN.md)

项目组织长期目标、研究、策略引用、Paper 部署和经验。策略家族及版本保存在独立策略库，一个准确版本可以被多个项目引用。项目不会拥有或复制策略参数。

项目树只列普通项目，可同时展开多个项目。选择项目旁的「在此项目中新建对话」直接在该项目中研究。顶部「新建对话」默认独立，可在讨论或正式课题阶段移入活跃项目。独立对话各自使用独立的内部记录，不能把这些记录作为普通项目管理、项目策略关联或 Paper 部署的目标。移动对话保留原历史，既有策略版本、审批、回测及部署均不变。详见[研究项目](research-experiments.zh-CN.md#研究项目)。

## 工作台

项目页提供概览、研究、策略、Paper、知识和设置。概览读取服务端持久状态，汇总待处理及正在推进的课题、结论、策略可执行性、Paper 状态、计算与 Token 用量、待审知识。列表分页且计数涵盖全部记录；未知用量不表示零，不跨不同窗口、股票池或成本重新排名。

策略页按家族展示准确版本。手工关联可标为基准、优化对象、比较对象或项目成果，并保存说明与修订号。研究来源、正式采纳及 Paper 引用为派生关系；移除手工关联不会移除它们或删除策略。项目创建、采纳的版本仍保存到全局策略库。策略的“使用”详情可反向查看项目与部署。

## Paper 草稿与归属

一个 Portfolio 是一个部署，最多归属一个项目；一个项目可以拥有多个 Portfolio。账户可以跨项目共用，实际现金、订单、持仓和对账仍按账户协调。项目资金分配不是独立券商账户。

新建 Portfolio 只保存 `draft`，策略分配保存 `draft` 且关闭自动运行，不调用券商。项目准备部署可以选择账户、准确策略版本和分配参数。激活继续通过明确标为“激活并运行”的既有 Paper 操作执行，需独立授权并通过原有数据及对账门禁。切换策略家族当前版本不升级现有部署。

既有 Portfolio 默认未分配项目。首次关联可保留其现有状态；已有归属的转移或解除要求部署非 active，且该组合没有未完成执行、待处理订单及本地持仓。并发修改校验原项目 ID。关联操作仅写本地归属，不取消订单、平仓或运行策略。

新运行保存执行时的项目、Portfolio 和策略版本身份。过去的运行不根据当前归属回填项目收益，原始组合历史仍可查看。项目存在 active 部署时禁止归档，并返回相关部署入口。

## 关系图

```mermaid
flowchart TB
    project["项目工作台"] --> topics["课题、方案、实验与结论"]
    project --> links["准确策略版本引用"]
    links --> library["独立策略库：家族与版本"]
    project --> paper["Paper Portfolio：单一项目归属"]
    account["共享 Paper 账户"] --> paper
    paper --> allocations["固定版本及资金分配"]
    allocations --> library
    topics --> drafts["提炼任务及待审知识"]
    files["资料原件及阅读范围"] --> drafts
    drafts -->|"人工审核"| knowledge["全平台知识库"]
    knowledge -->|"检索并冻结准确修订"| topics
```

## 接口与结构升级

项目策略使用 `/api/research/projects/{id}/strategies`，默认每页 20 个家族。添加引用指定版本和用途；修改及解除携带引用修订号。部署列表使用 `/api/research/projects/{id}/paper`；全局 Portfolio 列表支持项目和未分配筛选，`PATCH /api/strategy-portfolios/{id}/project` 校验原项目归属。

知识条目、提炼作业和历史候选的项目筛选只接受普通项目。来自独立研究的候选 `project_id` 及提炼作业、知识条目的 `source_project_id` 为 `null`。来源课题仍可追溯，后续移动不会改写已保存的知识来源。

先按[对话查询与归属升级](research-operations.zh-CN.md#对话查询与归属升级)核对项目与任务草案结构。项目中心另外需要项目策略关联、Portfolio 项目字段和 draft 状态，以及[知识库](knowledge-library.zh-CN.md)结构。仓库没有 Alembic 工作流，启动及页面读取不会升级。先停止相关 worker、只读核对准确连接与行数，备份并验证恢复，取得授权后再应用变更。

```bash
make project-center-schema
make project-center-schema PROJECT_CENTER_SCHEMA_ARGS=--sql
# 仅在确认目标、备份及升级授权后执行
make project-center-schema PROJECT_CENTER_SCHEMA_ARGS=--apply
```

脚本使用后端 `DATABASE_URL`；输出数据库、schema、端口、现有行数及待新增结构。升级不分配旧组合、不回填收益、不删除记录。隔离验证后再应用日常库；恢复使用已验证备份，不手工删除关联或原始行情。完整运行边界见[研究运维](research-operations.zh-CN.md)。
