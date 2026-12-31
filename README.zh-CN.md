# Quant Trading System

[English](README.md) | [中文](README.zh-CN.md)

[策略版本](docs/strategy-versions.zh-CN.md)使用同族递增编号，支持分支、三方合并、标签和回退。草稿通过正式验证后可人工合入 `main`，另行确认发布才会切换跟随计划。升级前先按[结构运维指南](docs/research-operations.zh-CN.md)核对新增表、当前标志默认值和复现档案。

- [信号中心：美股／A 股每日全市场买入信号、快照图表、邮件与保留](docs/signal-center.zh-CN.md)

信号中心默认手动扫描，勾选“创建定时任务”后配置每日运行。扫描策略可按类型筛选，通知邮箱可选择已记录地址或输入新地址。

每日信号任务跟随所选策略家族明确指定的当前版本，并在入队时冻结参数。各市场收盘数据校验就绪后，将通过阈值的看涨信号聚合为一只股票一行，保留独立策略证据及冻结 K 线。新任务默认保留 20 个完整交易日，既有固定版本／股票池任务保留原设置。每日运行仍需完成数据维护、有效策略算法身份、worker 与 SMTP 配置；本功能不下单。

一个面向股票量化研究与交易执行的全栈项目，覆盖了策略定义、特征数据准备、回测、paper trading、组合分配，以及基于 Alpaca 的定时自动下单链路。

当前仓库由两部分组成：

- `backend`：FastAPI + SQLAlchemy + PostgreSQL，负责策略、回测、市场数据、paper account、组合分配和调度执行
- `frontend`：Next.js，提供策略管理、回测查看、篮子管理、组合配置和 paper trading 页面

正式目录仅包含已实现、测试、部署并在原生模块注册的策略大类。新算法在注册前留在开发/研究流程，不再以仅存储 JSON/DSL 的占位策略进入目录；已有大类仍保留高级 JSON 参数编辑。注册不代表策略有效或盈利，参数校验成功不代表行情完整或获准进行 Paper Trading。Draft/active/archived 生命周期与输入校验保持独立。

## 当前支持的核心功能

项目中心将研究、独立策略版本引用、Paper 部署和经验组织在同一工作台。新 Portfolio 始终保存为不运行的草稿；共享知识须人工审核后才供后续研究自动检索。参见[项目中心与部署](docs/project-center.zh-CN.md)及[共享知识库](docs/knowledge-library.zh-CN.md)。已有数据库须显式升级，页面读取不会改表。

- 策略管理
  - 创建、查看、更新、归档策略
  - 从 `/strategies/new` 引导中心开始：可用五步向导手工配置已有引擎策略，也可转入 Agent 的已有大类研究或新算法研究
  - 手工创建在落库前完成校验和标准化，并且始终保存为 `draft`；不会激活 portfolio、创建 allocation、启动调度或提交订单
  - 「复制为独立策略」会预填参数并锁定原策略类型，将新策略保存为独立家族的 v1 草稿。要在同一家族调整参数，可使用「创建新版本」。
  - 获取策略 catalog 和 normalized runtime payload；共享 C++ descriptor registry 是默认值、JSON Schema、所需特征、历史窗口、校验和算法 revision 的唯一来源
  - 当前策略类型包含 `trend`、`mean_reversion`、`momentum_breakout`、`island_reversal`、`double_bottom`、`head_shoulders_bottom`、`rounded_bottom`、`v_reversal`、`support_resistance`
  - 五类底部反转策略使用 20% / 50% / 100% 累计目标分批建仓；详见 [底部反转策略](docs/bottom-reversal-strategies.zh-CN.md)
  - 九个已注册策略全部只由共享 C++ 内核执行
  - `momentum_breakout` 只使用现有优先前复权的日线收盘价、SMA20、20 日收益和成交量特征；T 日收盘信号在下一有效交易日（T+1）开盘成交

- 市场数据与特征工程
  - 维护 instruments、EOD bars、adjusted prices、daily features
  - 支持通过 Massive 补历史行情、补缺失行情、回刷特征
  - 支持通过 Tushare 将沪深北 A 股日线、复权因子、大盘指数和回测特征幂等导入 PostgreSQL；详见 [Tushare A 股数据](docs/tushare-a-share-data.zh-CN.md)
  - 每日 catch-up 在排他维护窗口中运行：先排空回测/研究，在写入前失效派生缓存，失败后继续阻塞

- 回测
  - 基于策略参数和 `daily_features` 生成信号
  - 在 PostgreSQL 中排队手动与研究回测，并由独立 worker 执行
  - 支持 `summary`、`trades`、`full` 三种持久化级别；手动回测默认 `full`
  - 使用 `make benchmark-backtests BENCHMARK_ARGS="plan"` 只读规划 correctness/screening 漏斗；写入基准必须显式增加 `--apply` 并满足性能指南的安全门禁
  - 手动、研究和验证回测统一解析稳定 instrument identity，并通过队列深度为 1 的生产者—消费者流水线处理“日历年 × 完整股票池”的 v6 PreparedDataset 块；热命中直接打开，损坏缓存会原子重建
  - 通过增量接口加载摘要、下采样权益、signals 和 transactions
  - 所有策略运行统一经过有状态的进程内 C++20 `BacktestSession`；typed 普通明细、共享支撑/压力生命周期事件、运行决策事件、链接和最终摘要在同一数据库事务中发布
  - 按 T 日冻结的信号强度对同策略 BUY 排名，再于下一有效交易日（T+1）开盘尝试成交；详见[信号强度](docs/signal-strength.zh-CN.md)

- Paper trading
  - 支持多个 Alpaca paper account
  - 支持一个 account 下挂多个 strategy portfolio
  - 支持 strategy allocation、capital base、是否允许碎股、是否参与 auto-run
  - 支持单策略和多策略 paper trading
  - 将 Paper 历史转换为内存 PreparedDataset v6，并调用原生 `evaluate_day(dataset_day, strategy, portfolio_state)`，与回测共享规则和 canonical metadata；券商查询、幂等订单、策略资金隔离和下一有效交易日开盘实时报价校验继续留在 Python
  - 支持向 Alpaca 提交真实 paper order

- 每日 scheduler
  - backend 启动时自动拉起 paper trading scheduler
  - scheduler 只会在 `daily_features` 对目标 trade date 完整落库后才执行
  - scheduler 只会跑 `auto_run_enabled=true` 的 active portfolio allocation
  - 可以配置为 dry run，也可以配置为直接提交 Alpaca paper orders

- Agent 辅助策略研究
  - 支持已注册的 `support_resistance` 研究：冻结支撑区反弹入场，保留通道与风险筛选；平仓后可在同一区域再次满足条件入场
  - 股票阶段身份与四状态分类独立，收盘破坏或区域冲突结束整个旧阶段。
  - [检测器修订版 16](docs/support-resistance-strategy.zh-CN.md) 使用成员拐点 ATR14 的时间加权中位数确定新区域的基础半宽。反弹确认与交易风控仍使用信号日 ATR14。

研究现使用 Quant 持有的 Topic、批准后不可变的 Plan、独立 research worker 和 STDIO MCP 平台／外部 Codex 分析。信号中心保持独立。参见[研究](docs/research-experiments.zh-CN.md)、[MCP](docs/quant-mcp.zh-CN.md)和[上线步骤](docs/research-operations.zh-CN.md)。

