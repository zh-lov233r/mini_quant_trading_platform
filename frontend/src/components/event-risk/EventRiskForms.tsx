import {useState, type FormEvent} from 'react';
import {Button} from '@/components/workspace/Button';
import {SelectControl} from '@/components/workspace/SelectControl';
import {searchStocks} from '@/api/stock-screening';
import {useI18n} from '@/i18n/provider';
import {eventRiskMessages} from '@/i18n/messages/event-risk';
import type {StockCandidate} from '@/types/stock-screening';
import type {CoverageCreate, EventCreate, EventSource} from '@/types/event-risk';
import styles from '@/styles/Research.module.css';

export function StockChoice({id, label, onSelect, disabled = false}: {id: number | null; label?: string; onSelect: (id: number) => void; disabled?: boolean}) {
  const {locale} = useI18n(), m = eventRiskMessages[locale];
  const [term, setTerm] = useState(''), [items, setItems] = useState<StockCandidate[]>([]), [error, setError] = useState(''), [busy, setBusy] = useState(false);
  async function search() {
    setBusy(true); setError('');
    try {setItems((await searchStocks({market: 'US', query: term}, 0, new AbortController().signal)).items);}
    catch (e) {setError(e instanceof Error ? e.message : String(e));}
    finally {setBusy(false);}
  }
  return <div className={styles.stack}>
    <strong>{m.symbol}: {label || (id ? `#${id}` : '—')}</strong>
    {!disabled && <><div className={styles.toolbar}><input className={styles.searchInput} aria-label={m.stockSearch} placeholder={m.stockSearch} value={term} onChange={e => setTerm(e.target.value)}/><Button disabled={busy || !term.trim()} onClick={() => void search()}>{busy ? m.loading : m.search}</Button></div>
      <div className={styles.toolbar}>{items.map(stock => <Button aria-pressed={stock.instrument_id === id} key={stock.instrument_id} onClick={() => onSelect(stock.instrument_id)}>{stock.ticker} · {stock.name} · #{stock.instrument_id}</Button>)}</div></>}
    {error && <p role="alert" className={styles.error}>{error}</p>}
  </div>;
}

export function SourceFields({initial, prefix = ''}: {initial?: EventSource; prefix?: string}) {
  const {locale} = useI18n(), m = eventRiskMessages[locale];
  const [authority, setAuthority] = useState<string>(initial?.source_authority ?? 'issuer');
  return <fieldset className={styles.panel}><legend>{m.source}</legend><div className={styles.stack}>
    <label className={styles.label}>{m.sourceUrl}<input className={styles.searchInput} name={`${prefix}source_url`} type="url" required pattern="https://.*" maxLength={2048} defaultValue={initial?.source_url}/></label>
    <label className={styles.label}>{m.authority}<SelectControl aria-label={m.authority} name={`${prefix}source_authority`} value={authority} onValueChange={setAuthority}
      options={[{value: 'issuer', label: m.issuer}, {value: 'regulator', label: m.regulator}]}/></label>
    <label className={styles.label}>{m.published}<input className={styles.searchInput} name={`${prefix}source_published_at`} required placeholder="2025-11-06T12:00:00Z" defaultValue={initial?.source_published_at}/></label>
    <p className={styles.muted}>{m.timeNote}</p>
    <label className={styles.label}>{m.excerpt}<textarea className={styles.input} name={`${prefix}source_excerpt`} required maxLength={12000} defaultValue={initial?.source_excerpt}/></label>
  </div></fieldset>;
}

function field(data: FormData, name: string) {return String(data.get(name) ?? '').trim();}
function source(data: FormData, prefix = ''): EventSource {
  return {source_url: field(data, `${prefix}source_url`), source_authority: field(data, `${prefix}source_authority`) === 'regulator' ? 'regulator' : 'issuer', source_published_at: field(data, `${prefix}source_published_at`), source_excerpt: field(data, `${prefix}source_excerpt`)};
}

export function EventEditor({initial, busy, onSave, onCancel}: {initial?: EventCreate; busy: boolean; onSave: (value: EventCreate) => Promise<void>; onCancel: () => void}) {
  const {locale} = useI18n(), m = eventRiskMessages[locale];
  const [instrument, setInstrument] = useState<number | null>(initial?.instrument_id ?? null);
  const [eventType, setEventType] = useState<string>(initial?.event_type ?? 'clinical_result');
  const [datePrecision, setDatePrecision] = useState<string>(initial?.date_precision ?? 'day');
  const [lifecycle, setLifecycle] = useState(initial?.lifecycle ?? 'expected');
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); if (!instrument || busy) return;
    const data = new FormData(e.currentTarget), precision = field(data, 'date_precision');
    await onSave({...source(data), instrument_id: instrument, event_type: initial?.event_type ?? (field(data, 'event_type') === 'regulatory_decision' ? 'regulatory_decision' : 'clinical_result'), title: field(data, 'title'), earliest_date: field(data, 'earliest_date'), latest_date: field(data, 'latest_date'), date_precision: precision === 'month' || precision === 'quarter' ? precision : 'day', lifecycle, actual_date: lifecycle === 'resolved' ? field(data, 'actual_date') : null});
  }
  return <form className={styles.stack} onSubmit={e => void submit(e)}><h3>{initial ? m.edit : m.newEvent}</h3>
    <StockChoice id={instrument} onSelect={setInstrument} disabled={!!initial}/>
    <label className={styles.label}>{m.eventType}<SelectControl aria-label={m.eventType} name="event_type" value={eventType} onValueChange={setEventType} disabled={!!initial}
      options={[{value: 'clinical_result', label: m.clinical_result}, {value: 'regulatory_decision', label: m.regulatory_decision}]}/></label>
    <label className={styles.label}>{m.titleField}<input className={styles.searchInput} name="title" required maxLength={200} defaultValue={initial?.title}/></label>
    <div className={styles.previewGrid}><label className={styles.label}>{m.start}<input className={styles.searchInput} name="earliest_date" type="date" required defaultValue={initial?.earliest_date}/></label><label className={styles.label}>{m.end}<input className={styles.searchInput} name="latest_date" type="date" required defaultValue={initial?.latest_date}/></label></div>
    <label className={styles.label}>{m.precision}<SelectControl aria-label={m.precision} name="date_precision" value={datePrecision} onValueChange={setDatePrecision}
      options={(['day', 'month', 'quarter'] as const).map(value => ({value, label: m[value]}))}/></label><p className={styles.muted}>{m.intervalNote}</p>
    <label className={styles.label}>{m.lifecycle}<SelectControl aria-label={m.lifecycle} value={lifecycle}
      onValueChange={v => {if (v === 'expected' || v === 'resolved' || v === 'cancelled') setLifecycle(v);}}
      options={(['expected', 'resolved', 'cancelled'] as const).map(value => ({value, label: m[value]}))}/></label>
    {lifecycle === 'resolved' && <label className={styles.label}>{m.actual}<input className={styles.searchInput} type="date" name="actual_date" required defaultValue={initial?.actual_date ?? ''}/></label>}
    <SourceFields initial={initial}/><div className={styles.toolbar}><Button variant="primary" type="submit" disabled={busy || !instrument}>{busy ? m.saving : m.save}</Button><Button disabled={busy} onClick={onCancel}>{m.cancel}</Button></div>
  </form>;
}

export function CoverageEditor({busy, onSave, onCancel}: {busy: boolean; onSave: (value: CoverageCreate) => Promise<void>; onCancel: () => void}) {
  const {locale} = useI18n(), m = eventRiskMessages[locale];
  const [instrument, setInstrument] = useState<number | null>(null), [sourceCount, setSourceCount] = useState(1);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); if (!instrument || busy) return;
    const data = new FormData(e.currentTarget);
    await onSave({instrument_id: instrument, date_start: field(data, 'date_start'), date_end: field(data, 'date_end'), note: field(data, 'note'), sources: Array.from({length: sourceCount}, (_, i) => source(data, `${i}_`))});
  }
  return <form className={styles.stack} onSubmit={e => void submit(e)}><h3>{m.newCoverage}</h3><p className={styles.muted}>{m.coverageNote}</p>
    <StockChoice id={instrument} onSelect={setInstrument}/>
    <div className={styles.previewGrid}><label className={styles.label}>{m.coverageStart}<input className={styles.searchInput} name="date_start" type="date" required/></label><label className={styles.label}>{m.coverageEnd}<input className={styles.searchInput} name="date_end" type="date" required/></label></div>
    <label className={styles.label}>{m.note}<textarea className={styles.input} name="note" required maxLength={4000}/></label>
    {Array.from({length: sourceCount}, (_, i) => <SourceFields key={i} prefix={`${i}_`}/>)}
    <div className={styles.toolbar}><Button disabled={busy || sourceCount >= 100} onClick={() => setSourceCount(sourceCount + 1)}>{m.addSource}</Button><Button disabled={busy || sourceCount <= 1} onClick={() => setSourceCount(sourceCount - 1)}>{m.removeSource}</Button></div>
    <div className={styles.toolbar}><Button variant="primary" type="submit" disabled={busy || !instrument}>{busy ? m.saving : m.save}</Button><Button disabled={busy} onClick={onCancel}>{m.cancel}</Button></div>
  </form>;
}
