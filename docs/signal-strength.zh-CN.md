# BUY 信号强度

[English](signal-strength.md)

九个已注册策略大类都会计算确定性的、策略内部可比的 0–100 BUY 信号强度。强度用于比较同一策略、同一信号日产生的入场候选，不代表历史胜率，也不能跨策略大类直接比较。

## 执行语义

- `signal.min_strength_score` 的合法范围为 `[0, 100]`，默认值为 `50`。
- 规范化时把阈值存为浮点数，`50` 和 `50.0` 等数值相等的写法生成同一规范化参数指纹。
- T 日数据决定分数、等级、阈值结果和确定性排名，这些值在下一交易日前冻结。
- 退出信号始终优先。通过阈值的 BUY 入场按 `strength DESC, instrument_id ASC, symbol ASC` 在下一有效交易日开盘执行，直到现金或 `risk.max_positions` 用完。
- 某候选缺少下一有效交易日（T+1）开盘价时跳过并尝试下一名；该开盘价不能改变已经冻结的排名。
- 低于阈值的信号仍保留在 full 回测和 Paper run 审计数据中，但不能开仓。

等级固定为：50 以下 `weak`，50 起 `medium`，70 起 `strong`，85 起 `very_strong`。API 通过 `SignalRecord.strength` 返回分数、等级、阈值、通过状态、排名、模型版本和加权组成项；旧回测返回 `null`。

## 各大类公式

每个组成项使用以下一种截断归一化，最终加权分数四舍五入到两位：

```text
rise(value, gate, cap) = 100 × clamp((value - gate) / (cap - gate), 0, 1)
fall(value, gate, ideal) = 100 × clamp((gate - value) / (gate - ideal), 0, 1)
```

平台在参数校验时拒绝宽度为零或负数的评分区间，避免等到触发买入时才发现归一化分母无效。`GET /api/strategies/catalog` 在各策略的 `parameter_schema` 中公布相同的边界。`signal` 下的相关字段须满足以下条件。

| 策略 | 取值要求 |
|---|---|
| 趋势 | `volume_multiplier > 0` |
| 均值回归 | `zscore_entry > 0` |
| 动量突破 | `minimum_return_20d > 0`、`volume_multiplier > 0`、`0 < breakout_buffer_pct < 1` |
| 双底 | `0 < breakout_buffer_pct < 1`、`0 ≤ rebound_up_day_ratio_min < 1` |

头肩底、圆弧底、V 形反转仍允许突破缓冲为零。九类策略的 `min_strength_score` 仍可设为零。已有报告及归档输入保持不变。

| 大类/setup | 组成与归一化 |
|---|---|
| 趋势 | 均线分离度/ATR 60%、交叉冲量/ATR 20%，均用 `rise(0, 0.5)`；量比 20%，用 `rise(volume_multiplier, 2 × volume_multiplier)`。 |
| 均值回归 | `abs(zscore)` 100%，用 `rise(zscore_entry, 2 × zscore_entry)`。 |
| 动量突破 | 20 日收益 40%、SMA20 上方延伸 35%、量比 25%；均从配置门槛到两倍门槛归一化。 |
| 岛形衰竭 | 向下缺口 60%、缩量质量 40%；配置的缺口和量比上限作为门槛。 |
| 岛形突破 | 左缺口 30%、右缺口 40%、突破量比 30%；均从各自配置下限到两倍下限归一化。 |
| 岛形回踩 | 左缺口 15%、右缺口 20%、突破量比 20%、回踩缩量 25%（`fall(retest_volume_ratio_max, 0)`）、ATR 站稳距离 20%（`rise(0, 1)`）。 |
| 双底 | 按阶段组合双底对称性、反弹质量、缩量、右侧站稳、突破量比和颈线延伸；最终突破阶段四项各占 25%。 |
| 头肩底 / 圆弧底 / V 型反转 | 结构质量、价格确认、成交量质量和阶段确认各占 25%。 |
| 支撑反弹 | 盈亏比 25%、成员数 15%、真实触碰 10%、拟合质量 15%、距支撑近度 20%、量比 15%。 |

[支撑压力策略](support-resistance-strategy.zh-CN.md) 仅交易 `support_bounce`。强度模型 `support_resistance:support_bounce:v2` 对以下六项分别归一化并限制在 0 至 100 分。

| 分项 | 从 0 分到 100 分的归一化区间 |
|---|---|
| 盈亏比 | `rise(min_reward_risk, 2 × min_reward_risk)` |
| 成员数 | `rise(min_line_pivots − 1, min_line_pivots + 3)` |
| 真实触碰 | `rise(0, 3)` |
| 拟合残差（ATR） | `fall(line_inlier_tolerance_atr, 0)` |
| 收盘高于支撑上沿的距离（信号日 ATR） | `fall(bounce_confirmation_atr + 2, bounce_confirmation_atr)`。刚达到反弹确认门槛时近度满分。 |
| 成交量相对 20 日均量的比值 | `rise(0.5, 1.5)`。缺失时该项计零分。 |

信号日毛盈亏比必须达到 `min_reward_risk`。该参数同时决定上述评分区间和下一有效开盘扣费后的最低盈亏比。趋势状态、通道、冷却和大盘过滤先于排名。原始 `score` 和 `score_evidence` 中的 Beta 后验只用于审计。

对于 `head_shoulders_bottom:head_candidate:v2`，令 `depth = (left_low - head_low) / left_low`，`gate = head_depth_min_pct`。结构分量为 `clamp((depth - gate) / gate, 0, 1)`，价格分量为 `clamp((confirmation_close - head_low) / (left_low - head_low), 0, 1)`，各最多贡献 25 分。确认收盘价取头部首次可确认当日的收盘价。

所有输入必须在 T 日收盘时可得。岛形回踩缺 ATR 或双底缺少必要量能数据时，跳过该次入场。满足条件的退出仍独立执行。若进入排序环节的分数无效，校验会失败。

## 持久化与兼容

策略原始 `signals.score` 保留不变，统一强度记录写入 `signals.features.strength`，因此不需要数据库 schema 迁移。缺少阈值的现有策略 JSON 会标准化为 `50`；历史信号不会回填。
