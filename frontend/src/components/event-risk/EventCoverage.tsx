import {useCallback, useState, type FormEvent} from 'react';
import {Button} from '@/components/workspace/Button';
import {useI18n} from '@/i18n/provider';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {eventRiskMessages} from '@/i18n/messages/event-risk';
import {checkEventCoverage, createEventCoverage, listEventCoverage, reviewEventCoverage} from '@/api/event-risk';
import type {CoverageSummary} from '@/types/event-risk';
import {CoverageEditor} from './EventRiskForms';
import {EventReview, EventSourceEvidence} from './EventReview';
import {useRiskMutation} from './useRiskMutation';
import styles from '@/styles/Research.module.css';

export function CoverageCheck() {
  const {locale} = useI18n(), m = eventRiskMessages[locale];
  const [data, setData] = useState<CoverageSummary | null>(null), mutation = useRiskMutation();
  async function check(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); const values = new FormData(e.currentTarget); setData(null);
    const result = await mutation.run('coverage-check', async () => {
      const ids = String(values.get('ids') ?? '').split(/[\s,]+/).filter(Boolean).map(Number);
      if (!ids.length || ids.some(id => !Number.isSafeInteger(id) || id <= 0)) throw new Error(m.invalidIds);
      return checkEventCoverage([...new Set(ids)], String(values.get('start')), String(values.get('end')));
    });
    if (result) setData(result);
  }
  return <section className={styles.stack}><h2>{m.check}</h2><p className={styles.muted}>{m.checkNote}</p><form className={styles.stack} onSubmit={e => void check(e)}><label className={styles.label}>{m.checkIds}<input name="ids" className={styles.searchInput} required placeholder="3280"/></label><div className={styles.previewGrid}><label className={styles.label}>{m.coverageStart}<input className={styles.searchInput} name="start" type="date" required/></label><label className={styles.label}>{m.coverageEnd}<input className={styles.searchInput} name="end" type="date" required/></label></div><Button type="submit" disabled={mutation.busy}>{mutation.busy ? m.loading : m.check}</Button></form>
    {mutation.error && <p role="alert" className={styles.error}>{mutation.error}</p>}
    {data && <><strong role="status">{data.qualified ? m.qualified : m.blocked}</strong><dl className={styles.metrics}>{(['unknown', 'covered_no_event', 'known_events'] as const).map(state => <div key={state}><dt>{m[state]}</dt><dd>{data.counts[state] ?? 0}</dd></div>)}</dl><div className={styles.tableScroll}><table className={styles.table}><thead><tr><th>{m.symbol}</th><th>{m.coverage}</th><th>{m.events}</th></tr></thead><tbody>{data.items.map(item => <tr key={item.instrument_id}><td>{item.symbol || `#${item.instrument_id}`}</td><td>{m[item.state]}</td><td>{item.event_count}</td></tr>)}</tbody></table></div></>}
  </section>;
}

export default function EventCoverage() {
  const {locale} = useI18n(), m = eventRiskMessages[locale];
  const [creating, setCreating] = useState(false), [offset, setOffset] = useState(0), mutation = useRiskMutation();
  const query = useResearchQuery(useCallback(() => listEventCoverage(offset), [offset]), () => true);
  return <section className={styles.stack}><div className={styles.toolbar}><h2>{m.coverage}</h2><Button onClick={() => setCreating(!creating)} disabled={mutation.busy}>{m.newCoverage}</Button></div><p className={styles.muted}>{m.coverageNote}</p>
    {(query.error || mutation.error) && <p role="alert" className={styles.error}>{mutation.error || query.error}</p>}
    {creating && <CoverageEditor busy={mutation.busy} onCancel={() => setCreating(false)} onSave={async value => {const result = await mutation.run(JSON.stringify(['coverage', value]), key => createEventCoverage(value, key)); if (result) {setCreating(false); await query.refresh();}}}/>}
    {query.loading && !query.data && <p role="status">{m.loading}</p>}
    {query.data?.items.map(item => <details key={item.id} className={styles.panel}><summary>{item.symbol || `#${item.instrument_id}`} · {item.date_start} — {item.date_end} · {m[item.status]}</summary><p className={styles.prose}>{item.note}</p>{item.sources.map((source, i) => <EventSourceEvidence source={source} key={i}/>)}<EventReview key={`${item.id}:${item.status}`} item={item} busy={mutation.busy} onReview={async (decision, reason) => {const result = await mutation.run(JSON.stringify(['review-coverage', item.id, item.status, decision, reason]), key => reviewEventCoverage(item, decision, reason, key)); if (result) await query.refresh();}}/></details>)}
    {query.data && <div className={styles.toolbar}><span>{query.data.total ? `${m.count}: ${query.data.total}` : m.empty}</span><Button disabled={!offset} onClick={() => setOffset(Math.max(0, offset - 20))}>{m.previous}</Button><Button disabled={offset + 20 >= query.data.total} onClick={() => setOffset(offset + 20)}>{m.next}</Button></div>}<Button disabled={query.loading} onClick={() => void query.refresh()}>{m.refresh}</Button>
  </section>;
}
