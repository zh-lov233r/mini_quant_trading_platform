import { DateRange } from '@/components/workspace/DateRange';
import { Button } from "@/components/workspace/Button";
import ResearchReport from './ResearchReport';
import Link from '@/components/workspace/WorkspaceLink';
import { useWorkspaceRouter as useRouter } from '@/components/workspace/WorkspaceTabContext';
import { useI18n } from '@/i18n/provider';
import { researchStatus } from '@/i18n/messages/research';
import type { ExperimentCandidate, ExperimentRound, ExperimentTrial, ResearchExperiment } from '@/types/research';
import { researchPathMessages } from '@/i18n/messages/research-paths';
import { baselineMetricDelta, compareTrialGroups, recordValue } from '@/utils/researchComparison';
import { flatten, metricName, metricValue, parameterName, parameterValue } from '@/utils/researchWorkspace';
import styles from '@/styles/Research.module.css';

export default function CandidateComparison({ experiment, candidates, rounds, trials, sample, cost, onReference, baselineCandidates = [] }: {
  experiment: ResearchExperiment; candidates: ExperimentCandidate[]; rounds: ExperimentRound[]; trials: ExperimentTrial[];
  baselineCandidates?: ExperimentCandidate[]; sample: string; cost: string; onReference?: (id: string) => void;
}) {
  const { locale } = useI18n(); const zh = locale === 'zh-CN'; const router = useRouter();
  const m = researchPathMessages[locale];
  const baselineIds = new Set(baselineCandidates.map(c => c.id));
  const baselineTrials = trials.filter(t => t.candidateId && baselineIds.has(t.candidateId));
  const base = flatten(recordValue(experiment.runManifest.baseParams));
  const parameters = [...new Set(candidates.flatMap(c => Object.keys(flatten(c.overrides))))].sort();
  const groups = compareTrialGroups(trials, candidates.map(c => c.id), sample, cost);
  const metrics = ['oos_total_return', 'oos_sharpe', 'oos_max_drawdown'];
  function runLink(runId: string, label: string) { return <Link href={{ pathname: `/backtests/${runId}`, query: { returnTo: router.asPath } }}>{label} →</Link>; }
  return <section className={styles.panel} aria-label={zh ? '候选并排比较' : 'Candidate comparison'}>
    <h2>{zh ? '候选并排比较' : 'Candidate comparison'}</h2><p className={styles.muted}>{m.baselineNote}</p>
    <p className={styles.muted}>{zh ? '以下为后端保存的指标与排名。首列仅作视觉参照，完成或排名第一不代表验证通过。' : 'Metrics and ranks are stored backend results. The first column is a visual reference; completion or rank one does not establish validation.'}</p>
    <div className={styles.contextBar}><span>{zh ? '冻结策略版本' : 'Frozen strategy version'}: {String(experiment.runManifest.strategyVersion ?? '—')}</span><span>{zh ? '算法版本' : 'Algorithm revision'}: {String(experiment.runManifest.algorithmRevision ?? '—')}</span><span>{zh ? '实验' : 'Experiment'}: {String(experiment.spec.name)}</span></div>
    <ResearchReport id={experiment.id} source='spec'/><ResearchReport id={experiment.id} source='manifest'/>
    <div className={styles.tableScroll} tabIndex={0} role='region' aria-label={zh ? '横向滚动比较表' : 'Scrollable comparison table'}><table className={`${styles.table} ${styles.comparison}`}><thead><tr><th>{zh ? '维度' : 'Dimension'}</th>{candidates.map((c, i) => <th key={c.id} className={i === 0 ? styles.reference : ''}>R{rounds.find(r => r.id === c.roundId)?.ordinal ?? '—'} · {c.isBaseline ? m.baseline : `${m.candidate} ${c.ordinal + 1}`}{onReference && <p><Button type="button" variant="secondary" className={styles.button} disabled={i === 0} onClick={() => onReference(c.id)}>{i === 0 ? (zh ? '参照列' : 'Reference') : (zh ? '设为参照' : 'Use as reference')}</Button></p>}</th>)}</tr></thead><tbody>
      <tr><th>Pareto {zh ? '排名' : 'rank'}</th>{candidates.map(c => <td key={c.id}>{c.paretoRank ?? '—'}</td>)}</tr>
      {metrics.map(key => <tr key={key}><th>{zh ? '样本外 ' : 'OOS '}{metricName(key, locale)}</th>{candidates.map(c => <td key={c.id}>{metricValue(key, c.aggregateMetrics[key], locale)}</td>)}</tr>)}
      {parameters.map(path => <tr key={path}><th>{parameterName(path, locale)}<p className={styles.small}>{zh ? '冻结基线' : 'Frozen baseline'}: {parameterValue(path, base[path], locale)}</p></th>{candidates.map(c => { const value = flatten(c.params)[path]; return <td key={c.id} className={JSON.stringify(value) !== JSON.stringify(base[path]) ? styles.changed : ''}>{parameterValue(path, value, locale)}</td>; })}</tr>)}
      <tr><th>{zh ? '完成 / 失败 / 取消 / 其他' : 'Completed / Failed / Cancelled / Other'}</th>{candidates.map(c => { const own = trials.filter(t => t.candidateId === c.id); return <td key={c.id}>{['completed', 'failed', 'cancelled'].map(s => own.filter(t => t.status === s).length).join(' / ')} / {own.filter(t => !['completed', 'failed', 'cancelled'].includes(t.status)).length}</td>; })}</tr>
      <tr><th>{zh ? '验证证据' : 'Verification evidence'}</th>{candidates.map(c => { const v = recordValue(c.aggregateMetrics.verification); return <td key={c.id}>{typeof v.status === 'string' ? researchStatus(v.status, locale) : '—'}<p>{typeof v.runId === 'string' && !v.deletedAt ? runLink(v.runId, zh ? '验证回测' : 'Verification run') : v.deletedAt ? (zh ? '已删除' : 'Deleted') : (zh ? '无可用链接' : 'No available link')}</p></td>; })}</tr>
      {groups.map(([key, group]) => { const first = group[0]; return <tr key={key}><th>{first.sampleKind === 'in_sample' ? (zh ? '样本内' : 'In sample') : first.sampleKind === 'out_of_sample' ? (zh ? '样本外' : 'Out of sample') : first.sampleKind}<p><DateRange start={first.windowStart} end={first.windowEnd} /></p><p>{first.costScenario}</p><span className={styles.small}>{Object.entries(first.costConfig).map(([k, v]) => `${parameterName(k, locale)}: ${String(v)}`).join(' · ')}</span></th>{candidates.map(c => { const own = group.filter(t => t.candidateId === c.id); return <td key={c.id}>{!own.length ? (zh ? '缺失试验' : 'Missing trial') : own.map(t => <div key={t.id}><strong>{researchStatus(t.status, locale)}</strong>{['total_return', 'sharpe', 'max_drawdown', 'trade_count'].map(metric => <p key={metric}>{metric === 'trade_count' ? (zh ? '交易数' : 'Trades') : metricName(metric, locale)}: {metricValue(metric, t.metrics[metric], locale)}</p>)}{!c.isBaseline && <p className={styles.small}>{m.baselineDelta}: {baselineMetricDelta(t, baselineTrials, 'total_return') === null ? m.missingBaseline : metricValue('total_return', baselineMetricDelta(t, baselineTrials, 'total_return'), locale)}</p>}{t.backtestRunId ? runLink(t.backtestRunId, zh ? '复盘回测' : 'Inspect backtest') : <span>{t.backtestDeletedAt ? (zh ? '已删除' : 'Deleted') : (zh ? '暂无回测' : 'No run yet')}</span>}{t.errorMessage && <p className={styles.error}>{t.errorMessage}</p>}</div>)}</td>; })}</tr>; })}
    </tbody></table></div>{!groups.length && <p>{zh ? '当前筛选下没有试验，不代表指标为零。' : 'No trials match these filters; missing metrics are not zero.'}</p>}
  </section>;
}
