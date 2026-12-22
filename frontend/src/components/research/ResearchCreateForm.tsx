import { useWorkspaceDomId } from "@/components/workspace/WorkspaceTabContext";
import { useWorkspaceTab, useWorkspaceDirty } from "@/components/workspace/WorkspaceTabContext";
import ResearchMaterials,{pasteMaterialFiles,dropMaterialFiles,type MaterialsHandle,type MaterialsState} from './ResearchMaterials';
import type {ContextItem} from '@/types/research-context';
import {useCallback,useEffect,useRef,useState} from 'react';
import {useWorkspaceRouter as useRouter} from '@/components/workspace/WorkspaceTabContext';
import {Button} from '@/components/workspace/Button';
import Link from '@/components/workspace/WorkspaceLink';
import ResearchTextarea from './ResearchTextarea';
import {getProject,listProjects} from '@/api/research-projects';
import {startResearchDiscussion} from '@/api/research-task-drafts';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import type {ResearchSubjectInput,ResearchSubject} from '@/types/research-task-drafts';
import type {ConfigurationInput} from '@/types/codex';
import {useI18n} from '@/i18n/provider';
import {researchWorkspaceMessages} from '@/i18n/messages/research-workspace';
import {researchStartMessages} from '@/i18n/messages/research-start';
import CodexStartSettings from './CodexStartSettings';
import ResearchSubjects from './ResearchSubjects';
import styles from '@/styles/Research.module.css';
import flow from './ResearchWorkspace.module.css';
export default function ResearchCreateForm({subjects=[],projectId,sourceTopicId,initialContext=[],inlineMaterials=false,onMaterialsPanel}:{inlineMaterials?:boolean;onMaterialsPanel?:(inline:boolean)=>void;initialContext?:ContextItem[];subjects?:ResearchSubject[];projectId?:string;sourceTopicId?:string}){
 const {locale}=useI18n(),m=researchWorkspaceMessages[locale],g=researchStartMessages[locale],router=useRouter();
 const workspaceTab=useWorkspaceTab();
 const domId=useWorkspaceDomId();
 const [question,setQuestion]=useState(''),[configuration,setConfiguration]=useState<ConfigurationInput|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
 useWorkspaceDirty('research-question',!!question.trim());
 const materialsRef=useRef<MaterialsHandle>(null),[materials,setMaterials]=useState<MaterialsState>({references:[],ready:false}),[modalities,setModalities]=useState<string[]|undefined>();
 const request=useRef({payload:'',key:''}),locked=useRef(false),storageKey=`research-start:${projectId||'new'}:${sourceTopicId||''}:${subjects.map(s=>s.id||s.strategy_type||s.description).join(':')}:${initialContext.map(item=>item.reference.id||item.reference.strategy_type).join(':')}`;
 useEffect(()=>{setQuestion(sessionStorage.getItem(storageKey)||'');},[storageKey]);
 const selectedProject=useResearchQuery(useCallback(()=>getProject(projectId!),[projectId]),()=>true,!!projectId),savedProject=selectedProject.data?.project;
 const recent=useResearchQuery(useCallback(()=>listProjects('',false,0,5),[]),()=>true,!projectId);
 const projectValid=!projectId||savedProject?.id===projectId&&!savedProject.archived_at;
 function writeQuestion(value:string){setQuestion(value);sessionStorage.setItem(storageKey,value);}
 async function submit(){
  if(locked.current||!configuration||!projectValid||!question.trim()||!materials.ready)return;locked.current=true;setBusy(true);setError('');
  try{
   const inputSubjects:ResearchSubjectInput[]=subjects.flatMap<ResearchSubjectInput>(subject=>subject.kind==='strategy_type'&&subject.strategy_type?[{kind:'strategy_type' as const,strategy_type:subject.strategy_type}]:subject.kind==='idea'&&subject.description?[{kind:'idea' as const,description:subject.description}]:((subject.kind==='strategy'||subject.kind==='backtest')&&subject.id?[{kind:subject.kind,id:subject.id}]:[]));
   const input={text:question.trim(),configuration,context_references:materials.references,...(sourceTopicId?{source_topic_id:sourceTopicId}:{}),...(projectId?{project_id:projectId}:{}),subjects:inputSubjects},payload=JSON.stringify(input),stored=sessionStorage.getItem(`${storageKey}:request`);
   if(request.current.payload!==payload){request.current={payload,key:stored&&stored.slice(37)===payload?stored.slice(0,36):crypto.randomUUID()};sessionStorage.setItem(`${storageKey}:request`,`${request.current.key}\n${payload}`);}
   const started=await startResearchDiscussion(input,request.current.key);await (workspaceTab ? workspaceTab.replacePage(`/research/projects/${started.project_id}?draft_id=${encodeURIComponent(started.draft_id)}`) : router.push({pathname:`/research/projects/${started.project_id}`,query:{draft_id:started.draft_id}}));
   for(const suffix of ['','request','config','materials'])sessionStorage.removeItem(suffix?`${storageKey}:${suffix}`:storageKey);
  }catch(e){setError(e instanceof Error?e.message:String(e));}finally{locked.current=false;setBusy(false);}
 }
 return <div className={flow.start}>
  <div className={flow.welcome}><span className={flow.eyebrow}>{m.title}</span><h2>{m.empty}</h2><p>{m.intro}</p></div>
  {!!subjects.length&&<><ResearchSubjects subjects={subjects}/><p className={styles.small}>{m.sourceHint}</p></>}
  <div className={flow.startComposer} onDragOver={e=>{if(e.dataTransfer.types.includes('Files'))e.preventDefault();}} onDrop={e=>dropMaterialFiles(e,materialsRef.current)} onPaste={e=>pasteMaterialFiles(e,materialsRef.current)}>
   <ResearchMaterials ref={materialsRef} inlineAllowed={inlineMaterials} onPanelDisplay={onMaterialsPanel} storageKey={storageKey} initialItems={initialContext} onChange={setMaterials} disabled={busy} inputModalities={modalities}/>
   <form data-workspace-dirty-managed id={domId("research-start-form")} onSubmit={e=>{e.preventDefault();void submit();}}><label className={flow.srOnly} htmlFor={domId("research-question")}>{g.question}</label><ResearchTextarea id={domId("research-question")} className={flow.ideaInput} required maxLength={4000} value={question} placeholder={g.questionPlaceholder} disabled={busy} onChange={e=>{const value=e.target.value;if(/(^|\s)@$/.test(value)&&!('isComposing' in e.nativeEvent&&e.nativeEvent.isComposing)){writeQuestion(value.slice(0,-1));materialsRef.current?.openSearch();}else writeQuestion(value);}}/></form>
   <CodexStartSettings storageKey={storageKey} onChange={setConfiguration} onModalitiesChange={setModalities} disabled={busy}/>
   <div className={flow.startFooter}><small>{!projectId?m.projectHelp:g.boundProject+': '+(savedProject?.name||m.loading)}</small><Button type='submit' form={domId("research-start-form")} variant='primary' disabled={busy||!configuration||!projectValid||!question.trim()||!materials.ready}>{busy?g.sending:g.send}</Button></div>
   {(error||selectedProject.error)&&<p role='alert' className={styles.error}>{error||selectedProject.error}</p>}{savedProject?.archived_at&&<p role='alert'>{g.archived}</p>}
  </div>
  <div className={flow.examples}>{m.examples.map((example,index)=><Button variant='ghost' key={example} disabled={busy} onClick={()=>writeQuestion(example)}><span aria-hidden='true'>0{index+1}</span>{example}<span aria-hidden='true'>↗</span></Button>)}</div>
  <p className={flow.footnote}>{m.automatic}</p>
  {recent.error&&<p role='alert'>{recent.error}<Button variant='ghost' onClick={()=>void recent.refresh()}>{locale==='zh-CN'?'重试':'Retry'}</Button></p>}
  {!!recent.data?.items.length&&<section className={flow.recent}><h3>{locale==='zh-CN'?'最近项目':'Recent projects'}</h3>{recent.data.items.slice(0,5).map(item=><Link key={item.id} href={`/research/projects/${item.id}`}><span><strong>{item.name}</strong><small>{item.summary_preview||item.goal}</small></span><time>{new Date(item.last_activity_at).toLocaleDateString(locale)}</time><span aria-hidden='true'>↗</span></Link>)}</section>}
 </div>;
}
