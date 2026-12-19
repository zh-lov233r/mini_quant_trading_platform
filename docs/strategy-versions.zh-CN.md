# 策略版本

[English](strategy-versions.md)

策略族使用稳定的 `strategy_key`。每个版本都有独立 UUID、不可变的规范化参数、算法 revision 和可空的来源版本。创建策略族必须使用未占用名称；同名不再隐式创建新版本。

## 在策略库中查找家族

打开 `/strategies` 可以查看全部家族，每页默认 20 个。每行显示该家族的当前版本、版本总数、生命周期和算法可用性。输入家族 key、当前或历史名称，或按大类和研究来源筛选。结果会列出命中的版本；打开该版本可查看它自己的规则、证据和固定引用。同名的研究方案各有独立的家族 key。

版本详情中的来源取自研究记录。研究方案为运行实验创建的策略显示「研究方案草稿」，可追溯课题和方案。正式采纳的版本显示「研究已采纳」，可查看允许公开的验证依据。缺乏可核实关联时显示「无已核实研究来源」。同族版本可有不同来源。较早版本可能缺少来源版本或算法修订号，详情按原记录展示；历史大类不一致时可逐版核对。

## 创建与选择版本

「创建新版本」以选中的版本为来源，在同一家族保存下一版草稿。「复制为独立策略」预填参数，在新家族中从 v1 开始积累证据。复制历史规则时，新草稿使用当前安装的算法重新校验参数。

「设为当前」先预览跟随该家族的信号计划及其启用或暂停状态。确认后，策略库展示选中的版本；跟随型计划在下一次入队时解析并冻结它。已入队的扫描、固定版本计划、回测、已冻结的研究与 Paper 配置都按原先的 UUID 追溯。在「使用」详情中可分别核对固定引用和跟随计划。参见[信号中心](signal-center.zh-CN.md)。

派生版本可展开「与来源版本比较」，查看保存参数和算法 revision 的差异。证据面板关联采纳依据中的研究与验证记录。策略详情的近期手动回测列表在分页前排除与封存区间重叠的记录。

每个版本的生命周期状态单独修改。改名更新整个策略族的展示名称，不改变稳定 key。有研究、运行、扫描、allocation、交易记录或后续版本引用的版本不能删除，应改为归档。当前版本若有其他兄弟版本，删除前需要先选择另一个当前版本。

## 算法可用性

历史读取直接返回保存的规则，不按当前默认参数重新规范化。只有记录的算法 revision 与已安装 native 目录一致时才能执行。不从当前实现推断或回填未知历史算法 revision。不可用版本仍可阅读规则与证据，不维护旧运行环境。创建参数版本要求来源算法仍可用；算法本身的变化通过研究及显式算法采纳处理。

## API

- `GET /api/strategies/families` 支持名称或 key 查询 `q`、`strategy_type`、`status`、`origin`、`limit` 和 `offset`。来源可选 `all`、`research`、`adopted`、`unknown`。多个条件必须命中同一版本。列表总版本数包含命中家族的全部版本。
- `GET /api/strategies/{strategy_id}/usage` 按所选版本返回来源和各类固定引用的总数、不可见数，以及默认最多 20 条可见明细。跟随家族的信号计划会全部列出。
- `GET /api/strategies?current_only=true`：只返回当前版本；省略筛选时逐条返回版本。
- `GET /api/strategies/{strategy_id}/versions`：按新到旧返回同族历史。
- `POST /api/strategies/{strategy_id}/versions`：请求 `{ "params": {}, "description": "..." }`，要求 `Idempotency-Key`；返回新草稿 UUID，匹配的重试返回原结果。
- `POST /api/strategies/{strategy_id}/set-current`：明确选择默认版本。
- `PATCH /api/strategies/{strategy_id}/status`：请求 `{ "status": "draft|active|archived" }`。
- `PATCH /api/strategies/{strategy_id}`：修改整个策略族名称。

移除旧 `PATCH /config` 接口。策略响应增加 `parent_strategy_id`、`algorithm_revision`、`is_current` 和 `execution_unavailable_reason`（`null`、`algorithm_revision_unknown` 或 `algorithm_revision_unavailable`）。保存草稿或选择当前版本不授权 Paper 下单或组合启用。

## 结构部署与验证

家族列表与使用详情直接读取现有策略、研究和配置表。本次工作台更新部署后端和前端即可，已有版本结构的数据库无需迁移。

增量结构增加来源 UUID、可空算法 revision 和当前标志，每个策略族只允许一个当前版本。显式升级前先核对本地数据库和行数，备份后遵循[结构运维指南](research-operations.zh-CN.md)。保留已有 UUID 和参数快照，不虚构历史算法身份。仓库没有 Alembic 工作流，浏览页面不会自动更新结构。

家族与来源回归见 [家族服务测试](../backend/tests/test_strategy_families.py)。[隔离 PostgreSQL 验收](../backend/tests/test_strategy_family_postgres.py) 使用专用本机测试库、确定性行情和原生执行器，检查并发操作、固定引用、参数快照及下一交易日的开盘成交。浏览器回归覆盖家族筛选、切换预览和历史方案链接。

验收中英文真实报告链接时，让测试前端通过 API 连接同一隔离库。将 `QUANT_UI_TEST_URL` 设为该前端地址，`STRATEGY_FAMILY_TEST_EVIDENCE` 设为原生验收生成的 `family-acceptance-evidence.json` 路径。在仓库根目录使用已有 Playwright 运行时执行 `node --test frontend/tests/strategy-native-report.browser.cjs`。浏览器从对应版本详情发起只读请求，打开四份已保存的报告。

## 项目引用

策略可被多个项目按准确版本引用。项目用途、研究来源、采纳和 Paper 部署分别展示，解除手工关联保留资产与派生证据。使用详情链接到项目及部署；当前版本切换不升级现有 Paper 配置。参见[项目中心](project-center.zh-CN.md)。
