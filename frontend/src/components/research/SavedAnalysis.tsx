import ResearchMarkdown,{researchLink} from './ResearchMarkdown';
import { Button } from "@/components/workspace/Button";
import {useWorkspaceRouter as useRouter} from '@/components/workspace/WorkspaceTabContext';
import Link from '@/components/workspace/WorkspaceLink';
import {useEffect,useState} from 'react';
import {getTaskAnalysis} from '@/api/research-topics';
import {useI18n} from '@/i18n/provider';
import {flowMessages} from '@/i18n/messages/workbench';
import type {AnalysisPage} from '@/types/research-topics';
import styles from '@/styles/Research.module.css';
export default function SavedAnalysis({analysis}:{analysis:AnalysisPage|null}) {
 const router=useRouter();const {locale}=useI18n(),m=flowMessages[locale];const [offset,setOffset]=useState<number|null>(null),[page,setPage]=useState<AnalysisPage|null>(null),[error,setError]=useState(''),[retry,setRetry]=useState(0);
 useEffect(()=>{setOffset(null);setPage(null);setError('');},[analysis?.task_id]);
 const topicId=analysis?.topic_id,taskId=analysis?.task_id,unavailable=analysis?.unavailable_reason;
 useEffect(()=>{if(offset===null||!topicId||!taskId||unavailable)return;const c=new AbortController();setPage(null);setError('');getTaskAnalysis(topicId,taskId,offset,c.signal).then(p=>{if(!c.signal.aborted)setPage(p);}).catch(e=>{if(!c.signal.aborted)setError(String(e));});return()=>c.abort();},[topicId,taskId,unavailable,offset,retry]);
 if(!analysis)return <p>{m.noAnalysis}</p>;
 if(unavailable)return <p role='alert'>{m.unavailable}: {unavailable}</p>;
 const shown=offset===null?analysis:page;
 return <section className={styles.stack}><h3>{analysis.is_final?m.conclusion:m.analysis}</h3><time>{new Date(analysis.created_at).toLocaleString(locale)}</time>{error?<p role='alert'>{error} <Button type="submit" variant="secondary" className={styles.button} onClick={()=>setRetry(x=>x+1)}>{m.retry}</Button></p>:!shown?<p>{m.loading}</p>:shown.unavailable_reason?<p role='alert'>{m.unavailable}: {shown.unavailable_reason}</p>:<><ResearchMarkdown text={shown.text||m.noAnalysis} topicId={topicId}/><div className={styles.links}>{shown.evidence_refs.map(uri=>{const href=researchLink(uri,topicId);return href?<Link href={`${href}${href.includes('?')?'&':'?'}returnTo=${encodeURIComponent(router.asPath)}`} key={uri}>{m.evidence} → {uri}</Link>:<span key={uri}>{uri}</span>;})}</div>{offset===null?shown.next_offset!==null&&<Button type="submit" variant="secondary" className={styles.button} onClick={()=>setOffset(0)}>{m.full}</Button>:<div className={styles.toolbar}><Button type="submit" variant="secondary" className={styles.button} disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-2000))}>{m.previous}</Button><span>{offset+1}–{shown.next_offset??shown.total} / {shown.total}</span><Button type="submit" variant="secondary" className={styles.button} disabled={shown.next_offset===null} onClick={()=>setOffset(shown.next_offset)}>{m.next}</Button></div>}</>}</section>;
}
