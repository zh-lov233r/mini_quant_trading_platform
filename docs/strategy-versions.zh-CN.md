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

普通执行要求保存的算法修订号与已安装目录匹配。旧版身份未知或不可执行时，历史页面仍按原样显示规则。选择同族升级，核对新算法与参数差异，校验后确认创建草稿。升级到支撑阻力 r13 时，预填参数仍会去掉 r12 已废弃的 `signal.min_line_span_sessions`。其他无法识别的参数须先核对。原 UUID、算法身份、证据及当前指向均保留。旧构建和冻结输入齐全时，可按[独立复现说明](backtest-performance.zh-CN.md)单独复跑原始回测。

支撑阻力 r13 修复未复权行情中的拆并股单位。开盘时换算已有支撑区、历史量价、在途指令与持仓退出依据，保留原信号记录。重放按每版支撑区的生效日更新。已复权行情不重复换算。旧几何缓存不能作为新修订的输入。升级不会自动激活策略。

### 趋势与动量突破 r2

重新编译并加载原生内核后，在策略详情的版本历史中选择「升级为同族草稿」。旧版等待人工升级，现有记录和已发布版本指向保持不变。也可向 `POST /api/strategies/{strategy_id}/upgrade` 提交 `{"message":"Review r2"}`，并使用下文的幂等键。

- `trend` 停用未参与交易判断的 `signal.atr_multiplier`。升级时省略 `params`，系统仅从拟建草稿中删除此字段。手工提交参数时须自行去掉该字段，校验会拒绝未知的信号参数。核对 `risk.stop_loss_atr`、`risk.take_profit_atr` 和 `risk.stop_loss_pct`。ATR 止损、止盈沿用当日 ATR14，交易规则不变。
- `momentum_breakout` 沿用原参数。T 日有效收盘价和持仓成本足以判断固定止损、止盈。若有有效收盘价，跌破 SMA20 或 20 日收益达到退出条件均可独立触发卖出，即使另一项或成交量特征缺失。买入仍需完整确认。缺失的指标与无法计算的原始分数显示为空。价格仍优先使用前复权，缺失时使用未复权价，回测于下一有效交易日开盘尝试成交。

为草稿重新回测并验证，按下文流程单独确认合入和发布。升级不会启动下单。

## 从研究到发布

1. 每个家族共用一套 v1、v2 等编号。新家族从未发布的 v1 开始，可先提交手动回测。既有当前指向保留。首次准入前 `main` 待建立。命名分支随提交推进，标签固定到准确版本。版本树可追踪两条合并来源。
2. 选择两个版本及各自的回测，核对窗口、股票池、基准、资金、费用和行情摘要。条件不同或缺失时，不能直接将收益差异归因于策略。封存窗口按访问规则隐藏。参见[研究实验](research-experiments.zh-CN.md)中的授权结题验证与动态留存。
3. 对已完成且有完整档案的手动回测，选择正式验证，确认以该运行的实际输入、构建、成本和窗口作为验证范围。系统独立计算并比较账本。仅复现不会授予准入资格。正式研究采纳须有可核实的验证作业、相同规则和构建。验证失败时保留草稿，缺失原材料时需为可执行草稿创建新回测。
4. 从共同父版本分叉后，先预览三方差异。单方改动自动合并。相同字段的不同值由人逐项决定，可按需请求 AI 根据三方字段给出建议及理由。服务端重新核对分支和共同来源，保存双亲草稿并要求单独验证。没有分叉时可在准入后直接推进 `main`。
5. 验证通过后人工确认合入。发布时另行核对受影响计划并填写原因。指向或跟随计划变动后需要刷新预览。可重新发布仍可执行、验证有效的已准入版本。要将旧规则恢复到主线，从祖先版本创建新的回退提交并重新验证。版本操作记录本地浏览器身份、时间和来源，不能启动下单。

## API

