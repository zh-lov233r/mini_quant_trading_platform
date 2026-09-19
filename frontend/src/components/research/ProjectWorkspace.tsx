import Link from 'next/link';
import {flowMessages,aiLabel} from '@/i18n/messages/workbench';
import {useRouter} from 'next/router';
import {useCallback,useRef,useState} from 'react';
import AppShell from '@/components/AppShell';
import {WorkspaceDialog,WorkspaceConfirmDialog} from '@/components/workspace/WorkspaceDialog';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {useI18n} from '@/i18n/provider';
import {projectMessages} from '@/i18n/messages/projects';
import {getProject,updateProject,getProjectEvidence,getProjectSummaries,selectProjectSummary,summarizeProject} from '@/api/research-projects';
import {listResearchTopics} from '@/api/research-topics';
import type {ChatState} from '@/types/codex';
import {phaseText,nextAction} from '@/utils/researchWorkspace';
import {pageOffset} from '@/utils/researchNavigation';
import {EvidenceCards,SourceIdentity} from './WorkspacePanels';
import CodexChat from './CodexChat';
import ResearchCreateForm from './ResearchCreateForm';
import ProjectForm from './ProjectForm';
import ProjectSummary from './ProjectSummary';
import styles from '@/styles/Research.module.css';
const tabs=['overview','topics','evidence','discussion'] as const;

