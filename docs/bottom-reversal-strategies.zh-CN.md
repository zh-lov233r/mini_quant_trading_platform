# 底部反转策略

[English](bottom-reversal-strategies.md)

五类日线多头策略共用 C++ 形态内核。岛形 `island_reversal` 和双底 `double_bottom` 使用算法 revision 3，头肩底 `head_shoulders_bottom` 使用 revision 4，圆弧底 `rounded_bottom` 和 V 型 `v_reversal` 使用 revision 2。回测和 Paper 日评估共用判定。新实例默认 `draft`。默认阈值尚未验证为最优，规则测试不能证明盈利。

## 版本变化与复测

- 升级时先重新编译并安装原生内核。旧策略的算法 revision 与当前目录不一致时，需以当前算法创建并验证新版本。既有报告保持原样。
- 岛形第三阶段回踩日须有正数 ATR14。双底第一阶段确认日须有成交量和正数 20 日均量。缺少这些评分输入时跳过该次买入，保留既有成交和符合条件的卖出。双底间距按两个低点的日期位置计算，含上下界。若两底相隔 4 根、右侧确认需 2 根，则 `max_bottom_spacing=4` 仍能在第 2 根确认日发出信号。
- 头肩底首阶段使用 [BUY 信号强度](signal-strength.zh-CN.md) 模型 `head_shoulders_bottom:head_candidate:v2`。设左肩低点为 L，头部低点为 H，确认日收盘为 C，深度 D = (L − H) / L，门槛 g = `head_depth_min_pct`。结构质量为 (D − g) / g，价格确认为 (C − H) / (L − H)，均截断到 [0, 1]。两项与缩量质量、阶段确认各占 25%。缺少 C 时跳过首阶段买入。头部深度刚达门槛时结构分为零，收盘收复左肩低点时价格确认满分。后续阶段评分不变。
- 圆弧底在可用历史达到 `min_lookback` 后只拟合最近 `min(可用根数, max_lookback)` 根。每根有效收盘价只计算一次对数，先排除既无突破量能又无合格回踩的日期，保持拟合顺序和交易规则。

## 数据、时序与累计仓位

- 成交量倍数为 `volume / volume_sma_20`；反弹段均量比为各交易日量比的算术均值。K 线实体为 `abs(close-open) / ATR14`。平台及整理区的区间、首尾位移使用窗口末日 ATR14 归一化。依赖字段缺失时，相应条件不成立。
- 沿用行情准备层的复权价格口径（优先前复权，缺失时使用既有未复权回退），不改变成交价格、成本或滑点。Pivot 必须等待右侧确认 K 线完整；图上的 Pivot 日期是极值日，信号日期是确认日。
- 突破要求**收盘严格高于关键位乘以 `(1 + breakout_buffer_pct)`，且量能达标**。岛形使用真实向上跳空阈值；缩量回踩本身不要求放量。T 日收盘产生信号，下一有效交易日开盘成交；缺失下一有效日开盘价的候选按既有执行规则跳过。
- 累计仓位默认 `risk.stage_1_target_pct=0.20`、`stage_2_target_pct=0.50`、`stage_3_target_pct=1.00`，必须 `0 < 第一阶段 < 第二阶段 < 第三阶段 = 1`。目标市值为 `当前组合权益 × position_size_pct × 当前阶段目标`。
- 允许直接进入后期阶段，但基础形态必须成立；同日同一形态取最高阶段。圆弧底第三次及以后合格回踩、V 型后续追涨均只补足第二阶段目标，已经达到目标则不买入。资金不足或部分成交后，后续同阶段信号可以补足剩余目标，不回退阶段。
- SELL 先于 BUY；同一 setup 加仓不占新持仓名额。保留幂等订单、逐批成交、加权成本和通用止损止盈。策略退出均为整仓退出。

### 未复权拆股单位与离线模拟交易复核

仅使用[公司行动流程](corporate-action-resolution.zh-CN.md)已核定的事件。拆股、反拆和股票股息的倍数均为新股数除以旧股数。OHLC 已完整前复权时，不再传入原价换算事件。混合复权口径须阻断。未复权的价格、ATR、成交量和均量必须与各根 K 线当时的单位一致，内核不重建上游特征。

在生效日或其后第一个可用交易时段开始前，将此前的形态历史、缓存拐点、待成交规则和持仓阈值换成新单位。价格和沿用的旧报价除以倍数，股数及历史成交量乘以倍数。预热期及跨数据分块同样执行。当日新开盘价或收盘价已是新单位。原始信号 JSON、阶段历史、现金和费用不变。重新编译原生模块后，应复测受影响的原价回测。

离线复核模拟账时，向 `_rebuild_virtual_subportfolio_state` 和 `_inject_virtual_positions` 传入同一个 `VirtualShareReplay`。需按证券 ID 提供当前主代码、截至纽约交易日已核定的股数事件，以及其中适用于原价 OHLC 的子集。历史成交按执行日换算，形态规则按信号日换算。两日之间的拆股可能只影响规则。已统一单位的账本不再转换股数。当天缺报价时，须提供有日期且按当时单位记录的旧报价。

