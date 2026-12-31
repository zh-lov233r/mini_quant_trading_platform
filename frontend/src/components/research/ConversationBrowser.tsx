import {useCallback,useEffect,useState} from 'react';
import {listConversations,listProjects} from '@/api/research-projects';
import {Button} from '@/components/workspace/Button';
import {WorkspaceDialog} from '@/components/workspace/WorkspaceDialog';
import {SelectControl} from '@/components/workspace/SelectControl';
import Link from '@/components/workspace/WorkspaceLink';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {useI18n} from '@/i18n/provider';
import {projectMessages} from '@/i18n/messages/projects';
import {researchNavigationMessages} from '@/i18n/messages/research-navigation';
import {conversationHref} from '@/utils/researchNavigation';
import {navigationStatus} from '@/utils/researchNavigationStatus';
import type {ResearchProject} from '@/types/research-projects';
import type {MembershipTarget} from './TopicProject';
import ResearchStatusDot from './ResearchStatusDot';
import styles from './ResearchNavigation.module.css';

export function QueryError({message,retry}:{message:string;retry:()=>void}) {
  const {locale}=useI18n();
  return <p role="alert">{message} <Button variant="ghost" onClick={retry}>{researchNavigationMessages[locale].retry}</Button></p>;
}

export function Pagination({offset,total,limit=20,onChange}:{offset:number;total:number;limit?:number;onChange:(offset:number)=>void}) {
  const {locale}=useI18n(),p=projectMessages[locale];
  if(!offset&&total<=limit)return null;
  return <div className={styles.actions}>
    <Button disabled={!offset} onClick={()=>onChange(Math.max(0,offset-limit))}>{p.previous}</Button>
    <small>{Math.floor(offset/limit)+1} / {Math.max(1,Math.ceil(total/limit))}</small>
    <Button disabled={offset+limit>=total} onClick={()=>onChange(offset+limit)}>{p.next}</Button>
  </div>;
}

function ProjectMatches({q,archived,onChoose,onOpen}:{q:string;archived:boolean;onChoose:(project:ResearchProject)=>void;onOpen:()=>void}){
  const {locale}=useI18n(),n=researchNavigationMessages[locale],p=projectMessages[locale];
  const [offset,setOffset]=useState(0);
  const projects=useResearchQuery(useCallback(()=>listProjects(q,archived,offset,5),[q,archived,offset]),()=>true);
  if(projects.error)return <QueryError message={projects.error} retry={projects.refresh}/>;
  if(!projects.data?.total)return null;
  return <section>
    <h3>{archived?n.archived:p.projects}</h3>
    {projects.data.items.map(project=><div key={project.id} className={styles.match}>
      <Link href={`/research/projects/${project.id}`} onClick={onOpen}>{project.name}</Link>
      <Button variant="ghost" onClick={()=>onChoose(project)}>{n.all}</Button>
    </div>)}
    <Pagination total={projects.data.total} offset={offset} limit={5} onChange={setOffset}/>
  </section>;
}

export default function ConversationBrowser({projects,onMove,triggerLabel,initialView='all'}:{
  projects?:ResearchProject[];onMove?:(target:MembershipTarget)=>void;triggerLabel?:string;initialView?:'all'|'attention';
}) {
  const {locale}=useI18n(),n=researchNavigationMessages[locale],p=projectMessages[locale];
  const [open,setOpen]=useState(false),[text,setText]=useState(''),[q,setQ]=useState('');
  const [scope,setScope]=useState('all'),[chosen,setChosen]=useState<ResearchProject>();
  const [archived,setArchived]=useState(false),[offset,setOffset]=useState(0);
  const [view,setView]=useState<keyof typeof n.views>(initialView);
  const available=useResearchQuery(useCallback(()=>listProjects('',archived,0,10),[archived]),()=>true,open&&!projects);
  const choices=projects??available.data?.items??[];
  const options=chosen&&!choices.some(item=>item.id===chosen.id)?[chosen,...choices]:choices;
  useEffect(()=>{
    const timer=window.setTimeout(()=>{setQ(text.trim());setOffset(0);},250);
    return ()=>window.clearTimeout(timer);
  },[text]);
  const query=useResearchQuery(useCallback(()=>{
    const params={q,view,include_archived:archived,offset,limit:20};
    return listConversations(scope==='independent'?{...params,independent_only:true}:
      {...params,project_id:scope==='all'?undefined:scope});
  },[scope,q,archived,offset,view]),()=>true,open,{refreshOnVisible:true});
  function changeScope(value:string) {
    setScope(value);
    setChosen(options.find(item=>item.id===value));
    setOffset(0);
  }
  function choose(project:ResearchProject) {
    setChosen(project);setScope(project.id);setOffset(0);setText('');setQ('');
  }
  const close=()=>setOpen(false);
  return <WorkspaceDialog title={n.all} triggerLabel={triggerLabel??n.all} open={open} onOpenChange={setOpen} size="form">
    <div className={styles.browser}>
      <input type="search" aria-label={n.search} placeholder={n.placeholder} maxLength={200}
        value={text} onChange={e=>setText(e.target.value)}/>
      <div className={styles.filters}>
        <SelectControl aria-label={n.scope} value={scope} onValueChange={changeScope}
          options={[{value:'all',label:n.all},{value:'independent',label:n.independent},
            ...options.filter(item=>archived||!item.archived_at).map(project=>({value:project.id,label:project.name}))]}/>
        <SelectControl aria-label={n.status} value={view} onValueChange={value=>{
          if(value==='all'||value==='attention'||value==='running'||value==='completed')setView(value);
          setOffset(0);
        }} options={Object.entries(n.views).map(([value,label])=>({value,label}))}/>
        <label><input type="checkbox" checked={archived} onChange={e=>{
          setArchived(e.target.checked);setOffset(0);
          if(!e.target.checked&&chosen?.archived_at)changeScope('all');
        }}/>{n.includeArchived}</label>
      </div>
      {scope==='all'&&q&&<>
        <ProjectMatches key={q} q={q} archived={false} onChoose={choose} onOpen={close}/>
        {archived&&<ProjectMatches key={`archived:${q}`} q={q} archived onChoose={choose} onOpen={close}/>}
      </>}
      <section aria-live="polite">
        {query.loading&&<p role="status">{p.loading}</p>}
        {query.error&&<QueryError message={query.error} retry={query.refresh}/>}
        {query.data&&!query.data.items.length&&<p>{q?n.noMatches:n.noConversations}</p>}
        {query.data?.items.map(item=><div key={item.entry_id} className={styles.match}>
          <Link href={conversationHref(item)} data-research-entry={item.entry_id} onClick={close}>
            <strong>{item.title}</strong>
            <small>{item.project_name||n.independent}{item.archived?` · ${p.archived}`:''} · <ResearchStatusDot notice={item.notice}/> {navigationStatus(item.notice,locale)}</small>
            {item.snippet&&<span>{item.snippet}</span>}
          </Link>
          {onMove&&!item.current_project_id&&!item.archived&&<Button variant="ghost" onClick={()=>{close();onMove(item);}}>{n.move}</Button>}
        </div>)}
      </section>
      {query.data&&<Pagination offset={offset} total={query.data.total} onChange={setOffset}/>}
    </div>
  </WorkspaceDialog>;
}