- `GET /api/strategies/families` 支持名称或 key 查询 `q`、`strategy_type`、`status`、`origin`、`limit` 和 `offset`。来源可选 `all`、`research`、`adopted`、`unknown`。多个条件必须命中同一版本。列表总版本数包含命中家族的全部版本。
- `GET /api/strategies/{strategy_id}/usage` 按所选版本返回来源和各类固定引用的总数、不可见数，以及默认最多 20 条可见明细。跟随家族的信号计划会全部列出。
- `GET /api/strategies?current_only=true`：只返回当前版本；省略筛选时逐条返回版本。
- `GET /api/strategies/{strategy_id}/versions`：按新到旧返回同族历史。
- `GET /api/strategies/{strategy_id}/history` 返回版本、事件、分支、标签、可见运行、有效验证、曾准入的版本和针对所选版本的发布凭据。下列操作均在此策略路径下使用 POST，要求本地浏览器会话和 CSRF 校验。除预览外，写操作须提供 `Idempotency-Key`，匹配重试复用结果。并发变更返回 409，参数错误返回 422。
- `refs` 接收 `{"kind":"branch","name":"risk"}` 或 `tag`。在分支头调用 `versions`，传入完整 `params`，可附 `branch`、`message` 和 `description`。`upgrade` 接收 `message` 和可选的已核对参数。
- 在主线头调用 `merge-preview`，例如 `{"branch":"risk","ai":false}`。`merge` 还需 `source_id`、`base_id`、`message` 和每个冲突路径的 `choices`，取值为 `ours` 或 `theirs`。`revert` 接收 `source_id` 和 `message`。
- `verify` 和 `replay` 接收 `run_id`。首次准入可调用 `admit` 并传入 `{"expected_main_id":null,"message":"首次准入"}`，此后传入预期主线 UUID。`set-current` 须传入最新 `preview_token` 和 `message`。
- `PATCH /api/strategies/{strategy_id}/status`：请求 `{ "status": "draft|active|archived" }`。
- `PATCH /api/strategies/{strategy_id}`：修改整个策略族名称。

移除旧 `PATCH /config` 接口。策略响应增加 `parent_strategy_id`、`algorithm_revision`、`is_current` 和 `execution_unavailable_reason`（`null`、`algorithm_revision_unknown` 或 `algorithm_revision_unavailable`）。保存草稿或选择当前版本不授权 Paper 下单或组合启用。

## 结构部署与验证

部署前在仓库根目录设置 `PYTHONPATH=backend`，分别运行 `python -m backend.utils.research_schema --sql` 和 `python -m backend.utils.research_dual_path_schema --sql` 审阅新增的 `strategy_version_events`、`research_retention` 及 `strategies.is_current` 的默认值变更。空标记填为假。按运维指南进行只读预检，核对目标、行数与可用空间，备份并在隔离库演练恢复数据库和对应档案。授权应用结构后同步部署后端、worker 与前端。

增量结构增加来源 UUID、可空算法 revision 和当前标志，每个策略族只允许一个当前版本。显式升级前先核对本地数据库和行数，备份后遵循[结构运维指南](research-operations.zh-CN.md)。保留已有 UUID 和参数快照，不虚构历史算法身份。仓库没有 Alembic 工作流，浏览页面不会自动更新结构。

家族与来源回归见 [家族服务测试](../backend/tests/test_strategy_families.py)。[隔离 PostgreSQL 验收](../backend/tests/test_strategy_family_postgres.py) 使用专用本机测试库、确定性行情和原生执行器，检查并发操作、固定引用、参数快照及下一交易日的开盘成交。浏览器回归覆盖家族筛选、切换预览和历史方案链接。

验收中英文真实报告链接时，让测试前端通过 API 连接同一隔离库。将 `QUANT_UI_TEST_URL` 设为该前端地址，`STRATEGY_FAMILY_TEST_EVIDENCE` 设为原生验收生成的 `family-acceptance-evidence.json` 路径。在仓库根目录使用已有 Playwright 运行时执行 `node --test frontend/tests/strategy-native-report.browser.cjs`。浏览器从对应版本详情发起只读请求，打开四份已保存的报告。

## 项目引用

策略可被多个项目按准确版本引用。项目用途、研究来源、采纳和 Paper 部署分别展示，解除手工关联保留资产与派生证据。使用详情链接到项目及部署；当前版本切换不升级现有 Paper 配置。参见[项目中心](project-center.zh-CN.md)。
