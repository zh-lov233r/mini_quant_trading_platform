import {useCallback, useState} from 'react';
import {Button} from '@/components/workspace/Button';
import {SelectControl} from '@/components/workspace/SelectControl';
import {useI18n} from '@/i18n/provider';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {eventRiskMessages} from '@/i18n/messages/event-risk';
import {createRiskEvent, editRiskEvent, getRiskEvent, importRiskEvents, listRiskEvents, reviewRiskEvent} from '@/api/event-risk';
import type {EventStatus, EventType} from '@/types/event-risk';
import {EventEditor} from './EventRiskForms';
import {EventReview, EventSourceEvidence} from './EventReview';
import {useRiskMutation} from './useRiskMutation';
import styles from '@/styles/Research.module.css';

function EventDetails({id, onChange}: {id: string; onChange: () => Promise<unknown>}) {
  const {locale} = useI18n(), m = eventRiskMessages[locale];
  const query = useResearchQuery(useCallback(() => getRiskEvent(id), [id]), () => true);
  const [editing, setEditing] = useState(false), mutation = useRiskMutation();
  const current = query.data?.revisions.find(r => r.revision === query.data?.current_revision);
  return <div className={styles.stack}>
    {(query.error || mutation.error) && <p className={styles.error} role="alert">{mutation.error || query.error}</p>}
    {query.loading && !query.data && <p role="status">{m.loading}</p>}
    {current && <><Button disabled={mutation.busy} onClick={() => setEditing(!editing)}>{m.edit}</Button>
      {editing && <EventEditor key={current.revision} initial={current} busy={mutation.busy} onCancel={() => setEditing(false)} onSave={async value => {
        const {instrument_id: _instrument, event_type: _type, ...content} = value;
        const result = await mutation.run(JSON.stringify(['edit', id, current.revision, content]), key => editRiskEvent(id, current.revision, content, key));
        if (result) {setEditing(false); await Promise.all([query.refresh(), onChange()]);}
      }}/>}</>}
    {query.data && <div className={styles.stack}><h3>{m.history}</h3>{query.data.revisions.map(revision => <details key={revision.id} className={styles.panel} open={revision.revision === query.data?.current_revision}>
      <summary>v{revision.revision} · {m[revision.status]} · {revision.title}</summary>
      <p>{revision.symbol || `#${revision.instrument_id}`} · {m[revision.event_type]} · {m[revision.lifecycle]}</p>
      <p>{revision.earliest_date} — {revision.latest_date} · {m[revision.date_precision]}{revision.actual_date && ` · ${m.actual}: ${revision.actual_date}`}</p>
      <EventSourceEvidence source={revision}/><EventReview key={`${revision.id}:${revision.status}`} item={revision} busy={mutation.busy} onReview={async (decision, reason) => {
        const result = await mutation.run(JSON.stringify(['review', revision.id, revision.status, decision, reason]), key => reviewRiskEvent(revision, decision, reason, key));
        if (result) await Promise.all([query.refresh(), onChange()]);
      }}/>
    </details>)}</div>}
  </div>;
}

export default function EventRegistry() {
  const {locale} = useI18n(), m = eventRiskMessages[locale];
  const [q, setQ] = useState(''), [search, setSearch] = useState(''), [status, setStatus] = useState<EventStatus | ''>(''), [eventType, setEventType] = useState<EventType | ''>(''), [offset, setOffset] = useState(0);
  const [creating, setCreating] = useState(false), [opened, setOpened] = useState(''), [batch, setBatch] = useState(''), [batchMessage, setBatchMessage] = useState('');
  const mutation = useRiskMutation();
  const query = useResearchQuery(useCallback(() => listRiskEvents({q: search, status: status || undefined, event_type: eventType || undefined, offset}), [search, status, eventType, offset]), () => true);
  async function importBatch() {
    setBatchMessage('');
    const result = await mutation.run(`import:${batch}`, async key => {
      const value: unknown = JSON.parse(batch);
      if (!Array.isArray(value) || !value.length || value.length > 100) throw new Error(m.jsonError);
      return importRiskEvents(value, key);
    });
    if (result) {setBatchMessage(`${m.imported}: ${result.length}`); setBatch(''); await query.refresh();}
  }
  return <section className={styles.stack}><div className={styles.toolbar}><h2>{m.events}</h2><Button disabled={mutation.busy} onClick={() => setCreating(!creating)}>{m.newEvent}</Button></div>
    {(query.error || mutation.error) && <p className={styles.error} role="alert">{mutation.error || query.error}</p>}
    {creating && <EventEditor busy={mutation.busy} onCancel={() => setCreating(false)} onSave={async value => {
      const result = await mutation.run(JSON.stringify(['create', value]), key => createRiskEvent(value, key));
      if (result) {setCreating(false); setOpened(result.event_id); await query.refresh();}
    }}/>}
    <form className={styles.toolbar} onSubmit={e => {e.preventDefault(); setSearch(q); setOffset(0);}}>
      <input className={styles.searchInput} aria-label={m.search} placeholder={m.search} value={q} onChange={e => setQ(e.target.value)}/><Button type="submit">{m.search}</Button>
      <SelectControl density="compact" aria-label={m.all} value={status} onValueChange={v => {
        if (v === '' || v === 'pending_review' || v === 'approved' || v === 'rejected' || v === 'withdrawn') {setStatus(v); setOffset(0);}
      }} options={[{value: '', label: m.all}, ...(['pending_review', 'approved', 'rejected', 'withdrawn'] as const).map(value => ({value, label: m[value]}))]}/>
      <SelectControl density="compact" aria-label={m.filterType} value={eventType} onValueChange={v => {
        if (v === '' || v === 'clinical_result' || v === 'regulatory_decision') {setEventType(v); setOffset(0);}
      }} options={[{value: '', label: m.allTypes}, ...(['clinical_result', 'regulatory_decision'] as const).map(value => ({value, label: m[value]}))]}/>
    </form>
    {query.loading && !query.data && <p role="status">{m.loading}</p>}
    {query.data?.items.map(event => <article className={styles.panel} key={event.event_id}><div className={styles.toolbar}><Button variant="ghost" aria-expanded={opened === event.event_id} onClick={() => setOpened(opened === event.event_id ? '' : event.event_id)}>{event.symbol || `#${event.instrument_id}`} · {event.title}</Button><span>{m[event.status]} · v{event.revision}</span></div><p>{m[event.event_type]} · {event.earliest_date} — {event.latest_date}</p>{opened === event.event_id && <EventDetails id={event.event_id} onChange={query.refresh}/>}</article>)}
    {opened && !query.data?.items.some(event => event.event_id === opened) && <EventDetails key={opened} id={opened} onChange={query.refresh}/>}
    {query.data && <div className={styles.toolbar}><span>{query.data.total ? `${m.count}: ${query.data.total}` : m.empty}</span><Button disabled={!offset} onClick={() => setOffset(Math.max(0, offset - 20))}>{m.previous}</Button><Button disabled={offset + 20 >= query.data.total} onClick={() => setOffset(offset + 20)}>{m.next}</Button></div>}
    <Button disabled={query.loading} onClick={() => void query.refresh()}>{m.refresh}</Button>
    <details className={styles.panel}><summary>{m.import}</summary><p className={styles.muted}>{m.importNote}</p><label className={styles.label}>{m.import}<textarea className={styles.input} value={batch} onChange={e => setBatch(e.target.value)} spellCheck={false}/></label><Button disabled={mutation.busy || !batch.trim()} onClick={() => void importBatch()}>{m.import}</Button>{batchMessage && <p role="status">{batchMessage}</p>}</details>
  </section>;
}