function TopicList({id,offset,view='all',q=''}:{id:string;offset:number;view?:'all'|'attention'|'running';q?:string}){
 const router=useRouter();const {locale}=useI18n(),m=projectMessages[locale];const fetcher=useCallback(()=>listResearchTopics({project_id:id,limit:20,offset,view,q}),[id,offset,view,q]);const query=useResearchQuery(fetcher,()=>false);
 return <>{query.error&&<p role='alert'>{query.error}</p>}{!query.data?<p>{m.loading}</p>:query.data.items.map(t=><Link className={styles.card} href={{pathname:`/research/${t.id}`,query:{returnTo:router.asPath}}} key={t.id}><div className={styles.rowBody}><strong>{t.title}</strong><p>{nextAction(t.summary.next_action,locale)}</p><p>{t.summary.budget.completed} / {t.summary.budget.allocated}</p></div><span>{phaseText(t.summary.phase,locale)}</span></Link>)}{query.data&&!query.data.items.length&&<p>0 {m.count}</p>}<p>{query.data?.total??0} {m.count}</p><div className={styles.footer}><button className={styles.button} disabled={!offset} onClick={()=>void router.push({pathname:router.pathname,query:{...router.query,offset:Math.max(0,offset-20)}},undefined,{shallow:true})}>{m.previous}</button><button className={styles.button} disabled={!query.data||offset+20>=query.data.total} onClick={()=>void router.push({pathname:router.pathname,query:{...router.query,offset:offset+20}},undefined,{shallow:true})}>{m.next}</button></div></>;
}
function Evidence({id,offset}:{id:string;offset:number}){
 const router=useRouter();const {locale}=useI18n(),m=projectMessages[locale];const fetcher=useCallback(()=>getProjectEvidence(id,offset),[id,offset]);const query=useResearchQuery(fetcher,()=>false);
 return <>{query.error&&<p role='alert'>{query.error}</p>}{!query.data?<p>{m.loading}</p>:query.data.items.map(item=><article className={styles.panel} key={item.topic_id}><h3><Link href={{pathname:`/research/${item.topic_id}`,query:{tab:'conclusion',returnTo:router.asPath}}}>{item.title}</Link></h3><SourceIdentity source={item.source||{}}/><p>{item.conclusion?.text||m.noEvidence}</p><EvidenceCards items={item.evidence}/></article>)}</>;
}
function SummaryHistory({id,onChange}:{id:string;onChange:()=>void}){
 const {locale}=useI18n(),m=projectMessages[locale];const [open,setOpen]=useState(false);const [offset,setOffset]=useState(0),[error,setError]=useState(''),[busy,setBusy]=useState(false);const fetcher=useCallback(()=>getProjectSummaries(id,offset),[id,offset]);const query=useResearchQuery(fetcher,()=>true,open);
 return <details onToggle={e=>setOpen(e.currentTarget.open)}><summary>{m.history}</summary>{(error||query.error)&&<p role='alert'>{error||query.error}</p>}{query.data?.items.map(s=><details key={s.id}><summary>{m.revision} {s.revision}</summary><ProjectSummary summary={s}/><button className={styles.button} disabled={busy||!s.content} onClick={async()=>{setBusy(true);setError('');try{await selectProjectSummary(id,s.id,crypto.randomUUID());onChange();}catch(e){setError(String(e));}finally{setBusy(false);}}}>{m.select}</button></details>)}<div className={styles.footer}><button className={styles.button} disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-10))}>{m.previous}</button><button className={styles.button} disabled={!query.data||offset+10>=query.data.total} onClick={()=>setOffset(offset+10)}>{m.next}</button></div></details>;
}
export default function ProjectWorkspace(){
 const router=useRouter(),{locale}=useI18n(),m=projectMessages[locale];const id=typeof router.query.projectId==='string'?router.query.projectId:'';const tab=tabs.find(t=>t===router.query.tab)||'overview',offset=pageOffset(router.query.offset);
 const view=router.query.view==='attention'?'attention':router.query.view==='running'?'running':'all';const q=typeof router.query.q==='string'?router.query.q:'';
 const [editing,setEditing]=useState(false),[creating,setCreating]=useState(false),[confirm,setConfirm]=useState(false),[error,setError]=useState(''),[busy,setBusy]=useState(false),[chatState,setChatState]=useState<ChatState|null>(null),[expanded,setExpanded]=useState(true);
 const request=useRef({payload:'',key:''});const fetcher=useCallback(()=>getProject(id),[id]);const query=useResearchQuery(fetcher,()=>false,Boolean(id));const p=query.data?.project;
 function navigate(values:Record<string,string|number>){void router.push({pathname:router.pathname,query:{...router.query,...values}},undefined,{shallow:true});}
 async function summarize(){if(!chatState?.config)return;const payload=JSON.stringify([id,chatState.config.id]);if(request.current.payload!==payload)request.current={payload,key:crypto.randomUUID()};setBusy(true);setError('');try{await summarizeProject(id,chatState.config.id,request.current.key);request.current={payload:'',key:''};navigate({tab:'discussion'});await query.refresh();}catch(e){setError(String(e));}finally{setBusy(false);}}
 return <AppShell title={p?.name||m.title} actions={<Link className={styles.button} href='/research'>{m.back}</Link>}><div className={styles.stack}>
 {(error||query.error)&&<p role='alert' className={styles.error}>{error||query.error}</p>}{!p?<p>{m.loading}</p>:<>
 <section className={styles.panel}><div className={styles.toolbar}><span>{p.archived_at?m.archived:m.active}</span><span>{p.topic_count} {m.count}</span><WorkspaceDialog title={m.edit} triggerLabel={m.edit} size='form' open={editing} onOpenChange={setEditing}><ProjectForm key={`${p.id}:${p.revision}`} initial={p} onSave={async(value,key)=>{await updateProject(id,{...value,revision:p.revision,archived:!!p.archived_at},key);setEditing(false);await query.refresh();}}/></WorkspaceDialog><button className={styles.button} onClick={()=>setConfirm(true)}>{p.archived_at?m.restore:m.archive}</button>{!p.archived_at&&<WorkspaceDialog title={m.createTopic} triggerLabel={m.createTopic} size='form' open={creating} onOpenChange={setCreating}><p>{m.scopeNote}</p><ResearchCreateForm projectId={id}/></WorkspaceDialog>}</div><p>{p.goal}</p>{p.archived_at&&<p>{m.archivedNote}</p>}</section>
 <WorkspaceConfirmDialog open={confirm} onOpenChange={setConfirm} title={p.archived_at?m.restore:m.archive} cancelLabel={locale==='zh-CN'?'取消':'Cancel'} confirmLabel={m.save} confirming={busy} onConfirm={async()=>{setBusy(true);setError('');try{await updateProject(id,{name:p.name,goal:p.goal,background:p.background,scope:p.scope,revision:p.revision,archived:!p.archived_at},crypto.randomUUID());setConfirm(false);await query.refresh();}catch(e){setError(String(e));}finally{setBusy(false);}}}>{m.archiveNote}</WorkspaceConfirmDialog>
 <nav className={styles.tabs} aria-label={m.title}>{tabs.map(t=><button className={styles.button} aria-current={tab===t?'page':undefined} key={t} onClick={()=>navigate({tab:t,offset:0})}>{m[t]}</button>)}</nav>
 {tab==='overview'&&<section className={styles.panel}>
 {(['attention','progressing','conclusions'] as const).map(group=><section key={group}><div className={styles.toolbar}><h2>{flowMessages[locale][group]}</h2><button className={styles.button} onClick={()=>navigate({tab:group==='conclusions'?'evidence':'topics',view:group==='attention'?'attention':group==='progressing'?'running':'all',offset:0})}>{flowMessages[locale].all}</button></div>{!query.data?.previews[group].length?<p>{flowMessages[locale].none}</p>:query.data.previews[group].map(topic=><Link className={styles.card} key={topic.id} href={{pathname:`/research/${topic.id}`,query:{...(group==='conclusions'?{tab:'conclusion'}:{}),returnTo:router.asPath}}}><div><strong>{topic.title}</strong><p>{group==='conclusions'?topic.conclusion_preview?.text:topic.summary.block_reason||`${phaseText(topic.summary.phase,locale)} · ${aiLabel(topic.summary.ai_state,locale)}`}</p></div><span>→</span></Link>)}</section>)}
 <h2>{m.summary}</h2><ProjectSummary summary={query.data?.current_summary||null}/><button className={styles.button} disabled={busy||!!p.archived_at||!chatState?.config||['queued','dispatching','running','uncertain'].includes(chatState?.current_turn?.status||'')} onClick={()=>void summarize()}>{m.summarize}</button><SummaryHistory id={id} onChange={()=>void query.refresh()}/>
 <details><summary>{flowMessages[locale].scope}</summary><h3>{m.goal}</h3><p className={styles.prose}>{p.goal}</p><h3>{m.background}</h3><p className={styles.prose}>{p.background||'—'}</p><h3>{m.scope}</h3><p className={styles.prose}>{p.scope||'—'}</p><button className={styles.button} onClick={()=>setEditing(true)}>{m.edit}</button></details></section>}
 {tab==='topics'&&<section className={styles.panel}><div className={styles.toolbar}>{(['all','attention','running'] as const).map(v=><button key={v} className={styles.button} aria-pressed={view===v} onClick={()=>navigate({view:v,offset:0})}>{v==='all'?m.allTopics:v==='attention'?m.pending:m.running}</button>)}</div><form onSubmit={e=>{e.preventDefault();const value=new FormData(e.currentTarget).get('q');navigate({q:typeof value==='string'?value:'',offset:0});}}><label>{locale==='zh-CN'?'搜索课题':'Search topics'}<input key={q} name='q' defaultValue={q} maxLength={200} className={`${styles.input} ${styles.search}`}/></label><button className={styles.button}>{locale==='zh-CN'?'搜索':'Search'}</button></form><TopicList id={id} offset={offset} view={view} q={q}/></section>}
 {tab==='evidence'&&<Evidence id={id} offset={offset}/>}
 {tab==='evidence'&&<div className={styles.footer}><button className={styles.button} disabled={!offset} onClick={()=>navigate({offset:Math.max(0,offset-20)})}>{m.previous}</button><span>{Math.floor(offset/20)+1}</span><button className={styles.button} disabled={offset+20>=p.topic_count} onClick={()=>navigate({offset:offset+20})}>{m.next}</button></div>}
 <div hidden={tab!=='discussion'}><CodexChat key={id} topicId={id} kind='projects' disabled={!!p.archived_at} expanded={tab==='discussion'&&expanded} onExpandedChange={setExpanded} onState={setChatState} onResearchChange={()=>void query.refresh()}/></div>
 </>}</div></AppShell>;
}