全量精确搜索可选择自动、仅 CPU 或 CPU 与 GPU 逐笔核对。自动模式当前使用 CPU。核对模式按负载调整账户批量。GPU 在显存中保留当前分块的行情和指标，批量生成美股和 A 股九类策略信号。历史形态和支撑阻力区间由 CPU 维护。GPU 跨日保留资金和持仓，按块回放订单。系统逐行核对信号、逐笔核对成交、逐日核对净值与回撤，再比较完整账本。正式结果由 CPU 发布。需要重建本机原生模块。详见[精确回测与设备核验](docs/backtest-performance.zh-CN.md)。

批量研究支持全量精确搜索与 GPU 预筛。复排倍数默认 8，预筛同时考虑训练收益、滚动表现、回撤和信号组覆盖。满足条件时，均值回归小网格结合事件频次、20 日超额收益和滚动表现探索反转，其他八类策略按训练收益、质量分及分窗口差异补选。均值回归小网格为高频、低频信号组增加复排机会。九类策略可用训练期内互不重叠的前后窗口修正排序。美股训练期从 2024 年或之后开始时，按策略和训练期末市场状态分别估计前列与唯一冠军概率。跨年震荡时，均值回归优先分散参数取值。基准测试单列样本外唯一第一名的入池与保留情况。历史权重和相邻参数稳定性仅供诊断，基准测试另列模拟名单的表现。正式排名只使用批准后的回测。详见[预筛规则与 CPU、内存、GPU 压测](docs/research-experiments.zh-CN.md)。

## 技术栈

- Backend
  - FastAPI
  - SQLAlchemy 2.x
  - PostgreSQL
  - C++20 / pybind11 / NumPy buffer protocol
  - Requests / Psycopg 3

- Frontend
  - Next.js 15
  - React 18
  - TypeScript
  - Axios

- Broker / Data
  - Alpaca paper trading API
  - Massive market data
  - Tushare A 股日线、复权因子、上证指数与深证成指

## 项目结构

```text
.
├── backend/
│   ├── src/
│   │   ├── api/          # FastAPI routers
│   │   ├── core/         # DB / config / app-level wiring
│   │   ├── models/       # ORM tables
│   │   └── services/     # 策略引擎、回测、paper trading、scheduler 等核心逻辑
│   ├── tests/            # 当前仓库里的后端单元测试
│   ├── utils/            # 建表、回填、特征刷新、数据修复脚本
│   ├── requirements.txt
│   └── Dockerfile
├── frontend/
│   ├── src/components/   # 公共 UI 组件
│   ├── src/pages/        # Next.js 页面
│   ├── package.json
│   └── Dockerfile
├── apps/openapi.yaml     # 项目 API 规格草案/对照文档
├── docs/                 # 架构、研究与联调指南
├── data/                 # 本地数据文件
├── logs/                 # 回填和定时任务日志
├── docker-compose.yml
├── Makefile
├── README.md
└── README.zh-CN.md
```

## 前端页面

