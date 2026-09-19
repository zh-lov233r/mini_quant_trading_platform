import {useRouter} from 'next/router';
import Link from 'next/link';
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
 return <section className={styles.stack}><h3>{analysis.is_final?m.conclusion:m.analysis}</h3><time>{new Date(analysis.created_at).toLocaleString(locale)}</time>{error?<p role='alert'>{error} <button className={styles.button} onClick={()=>setRetry(x=>x+1)}>{m.retry}</button></p>:!shown?<p>{m.loading}</p>:shown.unavailable_reason?<p role='alert'>{m.unavailable}: {shown.unavailable_reason}</p>:<><p className={styles.prose}>{shown.text||m.noAnalysis}</p><div className={styles.links}>{shown.evidence_refs.map(uri=>{const parts=uri.split('/');const prefix=parts[2]==='experiment'?'/research/experiments':parts[2]==='backtest'?'/backtests':parts[2]==='strategy'?'/strategies':'/research';return <Link href={{pathname:`${prefix}/${parts[3]}`,query:{returnTo:router.asPath}}} key={uri}>{m.evidence} → {parts[3]?.slice(0,8)}</Link>;})}</div>{offset===null?shown.next_offset!==null&&<button className={styles.button} onClick={()=>setOffset(0)}>{m.full}</button>:<div className={styles.toolbar}><button className={styles.button} disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-2000))}>{m.previous}</button><span>{offset+1}–{shown.next_offset??shown.total} / {shown.total}</span><button className={styles.button} disabled={shown.next_offset===null} onClick={()=>setOffset(shown.next_offset)}>{m.next}</button></div>}</>}</section>;
}
