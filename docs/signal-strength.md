# BUY Signal Strength

[中文](signal-strength.zh-CN.md)

The nine registered strategy categories calculate a deterministic, strategy-local BUY strength from 0 to 100. Strength compares entry candidates produced by the same strategy on the same signal date. It is not a historical win probability and must not be compared across strategy categories.

## Execution semantics

- `signal.min_strength_score` is validated within `[0, 100]` and defaults to `50`.
- Normalization stores the threshold as a floating-point number. Equivalent values such as `50` and `50.0` yield the same normalized parameter fingerprint.
- Day T data produces the score, level, threshold result, and deterministic rank. These values are frozen before the next session.
- Exit signals always run first. Passing BUY entries then run by `strength DESC, instrument_id ASC, symbol ASC` at the next valid session open until cash or `risk.max_positions` is exhausted.
- A missing next-valid-session (T+1) open price skips that candidate and allows the next ranked candidate to proceed. That open price never changes the frozen rank.
- Signals below the threshold remain in full-persistence backtests and paper-run audit data but cannot open a position.

Levels are `weak` below 50, `medium` from 50, `strong` from 70, and `very_strong` from 85. The API exposes the score, level, threshold, pass flag, rank, model version, and weighted components as `SignalRecord.strength`; legacy runs return `null`.

## Category formulas

Each component uses one of these clamped normalizers, and the weighted result is rounded to two decimals:

```text
rise(value, gate, cap) = 100 × clamp((value - gate) / (cap - gate), 0, 1)
fall(value, gate, ideal) = 100 × clamp((gate - value) / (gate - ideal), 0, 1)
```

The platform rejects scoring intervals with zero or negative width during parameter validation. This prevents a later failure when scoring a BUY. `GET /api/strategies/catalog` exposes the same bounds in each strategy's `parameter_schema`. For fields under `signal` the following limits apply.

| Strategy | Required values |
|---|---|
| Trend | `volume_multiplier > 0` |
| Mean reversion | `zscore_entry > 0` |
| Momentum breakout | `minimum_return_20d > 0`, `volume_multiplier > 0`, `0 < breakout_buffer_pct < 1` |
| Double bottom | `0 < breakout_buffer_pct < 1`, `0 ≤ rebound_up_day_ratio_min < 1` |

Head-and-shoulders, rounded bottom and V reversal still allow a zero breakout buffer. A zero `min_strength_score` remains valid for all nine categories. Existing reports and archived inputs stay unchanged.

| Category/setup | Components and normalization |
|---|---|
| Trend | Moving-average separation/ATR 60% and crossover impulse/ATR 20%, both `rise(0, 0.5)`; volume ratio 20%, `rise(volume_multiplier, 2 × volume_multiplier)`. |
| Mean reversion | `abs(zscore)` 100%, `rise(zscore_entry, 2 × zscore_entry)`. |
| Momentum breakout | 20-day return 40%, SMA20 extension 35%, and volume ratio 25%; each uses `rise(configured gate, 2 × configured gate)`. |
| Island exhaustion | Downside gap 60% and declining volume 40%; the configured gap and volume limits define the gates. |
| Island breakout | Left gap 30%, right gap 40%, and breakout volume ratio 30%; each uses its configured minimum as gate and twice that minimum as cap. |
| Island retest | Left gap 15%, right gap 20%, breakout volume 20%, retest volume contraction 25% with `fall(retest_volume_ratio_max, 0)`, and ATR-normalized hold margin 20% with `rise(0, 1)`. |
| Double bottom | Stage-specific combinations of bottom symmetry, rebound quality, volume contraction, right-side hold, breakout volume, and neckline extension. The confirmed breakout uses four equal 25% components. |
| Head-and-shoulders / rounded / V reversal | Structure quality, price confirmation, volume quality, and stage confirmation each contribute 25%. |
| Support bounce | Reward/risk 25%, pivot count 15%, observed touches 10%, fitting quality 15%, support proximity 20% and volume ratio 15%. |

The [support and resistance strategy](support-resistance-strategy.md) trades only `support_bounce`. Its model `support_resistance:support_bounce:v2` uses these six clamped components.

| Component | Normalization from 0 to 100 |
|---|---|
| Reward/risk | `rise(min_reward_risk, 2 × min_reward_risk)` |
| Pivot count | `rise(min_line_pivots − 1, min_line_pivots + 3)` |
| Observed touches | `rise(0, 3)` |
| Fit residual in ATR | `fall(line_inlier_tolerance_atr, 0)` |
| Close above the support upper edge in signal-day ATR | `fall(bounce_confirmation_atr + 2, bounce_confirmation_atr)`. A bounce at the confirmation threshold earns full proximity points. |
| Volume relative to its 20-day average | `rise(0.5, 1.5)`. Missing ratios earn zero points. |

Gross reward/risk on the signal date must meet `min_reward_risk`. The same parameter sets the score range above and the minimum after costs at the next valid open. Regime, channel, cooldown and market filters apply before ranking. The Beta posterior in `score` and `score_evidence` is for audit only.

For `head_shoulders_bottom:head_candidate:v2`, let `depth = (left_low - head_low) / left_low` and `gate = head_depth_min_pct`. Structure earns `clamp((depth - gate) / gate, 0, 1)` and price earns `clamp((confirmation_close - head_low) / (left_low - head_low), 0, 1)`. Each contributes up to 25 points. The confirmation close is the close of the day the head becomes observable.

All inputs must be available by the T-day close. An island retest without ATR or a double bottom lacking required volume data skips that entry. Eligible exits remain independent. A malformed score reaching the ranking step fails validation.

## Persistence and compatibility

The raw strategy `signals.score` is retained. The normalized record is stored under `signals.features.strength`, so no database schema migration is required. Existing strategy JSON without the threshold normalizes to `50`; historical signals are not backfilled.
