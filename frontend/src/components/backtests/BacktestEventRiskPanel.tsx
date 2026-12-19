import {useCallback, useState} from 'react';
import {getBacktestEventRisk} from '@/api/backtests';
import {Button} from '@/components/workspace/Button';
import {EventSourceEvidence} from '@/components/event-risk/EventReview';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {useI18n} from '@/i18n/provider';
import {eventRiskMessages} from '@/i18n/messages/event-risk';
import type {BacktestEventRiskSummary} from '@/types/backtest';
import styles from '@/styles/Research.module.css';

function FrozenEvents({runId}: {runId: string}) {
  const {locale} = useI18n(), m = eventRiskMessages[locale];
  const [offset, setOffset] = useState(0);
  const query = useResearchQuery(useCallback(() => getBacktestEventRisk(runId, offset), [runId, offset]), () => true);
  return <div className={styles.stack}>
    {query.error && <p className={styles.error} role="alert">{query.error}</p>}{query.loading && !query.data && <p role="status">{m.loading}</p>}
    {query.data?.items.map(event => <article key={event.id} className={styles.evidence}><strong>{event.symbol || `#${event.instrument_id}`} · {event.title} · v{event.revision}</strong><p>{m[event.event_type]} · {event.earliest_date} — {event.latest_date} · {m[event.date_precision]} · {m[event.lifecycle]}</p>{event.actual_date && <p>{m.actual}: {event.actual_date}</p>}<EventSourceEvidence source={event}/><p className={styles.small}>{m.hash}: {event.source_sha256}</p></article>)}
    {query.data && <div className={styles.toolbar}><span>{m.count}: {query.data.total}</span><Button disabled={!offset} onClick={() => setOffset(Math.max(0, offset - 20))}>{m.previous}</Button><Button disabled={offset + 20 >= query.data.total} onClick={() => setOffset(offset + 20)}>{m.next}</Button></div>}
    {query.error && <Button disabled={query.loading} onClick={() => void query.refresh()}>{m.refresh}</Button>}
  </div>;
}

export default function BacktestEventRiskPanel({runId, risk}: {runId: string; risk: BacktestEventRiskSummary}) {
  const {locale} = useI18n(), m = eventRiskMessages[locale], zh = locale === 'zh-CN';
  const [opened, setOpened] = useState(false);
  return <section className={styles.panel} aria-label={m.policy}><h2>{m.policy} · {risk.policy.version}</h2><p>{m.policyNote}</p>
    <dl className={styles.metrics}><div><dt>{m.coverage}</dt><dd>{risk.coverage_qualified ? m.qualified : m.blocked} · {risk.covered_instruments}</dd></div><div><dt>{zh ? '阻止的买入信号' : 'Blocked entry signals'}</dt><dd>{risk.blocked_entries ?? '—'}</dd></div><div><dt>{zh ? '事件退出信号' : 'Event exit signals'}</dt><dd>{risk.exit_signals ?? '—'}</dd></div></dl>
    <p className={styles.muted}>{zh ? '以下为本次运行冻结的事件修订；登记库的后续修订或撤回不会改写此报告。信号次数不等于成交次数。' : 'These event revisions were frozen for this run. Later registry edits or withdrawals do not rewrite this report. Signal counts are not fill counts.'}</p>
    <details open={opened} onToggle={e => setOpened(e.currentTarget.open)}><summary>{zh ? '查看冻结事件与来源' : 'View frozen events and sources'}</summary><p className={styles.small}>Context SHA256: {risk.context_sha256}<br/>Snapshot SHA256: {risk.snapshot_sha256}</p>{opened && <FrozenEvents runId={runId}/>}</details>
  </section>;
}
