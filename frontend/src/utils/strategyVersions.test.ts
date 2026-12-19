import { expect, it } from "vitest";
import type { StrategyOut } from "@/types/strategy";
import { strategyVersionChanges } from "./strategyVersions";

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