业务页面支持顶部多标签工作台：导航与详情自动打开或复用标签，切换保留输入、筛选和滚动位置，刷新恢复标签清单并按需加载。未保存内容关闭前确认；隐藏标签暂停轮询，关闭标签不取消后端任务。主区收紧边距，表格与图表利用可用宽度，研究对话利用剩余高度。具体行为及跨刷新草稿限制见[前端设计规范](docs/frontend-design.zh-CN.md#多标签工作台与空间利用)。

研究侧栏中的项目可分别展开，浏览项目树时当前对话保持打开。下方「最近对话」按这台设备上当前浏览器的打开顺序跨项目排列。右上角可显示或隐藏详情。「添加上下文」支持移除资料，并按策略类别、添加状态、版本和创建日期组合筛选。移除资料不影响历史消息与已批准任务。

顶部「新建对话」默认独立，项目内的「在此项目中新建对话」直接归入该项目。「全部对话」可按项目、独立对话和状态筛选，搜索项目名、标题、研究问题和可见聊天正文。归档记录默认隐藏。「定位当前」可回到正在查看的条目。讨论转为正式课题时保留原入口和历史。概览、证据、活动和结论按需分页读取，加载失败可重试。

独立的[设计样板页](http://localhost:3000/design-preview)展示密集研究终端、可交互控件及加载／空数据／错误状态，支持中英文。页面使用固定示例数据：搜索、排序、选择和新增示例课题仅保存在页面内存，刷新恢复。样板不调用业务 API、不启动研究或订单，也不挂载全局行情浮窗；样板与业务页面复用公共变量和控件，详见[前端设计规范](docs/frontend-design.zh-CN.md)。

平台默认打开工作首页 `/`。在 `/research` 开始讨论。首条消息保存任务草案并调用 AI，问题明确后自动建题并拟定方案。查看页面不调用模型，实验和研发仍须审批，首发不会提交订单。策略库分开呈现生命周期和可追溯证据，运行总览保留在 `/dashboard`。详情参见[研究工作台](docs/research-experiments.zh-CN.md)。

当前前端页面主要包括：

- `/` 工作首页集中显示最近研究、按实验汇总的近期回测、待处理事项和运行中任务。研究及验证回测打开课题分屏，手动回测打开回测工作台。 首页每个课题显示最近活动时间、状态图标和文字。活动任务列表有任务时每 5 秒刷新，空闲时每 30 秒刷新，返回首页时立即刷新。在任务中心 `/backtest-tasks` 横向滚动时操作列固定可见。可删除的任务从「更多操作」进入并确认删除。
- `/dashboard`
- `/strategies` 展示[策略家族与版本](docs/strategy-versions.zh-CN.md)，支持按历史名称、大类和研究来源筛选。每行显示当前版本和版本数；打开版本详情可核对回测证据、固定引用，以及切换当前版会影响的信号计划。
- `/strategies/new`
- `/strategies/[strategyId]`
- `/backtests`
- `/backtest-tasks`
- `/backtests/[runId]`
- `/stock-baskets`
- `/strategy-allocations`
- `/paper-trading`
- `/paper-trading/portfolios/[portfolioId]`
- `/research`
- `/research/[topicId]`
- `/research/experiments/[experimentId]`

全站业务页采用[密集专业终端设计规范](docs/frontend-design.zh-CN.md)。一级导航可排序、固定、隐藏和恢复入口，收起后保留所有可见图标。研究和回测各有独立的二级目录，可收起或拖动调宽。手动回测列表与删除操作在「管理手动回测」中。内容区变窄时，策略和模拟交易面板改为单列。窗口较矮时，向下滚动即可查看研究消息并使用输入区。不再保留固定右侧上下文栏。页面相关的配置、创建、身份和风险详情通过带明确标签、支持键盘操作的弹窗按需打开；低于 768px 时弹窗切换为全屏。重要进度、校验结果、券商警告仍直接显示在主区。全平台的短枚举与分页选择统一使用深色、青色强调的 Radix 自定义选项面板，不再调用操作系统菜单，并共享键盘、hover、focus、错误、禁用和移动端状态；回测与 Paper Trading 中的策略、股票组合和 Portfolio 实体选择器继续支持搜索和完整键盘导航，同时保留原有请求值。总览不再显示重复的“风险与待办”和“今日待办”卡片；回测工作台可从页面右上角发起新回测，策略库和策略详情中的“用它回测”入口则会直接打开同一回测窗口并预选当前已注册策略。结果列表支持按策略名或股票组合搜索，并按策略大类和运行状态筛选，默认每页显示 10 条、支持切换页容量，上一页/下一页固定居中，结果表格行使用大类标签及小色点。终态手动回测可在二次确认后逐条删除；确认后弹窗立即关闭，删除在后台继续，仅在成功或失败后于视口中间偏上显示固定通知，随后自动淡出。排队中和运行中的回测保持保护，研究与验证回测只能在所属实验中管理。创建策略保留大类标签，选中使用青色。回测详情独立加载与市场匹配的对比曲线：A 股回测使用上证指数与深证成指，其他回测使用 SPY 与 QQQ；该接口不扩大紧凑 summary/equity payload。详情页同时取消原始摘要指标列表，最新持仓只保留数量、成本价、收盘价和市值。密集表格支持排序、筛选、列显示、列宽调整以及明确的客户端/服务端分页；较小结果集保留语义化表格，达到 200 行后才启用可视区域虚拟化。窄屏下详情页双栏会切换为单栏，紧凑指标卡也会在卡片宽度不足时上下排列，以完整保留标签、金额和技术字段。开发服务与 production build 使用不同的 Next.js 输出目录，验证构建不会破坏正在运行的开发服务。

持仓生命周期按纽约交易日显示事件；未平仓行明确区分期末估值与真实卖出成交。SR 审计数据按可见 K 线窗口加载，不依赖首批信号分页；相同已完成请求复用，加载期间 K 线仍可交互。生命周期图不再绘制行情阶段背景或入场通道。

回测详情按“回测概览 → 权益曲线 → 回测复盘工作台”分为三个并列区块，每个区块只保留一层外框。四项核心指标合并为一排，回测信息、曲线统计、生命周期详情和期末持仓通过留白与分隔线组织，不再嵌套小卡片。“最新快照”仍默认收起；权益曲线加载、出错或数据不足时，概览仍可阅读。手机上指标自动换行，宽表格在自身区域滚动。

回测详情把个股盈亏、信号强度排名、生命周期、交易明细和最新持仓收纳进同一个复盘工作台，通过标签页切换，并默认首先显示“生命周期”。生命周期标签页直接显示整合后的指标、筛选和数量工具栏，去掉重复标题和说明。窗口内容区独立滚动，并保留各模块原有的筛选、排序、分页和展开交互；只有点击生命周期摘要行（或聚焦该行后按 Enter / 空格）才会展开或收起；详情文字、图表、空白区及拖拽都不会触发折叠。调整买入前或已平仓交易卖出后的显示天数时，生命周期蜡烛图保持可见，复盘工作台保留滚动位置。所选范围的 K 线就绪后，时间轴自动容纳这段行情的全部交易日，价格轴按其最高价和最低价自动调整。保持同一显示范围时，图表更新会保留手动缩放。生命周期图把所有颜色的事件圆点和买卖箭头放在价格区上下留白，并用虚线连接对应 K 线，避免遮挡蜡烛和成交量；相邻标记文字会自动换边或错层，避免相互覆盖。

SR 生命周期默认只显示本笔交易明确关联的区域：入场冻结区域、通道边界及匹配卖出证据（仅下跌趋势退出纳入该退出状态边界）。勾选“显示全部区域”查看当前窗口其他区域，缺少关联时不按价格猜测。浅色虚线明确表示从最早成员 Pivot 到确认日的“事后拟合”；实线为不可修改的有效几何，在阶段结束时截止。区域裁剪到所选窗口，不跨阶段拼接。悬停突出单一区域及其固定 Pivot/真实触碰，点击固定，Escape 或空白清除；区域选择器支持键盘、触屏及边缘多候选切换。窗口外 Pivot 只列日期。悬停不请求数据、不重建图表、不重置缩放。时序、同区重复交易、缓存 revision 与精确 ID 备份恢复规则见 [SR 策略与安全清理](docs/support-resistance-strategy.zh-CN.md)。

回测删除统一使用平台内的无障碍工作区弹窗，明确说明保留的数据，并分开提供取消与危险确认操作，不再调用浏览器原生确认框。

工作台控件与浮层使用 120ms 反馈，取消卡片抬升和连续入场，保留加载反馈。减少动态效果模式关闭动画和平滑滚动。弹窗恢复焦点及页面滚动，操作提示保留原有时长。所有业务工作区（含研究及所属 Portal 弹层）共享根级深色调色板与语义状态色。图表和图例统一使用青绿色策略权益、蓝色／橙色基准、绿色／粉色买卖成交及蓝色／琥珀色买卖信号，策略大类颜色身份保持不变。权益曲线与 K 线图默认滚动页面，点击、轻触或聚焦后按 Enter／空格启用图表缩放；Esc、点击或聚焦图表外部，或浏览器窗口失焦时恢复页面滚动并保留视口。本次呈现迁移不改变请求、金融计算或交易权限。

股票库支持编辑已保存组合的名称、说明、股票代码和状态（`PUT /api/stock-baskets/{basket_id}`），保留组合 ID；历史回测快照不变。可编辑的组合行提供编辑操作。创建与编辑均使用短 ticker / 公司名搜索、单个代码添加、市场 / 行业 / 市值筛选和每页 20 只的已选列表，不再存在完整 ticker 长文本框。全部匹配需确认后追加并去重；关闭而不保存会丢弃草稿，说明输入不会重渲染已记忆化的选择器。系统维护的两个默认股票池不可编辑，请另建独立组合。数据单位、手动更新和授权建表见[股票池筛选](docs/stock-basket-screening.zh-CN.md)。创建和克隆策略只配置交易逻辑，不再选择股票范围；定义与确认步骤不再显示重复的“股票范围”和“初始状态”卡片，提交仍固定保存为 Draft。每次新建手工回测必须选择已保存股票池，并把当次成员固化到运行快照。“发起回测”窗口会对齐同一行卡片内的控件；选择股票组合时，可编辑的基准标的会随之更新为 A 股的 `000001.SH` 或美股的 `SPY`。回测工作台支持 A 股 / 美股的结果筛选和组合选择筛选；结果市场来自运行快照，与当前组合名称无关。任务中心的“总耗时”使用开始执行到完成持久化的时间，不包含排队；缺失时间戳显示“—”或“-”，不估算。行情入口位于左侧栏底部，收起导航时显示图标，手机上位于左下角；行情窗默认从工作区左侧打开。

百分比参数以百分数展示和输入（输入 10 表示 10%，0.5 表示 0.5%），保存时仍为比例小数；数字和百分比字段编辑时可以暂时留空，清空后不会立刻被替换为 0，而是在校验时提示。收益指标保留必要的小数精度，ATR、成交量倍数、bps 和原始 JSON 不换算。总览的策略证据与回测活动、研究创建的大类选项复用策略库颜色。SR Pivot 标记仅在悬停或固定区域时显示，表示事后拟合依据，不表示极值当日已知的交易信号。

展示改动不改变执行时序或券商状态。股票筛选另需明确授权创建 `instrument_market_caps` 表，其余展示改动无需更新 schema。仓库没有 Alembic 工作流，也不执行数据库重置。

## 后端 API 模块

当前主要路由模块包括：

- `/api/strategies`
- `/api/backtests`
- `/api/backtests/tasks`
- `/api/research/worker-status`
- `/api/market-data`
- `/api/stock-baskets`
- `/api/stock-baskets/{basket_id}/history`
- `/api/strategy-allocations`
- `/api/paper-accounts`
- `/api/strategy-portfolios`
- `/api/paper-trading`
- `/api/research`

系统池在行情验收后同步。自建池仅自动替换已核实的同股类更名，保留记录和冻结快照。未决合并会阻止相关回测。部署前先增量建表，编辑须提交 `expected_updated_at`。详见[股票池发布、停牌和恢复](docs/stock-basket-screening.zh-CN.md)。 Windows 上的预备数据集缓存使用只读数组，避免文件映射阻止替换。仓库环境按 `backend/requirements.txt` 安装 portalocker 及 Windows 版 psutil。


Web 进程不执行 CPU 回测。完整平台命令会监管轻量 manager；manager 意外退出后 2 秒自动重启，并且只在存在 durable queued 任务时启动基于 `spawn` 的多进程 worker。`BACKTEST_WORKER_CONCURRENCY` 可设为 `1` 至 `4`，默认 `2`。设为 `3` 或 `4` 时，worker 在领取新任务前检查可用内存。设为 `1` 或 `2` 时，容量保持固定。`BACKTEST_INTRA_RUN_THREADS` 可设为 `1` 至 `16`，默认 `4`，并受可用 CPU 限制。该设置是每场线程上限。实际输入清单不超过 512 个标的时，趋势、均值回归、动量突破和 V 形反转单场使用一个线程。交易日之间保持串行。同日标的行数达到阈值时，由可复用的原生线程池并行评估。两个配置修改后都需重启 backend 与 manager。`GET /api/backtests/worker-status` 返回自动执行健康状态、进程容量、当前可用槽位 `available_slots` 以及每场配置和有效线程数。任务中心显示“进程数 × 每个 run 线程数”；列表页和任务中心显示结构化阶段、百分比和收尾条目进度；回测详情不再显示顶部执行进度面板，回测概览中的“最新快照”默认收起，可点击标题或用键盘展开。`/backtest-tasks` 工作台在不替换两层队列的前提下统一展示手动回测、研究 trial 和 verification job；并列的研究/回测健康卡可区分“尚未进入 durable queue”与“入队后暂停”。失败的普通回测和验证回测可在这里创建新的排队重试，同时保留原失败记录。普通回测的终态任务也可逐条删除；研究和验证证据仍归实验所有，只能从实验页删除。已批准的 SR 研究回测可在 Windows 和 Linux 上复用冻结的区域与行情阶段时间线。原生二进制变更后，旧缓存键自动失效。详见[回测性能与 worker 运维](docs/backtest-performance.zh-CN.md)。

应用健康检查：

- `/`
- `/healthz`
- `/readyz`（完整平台 readiness；要求存在健康的 backtest manager leader）

项目还维护了一份 API 规格文件：[apps/openapi.yaml](apps/openapi.yaml)

## 本地开发

### 前置依赖

建议准备：

- Python 3.12 左右的环境
- Node.js 18+
- PostgreSQL 16

### 1. 准备 Python 虚拟环境

`Makefile` 默认使用仓库根目录下的 `.venv/bin/python`，所以本地开发建议按这个结构准备：

```bash
python -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
.venv/bin/pip install -e backend/native
```

升级时先按 `backend/requirements.txt` 更新依赖并重新构建原生内核，再重启 backend 和 manager。依赖包括用于检查 worker 容量的 `psutil`，Windows 还会安装用于 SR 缓存锁的 `pywin32`。最后一条命令构建本地 C++20/pybind11 策略内核 wheel。Docker 在独立的构建阶段生成同一 wheel，运行镜像不包含编译工具链。

### 2. 安装前端依赖

```bash
cd frontend
npm install
```

### 3. 配置环境变量

项目会自动读取根目录 `.env`。

本地最常见的变量包括：

```env
DATABASE_URL=postgresql+psycopg://user:password@localhost:5432/dbname
SQLALCHEMY_DATABASE_URL=postgresql+psycopg://user:password@localhost:5432/dbname
FRONTEND_ORIGIN=http://localhost:3000

MASSIVE_API_KEY=
TUSHARE_TOKEN=

ALPACA_API_KEY=
ALPACA_SECRET_KEY=
ALPACA_BASE_URL=https://paper-api.alpaca.markets
```

说明：

- `DATABASE_URL` / `SQLALCHEMY_DATABASE_URL` 供 backend 使用
- `TUSHARE_TOKEN` 只由 A 股导入命令读取，不得提交到 Git
- Alpaca 相关功能可用 `ALPACA_API_KEY` / `ALPACA_SECRET_KEY`
- paper account 也支持把凭证映射到自定义环境变量名，例如 `ALPACA_API_KEY_MAIN`

### 4. 初始化数据库

首次启动前可以手动跑一次：

```bash
.venv/bin/python backend/utils/create_db.py
```

这个脚本会顺序执行 `backend/utils/` 下的 `create_*.sql` 文件，创建项目需要的表结构。

### 5. 启动开发环境

`make dev` 会启动 backend、frontend、research 与 Codex worker、Signal Center worker 和按需 backtest manager。Codex 轻量调度循环常驻，有登录、账号刷新、对话或已批准的分析任务时自动启动执行进程，空闲 60 秒后关闭执行进程；调度循环退出后在 2 秒后重启；使用部分启动方式时可单独运行 `make codex-worker`。worker 启动与空闲退出在后台完成，课题聊天区保留账号和对话操作，不展示 worker 状态。该完整平台入口会强制关闭 paper 调度与订单提交：

```bash
make dev
```

启动完整本地平台：

```bash
make dev
```

只启动 backend（部分启动方式，不自动消费队列；需要时仍须显式设置 paper 安全变量）：

```bash
make dev-backend
```

只启动 frontend：

```bash
make dev-frontend
```

默认地址：

- frontend: `http://localhost:3000`
- backend: `http://localhost:8000`

## Docker

这个仓库可以直接用 Docker Compose 启动完整本地环境：

- `frontend`: Next.js，默认 `http://localhost:3000`
- `backend`: FastAPI，默认 `http://localhost:8000`
- `backtest-worker-manager`: 轻量队列 manager；仅在有 eligible 任务时存在 worker 子进程
- `db`: PostgreSQL 16，默认 `localhost:5432`

### 1. 准备 Docker 环境变量

```bash
cp .env.docker.example .env.docker
```

推荐把 Docker 配置和本地开发 `.env` 分开维护。

至少确认这些变量存在或接受默认值：

```env
POSTGRES_DB=quant
POSTGRES_USER=quant
POSTGRES_PASSWORD=quantpass
POSTGRES_PORT=5432
FRONTEND_ORIGIN=http://localhost:3000
NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
```

如果要用 Massive 或 Alpaca，再补充：

```env
MASSIVE_API_KEY=
ALPACA_API_KEY=
ALPACA_SECRET_KEY=
ALPACA_BASE_URL=https://paper-api.alpaca.markets
```

### 2. 启动

```bash
make docker-up
```

或者：

```bash
docker compose --env-file .env.docker up --build -d
```

### 3. 查看日志

```bash
make docker-logs
```

### 4. 停止

```bash
make docker-down
```

### 5. Docker 运行说明

- backend 容器启动时会先执行 `python utils/create_db.py`
- frontend 会等待健康的 manager leader；空队列时 manager 健康且无需 worker 子进程
- backend 与 manager 都强制关闭 paper 调度和订单提交
- `./data` 会挂载到容器 `/app/data`
- `./logs` 会挂载到容器 `/app/logs`
- 修改 `NEXT_PUBLIC_API_BASE_URL` 后需要重新 build frontend 镜像

## 常用命令

```bash
make help
make dev
make dev-agent-all
make dev-agent-safe
make dev-backend
make dev-frontend
make backtest-worker-manager
make backfill-daily
make import-a-share A_SHARE_ARGS="plan --start-date 2024-01-01 --end-date 2024-12-31"
make check-data
make docker-build
make docker-up
make docker-down
make docker-logs
```

## 数据准备与回填

`backend/utils/` 里放着项目的数据脚本。常用的有：

- `create_db.py`
  - 初始化数据库表结构

- `run_daily_market_backfill.py`
  - 每日市场数据 catch-up 总入口
  - 顺序执行证券主数据 → SIC/代码事件 → EOD 缺口 → VWAP → 公司行动 → 复权价格 → short interest → `daily_features` → 只读完整性门禁

- `backfill_missing_eod_from_massive.py`
  - 用 Massive 补缺失的日线行情

- `backfill_vwap_from_massive.py`
  - 使用 point-in-time 代码映射，仅填充为空的未复权 `eod_bars.vwap`，绝不覆盖 OHLCV

- `backfill_sic_from_massive.py`
  - 保存当前（或退市日最终）SIC 快照及命名空间隔离的 Massive ticker-overview 原始响应

- `backfill_short_interest_from_massive.py`
  - 保存 Massive/FINRA 双周结算事实，不向日频特征 forward-fill

- `backfill_ticker_events_from_massive.py`
  - 保存 experimental 代码变更事件，只应用完整验证且无冲突的代码区间

- `backfill_adjusted_prices.py`
  - 刷新复权 OHLC

- `backfill_daily_features.py`
  - 基于 `eod_bars` 计算并回写 `daily_features`

- `import_tushare_a_share.py`
  - 导入沪深北 A 股证券主数据、未复权日线、前/后复权 OHLC、大盘指数和 `daily_features`
  - A 股导入后须通过维护验收，才会同步 `All A Shares (Tushare)`
  - A 股结果使用上证指数和深证成指对比，不再显示 SPY 与 QQQ

- `check_market_data_quality.py`
  - 只读检查价格/特征缺口、非法 VWAP/short interest、代码事件一致性、重复证券身份、代码历史重叠、数据陈旧和最新交易日是否完整

首次运行增强数据同步前，应先应用 `backend/utils/create_stock_enrichment.sql`。该 SQL 为增量且可幂等执行，但仓库没有 Alembic 迁移流程；应用前需要备份并核对目标数据库。它会新增 SIC 快照字段、`stock_short_interest`、`security_ticker_events` 和按证券记录的供应商同步状态。

Massive VWAP 以未复权口径保存（`adjusted=false`）。当前套餐历史边界从 2016-08-29 开始，更早的空 VWAP 属于预期 warning。SIC 是快照而非 point-in-time 行业历史。Short interest 以结算日为键；由于接口没有可靠发布日期，不能视为每个日线交易日当时已知。Ticker Events 仍是 experimental：原始事件始终可审计；不完整事件链、FIGI/交易所不一致、ticker 复用和区间冲突保持 `unresolved`，绝不猜测修复。

Tushare A 股导入必须先运行 `plan`，再显式运行 `apply`；apply 与每日 Massive 流水线复用同一个排他维护窗口，且不启动 backend、paper scheduler 或任何券商操作。完整命令、字段口径、恢复方式和回测限制见 [Tushare A 股数据](docs/tushare-a-share-data.zh-CN.md)。

通过 Makefile 触发每日回填：

```bash
make backfill-daily
```

如果需要传额外参数：

```bash
make backfill-daily BACKFILL_ARGS="--start-date 2026-04-01 --end-date 2026-04-10"
```

在不写数据库的情况下预览日期范围和供应商覆盖情况：

```bash
make backfill-daily BACKFILL_ARGS="--dry-run"
```

全量刷新 SIC 和 ticker events，或按数据集跳过：

```bash
make backfill-daily BACKFILL_ARGS="--full-reference-refresh --dry-run"
make backfill-daily BACKFILL_ARGS="--skip-sic --skip-ticker-events --skip-vwap --skip-short-interest"
```

dry-run 会读取所选增强数据集的供应商覆盖，但不会写事实表或修改身份区间；证券主数据同步会被跳过，因为其独立脚本尚无 dry-run 模式。所有写入均可幂等重跑。失败后的恢复方式是修复错误并重跑同一日期范围，不删除或重建历史；ticker-event 修复前后的区间快照保存在 `security_ticker_events` 中。

如果请求范围仅包含周末，EOD 补数步骤会成功跳过，不请求或写入行情。每日维护流水线仍继续其余步骤和最终质量门禁；空的周末范围本身不会导致维护失败。

美股默认 catch-up 即使已经存在较新数据，也始终重查最近至少 14 个自然日，同时刷新已有行情和补齐缺行。显式日期范围仍严格限定供应商请求范围，覆盖进度仅统计美股。更早的缺口和窗口外的供应商修订需要指定历史范围。

复权修复检查美股完整历史，仅写入不一致的行；分红或拆并股改变价格基准时，也会更新补数范围之前的历史行。Tushare 所属价格不参与该修复。特征步骤使用 `--market US --repair-stale`，对缺少特征或 `daily_features.asof < eod_bars.asof` 的标的重算完整历史，支持修复中断后的重跑。这可能更新供应商请求范围之外的派生数据。先用 `.venv/bin/python backend/utils/backfill_adjusted_prices.py --dry-run` 预览复权影响；应用修复前备份 `eod_bars`、`daily_features`、证券资料/公司行动表及维护/就绪状态。修复沿用现有 schema，无需迁移，不重置历史或修改券商状态。

美股后复权以首条已存、已经除权除息的原始报价为锚（`bwd_factor=1`）；首日行动没有前一段已存收益区间。补入更早历史后，锚会改变，须完整重建。该归一化不改变前复权价格及现有基于 FA 的策略时序。区间内部无效的分红因子仍阻断维护。来源审核、核定的上市股类范围及不支持的旧权益继续在[公司行动指南](docs/corporate-action-resolution.zh-CN.md)中明确说明。

质量 JSON 分别报告 `markets.US` 和 `markets.CN`，按市场计算每日行数、基准和可信交易日历的新鲜度。`--market US` 或 `--market CN` 限定这些检查的市场，结构完整性仍全局检查。美股 VWAP 权限、SIC 和空头持仓告警不用于 CN 检查。缺少日历覆盖会明确提示，不从另一个市场推断。

完整流水线成功后，就绪发布会重新验证已发布日期和市场最新数据日，包括周末运行。发布要求价格和特征行齐全、特征未过期，且覆盖至少 99% 的预期普通股/基准标的人群（前 30 个自然日出现过行情的标的加近期上市标的，排除尚未上市或已退市的标的）。剩余缺行情数量记录为 `missing_unclassified`，不会把缺行直接认定为停牌。该阈值是市场就绪门禁，不保证每个股票池成员都有行情；逐次扫描仍检查成员覆盖。失败或部分执行的流水线不会重新发布就绪状态。

Massive 证券资料、EOD 和增强数据请求对 DNS/网络超时、HTTP 响应体不完整、HTTP 429 和临时 5xx 最多尝试五次，间隔为 1/2/4/8 秒。不完整响应会被丢弃，并从头重试 GET；重试耗尽只报告异常类型，不输出响应字节。认证错误立即失败。维护错误保留市场、请求日期范围、失败步骤和脱敏后的子进程异常，隐藏凭证及 URL 中的 API key。修复原因后通过维护入口重跑，不手工强制设置 `ready`。

单独运行完整性门禁。关键错误始终返回非零状态；warning 默认只记录，传入 `--strict` 后才会导致失败：

```bash
make check-data
make check-data CHECK_DATA_ARGS="--strict --json"
```

`--skip-quality-check` 仅允许与 `--dry-run` 一起使用，写入运行始终执行最终门禁。可用 `--strict-quality-check` 让流水线中的 warning 也阻断任务。正常安装任务保持默认的“仅关键失败阻断”策略。

已安装的 macOS LaunchAgent 每天按本地时间 20:15 运行，并将日志写入 `logs/daily-market-backfill.log` 和 `logs/daily-market-backfill.err.log`。可用 `launchctl print "gui/$(id -u)/com.quant.daily-market-backfill"` 检查状态；补数脚本不会修改其日程或安装路径。写入运行先进入单例 `draining` 状态，拒绝新回测/研究并等待现有工作，取得数据库排他 advisory lock、失效派生缓存后才写源表。每个子进程收到同一维护所有者令牌，两项 Paper scheduler 配置始终显式关闭。流水线或质量门禁失败会把状态留在 `failed`，持续阻止策略工作，直到后续重跑成功。

### 经审核的证券身份修复

`backend/utils/repair_market_identity.py` 修复明确审核的符号历史链，并重放本地冻结的**未复权**报价，不下载数据。默认在只读事务中预检：

```bash
PYTHONPATH=backend:. .venv/bin/python backend/utils/repair_market_identity.py --manifest /path/to/reviewed-identity-repair.json
```

清单绑定 `target`（数据库、schema、地址、端口）、`evidence`（原因与保留的证据引用）及 `instruments`。每个证券指定 `instrument_id`、`expected_identity`（股类 FIGI 与 CIK）、通过 `SELECT * ... ORDER BY id` 取得的完整 `before_intervals`、完整目标 `after_intervals` 和明确的 `delete_interval_ids`。目标行包含 `id`（已有 ID，新增则为 null）、`exchange`、`mic`、`symbol`、`currency`、`valid_from`、`valid_to`、`is_primary`、`valid_from_precision`、`source`、`vendor_payload`。保留及删除 ID 必须完整划分原行，最多只允许显式删除一条错误别名；该删除须取得针对准确 ID 与影响范围的独立用户授权。

可选 `raw_bars` 通过 `path`、`sha256`、`identity_evidence`（供应商身份及未复权来源核验证据的本地路径与哈希）、`date_range`、`before_sha256`、`expected_counts`（inserted/updated/unchanged）和 `expected_residual_dates` 绑定本地 JSON 数组。每条报价包含 `symbol`、带时区的 `ts_utc`、未复权 OHLC 字段、`volume`、`vwap`、`trades`，必须匹配纽约交易日的已修正主代码并通过 OHLCV 检查。原价前态哈希用工具的 `digest(read_raw_bars(...))` 生成，完整符号行用 `read_intervals(...)` 读取。顶层 `expected_counts` 须提供 `symbol_updated`、`symbol_inserted`、`symbol_deleted`、`raw_inserted`、`raw_updated`、`raw_unchanged`。前态、身份、来源哈希或行数改变即拒绝清单。残余旧报价日期非空时报告 `BLOCKED`，工具不能应用仍有未替换日期的部分修复。

核对准确目标与行数、取得明确授权并备份行情后，只在官方活动维护窗口中应用：

```bash
PYTHONPATH=backend:. .venv/bin/python backend/utils/repair_market_identity.py --manifest /path/to/reviewed-identity-repair.json --apply --expected-database hzy --backup /private/path/identity-before.json
```

应用要求维护所有者令牌，重新锁定并核验范围内行与文件，并在写入前创建不覆盖已有文件、权限 0600 的前态备份。元数据及暂存原价更新处于同一事务；变化报价的 FA/BA 值与因子清空，等待重建。不删除 EOD、公司行动、特征或研究行，厂商公司行动原始观察保持不变。完成受影响证券完整历史的复权／特征重建并通过完整质量门禁后，才能结束维护；修复本身不设置行情就绪、不改变券商状态。不改 schema，也没有 Alembic 迁移。考虑恢复原数据库前，须先在隔离库演练备份恢复，并另行取得回滚授权。

如果无法取得正确历史替代数据，该工具必须继续阻塞。另行隔离须针对准确数据库、证券、日期和行数取得明确授权，并保留完整前态及行情备份。在维护窗口中只移出获准的误归属活跃行及依赖特征，记录新的可用历史起点，重建后才能就绪。批准较窄的已存历史范围不等于认证缺失的更早历史；研究和回测覆盖检查仍须明确暴露该限制。

## Paper Trading 与 Scheduler

### 执行与成交闭环

Paper 信号与回测继续共享原生策略规则：T 日收盘生成信号，按 Alpaca 交易日历冻结下一有效交易日。所有 BUY/SELL 在该日纽约时间 09:30–09:35 窗口执行；数据晚到但仍在窗口内可以恢复，错过窗口的未提交意图过期，不追补到其他交易日。普通买单使用新鲜报价限价约束预留资金，卖单继续使用市价单。实际券商成交价和成交时间独立记录，不假定与回测开盘价完全相同。SR BUY 保留冻结通道、新鲜报价、最坏限价仓位计算和违规成交审计。

所有入口复用账户锁、账户级成交同步、资格和持仓对账检查。订单请求先写入持久化信号意图再发送；提交结果不确定时按稳定 client_order_id 精确查询券商。查询失败或已冻结请求暂时返回 404 都保留待核对状态，阻止账户新单，不自动重发。部分成交仅记实际数量，撤单申请在券商确认终态前仍属待确认。未成交买单预留资金和持仓名额，相反方向的未终态订单不得交错执行。含未终态意图或未解释敞口的记录不能通过删除、重命名或更换账户身份绕过对账。

手动入口为 `/api/paper-trading/run` 和 `/api/paper-trading/run-multi`，`submit_orders` 默认 `false`。实际执行要求账户、组合、策略和 allocation 都为 active；自动来源还要求 `auto_run_enabled=true`。每日特征完整性门禁不变。同账户、组合、策略、信号日的真实执行复用既有意图，dry-run 不占用真实执行资格，一个策略失败不会让其余策略永久跳过。

### 独立对账与页面状态

模拟交易工作台加载账户列表后恢复上次选择的账户。切换账户或组合会关闭两种提交选项，清空上次运行反馈和对账预览。旧选择的迟到响应不会覆盖当前视图。提交订单前需再次确认模拟账户、组合、策略模式和交易日期。切换选择不会下单或撤单。

- `POST /api/paper-accounts/{account_id}/reconcile`，请求 `{"apply": false}` 只预览；`{"apply": true}` 将券商事实写入本地。两种模式都只读取券商，不下单、撤单或清仓。
- 工作台 GET 保持只读。页面的“券商数据已读取”和“账本已同步”是不同状态；`ledger_sync` 展示最近成功时间、未终态数量、差异和失败原因。
- 对账包含停用/归档组合的存量订单，按双方标的并集检查，券商缺失的持仓按零比较。外部订单产生的差异必须人工核对归属，不自动导入、补单或清仓。
- 运行生命周期 `completed` 表示计算结束；`execution_status` 分别为 `waiting_open`、`pending`、`closed`、`attention` 或 `expired`。`execution_counts` 和组合的 `latest_execution_counts` 分别展示待执行、待确认、成交、失败和过期数量。手动与定时任务的执行原因单独返回；历史权益快照不使用当前价格覆盖。

### 运行开关

```env
PAPER_TRADING_RECONCILIATION_ENABLED=false
PAPER_TRADING_SCHEDULER_ENABLED=false
PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false
PAPER_TRADING_SCHEDULER_RUN_TIME_NY=23:30
PAPER_TRADING_SCHEDULER_POLL_SECONDS=60
PAPER_TRADING_SCHEDULER_CONTINUE_ON_ERROR=true
PAPER_TRADING_OPEN_ENTRY_CUTOFF_NY=09:35
PAPER_TRADING_OPEN_QUOTE_MAX_AGE_SECONDS=15
```

三个开关均默认关闭。仅开启 RECONCILIATION 可在禁止新单时持续同步已存在订单。`make dev` 保持调度和提交关闭；启用真实 Paper 执行需要单独授权和显式启动配置。已授权的 SR 策略撤单属于执行行为，不能通过仅开启对账触发。

### Schema 部署、备份与验收

项目没有 Alembic 工作流。新增账户券商身份/同步状态、信号账户/订单标识、交易账户字段及唯一约束和删除保护；新库 `create_db.py` 包含相同的 `create_zzzzzzzz_paper_execution.sql`。现有库先关闭 Paper 开关并停止 Paper 任务，运行只读预检，再备份后增量应用：

```bash
PYTHONPATH=backend:. .venv/bin/python -m backend.utils.paper_execution_schema
PYTHONPATH=backend:. .venv/bin/python -m backend.utils.paper_execution_schema --apply --expected-database hzy --backup /absolute/path/paper-before.dump
```

以上命令使用进程的 DATABASE_URL；如从 `.env` 加载，应通过现有启动环境加载且不打印凭证。`pg_dump` / `pg_restore` 必须在 PATH 中。工具检查目标库、public schema、活动 Paper 运行和行数，生成权限为 0600 的 custom-format 备份、SHA-256 与清单；不删除数据。对于 localhost/hzy，先审阅准确账户、订单及派生快照影响再调用正式 reconcile。回退时先停用提交和后台同步，保留所有已发送意图及券商事实；仅在确认没有新增券商动作且停写后，按备份清单恢复受影响表，不能只回退代码而丢失未终态订单。

验收顺序：broker-mocked 单元测试 → 隔离 PostgreSQL 锁/唯一约束/级联删除测试 → 双语浏览器验收 → 已备份账户对账 → 明确账户、版本、额度、窗口和撤单规则后的实际 Paper 授权 → 连续两个有效交易周期验收。无明确额度时新单额度为零。真实 Paper 成交不能作为真实交易安全或盈利证明。

```bash
PYTHONPATH=backend PAPER_TEST_DATABASE_URL=postgresql+psycopg://localhost/quant_paper_execution_test .venv/bin/python -m unittest discover -s backend/tests -p 'test_paper*.py'
node --test frontend/tests/paper-reconciliation.browser.cjs
```

## 数据模型概览

项目目前的核心关系是：

```text
Strategy
  -> StrategyRun
    -> Signal
    -> Transaction
    -> PortfolioSnapshot

PaperTradingAccount
  -> StrategyPortfolio
    -> StrategyAllocation
      -> Strategy
```

这套模型将“策略定义”“策略执行结果”“组合分配”“券商账户映射”拆开，便于：

- 一套策略挂多个 portfolio
- 一个 paper account 管多个 portfolio
- 同时支持回测和 paper trading

## Dashboard：研究与运行总览

`/dashboard` 使用一个 `GET /api/dashboard/overview` 请求加载本地只读摘要，页面可见时每 30 秒刷新，也可手动刷新。刷新失败保留上次成功数据及时间；切换语言不会重新请求业务数据。接口不会初始化缺失记录、创建任务、运行调度或访问券商。

- 系统状态区分正常、受限、异常、未知和已关闭。数据维护 `ready` 仅表示门禁放行，不证明最新交易日行情完整；券商连接始终标为未检查。调度状态观察当前 Web 进程的循环，历史策略运行结果单独展示。
- 回测运行/排队数来自 durable queue；等待研究调度仅统计尚未关联回测 run 的 queued trial。统计不受列表分页或最近 50 条限制。待处理事项按严重程度排序，同类问题汇总，所有处理入口跳转既有正式页面。
- 策略证据最多展示最近更新的 10 个策略，使用同一 ID、版本的最新 completed 手动回测，排除研究和 verification 参数覆盖运行。同时比较规则、风险和执行参数，以区分历史记录和研究覆盖配置；metadata 不参与比较，股票池由每次运行独立解析，以详情中的股票池和窗口为准。参数不匹配时隐藏指标并标明配置变更。收益、Sharpe、回撤与交易次数直接读取既有指标，不重算，也不按不同范围排名。
- 研究实验、已评估候选（已有 Pareto 排名）、完整验证完成候选、已晋升策略、配置 Paper 的策略分别计数，单位不同且可能重叠。验证完成和历史晋升来源均不是通用有效性或盈利证明。
- Paper 仅统计 active paper 账户和 active 组合，最多展示 10 个组合。自动运行资格沿用调度选择条件：active 账户、组合、策略和 allocation，且 allocation 开启 auto-run；不可执行配置另行告警。最近策略运行保留 dry-run/提交订单模式区分，不代表整个组合结果。首页不提供实时挂单、账户权益、当日盈亏或权益曲线，后续优先单独接入真实单账户数据。
- 最近活动合并各来源最近记录，API 最多 20 条、页面显示 10 条；同一 run 不再以 job 重复呈现。空集合计数为 `0`，无法获得的数值为 `null`，界面显示 `—`。告警与活动使用稳定代码和本地化文本。

后端使用固定数量的批量查询与窗口查询，不逐账户调用 overview，不读取交易、信号或权益明细。需要检查当前策略参数是否合法，因此参数读取与校验成本仍随策略数量增长；查询次数固定不等同于耗时恒定。数据库或程序故障会暴露为请求失败，异常 JSON 仅影响对应证据。数据库结构、交易与回测语义均未改变，无需迁移。回滚使用代码版本，不保留第二套 Dashboard。

## 研究工作台

独立对话与项目内对话都能完成从提问到审阅成果的研究。独立对话可在讨论或正式课题阶段移入活跃项目。项目按聊天、编辑、审批及执行的持久活动排序，同一时间按稳定 ID 排序。AI 建题并拟定方案，用户批准后执行和分析。采纳是独立决定，未发现改善或证据不足也能正常结题。项目优先展示待办、推进中课题和最新结论。课题集中显示阶段及主要操作。实验分为进度、结果、候选比较和运行明细。本轮计算计数与整个方案预算分开，结果读取已保存分析，不因浏览触发模型或计算。

可从项目树、独立对话或最近记录打开讨论。课题主区按阶段切换标签页，窄屏可横向滚动标签栏并从菜单打开导航。切换阶段会保留未发送输入。证据导航保留筛选与比较，完整报告按章节分页读取。部署前按[运维指南](docs/research-operations.zh-CN.md)核对目标、备份并显式增量升级。策略编辑保存不可变 Draft 版本；采纳、切换当前版本、合并、部署及启用交易分别操作。详见[策略研发](docs/research-development.zh-CN.md)、[策略版本](docs/strategy-versions.zh-CN.md)、[研究实验](docs/research-experiments.zh-CN.md)和 [Codex 聊天](docs/codex-chat.zh-CN.md)。

## 测试与验证

在仓库根目录运行以下命令；`--durations 15` 直接列出慢用例，无需额外性能分析脚本。PostgreSQL 与真实 STDIO 集成测试需要显式提供隔离环境，否则报告跳过。不要将测试数据库变量指向日常研究数据库。

```bash
PYTHONPATH=backend PAPER_TRADING_SCHEDULER_ENABLED=false PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false RESEARCH_WORKER_ENABLED=false .venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py' --durations 15
.venv/bin/python -m compileall -q backend/src backend/utils backend/tests
npm --prefix frontend test
npm --prefix frontend run lint
NEXT_DIST_DIR=.next-codex-validation npm --prefix frontend run build
```

### 隔离集成测试

在仓库根目录激活已安装原生 `quant_kernel` 的后端 Python 环境。将 PostgreSQL 服务端工具 `initdb` 和 `pg_ctl` 所在目录加入 `PATH`，使用普通用户运行。已用 PostgreSQL 17 验证。浏览器验收还需安装前端依赖，确保 Node 能加载 Playwright（必要时设置 `NODE_PATH`），并使用 Chrome 或设置 `QUANT_UI_BROWSER=msedge` 使用 Edge。

```bash
npm --prefix frontend run build
python backend/utils/run_isolated_tests.py --browser
```

去掉 `--browser` 即可单独运行 PostgreSQL 和 STDIO 测试，无需构建前端。如需覆盖默认构建目录 `.next`，两条命令应使用相同的 `NEXT_DIST_DIR`。脚本仅在本机回环地址启动临时 PostgreSQL 实例，初始化测试库并使用合成行情，忽略日常数据库地址并关闭交易任务。浏览器验收会启动临时 API 和前端服务，用本次原生回测生成的清单设置 `STRATEGY_FAMILY_TEST_EVIDENCE`，再核对中英文报告。退出时停止临时服务并清理临时数据。此命令用于补充常规测试，常规测试在缺少前置条件时仍会跳过相关用例。

另有四项[工程容器测试](docs/research-operations.zh-CN.md)需要真实的 Linux Docker 引擎，设置 `QUANT_RUN_ENGINEERING_DOCKER=1` 并将 `QUANT_ENGINEERING_IMAGE` 设为已审核的镜像摘要。验证冻结版支撑压力策略的一致性还需将 `QUANT_ENGINEERING_TEST_WHEEL` 指向同目录有 `manifest.json` 的冻结 Linux wheel。设置好这些变量和 `PYTHONPATH=backend` 后，在仓库根目录运行 `python -m unittest discover -s backend/tests -p 'test_engineering_container.py' -v`。

### 浏览器测试

前端已经运行时，`npm --prefix frontend run test:browser` 串行运行全部浏览器测试，任一失败会使命令失败。默认地址为 `http://localhost:3000`，可用 `QUANT_UI_TEST_URL` 覆盖。需要已有 Playwright 运行时及 Chrome：运行时位于项目外时，将 `NODE_PATH` 指向其 `node_modules`。报告夹具使用仓库 `.venv`。请单独启动前端。默认浏览器测试使用拦截的 API。要从隔离库读取原生回测报告，可按[策略版本指南](docs/strategy-versions.zh-CN.md)设置 `STRATEGY_FAMILY_TEST_EVIDENCE`。中英文页面测试覆盖 1440、1024、390、320 和 667px 宽度。截图及结果默认写入 `/tmp/quant-*-ui-qa`。

保留审批、证据可见性、交易时序和原生计算确定性测试。避免重复 SQL 断言、原生字符串转换测试和导航常量照抄测试。浏览器检查等待可见结果或响应，不使用固定延迟。模拟浏览器验收不能替代 PostgreSQL 升级／并发及已登录 AI 验收。

## 文档

请从[文档索引](docs/README.zh-CN.md)开始。当前维护的指南包括：

- [系统架构](docs/architecture.zh-CN.md)
- [研究实验](docs/research-experiments.zh-CN.md)
- [组合回测](docs/portfolio-backtests.zh-CN.md) — 在 `/research/portfolios` 配置独立分仓或共享账户，对照资金与风控规则并复查流水。
- [支撑/压力区策略有效性研究](docs/support-resistance-effectiveness.zh-CN.md)
- [支撑线与压力线策略](docs/support-resistance-strategy.zh-CN.md)

`docs/` 下带日期的交付和验证报告属于历史证据，不纳入当前文档导航，也不能替代上述长期指南。

- [平台 Codex 对话、模型选择与自动分析](docs/codex-chat.zh-CN.md)

项目管理长期目标、课题和可追溯摘要，并提供项目级 AI 讨论。选择「继续研究」会创建关联原结论的新对话，独立研究仍保持独立，项目研究仍归入原项目。部署前需显式执行 `project-schema` 与 `research-task-draft-schema` 升级，详见[研究项目](docs/research-experiments.zh-CN.md#研究项目)及[升级与恢复](docs/research-operations.zh-CN.md#研究项目结构升级)。

## Windows 本机行情维护与升级

在已配置的 Windows 应用根目录执行 `python -m backend.utils.windows_market Check US` 或 `python -m backend.utils.windows_market Check CN`。此入口限定本机 `127.0.0.1:5433/hzy`，依赖部署目录中的 `db.cmd`，可启动数据库。它不启动交易服务。探测数据源用 `Probe`，每日增量用 `Daily`，补缺用 `Catchup`，全量检查用 `Audit`。数据源凭据仅由本机环境提供。

美股恢复先运行 `python -m backend.utils.recover_windows_market FOLDER --start YYYY-MM-DD --end YYYY-MM-DD`。核对数据库、证券、日期、行数和备份，取得授权后方可加 `--apply`。代码合并不会升级现有数据库。项目未使用 Alembic，部署前应备份并验证恢复，按[研究运维指南](docs/research-operations.zh-CN.md)核对项目归属和会话结构，并检查行情身份与公司行动相关 SQL。升级失败时恢复配套数据库备份和原应用版本。

重新编译原生内核后再使用检测器 16 和状态逻辑 4。测试或启动服务前将 `PAPER_TRADING_SCHEDULER_ENABLED` 和 `PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS` 显式设为 `false`。浏览器测试可通过 `QUANT_UI_BROWSER=msedge` 选择本机 Edge。
