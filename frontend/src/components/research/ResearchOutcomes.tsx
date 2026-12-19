import { useCallback, useRef, useState } from 'react';
import Link from '@/components/workspace/WorkspaceLink';
import { listResearchOutcomes, integrateResearchOutcome } from '@/api/research-topics';
import { useResearchQuery } from '@/hooks/useResearchQuery';
import { useI18n } from '@/i18n/provider';
import { researchPathMessages } from '@/i18n/messages/research-paths';
import { Button } from '@/components/workspace/Button';
import { Parameters } from './WorkspacePanels';
import { WorkspaceDialog } from '@/components/workspace/WorkspaceDialog';
import OutcomeReview from './OutcomeReview';
import type { ResearchOutcome } from '@/types/research-topics';
import styles from '@/styles/Research.module.css';
export default function ResearchOutcomes({topicId,onChange}:{topicId:string;onChange?:()=>Promise<unknown>}) {
  const {locale}=useI18n(),m=researchPathMessages[locale],fetcher=useCallback(()=>listResearchOutcomes(topicId),[topicId]);
  const query=useResearchQuery(fetcher,()=>true);const [busy,setBusy]=useState(''),[error,setError]=useState(''),[selected,setSelected]=useState<ResearchOutcome|null>(null);const keys=useRef(new Map<string,string>()),locked=useRef(false);
  return <section className={styles.stack}><WorkspaceDialog size='wide' title={m.reviewOutcome} open={!!selected} onOpenChange={open=>{if(!open)setSelected(null);}}>{selected&&<OutcomeReview topicId={topicId} outcome={selected}/>}</WorkspaceDialog><div className={styles.toolbar}><h2>{m.outcomes}</h2><Button type='button' variant='secondary' onClick={()=>void query.refresh()} disabled={query.loading}>{m.refresh}</Button></div>{(error||query.error)&&<p role='alert' className={styles.error}>{error||query.error}</p>}{query.data?.map(outcome=><article className={styles.evidence} key={outcome.id}><strong>{outcome.status==='pending_integration'?m.adopted_pending_integration:m.adopted}</strong><p>{outcome.decision}</p><Button type='button' variant='secondary' onClick={()=>setSelected(outcome)}>{m.reviewOutcome}</Button><details><summary>{m.rules}</summary><Parameters values={outcome.rules}/></details><details><summary>{locale==='zh-CN'?'引用证据':'Cited evidence'}</summary>{outcome.evidence_refs.map(uri=><p key={uri} className={styles.small}>{uri}</p>)}</details>{outcome.strategy_id?<Link href={`/strategies/${outcome.strategy_id}`}>{m.adopted} →</Link>:<><p>{m.integrationNote}</p><Button type='button' variant='primary' disabled={!!busy} onClick={async()=>{if(locked.current)return;locked.current=true;setBusy(outcome.id);setError('');let key=keys.current.get(outcome.id);if(!key){key=crypto.randomUUID();keys.current.set(outcome.id,key);}try{await integrateResearchOutcome(topicId,outcome.id,undefined,key);await query.refresh();await onChange?.();}catch(err){setError(err instanceof Error?err.message:String(err));}finally{setBusy('');locked.current=false;}}}>{busy===outcome.id?m.busy:m.integration}</Button></>}</article>)}</section>;
}
