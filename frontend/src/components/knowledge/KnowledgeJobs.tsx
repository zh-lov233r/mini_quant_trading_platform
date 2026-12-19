import {useCallback,useState} from 'react';
import Link from '@/components/workspace/WorkspaceLink';
import {Button} from '@/components/workspace/Button';
import {getKnowledgeJobs,controlKnowledgeJob} from '@/api/knowledge';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {useI18n} from '@/i18n/provider';
import {knowledgeMessages} from '@/i18n/messages/knowledge';
import styles from '@/styles/Research.module.css';
import {knowledgeBlockReason} from '@/utils/knowledge';

export default function KnowledgeJobs({projectId}:{projectId?:string}){
 const {locale}=useI18n(),m=knowledgeMessages[locale];
 const [offset,setOffset]=useState(0),[busy,setBusy]=useState(''),[error,setError]=useState('');
 const query=useResearchQuery(useCallback(()=>getKnowledgeJobs(offset,projectId),[offset,projectId]),data=>data.items.every(job=>['paused','completed','failed'].includes(job.status)));
 async function control(id:string,action:'pause'|'resume'|'retry'){setBusy(id);setError('');try{await controlKnowledgeJob(id,action);await query.refresh();}catch(err){setError(String(err));}finally{setBusy('');}}
 return <section className={styles.stack}><h2>{m.jobs}</h2>{(error||query.error)&&<p role='alert'>{error||query.error}</p>}{query.loading&&!query.data&&<p role='status'>{m.loading}</p>}
 {query.data?.items.map(job=><article className={styles.panel} key={job.id}><div className={styles.toolbar}><strong>{job.title}</strong><span>{m[job.status]}</span><span>{job.kind}</span></div><p>{m.coverage}: {job.completed_steps} / {job.total_steps} · {job.coverage_note}</p><progress aria-label={m.coverage} max={Math.max(1,job.total_steps)} value={job.completed_steps}/><p>{m.knownTokens}: {job.usage.total_tokens.toLocaleString(locale)} · {m.maxTurns}: {job.usage.turns} · {m.unknownUsage}: {job.usage.unknown_turns}</p>{job.block_reason&&<p role='status'>{knowledgeBlockReason(job.block_reason,locale)}</p>}
 <div className={styles.toolbar}>{job.needs_call_reconciliation===true&&<Button disabled={!!busy} onClick={()=>void control(job.id,'pause')}>{m.resolveUncertain}</Button>}{['queued','running'].includes(job.status)&&<Button disabled={!!busy} onClick={()=>void control(job.id,'pause')}>{m.pause}</Button>}{job.status==='paused'&&<Button disabled={!!busy} onClick={()=>void control(job.id,'resume')}>{m.resume}</Button>}{job.status==='failed'&&<Button disabled={!!busy} onClick={()=>void control(job.id,'retry')}>{m.retryJob}</Button>}{job.source_topic_id&&<Link href={`/research/${job.source_topic_id}`}>{m.sources}</Link>}{job.item_ids.map(id=><Link key={id} href={`/knowledge?item_id=${id}`}>{m.openItem}</Link>)}</div></article>)}
 {query.data&&!query.data.total&&<p>{m.noJobs}</p>}{query.data&&<div className={styles.toolbar}><Button disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-20))}>{m.previous}</Button><Button disabled={offset+20>=query.data.total} onClick={()=>setOffset(offset+20)}>{m.next}</Button></div>}<Button disabled={query.loading} onClick={()=>void query.refresh()}>{m.retry}</Button>
 </section>;
}
