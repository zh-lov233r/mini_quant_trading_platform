import TopicOrigin from './TopicOrigin';
import {useCallback,useEffect,useRef,useState} from 'react';
import {Button,buttonClassName} from '@/components/workspace/Button';
import {WorkspaceDialog} from '@/components/workspace/WorkspaceDialog';
import Link from '@/components/workspace/WorkspaceLink';
import {useWorkspaceRouter} from '@/components/workspace/WorkspaceTabContext';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {createProject,listProjects,listConversations} from '@/api/research-projects';
import {useI18n} from '@/i18n/provider';
import {projectMessages} from '@/i18n/messages/projects';
import {researchWorkspaceMessages} from '@/i18n/messages/research-workspace';
import {researchNavigationMessages} from '@/i18n/messages/research-navigation';
import {conversationHref} from '@/utils/researchNavigation';
import {navigationStatus,type ResearchNotice} from '@/utils/researchNavigationStatus';
import type {ResearchProject,ResearchNavigationItem} from '@/types/research-projects';
import type {MembershipTarget} from './TopicProject';
import ConversationBrowser,{Pagination,QueryError} from './ConversationBrowser';
import ProjectForm from './ProjectForm';
import ResearchStatusDot from './ResearchStatusDot';
import styles from './ResearchNavigation.module.css';

type Entry=MembershipTarget & {creation_origin?:ResearchNavigationItem["creation_origin"];entry_id:string;notice?:ResearchNotice};
type Navigation={
  selected?:ResearchProject;current?:Entry;revision:number;
  recent:{ids:string[];storageError:boolean};onMove:(target:MembershipTarget)=>void;
};

function ConversationRow({item,active,onMove,projectName}:{item:Entry;active:boolean;projectName?:string|null;onMove?:Navigation['onMove']}) {
  const {locale}=useI18n(),n=researchNavigationMessages[locale];
  const status=item.notice?navigationStatus(item.notice,locale):'';
  const label=[item.title,projectName,status].filter(Boolean).join(' · ');
  return <div className={styles.row}>
    <Link data-research-entry={item.entry_id} aria-label={label} title={label} aria-current={active?'page':undefined}
      className={styles.item} href={conversationHref(item)}>
      <strong>{item.title}</strong>
      {item.topic_id&&item.creation_origin&&<TopicOrigin id={item.topic_id} origin={item.creation_origin}/>}
      <ResearchStatusDot notice={item.notice}/>
      {status&&<small aria-hidden="true">{status}</small>}
    </Link>
    {onMove&&!item.current_project_id&&<button type="button" className={styles.icon} title={n.move}
      aria-label={`${n.move} · ${item.title}`} onClick={()=>onMove(item)}>⋯</button>}
    <span className={styles.fullTitle} aria-hidden="true">{label}</span>
  </div>;
}

type Branch={
  project:ResearchProject;current?:Entry;live:Map<string,ResearchNavigationItem>;
};

function ProjectConversations({project,current,live,offset=0,previous=[]}:Branch & {offset?:number;previous?:string[]}) {
  const {locale}=useI18n(),n=researchNavigationMessages[locale],m=researchWorkspaceMessages[locale];
  const [more,setMore]=useState(false);
  const archived=!!project.archived_at;
  const query=useResearchQuery(useCallback(()=>listConversations({
    project_id:project.id,include_archived:archived,offset,limit:8
  }),[project.id,archived,offset]),()=>true,true,{refreshOnVisible:true});
  const page=query.data;
  const items=(page?.items||[]).map(item=>live.get(item.entry_id)||item)
    .filter(item=>item.current_project_id===project.id&&!previous.includes(item.entry_id));
  const pin=current&&offset===0&&!items.some(item=>item.entry_id===current.entry_id);
  const seen=[...previous,...items.map(item=>item.entry_id)];
  if(pin)seen.push(current.entry_id);
  return <>
    {pin&&page&&<p>{n.outside}</p>}
    {pin&&<ConversationRow item={current} active/>}
    {query.loading&&!page&&<p role="status">{m.loading}</p>}
    {query.error&&<QueryError message={query.error} retry={query.refresh}/>}
    {!current&&page&&!page.total&&<p>{n.noConversations}</p>}
    {items.map(item=><ConversationRow key={item.entry_id} item={item} active={item.entry_id===current?.entry_id}/>)}
    {page&&offset+page.limit<page.total&&(more?
      <ProjectConversations project={project} live={live} current={current} offset={offset+page.limit} previous={seen}/>:
      <Button variant="ghost" onClick={()=>setMore(true)}>{m.more}</Button>)}
  </>;
}

