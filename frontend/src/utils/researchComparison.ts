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
