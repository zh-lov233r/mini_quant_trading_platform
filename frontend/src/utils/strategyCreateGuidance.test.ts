import { describe, expect, it } from "vitest";

import { openSignalRange, parseGuidedNumberInput, STRATEGY_GUIDANCE } from "./strategyCreateGuidance";

describe("guided strategy numeric inputs", () => {
  it("keeps a cleared value blank until the user enters a replacement", () => {
    expect(parseGuidedNumberInput("", false)).toBe("");
    expect(parseGuidedNumberInput("", true)).toBe("");
    expect(parseGuidedNumberInput("12", false)).toBe(12);
    expect(parseGuidedNumberInput("12", true)).toBe(0.12);
  });

  it("requires whole positive SR durations and keeps its target and holding hints strategy-specific", () => {
    const sr = STRATEGY_GUIDANCE.support_resistance;
    expect(sr.signal.find(field => field.path === "signal.decay_half_life"))
      .toMatchObject({ integer: true, min: 1, step: 1 });
    expect(sr.risk.find(field => field.path === "risk.max_holding_days"))
      .toMatchObject({ key: "srMaxHoldingDays", integer: true, min: 1, step: 1 });
    expect(sr.risk.find(field => field.path === "risk.take_profit_atr")?.key).toBe("srTakeProfitAtr");
    expect(STRATEGY_GUIDANCE.mean_reversion.risk.find(field => field.path === "risk.max_holding_days"))
      .toMatchObject({ key: "maxHoldingDays", min: 0 });
  });

  it("distinguishes zero-safe signals from open scoring bounds in the selected catalog", () => {
    const range = (strategy: keyof typeof STRATEGY_GUIDANCE, key: string, limits: Record<string,number>) => {
      const field = STRATEGY_GUIDANCE[strategy].signal.find(item => item.path === "signal." + key)!;
      return openSignalRange(field, {properties: {signal: {properties: {[key]: limits}}}});
    };
    const buffer = range("momentum_breakout", "breakout_buffer_pct", {exclusiveMinimum: 0, exclusiveMaximum: 1})!;
    expect(buffer.label).toBe("(0%, 100%)");
    expect([0, 0.00001, 0.02, 1].map(buffer.contains)).toEqual([false, true, true, false]);
    const minimum = range("momentum_breakout", "minimum_return_20d", {exclusiveMinimum: 0})!;
    expect([0, 1.2].map(minimum.contains)).toEqual([false, true]);
    const closedStart = {minimum: 0, exclusiveMaximum: 1};
    expect(range("rounded_bottom", "breakout_buffer_pct", closedStart)?.contains(0)).toBe(true);
    const ratio = range("double_bottom", "rebound_up_day_ratio_min", closedStart)!;
    expect([0, 0.99, 1].map(ratio.contains)).toEqual([true, true, false]);
  });
});
