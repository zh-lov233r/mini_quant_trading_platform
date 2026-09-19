import ProjectHome, {ProjectNavigation} from '@/components/research/ProjectHome';
import Link from 'next/link';
import { useRouter } from 'next/router';
import { useCallback, useEffect, useState } from 'react';
import AppShell from '@/components/AppShell';
import ResearchCreateForm from '@/components/research/ResearchCreateForm';
import { WorkspaceDialog } from '@/components/workspace/WorkspaceDialog';
import { useI18n } from '@/i18n/provider';
import { researchMessages, workspaceMessages } from '@/i18n/messages/research';
import { listResearchTopics, type ResearchQuery } from '@/api/research-topics';
import { useResearchQuery } from '@/hooks/useResearchQuery';
import { nextAction, phaseText } from '@/utils/researchWorkspace';
import { pageOffset, queryText, researchView } from '@/utils/researchNavigation';
import styles from '@/styles/Research.module.css';

function ResearchPreview({ view }: { view: 'running' | 'completed' }) {
  const { locale } = useI18n(); const m = researchMessages[locale]; const w = workspaceMessages[locale];
  const fetcher = useCallback(() => listResearchTopics({ view, limit: 3 }), [view]);
  const query = useResearchQuery(fetcher, () => false);
  return <section className={styles.panel}><div className={styles.toolbar}><h2>{view === 'running' ? w.running : locale === 'zh-CN' ? '最新结论' : 'Latest conclusions'}</h2><Link href={`/research?view=${view}`}>{m.all} →</Link></div>
    {query.error && <p role='alert' className={styles.error}>{query.error}</p>}
    {!query.data ? <p>{m.loading}</p> : !query.data.items.length ? <p className={styles.muted}>{m.empty}</p> : query.data.items.map(topic => <Link key={topic.id} className={styles.card} href={`/research/${topic.id}${view === 'completed' ? '?tab=conclusion' : ''}`}><div className={styles.rowBody}><strong>{topic.title || topic.question}</strong><p className={styles.small}>{view === 'completed' ? topic.conclusion_preview?.text || (locale === 'zh-CN' ? '尚无保存的结论' : 'No saved conclusion') : `${nextAction(topic.summary.next_action, locale)} · ${topic.summary.budget.completed} / ${topic.summary.budget.allocated}`}</p>{topic.conclusion_preview && <time className={styles.small}>{new Date(topic.conclusion_preview.created_at).toLocaleString(locale)}</time>}</div></Link>)}
  </section>;
}
function ResearchHomePage() {
  const { locale, messages } = useI18n(); const m = researchMessages[locale], w = workspaceMessages[locale]; const router = useRouter();
  const view = researchView(router.query.view), offset = pageOffset(router.query.offset), q = queryText(router.query.q).slice(0, 200);
  const [search, setSearch] = useState(q), [creating, setCreating] = useState(false);
  useEffect(() => setSearch(q), [q]);
  useEffect(() => { if (router.isReady && router.query.create === '1') setCreating(true); }, [router.isReady, router.query.create]);
  const sourceType = router.query.source_type === 'strategy' || router.query.source_type === 'backtest' ? router.query.source_type : undefined;
  const sourceId = queryText(router.query.source_id);
  const unassigned=router.query.mode==='unassigned';
  const fetcher = useCallback(() => listResearchTopics({ unassigned, limit: 20, offset, q, view, ...(sourceType && sourceId ? { source_type: sourceType, source_id: sourceId } : {}) }), [offset, q, view, sourceType, sourceId, unassigned]);
  const query = useResearchQuery(fetcher, () => view === 'completed', router.isReady);
  function navigate(next: ResearchQuery) { void router.push({ pathname: '/research', query: { mode:unassigned?'unassigned':'topics', ...(sourceType && sourceId ? { source_type: sourceType, source_id: sourceId } : {}), view, q, offset, ...next } }, undefined, { shallow: true, scroll: false }); }
  return <AppShell title={messages.nav.research} subtitle={locale === 'zh-CN' ? '继续研究、检查证据，决定下一步。' : 'Continue research, inspect evidence, and decide the next step.'} actions={<WorkspaceDialog triggerLabel={m.create} title={m.create} size='form' triggerTone='primary' open={creating} onOpenChange={setCreating}><ResearchCreateForm source={sourceType && sourceId ? { type: sourceType, id: sourceId } : undefined} /></WorkspaceDialog>}>
    <div className={styles.stack}>
      <ProjectNavigation/>
      <div className={styles.previewGrid}><ResearchPreview view='running' /><ResearchPreview view='completed' /></div>
      <section className={styles.panel}><div className={styles.stack}>
        <div className={styles.toolbar}>{(['attention', 'running', 'completed', 'all'] as const).map(v => <button className={styles.button} aria-pressed={view === v} key={v} onClick={() => navigate({ view: v, offset: 0 })}>{w[v]}</button>)}<button className={styles.button} disabled={query.loading} onClick={() => void query.refresh()}>{m.refresh}</button></div>
        <form className={styles.toolbar} onSubmit={e => { e.preventDefault(); navigate({ q: search.trim(), offset: 0 }); }}><input className={`${styles.input} ${styles.search}`} aria-label={w.search} placeholder={w.search} maxLength={200} value={search} onChange={e => setSearch(e.target.value)} /><button className={styles.button}>{w.searchAction}</button></form>
        {sourceType && sourceId && <p className={styles.small}>{m.source}: {sourceType} · {sourceId} · <Link href='/research'>{m.all}</Link></p>}
        {query.error && <p role='alert' className={styles.error}>{query.error}</p>}
        <p aria-live='polite'>{query.data?.total ?? 0} {w.total}</p>
        {!query.data ? <p>{query.error ? w.unavailable : m.loading}</p> : !query.data.items.length ? <div><p>{q || view !== 'all' || sourceId ? w.noMatches : m.empty}</p><button className={styles.button} onClick={() => setCreating(true)}>{m.create}</button></div> : <div>{query.data.items.map(topic => <Link className={styles.card} key={topic.id} href={`/research/${topic.id}`}><div className={styles.rowBody}><strong>{topic.title || topic.question}</strong>{topic.summary.source.id && <p className={styles.small}>{m.source}: {topic.summary.source.name} · v{topic.summary.source.version}{topic.summary.source.available === false && ` · ${w.unavailable}`}</p>}<p>{w.next}: {nextAction(topic.summary.next_action, locale)}</p>{topic.summary.block_reason && <p className={styles.error}>{topic.summary.block_reason}</p>}<p className={styles.small}>{w.finished}: {topic.summary.budget.completed} / {topic.summary.budget.allocated} · {w.failed}: {topic.summary.budget.failed} · {new Date(topic.updated_at).toLocaleString(locale)}</p></div><span className={styles.badge}>{phaseText(topic.summary.phase, locale)}</span></Link>)}</div>}
        <div className={styles.footer}><button className={styles.button} disabled={!offset || query.loading} onClick={() => navigate({ offset: Math.max(0, offset - 20) })}>{m.previous}</button><span>{Math.floor(offset / 20) + 1}</span><button className={styles.button} disabled={!query.data || offset + query.data.items.length >= query.data.total || query.loading} onClick={() => navigate({ offset: offset + 20 })}>{m.next}</button></div>
      </div></section>
    </div>
  </AppShell>;
}

export default function ResearchEntry(){const router=useRouter();return router.query.mode==='topics'||router.query.mode==='unassigned'||router.query.view||router.query.source_id||router.query.create ? <ResearchHomePage/> : <ProjectHome/>;}
