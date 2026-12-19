import type { ExperimentCandidate, ExperimentTrial } from '@/types/research';
import { queryText } from './researchNavigation';
export function recordValue(value: unknown): Record<string, unknown> { return value !== null && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {}; }
export function selectedCandidates(value: string | string[] | undefined, candidates: ExperimentCandidate[]) {
  const ids = [...new Set(queryText(value).split(','))].slice(0, 4);
  return ids.flatMap(id => { const item = candidates.find(c => c.id === id); return item ? [item] : []; });
}
export function toggleCandidate(ids: string[], id: string): string[] {
  return ids.includes(id) ? ids.filter(value => value !== id) : ids.length < 4 ? [...ids, id] : ids;
}
export function trialConditionKey(trial: ExperimentTrial): string {
  return JSON.stringify([trial.sampleKind, trial.windowStart, trial.windowEnd, trial.costScenario, Object.entries(trial.costConfig).sort(([a], [b]) => a.localeCompare(b))]);
}
export function compareTrialGroups(trials: ExperimentTrial[], ids: string[], sample: string, cost: string) {
  const groups = new Map<string, ExperimentTrial[]>();
  trials.filter(t => t.candidateId && ids.includes(t.candidateId) && (!sample || t.sampleKind === sample) && (!cost || t.costScenario === cost)).forEach(t => {
    const key = trialConditionKey(t); groups.set(key, [...(groups.get(key) || []), t]);
  });
  return [...groups.entries()].sort(([a], [b]) => a.localeCompare(b));
}

/** Only completed, identically conditioned observations support a baseline delta. */
export function baselineMetricDelta(trial: ExperimentTrial, baselines: ExperimentTrial[], metric: string): number | null {
  if (trial.status !== 'completed') return null;
  const matches = baselines.filter(baseline => baseline.status === 'completed' && trialConditionKey(baseline) === trialConditionKey(trial));
  if (matches.length !== 1) return null;
  const value = trial.metrics[metric], baseline = matches[0].metrics[metric];
  return typeof value === 'number' && Number.isFinite(value) && typeof baseline === 'number' && Number.isFinite(baseline) ? value - baseline : null;
}
