import { workspaceMessages } from '@/i18n/messages/research';
import { benchMessages } from '@/i18n/messages/workbench';
import { STRATEGY_GUIDANCE } from '@/utils/strategyCreateGuidance';
import { strategyCreateZhCN } from '@/i18n/messages/strategy-create/zh-CN';
import { strategyCreateEnUS } from '@/i18n/messages/strategy-create/en-US';
import {isAdaptiveResearchPlan} from '@/types/research-topics';
import type { ResearchAction, ResearchEvidence, ResearchPhase, ResearchPlan } from '@/types/research-topics';
export type ResearchLocale = keyof typeof workspaceMessages;
export function phaseText(phase: ResearchPhase, locale: ResearchLocale) { const m = workspaceMessages[locale]; return phase === 'analysis' ? m.waitingExternal : phase === 'cancelled' ? m.cancelled : m[phase]; }
export function phaseHelp(phase: ResearchPhase, locale: ResearchLocale) { const m = workspaceMessages[locale]; return ({ planning: m.helpPlanning, approval: m.helpApproval, experiment: m.helpExperiment, analysis: m.helpAnalysis, completed: m.helpCompleted, cancelled: m.helpCancelled, blocked: m.helpBlocked, engineering: m.helpEngineering, revision: m.helpRevision })[phase]; }
export function nextAction(action: ResearchAction, locale: ResearchLocale) { const m = workspaceMessages[locale]; return { copy_planning: locale === 'zh-CN' ? '拟定研究方案' : 'Prepare research plan', review_plan: m.review, view_experiment: m.viewExperiment, copy_analysis: locale === 'zh-CN' ? '分析已有结果' : 'Analyze saved results', view_evidence: m.viewEvidence, resolve_blocker: locale === 'zh-CN' ? '处理受阻原因' : 'Resolve blocker', review_engineering: m.review, request_revision: locale === 'zh-CN' ? '修订研究方案' : 'Revise research plan', resume_ai: locale === 'zh-CN' ? '恢复研究讨论' : 'Resume discussion', reconcile_ai: locale === 'zh-CN' ? '核对执行状态' : 'Reconcile execution', view_progress: locale === 'zh-CN' ? '查看当前进度' : 'View current progress', review_candidates: locale === 'zh-CN' ? '审阅候选与验证' : 'Review candidates & verification', view_outcomes: locale === 'zh-CN' ? '查看已保存成果' : 'View saved outcomes', view_conclusion: locale === 'zh-CN' ? '审阅研究结论' : 'Review conclusion' }[action]; }
export function metricValue(key: string, value: unknown, locale: ResearchLocale) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  const percent = key.includes('return') || key.includes('drawdown') || key.endsWith('win_rate');
  const factor = key.endsWith('profit_factor');
  return new Intl.NumberFormat(locale, {
    style: percent ? 'percent' : 'decimal', minimumFractionDigits: factor ? 3 : 0, maximumFractionDigits: factor ? 3 : 2,
  }).format(value);
}
export function metricUnavailableReason(reason: unknown, locale: ResearchLocale) {
  if (reason === 'no_closed_trades') return benchMessages[locale].noClosedTrades;
  if (reason === 'no_losing_trades') return benchMessages[locale].noLosses;
  if (reason === 'all_closed_trades_flat') return benchMessages[locale].allClosedFlat;
  if (reason === 'counterfactual_not_simulated') return locale === 'zh-CN' ? '未模拟按末价计价的退市反事实场景，无法计算敏感性。' : 'The last-close delisting counterfactual was not simulated; sensitivity is unavailable.';
  return typeof reason === 'string' ? reason : '';
}
export function metricName(key: string, locale: ResearchLocale) {
  const zh = locale === 'zh-CN', m = benchMessages[locale];
  const labels: Record<string, string> = {
    total_return: zh ? '总收益率' : 'Total return', max_drawdown: zh ? '最大回撤' : 'Maximum drawdown',
    sharpe: 'Sharpe', excess_return: zh ? '超额收益率' : 'Excess return',
    win_rate: m.winRate, closed_batch_count: m.closedBatchCount, profit_factor: m.netProfitFactor,
  };
  return labels[key.replace(/^oos_/, '')] || key;
}
const fields = Object.values(STRATEGY_GUIDANCE).flatMap(g => [...g.signal, ...g.risk]);
export function parameterName(path: string, locale: ResearchLocale) { const field = fields.find(f => f.path === path); const labels: Record<string, { label: string }> = locale === 'zh-CN' ? strategyCreateZhCN.fields : strategyCreateEnUS.fields; return field ? labels[field.key]?.label || path : path; }
export function parameterValue(path: string, value: unknown, locale: ResearchLocale): string {
  if (Array.isArray(value)) return value.map(v => parameterValue(path, v, locale)).join(' / ');
  if (typeof value === 'boolean') return workspaceMessages[locale][value ? 'yes' : 'no'];
  if (typeof value === 'number') return new Intl.NumberFormat(locale, { ...(fields.find(f => f.path === path)?.kind === 'percent' ? { style: 'percent' as const } : {}), maximumFractionDigits: 6 }).format(value);
  return String(value ?? '—');
}
export function flatten(value: Record<string, unknown>, prefix = ''): Record<string, unknown> { return Object.fromEntries(Object.entries(value).flatMap(([key, v]) => { const path = prefix ? `${prefix}.${key}` : key; return v && typeof v === 'object' && !Array.isArray(v) ? Object.entries(flatten(v as Record<string, unknown>, path)) : [[path, v]]; })); }
export function planChanges(current: ResearchPlan, previous: ResearchPlan | null) {
  if (!previous || !isAdaptiveResearchPlan(current) || !isAdaptiveResearchPlan(previous)) return [];
  const before = flatten({ ...previous.spec, persist_level:previous.spec.persist_level??'summary', algorithm_revision: previous.snapshot.strategy.algorithm_revision, strategy_version: previous.snapshot.strategy.version, universe: previous.snapshot.universe_summary });
  const after = flatten({ ...current.spec, persist_level:current.spec.persist_level??'summary', algorithm_revision: current.snapshot.strategy.algorithm_revision, strategy_version: current.snapshot.strategy.version, universe: current.snapshot.universe_summary });
  return [...new Set([...Object.keys(before), ...Object.keys(after)])].filter(key => JSON.stringify(before[key]) !== JSON.stringify(after[key])).map(key => ({ key, before: before[key], after: after[key] }));
}
export function evidenceHref(e: Pick<ResearchEvidence, 'kind' | 'id' | 'available' | 'status'>) { if (!e.available || e.status === 'sealed') return null; if(e.kind==='study')return `#study-${encodeURIComponent(e.id)}`; return `${ e.kind === 'experiment' ? '/research/experiments' : e.kind === 'strategy' ? '/strategies' : '/backtests'}/${encodeURIComponent(e.id)}`; }