离线复核遇到身份缺失、缺少形态信号时间或旧报价无法核实即阻断。不会改写账本、操作券商或启用自动交易。考虑实际接入前，须另行核对缺失的证券身份和券商对零碎股的处理。回归测试见 `backend/tests/test_virtual_share_replay.py` 和 `backend/tests/test_native_backtest_kernel.py`。

## 原文要求与量化定义

| 策略 / 原文要求 | 可执行定义及阶段 | 参数与回归测试 |
|---|---|---|
| 岛形：下跌末端、长阴后小实体岛区、放量长阳跳出 | 第一阶段为缩量向下缺口，前根须阴线且实体 ≥0.5 ATR，跳空阴线实体 ≤1 ATR；其他岛内 K 线实体 ≤0.5 ATR，不强制交替阴阳。第二阶段为真实向上缺口、阳线实体 ≥0.5 ATR 且放量。第三阶段为缩量缺口回踩守住支撑。必须满足窗口跌幅，低于 SMA50 不能代替下跌背景。 | `previous_body_atr_min`、`breakout_body_atr_min`、`exhaustion_body_atr_max`、`island_body_atr_max`；`test_island_*` 覆盖方向、实体、量能、缺口、岛内回补、失守。 |
| 双底：第二底不创新低，反弹温和放量，右侧确认 | 右底位于 `[左底, 左底×1.03]`；上涨日占比在左底之后至颈线高点（含）计算，默认 ≥60%，该段平均量比 1.0–1.5。第一阶段为右底确认。第二阶段须在右底后 `retest_window` 内，反弹段温和放量后出现缩量回踩；成交量 ≤前反弹段最大日量×`retest_volume_ratio_max`。第三阶段放量收盘突破颈线，可跳过回踩。 | `bottom_tolerance_pct` 只允许向上容差；`rebound_up_day_ratio_min`、`rebound_volume_ratio_min/max`、`breakout_buffer_pct`；`test_double_bottom_*` 覆盖 98/96.5 拒绝、相等及较高右底、盘中假突破、量能及时间窗。 |
| 头肩底：左肩平台、缩量头部、回到平台、缩量右肩 | 每个阶段重新检查下跌背景、头部深度与缩量、左肩平台。平台为头部前包含左肩的连续 5 根，区间 ≤3 ATR、首尾收盘位移 ≤1 ATR，多组时选结束最近一组。头部后反弹收盘落在平台高低价格区间内，至反弹高点平均量比 1.0–1.5，再判断缩量右肩及动态颈线突破。三阶段为头部候选、右肩、颈线突破。空仓直接进入第三阶段要求信号当日的投影颈线大于零。投影非正时拒绝当前突破，不再查找更早形态。已有持仓的退出和加仓规则不变。 | `platform_bars`、`platform_range_atr_max`、`platform_drift_atr_max`、`rebound_volume_ratio_min/max`；`test_head_*` 验证后期不能绕过基础条件及同日最高阶段。 |
| 圆弧底：右侧反复放量上攻、缩量更高回踩、走弱离场 | 保留 80–240 日对数收盘价二次拟合。每次回踩前的反弹必须有收盘上涨且量比达标的上攻；相邻合格回踩低点及对应反弹高点均抬高。第一次阶段 1，第二次及以后阶段 2；至少两次后才能放量收盘突破碗口至阶段 3。阶段 3 前，已确认高点较前峰低 ≥0.5%，随后收盘跌破中间已确认回踩低点至少 0.5%，且期间未重新放量突破前峰，整仓退出。 | `right_volume_ratio_min`、`pullback_volume_ratio_max`、`weakening_buffer_pct`；`test_rounded_*` 验证第三、四次回踩及通用止损前走弱退出、正常结构不误退。 |
| V 型：急跌后的放量转折、连续上涨、横盘突破回踩、巨量阴线 | 放量反转允许在最低点当日或随后两根形成，保留反弹幅度及 ATR 门槛，之后不得破底。连续上涨从转折收盘逐日比较。整理 3–10 根，区间 ≤3 ATR、首尾位移 ≤1 ATR，选择最长合格窗口。放量突破收盘高于顶部 0.5%；回踩低点在顶部 ±2%，收盘 ≥顶部、缩量，中间收盘不能低于容差下沿。有效顶部突破前，前两日连续放量上涨后出现实体 ≥0.5 ATR 的巨量阴线才触发专用退出。 | `pivot_max_bars`、`consolidation_range_atr_max`、`consolidation_drift_atr_max`、`breakout_buffer_pct`、`bearish_body_atr_min`；`test_v_*` 覆盖顶部 98.5 而低点 105 的假回踩、真回踩、失守、延迟转折与阴线退出。 |

