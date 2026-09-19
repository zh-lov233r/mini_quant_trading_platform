import Link from 'next/link';
import { useCallback } from 'react';
import { listResearchTopics } from '@/api/research-topics';
import { useResearchQuery } from '@/hooks/useResearchQuery';
import { useI18n } from '@/i18n/provider';
import { researchMessages, workspaceMessages } from '@/i18n/messages/research';
import { phaseText } from '@/utils/researchWorkspace';
import styles from '@/styles/Research.module.css';
export default function RelatedResearch({ sourceType, sourceId }: { sourceType: 'strategy' | 'backtest'; sourceId: string }) {
  const { locale } = useI18n(); const w = workspaceMessages[locale], m = researchMessages[locale];
  const fetcher = useCallback(() => listResearchTopics({ source_type: sourceType, source_id: sourceId, limit: 5 }), [sourceType, sourceId]);
  const query = useResearchQuery(fetcher, () => true);
  return <details className={styles.panel}><summary>{locale === 'zh-CN' ? '从此来源发起的研究' : 'Research launched from this source'} ({query.data?.total ?? '…'}){query.data?.owner_topic && ` · ${w.owner}`}</summary>{query.error && <p role='alert' className={styles.error}>{query.error}</p>}{query.data?.owner_topic && <p><Link className={styles.button} href={`/research/${query.data.owner_topic.id}`}>{w.owner}: {query.data.owner_topic.title}</Link></p>}{query.data?.items.map(t => <Link className={styles.card} key={t.id} href={`/research/${t.id}`}><strong>{t.question}</strong><span>{phaseText(t.summary.phase, locale)}</span></Link>)}{query.data?.total === 0 && <p>{w.noRelated}</p>}<div className={styles.toolbar}><Link href={`/research?source_type=${sourceType}&source_id=${encodeURIComponent(sourceId)}`}>{m.all}</Link><button className={styles.button} disabled={query.loading} onClick={() => void query.refresh()}>{m.refresh}</button></div></details>;
}
