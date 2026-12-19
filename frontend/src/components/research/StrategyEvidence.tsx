import Badge from "@/components/Badge";
import { Button } from "@/components/workspace/Button";
import Link from '@/components/workspace/WorkspaceLink';
import { useCallback } from 'react';
import { getStrategyEvidence } from '@/api/strategies';
import { useResearchQuery } from '@/hooks/useResearchQuery';
import { useI18n } from '@/i18n/provider';
import { researchStatus } from '@/i18n/messages/research';
import type { DashboardStrategyEvidence } from '@/types/dashboard';
import { metricValue } from '@/utils/researchWorkspace';
import styles from '@/styles/Research.module.css';

export function useStrategyEvidence(ids: string[]) {
  const key = ids.join(',');
  const fetcher = useCallback(() => getStrategyEvidence(key.split(',')), [key]);
  return useResearchQuery(fetcher, () => true, Boolean(key));
}
export function StrategyEvidenceSummary({ evidence, compact = false }: { evidence?: DashboardStrategyEvidence; compact?: boolean }) {
  const { locale } = useI18n(); const zh = locale === 'zh-CN';
  if (!evidence) return <p className={styles.muted}>{zh ? '证据暂不可用' : 'Evidence unavailable'}</p>;
  const e = evidence;
  const labels = zh ? { available: '同版本回测可用', missing: '暂无同版本手动回测', configuration_changed: '配置已变化', invalid: '证据不可用' } : { available: 'Same-version backtest available', missing: 'No same-version manual backtest', configuration_changed: 'Configuration changed', invalid: 'Evidence unavailable' };
  if (compact) return <Badge tone={e.evidence_status === 'available' ? 'neutral' : 'warning'}>{labels[e.evidence_status]}</Badge>;
  const matches = zh ? { none: '无候选来源', matched: '当前版本条件匹配', historical: '历史来源，当前条件已变化', unknown: '来源身份尚不足以核验当前版本' } : { none: 'No candidate source', matched: 'Current-version conditions match', historical: 'Historical source; current conditions changed', unknown: 'Insufficient identity to verify the current version' };
  return <div className={styles.small}>
    <p><strong>{zh ? '研究证据' : 'Research evidence'}</strong> · {labels[e.evidence_status]}</p>
    {e.backtest_id && <p><Link href={`/backtests/${e.backtest_id}`}>{zh ? '手动回测' : 'Manual backtest'} →</Link> · {e.window_start ?? '—'} — {e.window_end ?? '—'}</p>}
    {e.evidence_status === 'available' && <p>{zh ? '收益' : 'Return'} {metricValue('total_return', e.total_return, locale)} · Sharpe {metricValue('sharpe', e.sharpe, locale)} · {zh ? '回撤' : 'Drawdown'} {metricValue('max_drawdown', e.max_drawdown, locale)} · {zh ? '交易' : 'Trades'} {e.trade_count ?? '—'}</p>}
    {e.source_match !== 'none' && <><p>{zh ? '产生此策略的候选来源' : 'Candidate that produced this strategy'}: {matches[e.source_match]}</p>{e.source_topic_id && <Link href={`/research/${e.source_topic_id}?tab=evidence`}>{e.source_topic_title || e.source_topic_id}</Link>}{e.experiment_id && <p><Link href={`/research/experiments/${e.experiment_id}`}>{zh ? '来源实验' : 'Source experiment'} →</Link></p>}<p>{zh ? '来源验证记录' : 'Source verification record'}: {e.verification_status ? researchStatus(e.verification_status, locale) : '—'}{e.source_match !== 'matched' && ` · ${zh ? '不代表当前版本已验证' : 'Does not validate the current version'}`}</p>{e.verification_run_id && <Link href={`/backtests/${e.verification_run_id}`}>{zh ? '复核验证回测' : 'Inspect verification run'} →</Link>}</>}
    {e.issues.length > 0 && <p className={styles.error}>{e.issues.map(issue => ({ sealed_holdout: zh ? '证据处于封存窗口' : 'Evidence window is sealed', verification_unavailable: zh ? '验证回测不可用' : 'Verification run unavailable', invalid_configuration: zh ? '配置无效' : 'Invalid configuration', invalid_metrics: zh ? '指标无效' : 'Invalid metrics', invalid_research_evidence: zh ? '研究记录无效' : 'Invalid research record' }[issue] || issue)).join(' · ')}</p>}
  </div>;
}
export default function StrategyEvidencePanel({ strategyId }: { strategyId: string }) {
  const { locale } = useI18n(); const query = useStrategyEvidence([strategyId]);
  return <section className={styles.panel} aria-label={locale === 'zh-CN' ? '策略证据' : 'Strategy evidence'}>{query.error && <p role='alert' className={styles.error}>{query.error}</p>}{query.loading && !query.data ? <p>{locale === 'zh-CN' ? '正在读取证据…' : 'Loading evidence…'}</p> : <StrategyEvidenceSummary evidence={query.data?.items[0]} />}<Button type="submit" variant="secondary" className={styles.button} disabled={query.loading} onClick={() => void query.refresh()}>{locale === 'zh-CN' ? '刷新证据' : 'Refresh evidence'}</Button></section>;
}