### 头肩底投影接近零时的判定

空仓直接进入第三阶段要求投影价格为正，且两个投影项之差的正号可以与浮点舍入区分。两个高点 `p1` 和 `p2` 分别位于 `x1 < x2`，信号日为 `t`。记 `A = p2 × (t − x1)`、`B = p1 × (t − x2)`。若 `A − B ≤ 2 × double epsilon × (|A| + |B|)`，则拒绝这一入场。此相对判定也可能挡住同等量级的真实微小正值。突破与评分所用价格、平台宽度、持仓管理及次日开盘成交均保持不变。

## 新增高级参数契约

创建向导与编辑表单均提供以下字段；头肩底、圆弧底和 V 型还开放其余完整信号参数。API 的五类详细 schema 与 native descriptor 同步。上下限组合必须有序；整数窗口必须为正。百分比在 JSON 中使用小数，界面使用百分数。

| 策略 | `signal` 参数 | 默认值 | 范围 |
|---|---|---:|---|
| `island_reversal` | `previous_body_atr_min` | 0.5 | >0 |
| `island_reversal` | `breakout_body_atr_min` | 0.5 | >0 |
| `island_reversal` | `exhaustion_body_atr_max` | 1.0 | >0 |
| `island_reversal` | `island_body_atr_max` | 0.5 | >0 |
| `double_bottom` | `rebound_volume_ratio_min` | 1.0 | >0 |
| `double_bottom` | `rebound_volume_ratio_max` | 1.5 | >0 |
| `head_shoulders_bottom` | `head_depth_min_pct` | 0.05 | (0, 1] |
| `head_shoulders_bottom` | `platform_bars` | 5 | integer ≥3 |
| `head_shoulders_bottom` | `platform_range_atr_max` | 3.0 | >0 |
| `head_shoulders_bottom` | `platform_drift_atr_max` | 1.0 | >0 |
| `head_shoulders_bottom` | `rebound_volume_ratio_min` | 1.0 | >0 |
| `head_shoulders_bottom` | `rebound_volume_ratio_max` | 1.5 | >0 |
| `rounded_bottom` | `weakening_buffer_pct` | 0.005 | (0, 1) |
| `v_reversal` | `consolidation_range_atr_max` | 3.0 | >0 |
| `v_reversal` | `consolidation_drift_atr_max` | 1.0 | >0 |
| `v_reversal` | `breakout_buffer_pct` | 0.005 | [0, 1) |
| `v_reversal` | `bearish_body_atr_min` | 0.5 | >0 |

## 审计与生命周期图

沿用信号审计 JSON，不新增审计表或端点。`setup` 包含形态、稳定 setup ID、阶段、累计目标、失效价与 anchors；新增实体量比、反弹均量比、左肩平台起止及高低区间、圆弧反弹峰值、V 型整理区起止及边界。走弱 SELL 记录前峰、较低高点、失守回踩低点和退出日期；图中展示相应确认点与中英文退出原因。信号包含原始观测值，图表只展示当时已确认结构。 拥挤的右边缘标注优先向左或换行显示，避免裁切退出原因。

## 验证与操作边界

`backend/tests/test_bottom_reversal_rules.py` 为正反例入口，每个正例断言动作、阶段、日期与关键价格，逐日截断回测检查未来后缀不会改写过去信号。`test_native_backtest_kernel.py` 覆盖下一有效日开盘、缺失开盘、成本、现金限制、累计目标及拆股阶段衔接；`test_paper_trading_service.py` 使用内存数据库和模拟券商验证部分成交。前端 `patternLifecycle.test.ts` 与 `BottomReversalFields.test.ts` 检查标注、参数及双语显示。

在五类固定样本中，金融摘要和成交阶段保持一致。头肩底样本的深度和收复幅度均达满分，仅评分版本标识改变了信号、成交及持仓元数据的哈希。另有边界样例验证得分会随深度余量和确认日收盘变化。圆弧样本第二回踩日先触发通用止盈，SELL 仍携带阶段 1。独立正例验证阶段 2 与后续重复补仓。

退出条件随形态和确认阶段变化。双底只有在持仓记录同时具备突破收盘价和突破时 ATR 时才启用止盈。收盘价需达到突破收盘价加上 `risk.take_profit_atr` 倍的突破时 ATR。突破前，形态失效、最大亏损和 ATR 止损仍可触发。ATR 止损采用当前 ATR，参考价在有突破收盘价后由平均入场价切换为突破收盘价。比较已平仓批次收益与年末净值时需要考虑这一差异。

原文的基本面持股建议、消息解释和收益判断仅作说明，没有新增自动条件或数据源。此次变更无需数据库迁移、重置或历史改写；不会启动调度、激活组合或提交券商订单。收益研究需单独进行，结论标记为 `validated`、`not_validated` 或 `inconclusive`。
