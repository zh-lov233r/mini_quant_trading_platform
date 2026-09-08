import Link from 'next/link';
import { useRouter } from 'next/router';
import { useCallback, useRef, useState } from 'react';
import AppShell from '@/components/AppShell';
import { useI18n } from '@/i18n/provider';
import { researchMessages, workspaceMessages } from '@/i18n/messages/research';
import { createResearchTopic, listResearchTopics, ResearchQuery } from '@/api/research-topics';
import { useResearchQuery } from '@/hooks/useResearchQuery';
import { nextAction, phaseText } from '@/utils/researchWorkspace';
import styles from '@/styles/Research.module.css';
export default function ResearchHomePage() {
  const { locale } = useI18n(); const m = researchMessages[locale], w = workspaceMessages[locale]; const router = useRouter();
  const [question, setQuestion] = useState(''), [search, setSearch] = useState(''), [q, setQ] = useState(''), [view, setView] = useState<ResearchQuery['view']>('all'), [offset, setOffset] = useState(0), [busy, setBusy] = useState(false), [error, setError] = useState(''); const key = useRef<string>(), locked = useRef(false);
  const sourceType = router.query.source_type === 'strategy' || router.query.source_type === 'backtest' ? router.query.source_type : undefined; const sourceId = typeof router.query.source_id === 'string' ? router.query.source_id : undefined;
  const fetcher = useCallback(() => listResearchTopics({ limit: 20, offset, q, view, source_type: sourceType, source_id: sourceId }), [offset, q, view, sourceType, sourceId]);
  const query = useResearchQuery(fetcher, () => view === 'completed', router.isReady);
  return <AppShell title={m.title} subtitle={m.subtitle}><div className={styles.stack}>
    <form className={styles.panel} onSubmit={async e => { e.preventDefault(); if (locked.current) return; locked.current = true; setBusy(true); setError(''); try { key.current ||= crypto.randomUUID(); const topic = await createResearchTopic({ question }, key.current); await router.push(`/research/${topic.id}`); } catch (err) { setError(err instanceof Error ? err.message : String(err)); } finally { setBusy(false); locked.current = false; } }}>
      <label className={styles.label}>{m.question}<textarea className={styles.input} value={question} onChange={e => { setQuestion(e.target.value); key.current = undefined; }} required maxLength={4000} placeholder={m.placeholder} /></label><p><button className={styles.button} disabled={busy || !question.trim()}>{busy ? m.creating : m.create}</button></p>
    </form>{(error || query.error) && <p role='alert' className={styles.error}>{error || query.error}</p>}
    <section className={styles.panel}><div className={styles.stack}><div className={styles.toolbar}>{(['attention', 'running', 'completed', 'all'] as const).map(v => <button className={styles.button} aria-pressed={view === v} key={v} onClick={() => { setView(v); setOffset(0); }}>{w[v]}</button>)}<button className={styles.button} disabled={query.loading} onClick={() => void query.refresh()}>{m.refresh}</button></div>
      <form className={styles.toolbar} onSubmit={e => { e.preventDefault(); setQ(search.trim()); setOffset(0); }}><input className={`${styles.input} ${styles.search}`} aria-label={w.search} placeholder={w.search} maxLength={200} value={search} onChange={e => setSearch(e.target.value)} /><button className={styles.button}>{w.searchAction}</button></form>
      {sourceType && sourceId && <p className={styles.small}>{m.source}: {sourceType} · {sourceId} · <Link href='/research'>{m.all}</Link></p>}
      <p aria-live='polite'>{query.data?.total ?? 0} {w.total}</p>
      {!query.data ? <p>{m.loading}</p> : !query.data.items.length ? <p>{q || view !== 'all' || sourceId ? w.noMatches : m.empty}</p> : <div className={styles.cards}>{query.data.items.map(topic => <Link className={styles.card} key={topic.id} href={`/research/${topic.id}`}><div className={styles.rowBody}><strong>{topic.question}</strong>{topic.summary.source.id && <p className={styles.small}>{m.source}: {topic.summary.source.name} · v{topic.summary.source.version}{topic.summary.source.available === false && ` · ${w.unavailable}`}</p>}<p>{w.next}: {nextAction(topic.summary.next_action, locale)}</p>{topic.summary.block_reason && <p className={styles.error}>{topic.summary.block_reason}</p>}<p className={styles.small}>{w.finished}: {topic.summary.budget.completed} / {topic.summary.budget.allocated} · {w.failed}: {topic.summary.budget.failed} · {new Date(topic.updated_at).toLocaleString(locale)}</p></div><span className={styles.badge}>{phaseText(topic.summary.phase, locale)}</span></Link>)}</div>}
    </div></section><div className={styles.footer}><button className={styles.button} disabled={!offset || query.loading} onClick={() => setOffset(Math.max(0, offset - 20))}>{m.previous}</button><button className={styles.button} disabled={!query.data || offset + query.data.items.length >= query.data.total || query.loading} onClick={() => setOffset(offset + 20)}>{m.next}</button></div>
  </div></AppShell>;
}
