import type { StrategyHistory, StrategyHistoryRun, StrategyOut } from "@/types/strategy";
import { flatten } from "@/utils/researchWorkspace";

export function prefillUpgrade(type: StrategyOut["strategy_type"], revision: number, params: Record<string, unknown>) {
  const signal = params.signal;
  if (type === "trend" && revision === 2 && signal && typeof signal === "object" && "atr_multiplier" in signal) {
    const { atr_multiplier: previousAtr, ...remaining } = signal;
    return { params: { ...params, signal: remaining }, previousAtr };
  }
  if (type === "support_resistance" && revision === 13 && signal && typeof signal === "object" &&
      "min_line_span_sessions" in signal) {
    const { min_line_span_sessions: previousSpan, ...remaining } = signal;
    return { params: { ...params, signal: remaining }, previousSpan };
  }
  return { params, previousSpan: undefined };
}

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

export function versionTree(history: Pick<StrategyHistory, "versions" | "events" | "refs">) {
  const nodes = new Map(history.versions.map(item => [item.id, item]));
  const children = new Map<string | null, StrategyOut[]>();
  for (const version of [...history.versions].sort((a, b) => a.version - b.version)) {
    const parent = version.parent_strategy_id && nodes.has(version.parent_strategy_id)
      ? version.parent_strategy_id : null;
    const siblings = children.get(parent) ?? [];
    siblings.push(version);
    children.set(parent, siblings);
  }
  const merges = new Map(history.events.filter(event => event.second_parent_id)
    .map(event => [event.strategy_id, event.second_parent_id]));
  const main = history.refs.find(ref => ref.kind === "branch" && ref.name === "main")?.strategy_id;
  const lineage = new Set<string>();
  const descendants = new Set<string>();
  const ordered = [...nodes.values()].sort((a, b) => a.version - b.version);
  for (const v of ordered) {
    if (!main || v.id === main || descendants.has(v.parent_strategy_id ?? "") ||
        descendants.has(merges.get(v.id) ?? "")) descendants.add(v.id);
  }
  for (const v of ordered.reverse()) {
    if (main !== v.id && !lineage.has(v.id)) continue;
    lineage.add(v.id);
    if (v.parent_strategy_id) lineage.add(v.parent_strategy_id);
    const second = merges.get(v.id);
    if (second) lineage.add(second);
  }
  const rows: { item: StrategyOut; depth: number; parents: StrategyOut[]; direct: boolean }[] = [];
  function visit(parentId: string | null, depth: number) {
    for (const item of children.get(parentId) ?? []) {
      const parents = [parentId, merges.get(item.id)].flatMap(id => id && nodes.has(id) ? [nodes.get(id)!] : []);
      rows.push({ item, depth, parents, direct: descendants.has(item.id) && item.id !== main });
      visit(item.id, depth + 1);
    }
  }
  visit(null, 0);
  return { rows, lineage };
}

export function comparableRuns(left: StrategyHistoryRun, right: StrategyHistoryRun) {
  return /\bdata [a-f0-9]{12}\b/i.test(left.conditions) && !/[?—]/.test(left.conditions) && left.conditions === right.conditions &&
    left.window_start === right.window_start && left.window_end === right.window_end;
}
