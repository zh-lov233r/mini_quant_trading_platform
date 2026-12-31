import { describe, expect, it } from "vitest";

import type { StrategyOut } from "@/types/strategy";
import { buildStrategyCloneDraft, buildStrategyCloneName } from "./strategyClone";

function strategy(overrides: Partial<StrategyOut> = {}): StrategyOut {
  return {
    parent_strategy_id: null, algorithm_revision: 1, is_current: true, execution_unavailable_reason: null,
  id: "source-id",
    strategy_key: "source-key",
    name: "Source Strategy",
    strategy_type: "mean_reversion",
    status: "active",
    version: 7,
    params: {
      signal: { lookback_window: 20, min_strength_score: 0, zscore_entry: -2, zscore_exit: 0, price_field: "close" },
      universe: { symbols: ["AAPL", "MSFT"], selection_mode: "explicit" },
      risk: { max_positions: 10, position_size_pct: 0.1, max_holding_days: 20, stop_loss_pct: 0.05, take_profit_pct: 0.1 },
      execution: { timeframe: "1d", rebalance: "daily", run_at: "close" },
      metadata: { description: "Source description", schema_version: 1 },
    },

    ...overrides,
  };
}

describe("strategy clone draft", () => {
  it("builds an editable copy without mutating the source params", () => {
    const source = strategy();
    const draft = buildStrategyCloneDraft(source);

    expect(draft.name).toBe("Source Strategy Copy");
    expect(draft.description).toBe("Source description");
    expect(draft.strategyType).toBe("mean_reversion");
    expect(draft.params.universe).toEqual({ symbols: [], selection_mode: "all_common_stock" });
    expect(draft.params).not.toBe(source.params);

    (draft.params.signal as Record<string, unknown>).lookback_window = 10;
    expect((source.params.signal as Record<string, unknown>).lookback_window).toBe(20);
  });

  it("keeps the generated copy name within the API limit", () => {
    const cloneName = buildStrategyCloneName("A".repeat(128));
    expect(cloneName).toHaveLength(128);
    expect(cloneName.endsWith(" Copy")).toBe(true);
  });

  it("clones an old trend signal without replacing its independent ATR stop", () => {
    const original = strategy();
    const signal = { atr_multiplier: 8, fast_indicator: {kind: "ema" as const, window: 15},
      slow_indicator: {kind: "sma" as const, window: 200}, min_strength_score: 50,
      volume_multiplier: 1.5, price_field: "close", trigger: "cross_over" };
    const risk = { max_positions: 10, position_size_pct: 0.1, stop_loss_pct: 0.1,
      stop_loss_atr: 1.25, take_profit_atr: 4 };
    const source = strategy({ strategy_type: "trend", params: { ...original.params, signal, risk } });
    const copy = buildStrategyCloneDraft(source);
    expect(copy.params.signal).not.toHaveProperty("atr_multiplier");
    expect(copy.params.risk).toEqual(risk);
    expect(signal.atr_multiplier).toBe(8);
  });

  it("copies a historical SR configuration onto the current fitting rules", () => {
    const historicalSignal = {
      min_strength_score: 55, support_bounce_enabled: true, pivot_left_bars: 3,
      pivot_right_bars: 4, detection_window: 120, min_line_pivots: 2, min_line_span_sessions: 10,
      max_zones_per_kind: 3, pivot_tolerance_atr: 0.05, line_inlier_tolerance_atr: 0.75,
      max_abs_slope_atr_per_session: 0.25, zone_half_width_atr: 0.5, decay_half_life: 60, bounce_confirmation_atr: 0.25,
    };
    const source = strategy({
      strategy_type: "support_resistance", algorithm_revision: 11, execution_unavailable_reason: "algorithm_revision_unavailable",
      params: {
        signal: historicalSignal, universe: {symbols: [], selection_mode: "all_common_stock"},
        risk: {max_positions: 10, position_size_pct: 0.15, stop_loss_atr: 1.5, max_loss_pct: 0.08,
          take_profit_atr: 3, min_reward_risk: 1.5, max_holding_days: 40, risk_per_trade_pct: 0.005,
          stop_cooldown_sessions: 5, break_even_at_r: 1, market_filter_enabled: false, market_filter_symbol: "SPY"},
        execution: {timeframe: "1d", rebalance: "daily", run_at: "close"},
        metadata: {description: "", schema_version: 1, algorithm_version: "pivot-slope-regime-v3",
          price_semantics: "forward_adjusted_preferred_unadjusted_fallback"},
      },
    });
    const { min_line_span_sessions, ...currentSignal } = historicalSignal;
    expect(buildStrategyCloneDraft(source).params.signal).toEqual(currentSignal);
    expect(historicalSignal.min_line_span_sessions).toBe(min_line_span_sessions);
  });

  it("rejects historical strategy types that are not in the current catalog", () => {
    // @ts-expect-error Exercise malformed external data outside the StrategyType union.
    expect(() => buildStrategyCloneDraft(strategy({ strategy_type: "retired_type" }))).toThrow(
      "unsupported strategy type",
    );
  });
});
