# 官方事件证据与研究风控

[English](event-risk.md)

事件风险登记按稳定的证券 ID 保存重大临床结果与监管决定，独立于拆股、分红等经济公司行动。本登记与研究风控不改变 Paper 组合、券商订单、对账或调度。

## 登记与审核证据

打开**事件风险**（`/event-risk`），可按证券代码或事件标题搜索、筛选审核状态和事件类型、录入事件、批量导入 JSON 草稿及查看修订。录入和导入均生成 `pending_review`。批准、拒绝和撤回仅接受通过本地浏览器会话、Origin 与 CSRF 校验的请求；审核操作不向 MCP 开放。所有写操作要求 `Idempotency-Key`。

每个事件保留证券 ID 与事件类型。编辑须携带 `expected_revision`，并创建正文不可变的新修订，不覆盖历史内容。修订保存：

- 预计最早/最晚日期与日、月、季度精度。月和季度必须保存完整日历区间，不能悄悄收窄为事后实际结果日期。
- `expected`、`resolved` 或 `cancelled` 生命周期；只有 `resolved` 包含 `actual_date`，并须有已经公开的确认依据。
- 发行人或监管机构的 HTTPS 官方来源、带时区的公开时刻、证据摘录与来源指纹。
- 相互独立的收录、审核和撤回时间。审核状态为 `pending_review`、`approved`、`rejected` 或 `withdrawn`；撤回保留原审核时间及原因。

界面将公开、收录和审核时间统一显示为 UTC，并明确标出时区。

`source_sha256` 是来源 URL、来源类型、公开时刻和摘录的规范化指纹，并不代表已下载全文或自动核实网页。人工审核须核对官方来源、时间、日期精度、证券身份及覆盖完整性。模型不能批准证据。

例如，发行人 11 月 6 日公告“预计 12 月公布结果”，就必须保存 `2025-12-01` 至 `2025-12-31`。12 月 11 日的结果公告是另一个修订，拥有独立的公开时刻。即使这两个修订都在更晚时候收录和审核，12 月 1 日的历史决策也不能使用 12 月 11 日的结果。

## 覆盖是独立的审核声明

覆盖声明表示已核查**指定证券、整个日期区间内的两种事件类型**的官方来源，必须有来源证据和说明，且初始同样待审。相邻已审区间可以拼接覆盖窗口。录入一个事件不意味着数据已经完整。

只读覆盖接口为每个请求证券返回一种状态：

| 状态 | 含义 |
| --- | --- |
| `unknown` | 已审覆盖声明不能覆盖完整请求区间，即使已经知道某些事件。 |
| `covered_no_event` | 区间已覆盖，且截至窗口末日没有已审的公开事件记录。 |
| `known_events` | 区间已覆盖，并存在已审事件证据。 |

只有未知证券数为零，`qualified` 才为真。窗口开始前公布或预计发生在窗口结束后的事件也会保留，因为禁入期可能与窗口重叠。`event_count` 统计已知历史事件身份，包括已解决事件，不等于当前生效的禁入数。撤回覆盖声明后，新快照不能再使用它通过门禁；已有冻结快照仍保留准确证据。

全股票池对照必须等待全股票池覆盖合格。验证一个代码不能代表数千只证券。未知覆盖不会被悄悄视为“无事件”，也不会通过从冻结股票池删除证券来处理。

## 冻结的原生研究风控

原生研究方案可指定 `event_risk`，自适应实验 API 使用 `eventRisk`。这是独立于策略参数的配置：

```json
{
  "version": "event-risk-v1",
  "entry_blackout_sessions": 5,
  "resume_after_complete_sessions": 2
}
```

v1 的这些数值固定。运行产物方案不接受该风控。未指定该字段的普通回测和研究方案保持原行为，Paper 未接入。

预检要求事件覆盖合格和官方交易时段日历。审批/入队冻结规则、全部已审历史修订、覆盖声明、来源指纹、交易时段开闭时间、编译后的门禁及哈希。拒绝和撤回的记录不进入新快照。执行按决策时刻选择当时已经公开的最新修订；收录/审核时间是证据可信边界，不是历史信息可用时刻。登记后续变化不能改写运行中的研究快照。

预计最早日期前 5 个交易日起，禁止新开仓/加仓；若买入的下一交易日成交会跨入禁入期，也会拦截。已有持仓在风险窗口前退出，仍遵守 T 日收盘信号、下一有效交易日开盘成交；清仓准备的收盘时点也禁止新建/加仓。晚知公告只能触发之后的有效成交，不能虚构提前清仓。正式结果确认后，须经过 2 个完整交易日才能恢复。开盘前公布可将当日计入，盘中或盘后公布的当天不计入；第二个完整交易日收盘可生成下一日开盘买入信号。预计日期过期但尚无确认时，不自动解除限制。

