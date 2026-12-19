import {useCallback,useState} from 'react';
import Link from '@/components/workspace/WorkspaceLink';
import {useWorkspaceRouter as useRouter} from '@/components/workspace/WorkspaceTabContext';
import {Button,buttonClassName} from '@/components/workspace/Button';
import {WorkspaceDialog} from '@/components/workspace/WorkspaceDialog';
import {useI18n} from '@/i18n/provider';
import {researchContextMessages} from '@/i18n/messages/research-context';
import {listResearchTopics} from '@/api/research-topics';
import {listResearchTaskDrafts} from '@/api/research-task-drafts';
import {getResearchContext,updateResearchContext} from '@/api/research-context';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import type {ContextScope} from '@/types/research-context';
import ProjectSelect from './ProjectSelect';
import styles from '@/styles/Research.module.css';
export default function ResearchLaunchButton({sourceType,sourceId,sourceName,sourceVersion}:{sourceType:'strategy'|'backtest';sourceId:string;sourceName:string;sourceVersion:number}){
 const {locale}=useI18n(),m=researchContextMessages[locale],router=useRouter();
 const [open,setOpen]=useState(false),[project,setProject]=useState<string|null>(null),[offset,setOffset]=useState(0),[choice,setChoice]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const entries=useResearchQuery(useCallback(async()=>{const [drafts,topics]=await Promise.all([listResearchTaskDrafts(project||'',offset),listResearchTopics({project_id:project||'',offset,limit:20})]);return {drafts,topics};},[project,offset]),()=>true,open&&!!project);
 const choices=[...(entries.data?.drafts.items||[]).map(draft=>({key:`draft:${draft.id}`,scope:{kind:'draft',id:draft.id} as ContextScope,title:draft.proposal?.title||draft.initial_text,path:`/research/projects/${project}?draft_id=${draft.id}`})),...(entries.data?.topics.items||[]).filter(topic=>!entries.data?.drafts.items.some(draft=>draft.topic_id===topic.id)).map(topic=>({key:`topic:${topic.id}`,scope:{kind:'topic',id:topic.id} as ContextScope,title:topic.title||topic.question,path:`/research/${topic.id}`}))];
 async function attach(){const item=choices.find(value=>value.key===choice);if(!item)return;setBusy(true);setError('');try{const context=await getResearchContext(item.scope),reference={kind:sourceType,id:sourceId};await updateResearchContext(item.scope,context.revision,[...context.items.map(value=>value.reference).filter(value=>!(value.kind===sourceType&&value.id===sourceId)),reference],crypto.randomUUID());await router.push(item.path);}catch(e){setError(e instanceof Error?e.message:String(e));}finally{setBusy(false);}}
 return <WorkspaceDialog open={open} onOpenChange={setOpen} triggerLabel={m.addToResearch} title={m.addToResearch} size='form'><div className={styles.stack}><p>{sourceName} · v{sourceVersion}</p><Link className={buttonClassName('primary')} href={{pathname:'/research/new',query:{context_kind:sourceType,context_id:sourceId,context_title:sourceName}}}>{m.newResearch}</Link><h3>{m.existingResearch}</h3><ProjectSelect value={project} onChange={value=>{setProject(value);setOffset(0);setChoice('');}}/>{project&&<><label className={styles.label}>{m.chooseResearch}<select className={styles.input} value={choice} onChange={e=>setChoice(e.target.value)}><option value=''>{m.chooseResearch}</option>{choices.map(item=><option key={item.key} value={item.key}>{item.title}</option>)}</select></label><div className={styles.toolbar}><Button disabled={!offset} onClick={()=>{setOffset(Math.max(0,offset-20));setChoice('');}}>{m.previous}</Button><Button disabled={!entries.data||offset+20>=Math.max(entries.data.drafts.total,entries.data.topics.total)} onClick={()=>{setOffset(offset+20);setChoice('');}}>{m.next}</Button></div><Button variant='primary' disabled={busy||!choice} onClick={()=>void attach()}>{m.addToResearch}</Button></>}{(error||entries.error)&&<p role='alert' className={styles.error}>{error||entries.error}</p>}</div></WorkspaceDialog>;
}
