import {useCallback,useRef,useState} from 'react';
import {Button} from '@/components/workspace/Button';
import {SelectControl} from '@/components/workspace/SelectControl';
import {getKnowledgeHistoryCandidates,scanKnowledgeHistory,getKnowledgeConfig} from '@/api/knowledge';
import {listProjects} from '@/api/research-projects';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {useI18n} from '@/i18n/provider';
import {knowledgeMessages} from '@/i18n/messages/knowledge';
import {KnowledgeBudget} from './KnowledgeSettings';
import {historyCandidateSelectable,knowledgeBlockReason} from '@/utils/knowledge';
import styles from '@/styles/Research.module.css';

export default function KnowledgeHistoryScan({onQueued,projectId='',onProjectChange}:{onQueued:()=>void;projectId?:string;onProjectChange:(id:string)=>void}){
 const {locale}=useI18n(),m=knowledgeMessages[locale];
 const [projectSearch,setProjectSearch]=useState(''),[offset,setOffset]=useState(0),[selected,setSelected]=useState<string[]>([]),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const request=useRef({payload:'',key:''});
 const projects=useResearchQuery(useCallback(()=>listProjects(projectSearch),[projectSearch]),()=>true);
 const config=useResearchQuery(useCallback(()=>getKnowledgeConfig(),[]),()=>true);
 const query=useResearchQuery(useCallback(()=>getKnowledgeHistoryCandidates(offset,projectId||undefined),[offset,projectId]),()=>true);
 return <section className={styles.stack}><h2>{m.history}</h2><p>{m.needsReview}</p>
 {config.data&&<KnowledgeBudget value={config.data}/>}
 <div className={styles.toolbar}><input className={styles.searchInput} aria-label={m.selectProject} placeholder={m.selectProject} value={projectSearch} onChange={e=>setProjectSearch(e.target.value)}/><SelectControl aria-label={m.selectProject} value={projectId} onValueChange={value=>{onProjectChange(value);setOffset(0);setSelected([]);}} options={[{value:'',label:m.allProjects},...(projectId&&!projects.data?.items.some(project=>project.id===projectId)?[{value:projectId,label:projectId}]:[]),...(projects.data?.items??[]).map(project=>({value:project.id,label:project.name}))]}/></div>
 {(error||query.error||config.error||projects.error)&&<p role='alert'>{error||query.error||config.error||projects.error}</p>}
 <Button onClick={()=>setSelected(query.data?.items.filter(item=>historyCandidateSelectable(item.status)).map(item=>item.topic_id)??[])}>{m.selectAllPage}</Button>
 {query.data?.items.map(item=><label key={item.topic_id} className={styles.card}><input type='checkbox' checked={selected.includes(item.topic_id)} disabled={!historyCandidateSelectable(item.status)||busy||selected.length>=100&&!selected.includes(item.topic_id)} onChange={e=>setSelected(e.target.checked?[...selected,item.topic_id]:selected.filter(id=>id!==item.topic_id))}/><span>{item.status==='protected'?m.protectedTitle:item.title} · {m[item.status]}{item.unavailable_reason?` · ${knowledgeBlockReason(item.unavailable_reason,locale)}`:''}</span></label>)}
 {query.data&&!query.data.total&&<p>{m.historyEmpty}</p>}
 {query.data&&<div className={styles.toolbar}><Button disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-20))}>{m.previous}</Button><Button disabled={offset+20>=query.data.total} onClick={()=>setOffset(offset+20)}>{m.next}</Button></div>}
 <Button variant='primary' disabled={busy||!selected.length||!config.data?.configured||config.data.paused} onClick={async()=>{setBusy(true);setError('');try{const payload=JSON.stringify([projectId,[...selected].sort()]);if(request.current.payload!==payload)request.current={payload,key:crypto.randomUUID()};await scanKnowledgeHistory(selected,projectId||undefined,request.current.key);setSelected([]);onQueued();}catch(err){setError(String(err));}finally{setBusy(false);}}}>{m.extractSelected} ({selected.length})</Button><Button onClick={()=>{void query.refresh();void config.refresh();}}>{m.retry}</Button>
 </section>;
}