function ProjectBranch({project,current,live,selected,locate,revision}:Branch & {selected:boolean;locate:number;revision:number}) {
  const {locale}=useI18n(),n=researchNavigationMessages[locale];
  const [open,setOpen]=useState(selected);
  useEffect(()=>{if(selected)setOpen(true);},[selected,locate]);
  const title=project.navigation_title&&project.navigation_title!==project.name?
    `${project.name} · ${project.navigation_title}`:project.name;
  return <div data-project-id={project.id} className={styles.folder}>
    <button type="button" aria-expanded={open} aria-label={title} title={title}
      className={styles.disclosure} onClick={()=>setOpen(value=>!value)}>
      <span aria-hidden="true">{open?'▾':'▸'}</span><strong>{project.name}</strong>
    </button>
    {!project.archived_at&&<Link className={styles.icon} href={`/research/new?project_id=${project.id}`}
      title={n.inProject} aria-label={`${n.inProject} · ${project.name}`}>＋</Link>}
    <Link className={styles.icon} href={`/research/projects/${project.id}`} aria-current={selected&&!current?'page':undefined}
      title={n.manage} aria-label={`${n.manage} · ${project.name}`}>↗</Link>
    {open&&<div className={styles.children}>
      <ProjectConversations key={revision} project={project} current={current} live={live}/>
    </div>}
  </div>;
}

function useProjectPage(archived:boolean,enabled:boolean,selected:ResearchProject|undefined,revision:number) {
  const [offset,setOffset]=useState(0);
  const query=useResearchQuery(useCallback(()=>listProjects('',archived,offset,10),[archived,offset]),()=>true,enabled,{refreshOnVisible:true});
  const refresh=query.refresh;
  useEffect(()=>{if(revision)void refresh();},[refresh,revision]);
  const items=query.data?.items||[];
  const projects=selected&&!!selected.archived_at===archived&&!items.some(item=>item.id===selected.id)?[selected,...items]:items;
  return {...query,projects,offset,setOffset};
}

