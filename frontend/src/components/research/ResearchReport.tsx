import { Button } from "@/components/workspace/Button";
import {useWorkspaceRouter as useRouter} from '@/components/workspace/WorkspaceTabContext';
import Link from '@/components/workspace/WorkspaceLink';
import { useEffect, useState } from 'react';
import { getReportSection } from '@/api/research';
import { useI18n } from '@/i18n/provider';
import { researchStatus } from '@/i18n/messages/research';
import { reportLabel, reportMessages } from '@/i18n/messages/research-report';
import type { ReportField, ReportSection, ReportSource } from '@/types/research';
import styles from '@/styles/Research.module.css';
import reportStyles from '@/styles/ResearchReport.module.css';

const percentFields = new Set(['totalReturn', 'maxDrawdown', 'excessReturn', 'inSampleReturn', 'outOfSampleReturn', 'outMinusIn', 'baseReturn', 'stressReturn', 'decay', 'returnDifference', 'total_return', 'max_drawdown', 'excess_return']);

export default function ResearchReport({ id, source = 'report' }: { id: string; source?: ReportSource }) {
  const { locale } = useI18n(), m = reportMessages[locale];
  const [open, setOpen] = useState(false);
  return <div className={styles.stack}>
    <Button variant="secondary" type='button' className={styles.button} aria-expanded={open} onClick={() => setOpen(value => !value)}>{source === 'report' ? (open ? m.close : m.open) : m[source]}</Button>
    {open && <ReportChapter id={id} source={source} />}
  </div>;
}

function ReportChapter({ id, source }: { id: string; source: ReportSource }) {
  const router=useRouter();
  const { locale } = useI18n(), m = reportMessages[locale];
  const [path, setPath] = useState<string[]>([]), [pages, setPages] = useState([0]);
  const [data, setData] = useState<ReportSection | null>(null), [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  const offset = pages[pages.length - 1];
  useEffect(() => {
    const controller = new AbortController();
    setData(null); setError('');
    getReportSection(id, source, path, offset, controller.signal)
      .then(value => { if (!controller.signal.aborted) setData(value); })
      .catch(err => { if (!controller.signal.aborted) setError(err instanceof Error ? err.message : String(err)); });
    return () => controller.abort();
  }, [id, source, path, offset, retry]);
  function navigate(next: string[]) { setData(null); setError(''); setPath(next); setPages([0]); }
  function value(field: ReportField, at: string[]) {
    if (field.kind !== 'value' || field.truncated) return <Button variant="secondary" type='button' className={styles.button} aria-label={`${m.read} ${reportLabel(field.key, locale)}`} onClick={() => navigate(at)}>{m.read} · {field.total.toLocaleString(locale)} {field.truncated ? m.text : m.items}</Button>;
    if (field.value === null) return m.missing;
    if (typeof field.value === 'boolean') return field.value ? m.yes : m.no;
    if (typeof field.value === 'number') return new Intl.NumberFormat(locale, { maximumFractionDigits: 4, ...(percentFields.has(field.key) ? { style: 'percent' } : {}) }).format(field.value);
    if (field.key === 'status') return researchStatus(field.value, locale);
    const prefix = ['backtestRunId', 'runId'].includes(field.key) ? '/backtests' : ['experimentId', 'parentExperimentId'].includes(field.key) ? '/research/experiments' : ['strategyId', 'promotedStrategyId'].includes(field.key) ? '/strategies' : null;
    return prefix && /^[0-9a-f-]{36}$/i.test(field.value) ? <Link href={{pathname:`${prefix}/${field.value}`,query:{returnTo:router.asPath}}} title={field.value}>{m.read} → {field.value.slice(0, 8)}</Link> : field.value;
  }
  return <section className={styles.stack} aria-label={m[source]}>
    <p className={styles.muted}>{m.hint}</p>
    <nav aria-label={m.chapters} className={styles.toolbar}>
      <Button variant="secondary" type='button' className={styles.button} onClick={() => navigate([])}>{m[source]}</Button>
      {path.map((part, index) => <Button variant="secondary" type='button' className={styles.button} key={index} onClick={() => navigate(path.slice(0, index + 1))}>{/^\d+$/.test(part) ? `#${Number(part) + 1}` : reportLabel(part, locale)}</Button>)}
      {path.length > 0 && <Button variant="secondary" type='button' className={styles.button} onClick={() => navigate(path.slice(0, -1))}>{m.back}</Button>}
    </nav>
    {error ? <div role='alert'><p>{error}</p><Button variant="secondary" type='button' className={styles.button} onClick={() => setRetry(n => n + 1)}>{m.retry}</Button></div> : !data ? <p role='status'>{m.loading}</p> : <>
      <div className={styles.toolbar} aria-label={m.chapters}><span role='status'>{data.total === 0 ? 0 : data.offset + 1}–{data.next_offset ?? data.total} / {data.total.toLocaleString(locale)} {data.kind === 'text' ? m.text : m.items}</span>
        <Button variant="secondary" type='button' className={styles.button} disabled={pages.length === 1} onClick={() => { setData(null); setPages(values => values.slice(0, -1)); }}>{m.previous}</Button>
        <Button variant="secondary" type='button' className={styles.button} disabled={data.next_offset === null} onClick={() => { if (data.next_offset !== null) { const next = data.next_offset; setPages(values => [...values, next]); setData(null); } }}>{m.next}</Button>
      </div>
      {data.kind === 'text' || data.kind === 'value' ? <p className={styles.prose}>{String(data.value ?? m.missing)}</p> : !data.items.length ? <p>{m.empty}</p> : data.kind === 'object' ? <dl className={`${styles.metrics} ${reportStyles.chapters}`}>
        {data.items.map(item => <div key={item.key} className={typeof item.value === 'string' && item.value.length > 80 ? reportStyles.narrative : undefined}><dt>{reportLabel(item.key, locale)}</dt><dd className={styles.prose}>{value(item, [...path, item.key])}</dd></div>)}
      </dl> : <div className={styles.tableScroll}><table className={`${styles.table} ${reportStyles.table}`}><thead><tr><th>#</th><th>{path.length ? reportLabel(path[path.length - 1], locale) : m.details}</th></tr></thead><tbody>
        {data.items.map(item => <tr key={item.key}><th scope='row'>{Number(item.key) + 1}</th><td>{item.fields.length ? <><dl className={styles.metrics}>{item.fields.map(field => <div key={field.key}><dt>{reportLabel(field.key, locale)}</dt><dd className={styles.prose}>{value(field, [...path, item.key, field.key])}</dd></div>)}</dl><Button variant="secondary" type='button' className={styles.button} onClick={() => navigate([...path, item.key])}>{m.details} · {item.total} {m.fields}</Button></> : <span className={styles.prose}>{value(item, [...path, item.key])}</span>}</td></tr>)}
      </tbody></table></div>}

    </>}
  </section>;
}
