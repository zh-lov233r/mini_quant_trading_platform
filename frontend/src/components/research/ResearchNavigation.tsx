import {useWorkspaceDomId} from '@/components/workspace/WorkspaceTabContext';
import Link from '@/components/workspace/WorkspaceLink';
import {useCallback,useEffect,useId,useRef,useState} from 'react';
import {Button,buttonClassName} from '@/components/workspace/Button';
import WorkspacePicker from '@/components/workspace/WorkspacePicker';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {getProject,listProjects,getProjectResearch} from '@/api/research-projects';
import {useI18n} from '@/i18n/provider';
import {researchWorkspaceMessages} from '@/i18n/messages/research-workspace';
import ResearchStatusDot from './ResearchStatusDot';
import {navigationStatus} from '@/utils/researchNavigationStatus';
import type {ResearchProject,ResearchNavigationItem,ResearchNavigationPage} from '@/types/research-projects';
import styles from './ResearchWorkspace.module.css';

type Current={projectId?:string;draftId?:string;topicId?:string;currentTitle?:string};
function entryHref(item:Pick<ResearchNavigationItem,'topic_id'|'draft_id'|'project_id'>) {
 return item.topic_id?`/research/${item.topic_id}`:`/research/projects/${item.project_id}?draft_id=${encodeURIComponent(item.draft_id!)}`;
}
function ProjectResearch({project,active,current,navigationId,locate}:{project:ResearchProject;active:boolean;current:Current;navigationId:string;locate:number}) {
 const {locale}=useI18n(),zh=locale==='zh-CN',m=researchWorkspaceMessages[locale];
 const [text,setText]=useState(''),[search,setSearch]=useState('');
 const [page,setPage]=useState<ResearchNavigationPage|null>(null),[changed,setChanged]=useState(false);
 const pageRef=useRef(page);pageRef.current=page;
 const section=useRef<HTMLElement|null>(null);
 useEffect(()=>{const timer=setTimeout(()=>{setSearch(text);},250);return()=>clearTimeout(timer);},[text]);
 const fetcher=useCallback(()=>getProjectResearch(project.id,{q:search,view:'all',offset:0,limit:5}),[project.id,search]);
 const query=useResearchQuery(fetcher,()=>true,active);
 useEffect(()=>{if(query.data){pageRef.current=query.data;setPage(query.data);setChanged(false);}},[query.data]);
 const poll=useResearchQuery(useCallback(async()=>{
  const previous=pageRef.current;
  if(!previous)return null;
  const [fresh,visible]=await Promise.all([fetcher(),previous.items.length?getProjectResearch(project.id,{entryIds:previous.items.map(item=>item.entry_id)}):Promise.resolve({items:[],total:0,offset:0,limit:20})]);
  return {fresh,visible,previous};
 },[fetcher,project.id]),()=>false,active&&!!page);
 useEffect(()=>{if(!poll.data||pageRef.current!==poll.data.previous)return;const {fresh,visible,previous}=poll.data;
  const live=new Map(visible.items.map(item=>[item.entry_id,item]));
  setChanged(fresh.total!==previous.total||fresh.items.map(item=>item.entry_id).join()!==previous.items.map(item=>item.entry_id).join());
  setPage({...previous,items:previous.items.flatMap(item=>{const next=live.get(item.entry_id);return next?[next]:[];})});
 },[poll.data]);
 useEffect(()=>{if(active&&locate)section.current?.querySelector<HTMLElement>('[aria-current="page"]')?.scrollIntoView({block:'nearest'});},[active,locate,page]);
 const isCurrent=(item:ResearchNavigationItem)=>!!(item.topic_id&&item.topic_id===current.topicId||item.draft_id&&item.draft_id===current.draftId);
 const currentHere=current.projectId===project.id&&(current.topicId||current.draftId);
 const currentMissing=currentHere&&!page?.items.some(isCurrent);
 return <section ref={section} hidden={!active} role='tabpanel' id={`${navigationId}-panel-${project.id}`} aria-labelledby={`${navigationId}-tab-${project.id}`} className={styles.projectPanel}>
  {!project.archived_at&&<Link className={styles.item} href={{pathname:'/research/new',query:{project_id:project.id}}}>＋ {zh?'在此项目中新建研究':'New research in this project'}</Link>}
  <input className={styles.search} aria-label={zh?'搜索当前项目研究':'Search research in this project'} placeholder={zh?'搜索当前项目研究':'Search this project’s research'} value={text} onChange={event=>setText(event.target.value)}/>
  {currentMissing&&<Link className={styles.currentShortcut} title={current.currentTitle} aria-current='page' href={entryHref({topic_id:current.topicId||null,draft_id:current.draftId||null,project_id:project.id})}>{zh?'当前研究（不计入筛选结果）':'Current research (outside results)'}</Link>}
  {(query.error||poll.error)&&<p role='alert'>{query.error||poll.error}<Button onClick={()=>void query.refresh()}>{zh?'重试':'Retry'}</Button></p>}
  {changed&&<Button onClick={()=>void query.refresh()}>{zh?'列表有更新，刷新查看':'List updated · Refresh'}</Button>}
  {!page&&!query.error&&<p role='status'>{m.loading}</p>}
  {page&&!page.items.length&&<p>{zh?'本项目暂无匹配研究。':'No matching research in this project.'}</p>}
  {page?.items.map(item=><Link key={item.entry_id} data-research-entry={item.entry_id} className={styles.item} title={`${item.title} · ${navigationStatus(item.notice,locale)}`} aria-current={isCurrent(item)?'page':undefined} href={entryHref(item)}><strong>{item.title}</strong><ResearchStatusDot notice={item.notice}/></Link>)}
 </section>;
}
function AllProjects({onSelect}:{onSelect:(project:ResearchProject)=>void}) {
 const {locale}=useI18n(),zh=locale==='zh-CN';const [open,setOpen]=useState(false),[q,setQ]=useState(''),[archived,setArchived]=useState(false),[offset,setOffset]=useState(0);
 const query=useResearchQuery(useCallback(()=>listProjects(q,archived,offset),[q,archived,offset]),()=>true,open);
 return <WorkspacePicker label={zh?'全部项目':'All projects'} open={open} onOpenChange={setOpen}><input className={styles.search} aria-label={zh?'搜索全部项目名称':'Search all project names'} placeholder={zh?'搜索项目名称':'Search project names'} value={q} onChange={event=>{setQ(event.target.value);setOffset(0);}}/><label className={styles.archive}><input type='checkbox' checked={archived} onChange={event=>{setArchived(event.target.checked);setOffset(0);}}/>{zh?'已归档项目':'Archived projects'}</label>{query.error&&<p role='alert'>{query.error}</p>}{query.data?.items.map(project=><button type='button' className={styles.projectChoiceRow} key={project.id} onClick={()=>{onSelect(project);setOpen(false);}}><strong>{project.navigation_title||project.goal||project.name}</strong><small>{project.name}</small></button>)}{query.data&&!query.data.items.length&&<p>{zh?'没有匹配项目':'No matching projects'}</p>}<div className={styles.navActions}><Button disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-20))}>{zh?'上一页':'Previous'}</Button><Button disabled={!query.data||offset+20>=query.data.total} onClick={()=>setOffset(offset+20)}>{zh?'下一页':'Next'}</Button></div></WorkspacePicker>;
}
export default function ResearchNavigation(current:Current) {
 const {projectId,draftId,topicId}=current;
 const {locale,messages}=useI18n(),zh=locale==='zh-CN',m=researchWorkspaceMessages[locale],[offset,setOffset]=useState(0),[search,setSearch]=useState(''),[archived,setArchived]=useState(false),query=useResearchQuery(useCallback(()=>listProjects(search,archived,offset),[search,archived,offset]),()=>false);
 const selected=useResearchQuery(useCallback(()=>getProject(projectId||''),[projectId]),()=>true,!!projectId&&!!query.data&&!query.data.items.some(project=>project.id===projectId));
 const projects=selected.data&&!query.data?.items.some(project=>project.id===selected.data?.project.id)?[selected.data.project,...(query.data?.items||[])]:query.data?.items||[];
 const [selectedId,setSelectedId]=useState(projectId||''),[locate,setLocate]=useState(0),[overflow,setOverflow]=useState(false);
 const domId=useWorkspaceDomId(),instanceId=useId(),navigationId=domId(`project-nav-${instanceId}`),strip=useRef<HTMLDivElement>(null),known=useRef(new Map<string,ResearchProject>()),visited=useRef(new Set<string>());
 projects.forEach(project=>known.current.set(project.id,project));
 useEffect(()=>{setSelectedId(projectId||'');},[projectId,topicId,draftId]);
 const chosen=selectedId||projectId||projects[0]?.id;
 if(chosen&&known.current.has(chosen))visited.current.add(chosen);
 const shown=chosen&&known.current.has(chosen)&&!projects.some(project=>project.id===chosen)?[known.current.get(chosen)!,...projects]:projects;
 useEffect(()=>{const node=strip.current;if(!node)return;const reveal=()=>{node.querySelector('[aria-selected=true]')?.scrollIntoView({block:'nearest',inline:'nearest'});setOverflow(node.scrollWidth>node.clientWidth+1);};reveal();const observer=new ResizeObserver(reveal);observer.observe(node);return()=>observer.disconnect();},[chosen,shown.length]);
 return <nav className={styles.nav} aria-label={m.projects}>
  <Link className={buttonClassName('primary')} href='/research/new'>＋ {zh?'开始新研究':'Start new research'}</Link><h2>{m.projects}</h2><input className={styles.search} aria-label={zh?'搜索项目':'Search projects'} placeholder={zh?'搜索项目名称':'Search project names'} value={search} onChange={e=>{setSearch(e.target.value);setOffset(0);}}/><label className={styles.archive}><input type='checkbox' checked={archived} onChange={e=>{setArchived(e.target.checked);setOffset(0);}}/>{zh?'已归档项目':'Archived projects'}</label>
  <div className={styles.navActions}><AllProjects onSelect={project=>{known.current.set(project.id,project);setSelectedId(project.id);}}/>{projectId&&<Button onClick={()=>{setSelectedId(projectId);setLocate(value=>value+1);}}>{zh?'定位当前研究':'Locate current research'}</Button>}</div>
  {query.error&&<p role='alert'>{query.error}</p>}{query.data&&!query.data.items.length&&<p>{m.noProjects}</p>}
  {overflow&&<div className={styles.navActions}><Button aria-label={zh?'向左浏览项目':'Scroll projects left'} onClick={()=>strip.current?.scrollBy({left:-164,behavior:'smooth'})}>←</Button><small>{zh?'横向浏览项目':'Scroll projects'}</small><Button aria-label={zh?'向右浏览项目':'Scroll projects right'} onClick={()=>strip.current?.scrollBy({left:164,behavior:'smooth'})}>→</Button></div>}
  <div className={styles.projectTabs} role='tablist' aria-label={m.projects} ref={strip}>{shown.map((project,index)=><button type='button' role='tab' key={project.id} id={`${navigationId}-tab-${project.id}`} aria-controls={`${navigationId}-panel-${project.id}`} aria-selected={project.id===chosen} tabIndex={project.id===chosen?0:-1} aria-label={`${project.navigation_title||project.goal||project.name} · ${project.name}`} title={`${project.navigation_title||project.goal||project.name} · ${project.name}`} onClick={()=>setSelectedId(project.id)} onKeyDown={event=>{
   const next=event.key==='ArrowRight'?(index+1)%shown.length:event.key==='ArrowLeft'?(index+shown.length-1)%shown.length:event.key==='Home'?0:event.key==='End'?shown.length-1:undefined;
   if(next===undefined)return;event.preventDefault();setSelectedId(shown[next].id);document.getElementById(`${navigationId}-tab-${shown[next].id}`)?.focus({preventScroll:true});
  }}><strong>{project.navigation_title||project.goal||project.name}</strong><small>{project.name}</small></button>)}</div>
  {Array.from(visited.current).map(id=><ProjectResearch key={id} navigationId={navigationId} project={known.current.get(id)!} active={id===chosen} current={current} locate={locate}/>)}
  {query.data&&(offset>0||offset+20<query.data.total)&&<div className={styles.navActions}><Button aria-label={zh?'上一页项目':'Previous projects'} disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-20))}>{zh?'上一页':'Previous'}</Button><Button aria-label={zh?'下一页项目':'Next projects'} disabled={offset+20>=query.data.total} onClick={()=>setOffset(offset+20)}>{zh?'下一页':'Next'}</Button></div>}
  <details className={styles.apps}><summary>{m.apps}</summary>{[['/strategies',messages.nav.strategies],['/backtests',messages.nav.backtests],['/signals',messages.nav.signals],['/paper-trading',messages.nav.paperTrading],['/stock-baskets',messages.nav.stockBaskets],['/backtest-tasks',messages.nav.backtestTasks],['/dashboard',messages.nav.dashboard]].map(([href,label])=><Link key={href} href={href}>{label}</Link>)}</details>
 </nav>;
}