行情、佣金、滑点、仓位计算、策略其他参数及冻结行情输入保持不变，不为隔夜跳空虚构无法成交的止损价。运行保存 `config_snapshot.event_risk_context`；类型化的 `summary.event_risk` 包含规则/上下文哈希、覆盖状态/计数，以及被拦买入/退出信号次数（无法获知时为 `null`）。`GET /api/backtests/{run_id}/event-risk?limit=20&offset=0` 分页读取准确冻结修订及官方来源，沿用回测原有证据可见性规则，不查询当前登记；未启用风控时返回 404。冻结修订不携带登记当前的 `current_revision`。基线和风控版须使用相同窗口、股票池、数据及成本比较。参见[研究实验](research-experiments.zh-CN.md)与[回测复盘](backtest-performance.zh-CN.md)。

## API 契约

所有路径位于 `/api/event-risk`，使用本地浏览器身份。读取不会建表、抓网页、调用模型或访问券商。

| 路径 | 行为 |
| --- | --- |
| `GET /events` | 当前修订分页；`q` 搜索标题/代码，支持 `instrument_id`、`event_type` 和 `status` 筛选。 |
| `POST /events` | 创建单个待审事件。 |
| `POST /events/import` | 原子导入 `{ "events": [...] }`，最多 100 个待审事件。 |
| `GET /events/{event_id}` | 读取全部历史修订。 |
| `PUT /events/{event_id}` | 携带 `expected_revision` 增加正文修订。 |
| `POST /events/{event_id}/revisions/{revision}/review` | `decision` 为 `approve`、`reject` 或 `withdraw`，要求 `expected_status` 和 `reason`。 |
| `GET /coverage` | 用重复的 `instrument_ids`、`date_start`、`date_end` 读取覆盖情况。 |
| `GET /coverage/attestations` | 覆盖声明分页，可按证券/状态筛选。 |
| `POST /coverage/attestations` | 创建完整区间的待审覆盖证据。 |
| `POST /coverage/attestations/{attestation_id}/review` | 显式人工审核，校验原状态以防冲突。 |

列表默认每页 20 条，支持最高 100 的 `limit` 与 `offset`。缺少结构返回 `event_risk_schema_missing`（503）；执行覆盖不足返回 `event_coverage_incomplete`（409）。编辑、审核及幂等键冲突返回 409。准确的必填/可空字段见 [OpenAPI](../apps/openapi.yaml)。服务端通过 `src.event_risk.service.freeze_snapshot(db, instrument_ids, start, end)` 获取确定性的 schema-v1 快照，默认强制覆盖合格。

## 显式结构部署与恢复

项目没有 Alembic 流程。本次增量结构建立 `event_risk_events`、`event_risk_revisions`、`event_risk_coverage` 和 `event_risk_operations`，并为修订与覆盖声明建立正文不可变触发器。不改动已有行情、研究或 Paper 行记录，不在启动或打开页面时安装结构。

先在具有 `instruments` 基础表的隔离 PostgreSQL 验证。工具默认只读预检，校验准确数据库与 `public` schema，并报告表和行数：

```bash
DATABASE_URL=postgresql+psycopg://localhost:5432/quant_event_risk_test_20261123 \
  .venv/bin/python backend/utils/event_risk_schema.py \
  --expected-database quant_event_risk_test_20261123
```

对日常库，先核对准确目标及行数，备份结构与受影响数据/依赖，在隔离库验证恢复，并取得本次结构升级所需授权。之后才能显式应用：

```bash
.venv/bin/python backend/utils/event_risk_schema.py --expected-database hzy
.venv/bin/python backend/utils/event_risk_schema.py --expected-database hzy --apply
```

目标名称必须匹配配置的连接；指定名称不会切换数据库。`DATABASE_URL` 优先于 `.env`。应用过程使用事务、advisory lock、5 秒锁超时及前后行数检查，可重复执行。[event_risk.sql](../backend/utils/event_risk.sql) 与工具由同一 ORM 和触发器定义生成。失败时事务回滚；只有在获得相应数据变更授权后，才从已验证备份恢复。不要为重试随意删除已有表，也不要在部署过程中批准导入的记录。

聚焦验证：

```bash
PYTHONPATH=backend \
  EVENT_RISK_TEST_DATABASE_URL=postgresql+psycopg://localhost:5432/quant_event_risk_test_20261123 \
  .venv/bin/python -m unittest backend.tests.test_event_risk_registry -v
```

集成测试校验指定的本地隔离目标、重复应用及不可变 UPDATE/DELETE 行为；证据写入会回滚。不提供测试 URL 时，会明确跳过 PostgreSQL 用例。测试不调用模型、行情供应商或券商。
