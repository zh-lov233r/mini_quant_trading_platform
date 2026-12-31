import { expect, it } from "vitest";
import type { StrategyOut } from "@/types/strategy";
import { comparableRuns, prefillUpgrade, strategyVersionChanges, versionTree } from "./strategyVersions";

it("removes only the unused trend signal multiple and preserves the actual risk settings", () => {
  const signal = Object.freeze({ atr_multiplier: 8, volume_multiplier: 1.5 });
  const params = { signal, risk: { stop_loss_atr: 1.25, take_profit_atr: 3 } };
  expect(prefillUpgrade("trend", 2, params)).toEqual({
    previousAtr: 8, params: { signal: { volume_multiplier: 1.5 }, risk: params.risk },
  });
});

it("prefills only the retired support/resistance r12 field without mutating historical parameters", () => {
  const signal = Object.freeze({ min_line_span_sessions: 15, min_line_pivots: 3, custom: true });
  const params = Object.freeze({ signal, risk: { max_positions: 5 } });
  const draft = prefillUpgrade("support_resistance", 13, params);
  expect(draft).toEqual({
    previousSpan: 15,
    params: { signal: { min_line_pivots: 3, custom: true }, risk: params.risk },
  });
  expect(prefillUpgrade("support_resistance", 14, params).params).toEqual(params);
  expect(prefillUpgrade("trend", 12, params).params).toEqual(params);
  expect(prefillUpgrade("support_resistance", 13, draft.params).previousSpan).toBeUndefined();
});

it("keeps category and removed parameter differences visible across family versions", () => {
  const parent = {
    strategy_type: "trend", algorithm_revision: 1,
    params: { signal: { fast_indicator: { kind: "ema", window: 15 } } },
  } as StrategyOut;
  const version = {
    ...parent, strategy_type: "mean_reversion", algorithm_revision: 2,
    params: { signal: { lookback_window: 20 } },
  } as StrategyOut;
  const changes = strategyVersionChanges(parent, version);
  expect(changes).toEqual(expect.arrayContaining([
    { key: "strategy_type", before: "trend", after: "mean_reversion" },
    { key: "algorithm_revision", before: 1, after: 2 },
    { key: "signal.fast_indicator.window", before: 15, after: undefined },
    { key: "signal.lookback_window", before: undefined, after: 20 },
  ]));
  expect(strategyVersionChanges(parent, parent)).toEqual([]);
});

it("requires a merge for a divergent branch and remembers both parents once merged", () => {
  const versions = ["a", "b", "c", "d"].map((id, index) => ({
    id, version: index + 1, parent_strategy_id: [null, "a", "a", "b"][index],
  } as StrategyOut));
  const graph = (strategy_id: string) => versionTree({
    versions,
    refs: [{kind:"branch", name:"main", strategy_id}],
    events: [{action:"merge", strategy_id:"d", second_parent_id:"c", created_at:"2026-01-02", message:"combine", run_id:null}],
  });
  expect(graph("b").rows.filter(row => row.direct).map(row => row.item.id)).toEqual(["d"]);
  expect(graph("b").rows.find(row => row.item.id === "d")?.parents.map(v => v.id)).toEqual(["b", "c"]);
  expect(graph("d").lineage).toEqual(new Set(["a", "b", "c", "d"]));
});

it("compares windows and frozen conditions before matching backtests", () => {
  const run = { id:"1", strategy_id:"a", window_start:"2024-01-02", window_end:"2024-12-31",
    metrics:{}, conditions:"AAPL · 1 bps · data 123456abcdef", replayable:true };
  expect(comparableRuns(run, {...run,id:"2"})).toBe(true);
  expect(comparableRuns(run, {...run, window_end:"2025-01-02"})).toBe(false);
  expect(comparableRuns(run, {...run, conditions:"AAPL · 5 bps · data 123456abcdef"})).toBe(false);
  for (const conditions of ["AAPL · 1 bps", "AAPL · 1 bps · data —", "AAPL · ? bps · data 123456abcdef"]) {
    expect(comparableRuns({...run, conditions}, {...run, conditions})).toBe(false);
  }
});
