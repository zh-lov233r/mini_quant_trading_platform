import { Button } from "@/components/workspace/Button";
import Link from '@/components/workspace/WorkspaceLink';
import { useCallback, useEffect, useState } from 'react';
import { listResearchTopics } from '@/api/research-topics';
import { useResearchQuery } from '@/hooks/useResearchQuery';
import { useI18n } from '@/i18n/provider';
import { researchMessages, workspaceMessages } from '@/i18n/messages/research';
import { phaseText } from '@/utils/researchWorkspace';
import styles from '@/styles/Research.module.css';
export default function RelatedResearch({ sourceType, sourceId, linkedOwner }: { linkedOwner?:string|null; sourceType: 'strategy' | 'backtest'; sourceId: string }) {
  const { locale } = useI18n(); const w = workspaceMessages[locale], m = researchMessages[locale];
  const [offset, setOffset] = useState(0);
  useEffect(() => setOffset(0), [sourceType, sourceId]);
  const fetcher = useCallback(() => listResearchTopics({ source_type: sourceType, source_id: sourceId, limit: 5, offset }), [sourceType, sourceId, offset]);
  const query = useResearchQuery(fetcher, () => true);
  if (!query.error && query.data?.total === 0) {
    if (!query.data.owner_topic || query.data.owner_topic.id === linkedOwner) return null;
    return <Link href={`/research/${query.data.owner_topic.id}`}>{w.owner} · {query.data.owner_topic.title}</Link>;
  }
  return <details hidden={!query.data && !query.error} className={styles.panel}><summary>{locale === 'zh-CN' ? '从此来源发起的研究' : 'Research launched from this source'} ({query.data?.total ?? '…'}){query.data?.owner_topic && ` · ${w.owner}`}</summary>{query.error && <p role='alert' className={styles.error}>{query.error}</p>}{query.data?.owner_topic && <p><Link className={styles.button} href={`/research/${query.data.owner_topic.id}`}>{w.owner}: {query.data.owner_topic.title}</Link></p>}{query.data?.items.map(t => <Link className={styles.card} key={t.id} href={`/research/${t.id}`}><strong>{t.question}</strong><span>{phaseText(t.summary.phase, locale)}</span></Link>)}<div className={styles.toolbar}><Button type="button" variant="secondary" disabled={!offset || query.loading} onClick={() => setOffset(Math.max(0, offset - 5))}>{m.previous}</Button><span>{Math.floor(offset / 5) + 1}</span><Button type="button" variant="secondary" disabled={!query.data || offset + 5 >= query.data.total || query.loading} onClick={() => setOffset(offset + 5)}>{m.next}</Button><Button type="submit" variant="secondary" className={styles.button} disabled={query.loading} onClick={() => void query.refresh()}>{m.refresh}</Button></div></details>;
}
