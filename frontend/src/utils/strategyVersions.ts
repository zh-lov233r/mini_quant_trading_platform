import type { StrategyOut } from "@/types/strategy";
import { flatten } from "@/utils/researchWorkspace";

export function strategyVersionChanges(parent: StrategyOut, version: StrategyOut) {
  const values = (item: StrategyOut) => flatten({
    ...item.params,
    strategy_type: item.strategy_type,
    algorithm_revision: item.algorithm_revision,
  });
  const before = values(parent);
  const after = values(version);
  return [...new Set([...Object.keys(before), ...Object.keys(after)])].sort()
    .filter((key) => JSON.stringify(before[key]) !== JSON.stringify(after[key]))
    .map((key) => ({ key, before: before[key], after: after[key] }));
}