export default function ResearchNavigation({selected,current,recent,onMove,revision}:Navigation) {
  const {locale,messages}=useI18n(),m=researchWorkspaceMessages[locale],p=projectMessages[locale],n=researchNavigationMessages[locale];
  const router=useWorkspaceRouter();
  const [creating,setCreating]=useState(false),[archived,setArchived]=useState(false),[locate,setLocate]=useState(0);
  const nav=useRef<HTMLElement>(null);
  const ordinary=useProjectPage(false,true,selected,revision);
  const history=useProjectPage(true,archived,selected,revision);
  const recentQuery=useResearchQuery(useCallback(()=>listConversations({entry_ids:recent.ids}),[recent.ids]),()=>false,!!recent.ids.length);
  const refreshRecent=recentQuery.refresh;
  useEffect(()=>{if(revision)void refreshRecent();},[refreshRecent,revision]);
  const live=new Map(recentQuery.data?.items.filter(item=>!item.archived).map(item=>[item.entry_id,item]));
  const ordered=recent.ids.flatMap(id=>live.get(id)||[]);
  const showCurrent=current&&!current.current_project_id&&!live.has(current.entry_id);
  const locating=useRef(false);
  useEffect(()=>{
    if(!locating.current)return;
    const frame=requestAnimationFrame(()=>{
      const selector=selected?`[data-project-id="${selected.id}"]`:'[data-recent-conversations]';
      const target=nav.current?.querySelector<HTMLElement>(`${selector} [aria-current="page"]`);
      if(!target)return;
      target.focus({preventScroll:true});target.scrollIntoView({block:'nearest'});
      locating.current=false;
    });
    return ()=>cancelAnimationFrame(frame);
  },[locate,selected,archived,history.data,ordinary.data,recentQuery.data]);
  function projectList(page:typeof ordinary) {
    return <>
      {page.loading&&!page.data&&<p role="status">{p.loading}</p>}
      {page.error&&<QueryError message={page.error} retry={page.refresh}/>}
      {page.data&&!page.projects.length&&<p>{m.noProjects}</p>}
      {page.projects.map(project=><ProjectBranch key={project.id} project={project} live={live}
        selected={selected?.id===project.id} current={current?.current_project_id===project.id?current:undefined}
        locate={locate} revision={revision}/>)}
      {page.data&&<Pagination offset={page.offset} limit={page.data.limit} total={page.data.total} onChange={page.setOffset}/>}
    </>;
  }
  return <nav className={styles.nav} ref={nav} aria-label={m.projects}>
    <div className={styles.actions}>
      <Link className={buttonClassName('primary')} aria-label={n.create} href="/research/new">＋ {n.create}</Link>
      {(current||selected)&&<Button variant="ghost" onClick={()=>{
        locating.current=true;if(selected?.archived_at)setArchived(true);setLocate(value=>value+1);
      }}>{n.locate}</Button>}
    </div>
    <ConversationBrowser projects={[...ordinary.projects,...history.projects]} onMove={onMove}/>
    <section data-project-tree="">
      <div className={styles.sectionTitle}><h2>{p.projects}</h2>
        <WorkspaceDialog title={m.newProject} triggerLabel={m.newProject} open={creating} onOpenChange={setCreating} size="form">
          <ProjectForm onSave={async(input,key)=>{
            const project=await createProject(input,key);
            setCreating(false);ordinary.setOffset(0);void ordinary.refresh();
            await router.push(`/research/projects/${project.id}`);
          }}/>
        </WorkspaceDialog>
      </div>
      {projectList(ordinary)}
      <button type="button" aria-expanded={archived} className={styles.disclosure} onClick={()=>setArchived(value=>!value)}>
        <span aria-hidden="true">{archived?'▾':'▸'}</span>{n.archived}
      </button>
      {archived&&<div className={styles.children}>{projectList(history)}</div>}
    </section>
    <section data-recent-conversations="">
      <h2>{n.recent}</h2>
      {recent.storageError&&<p role="alert">{n.storageError}</p>}
      {recentQuery.error&&<QueryError message={recentQuery.error} retry={recentQuery.refresh}/>}
      {recentQuery.loading&&!recentQuery.data&&<p role="status">{p.loading}</p>}
      {showCurrent&&<ConversationRow item={current} active onMove={onMove} projectName={n.independent}/>}
      {ordered.map(item=><ConversationRow key={item.entry_id} item={item} active={item.entry_id===current?.entry_id}
        onMove={onMove} projectName={item.project_name||n.independent}/>)}
      {!showCurrent&&!ordered.length&&!recentQuery.error&&!recentQuery.loading&&<p>{n.noRecent}</p>}
    </section>
    <details className={styles.apps}><summary>{m.apps}</summary>
      {[
        ['/strategies',messages.nav.strategies],['/backtests',messages.nav.backtests],['/signals',messages.nav.signals],
        ['/paper-trading',messages.nav.paperTrading],['/stock-baskets',messages.nav.stockBaskets],
        ['/backtest-tasks',messages.nav.backtestTasks],['/dashboard',messages.nav.dashboard]
      ].map(([href,label])=><Link key={href} href={href}>{label}</Link>)}
    </details>
  </nav>;
}
