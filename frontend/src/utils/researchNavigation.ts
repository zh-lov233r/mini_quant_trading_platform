import type { ResearchGuide,ResearchPhase } from '@/types/research-topics';
import type { ResearchNavigationItem } from '@/types/research-projects';

export function conversationHref(item: Pick<ResearchNavigationItem,'topic_id'|'intake_project_id'|'draft_id'>) {
  return item.topic_id ? `/research/${item.topic_id}` : `/research/projects/${item.intake_project_id}?draft_id=${item.draft_id}`;
}

export function continuationHref(sourceTopicId: string, projectId: string | null) {
  return {pathname:'/research/new',query:{sourceTopicId,...(projectId ? {project_id:projectId} : {})}};
}

export function sourceConversationHref(kind: 'strategy'|'backtest', id: string, title: string, projectId: string | null) {
  return {pathname:'/research/new',query:{
    context_kind:kind,context_id:id,context_title:title,...(projectId ? {project_id:projectId} : {})
  }};
}

export function recentConversationIds(stored: string | null, opened?: string): string[] {
  let parsed: unknown;
  try { parsed = JSON.parse(stored || '[]'); } catch { parsed = []; }
  const ids: unknown[] = Array.isArray(parsed) ? parsed : [];
  if (opened) ids.unshift(opened);
  const valid = ids.filter((id): id is string => typeof id === 'string' &&
    /^(draft|topic):[\da-f]{8}-[\da-f]{4}-[\da-f]{4}-[\da-f]{4}-[\da-f]{12}$/i.test(id));
  return [...new Set(valid)].slice(0,20);
}
export const researchTabs = ['overview', 'plan', 'evidence', 'conclusion', 'activity'] as const;
export type ResearchTab = typeof researchTabs[number];
export const workspaceViews = ['discussion', ...researchTabs] as const;
export type WorkspaceView = typeof workspaceViews[number];
export function researchActionHref(topicId:string,target:ResearchGuide['primary_target']):string{
 const tab={discussion:'discussion',plan:'plan',engineering:'plan',progress:'evidence',conclusion:'conclusion'}[target];
 return `/research/${encodeURIComponent(topicId)}?tab=${tab}`;
}
export function queryText(value: string | string[] | undefined): string { return typeof value === 'string' ? value : ''; }
export function researchView(value: string | string[] | undefined) {
  return value === 'all' || value === 'running' || value === 'completed' ? value : 'attention';
}
export function pageOffset(value: string | string[] | undefined) {
  const text = queryText(value); return /^\d+$/.test(text) && Number.isSafeInteger(Number(text)) ? Math.floor(Number(text) / 20) * 20 : 0;
}
export function defaultResearchTab(phase: ResearchPhase, notice?: ResearchGuide['notice']): WorkspaceView {
  if (phase === 'blocked' || notice === 'service_offline' || notice === 'failed' || notice === 'uncertain' || notice === 'verification_failed') return 'activity';
  if (phase === 'completed') return 'conclusion';
  if (notice === 'awaiting_approval' || phase === 'approval' || phase === 'engineering') return 'plan';
  if (phase === 'experiment' || phase === 'analysis' || phase === 'cancelled') return 'evidence';
  return 'discussion';
}
export function defaultChatExpanded(phase?: ResearchPhase) { return phase === 'planning' || phase === 'revision' || phase === 'analysis'; }
export function safeExperimentReturn(value: string | string[] | undefined, experimentId: string): string {
  return safeResearchReturn(value, `/research/experiments/${encodeURIComponent(experimentId)}`);
}
export function safeResearchReturn(value: string | string[] | undefined, base: string): string {
  if (typeof value !== 'string') return base;
  // A return query can restore presentation, never change the persisted owner.
  try { const url = new URL(value, 'https://quant.local'); return url.origin === 'https://quant.local' && url.pathname === base ? `${base}${url.search}` : base; } catch { return base; }
}
