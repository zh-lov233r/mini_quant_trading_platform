import ResearchSplit from "@/components/backtests/ResearchSplit";
import {useSavedScroll} from "@/components/backtests/detailState";
import type {ResearchNotice} from '@/utils/researchNavigationStatus';
import { WorkspaceTabContext, useWorkspaceActive, useWorkspaceTab } from "@/components/workspace/WorkspaceTabContext";
import type {ContextItem} from '@/types/research-context';
import {useCallback,useEffect,useMemo,useState,useRef} from 'react';
import Link from '@/components/workspace/WorkspaceLink';
import {useWorkspaceRouter as useRouter} from '@/components/workspace/WorkspaceTabContext';
import AppShell from '@/components/AppShell';
import {Button} from '@/components/workspace/Button';
import {useI18n} from '@/i18n/provider';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {getResearchPlanHistory, getResearchTopic} from '@/api/research-topics';
import {getProject} from '@/api/research-projects';
import type {ChatState} from '@/types/codex';
import type {ResearchDraftWorkspace,ResearchSubject} from '@/types/research-task-drafts';
import {workspaceViews,defaultResearchTab,type WorkspaceView,continuationHref,queryText,type ResearchTab} from '@/utils/researchNavigation';
import {researchWorkspaceMessages} from '@/i18n/messages/research-workspace';
import {researchGuideMessages} from '@/i18n/messages/research-guide';
import ResearchNavigation from './ResearchNavigation';
import ResearchCreateForm from './ResearchCreateForm';
import CodexChat from './CodexChat';
import ResearchTaskDraft from './ResearchTaskDraft';
import TopicProject,{type MembershipTarget} from './TopicProject';
import {useRecentConversations} from '@/hooks/useRecentConversations';
import {researchNavigationMessages} from '@/i18n/messages/research-navigation';
import ResearchTopicWorkspace from './ResearchTopicWorkspace';
import {PlanReview} from './WorkspacePanels';
import ProjectWorkbench from './ProjectWorkbench';
import TopicOrigin from './TopicOrigin';
import styles from './ResearchWorkspace.module.css';

function LinkedResearchPlan({ topicId, planId }: { topicId: string; planId: string }) {
  const { locale } = useI18n();
  const fetcher = useCallback(() => getResearchPlanHistory(topicId, 0, planId), [topicId, planId]);
  const { data, error, refresh } = useResearchQuery(fetcher, () => true);
  if (error) return <div role="alert">{error} <Button onClick={() => void refresh()}>{locale === 'zh-CN' ? '重新加载' : 'Reload'}</Button></div>;
  if (!data) return <p role="status">{researchWorkspaceMessages[locale].loading}</p>;
  const plan = data.items.find(item => item.id === planId);
  if (!plan) return <p role="alert">{locale === 'zh-CN' ? '此课题中找不到指定的方案。' : 'This plan could not be found in this topic.'}</p>;
  return <section aria-label={locale === 'zh-CN' ? '来源方案' : 'Source plan'}>
    <h2>{locale === 'zh-CN' ? '来源方案' : 'Source plan'} · v{plan.revision}</h2>
    <PlanReview plan={plan} previous={null} />
  </section>;
}

export default function ResearchWorkspace(){
 const [mounted,setMounted]=useState(false);useEffect(()=>setMounted(true),[]);
 const workspaceActive=useWorkspaceActive();
 const workspaceTab=useWorkspaceTab();
 const associate=workspaceTab?.alias;
 const publishStatus=workspaceTab?.researchStatus;
 const [draftNotice,setDraftNotice]=useState<ResearchNotice>();
 const router=useRouter(),{locale}=useI18n(),m=researchWorkspaceMessages[locale],n=researchNavigationMessages[locale],g=researchGuideMessages[locale];
 const routeProject=queryText(router.query.projectId)||queryText(router.query.project_id),routeDraft=queryText(router.query.draft_id),routeTopic=queryText(router.query.topicId),creating=router.pathname==='/research/new'||router.pathname==='/research';
 const [workspace,setWorkspace]=useState<ResearchDraftWorkspace|null>(null),[chat,setChat]=useState<ChatState|null>(null),[wide,setWide]=useState(false);
 const topicId=routeTopic||(workspace?.draft.id===routeDraft?workspace.draft.topic_id:null)||'';
 const topic=useResearchQuery(useCallback(()=>getResearchTopic(topicId),[topicId]),data=>['completed','cancelled'].includes(data.topic.status)&&data.summary.guide.notice!=='verifying',!!topicId,{refreshOnVisible:true});
 const conversationProjectId=routeDraft?routeProject:topic.data?.intake?.project_id||'',draftId=routeDraft||topic.data?.intake?.draft_id||'';
 const scope=useMemo(()=>conversationProjectId&&draftId?{projectId:conversationProjectId,draftId}:undefined,[conversationProjectId,draftId]);
 useEffect(()=>{setWorkspace(null);setChat(null);setDraftNotice(undefined);publishStatus?.(undefined);},[routeProject,routeDraft,routeTopic,publishStatus]);
 useEffect(()=>{const media=matchMedia('(min-width:1280px)');const update=()=>setWide(media.matches);update();media.addEventListener('change',update);return()=>media.removeEventListener('change',update);},[]);
 const lastPanel=useRef<ResearchTab>('overview');
 const [entry,setEntry]=useState<{key:string;view:WorkspaceView}>();
 const workspaceRef=useRef<HTMLDivElement>(null),[workspaceWidth,setWorkspaceWidth]=useState(0);
 useEffect(()=>{if(!mounted||!workspaceRef.current)return;const observer=new ResizeObserver(([entry])=>entry.contentRect.width>0&&setWorkspaceWidth(entry.contentRect.width));observer.observe(workspaceRef.current);return()=>observer.disconnect();},[mounted,router.isReady]);
 const [materialsInline,setMaterialsInline]=useState(false);
 const inlineMaterials=wide&&workspaceWidth>=984;
 // The intake route owns the messages even after the conversation moves.
 const identity=topic.data?.topic||workspace?.draft;
 const projectId=routeDraft||routeTopic ? identity?.current_project_id||'' : routeProject;
 const [moving,setMoving]=useState<MembershipTarget|null>(null);
 const [membershipRevision,setMembershipRevision]=useState(0);
 function refreshMembership(){
  setMembershipRevision(value=>value+1);
  void topic.refresh();
  void project.refresh();
 }
 const project=useResearchQuery(useCallback(()=>getProject(projectId),[projectId]),()=>true,!!projectId,{refreshOnVisible:true});
 const labels={discussion:m.discussion,overview:m.purpose,plan:m.plan,evidence:m.experiments,conclusion:m.results,activity:m.activity};
 const summary=topic.data?.summary;
 const suggested=summary?defaultResearchTab(summary.phase,summary.guide.notice):'discussion';
 const entryKey=routeDraft||routeTopic;
 const topicReady=!!topic.data;
 // Freeze the default on entry. Subsequent polls update the status, never the reader's selection.
 useEffect(()=>{
   if(entryKey && (routeDraft||topicReady) && entry?.key!==entryKey) setEntry({key:entryKey,view:suggested});
 },[entryKey,routeDraft,topicReady,entry,suggested]);
 const tab=workspaceViews.find(value=>value===router.query.tab) ?? (entry?.key===entryKey?entry.view:suggested);
 const active=!!scope||!!routeTopic&&topicReady;
 const bodyScroll=useSavedScroll("quant.research."+topicId+"."+tab,mounted&&router.isReady&&active&&!!topicId&&tab!=="discussion");
 const discussing=tab==='discussion';
 const selectedButton=useRef<HTMLButtonElement>(null);
 useEffect(()=>{
   if(!workspaceActive)return;
   if(tab!=='discussion')lastPanel.current=tab;
   const button=selectedButton.current;
   if(button && button.parentElement && button.parentElement.scrollWidth>button.parentElement.clientWidth)
     button.scrollIntoView({block:'nearest',inline:'nearest'});
 },[tab,workspaceActive,topicReady]);
 function panel(value:WorkspaceView){
   const next:typeof router.query={...router.query,tab:value};
   delete next.plan_id;
   void router.push({pathname:router.pathname,query:next},undefined,{shallow:true,scroll:false});
 }
 const sourceType=queryText(router.query.source_type),sourceId=queryText(router.query.source_id),strategyType=queryText(router.query.strategy_type);
 const subjects:ResearchSubject[]=sourceId&&(sourceType==='strategy'||sourceType==='backtest')?[{kind:sourceType,id:sourceId,name:queryText(router.query.source_name),version:Number(queryText(router.query.source_version))||undefined}]:strategyType?[{kind:'strategy_type',strategy_type:strategyType}]:[];
 const contextKind=queryText(router.query.context_kind),contextId=queryText(router.query.context_id);
 const initialContext:ContextItem[]=(contextKind==='strategy'||contextKind==='backtest')&&contextId?[{reference:{kind:contextKind,id:contextId},title:queryText(router.query.context_title)||contextId,status:'ready',summary:{}}]:[];
 const guide=topic.data?.summary.guide,title=workspace?.draft.proposal?.title||topic.data?.topic.title||workspace?.draft.initial_text||project.data?.project.name||m.title;
 const currentProject=project.data?.project.id===projectId?project.data.project:undefined;
 const archived=!!currentProject?.archived_at;
 const current=identity&&active?{
  creation_origin:summary?.creation_origin,entry_id:draftId?`draft:${draftId}`:`topic:${topicId}`,title,topic_id:topicId||null,draft_id:draftId||null,
  intake_project_id:conversationProjectId||null,current_project_id:identity.current_project_id,
  project_id:identity.current_project_id||identity.project_id,notice:guide?.notice||draftNotice
 }:undefined;
 const recent=useRecentConversations(current&&!archived&&(!projectId||currentProject)?current.entry_id:undefined);
 const membership=current&&<div className={styles.breadcrumb}>
  {identity?.codex_promoted&&<span>{n.promoted}</span>}
  {archived?<span>{n.archivedHint}</span>:(!projectId||topicId&&currentProject)&&<Button variant="ghost" onClick={()=>setMoving(current)}>{projectId?n.change:n.move}</Button>}
 </div>;
 useEffect(()=>{const notice=topicId?guide?.notice:scope?draftNotice:undefined;if(notice)publishStatus?.(notice);},[topicId,guide?.notice,scope,draftNotice,publishStatus]);
 useEffect(()=>()=>publishStatus?.(undefined),[publishStatus]);
 const shownPanel=tab==='discussion'?lastPanel.current:tab;
 const linkedPlanId = tab === 'plan' && queryText(router.query.plan_id);
 const detail = topicId && linkedPlanId ? <LinkedResearchPlan key={linkedPlanId} topicId={topicId} planId={linkedPlanId}/> :
   topicId?<>{shownPanel==='overview'&&<>{workspace&&<ResearchTaskDraft draft={workspace.draft}/>}{membership}</>}<ResearchTopicWorkspace key={topicId} topicId={topicId} embedded selectedPanel={shownPanel} providedChat={chat} providedState={topic.data||undefined} onRefresh={topic.refresh} panelActive={!discussing&&workspaceActive} onPanelChange={panel}/></>:workspace?<><ResearchTaskDraft draft={workspace.draft}/>{membership}</>:null;

 useEffect(()=>{if(topicId)associate?.(`/research/${topicId}`);if(conversationProjectId&&draftId)associate?.(`/research/projects/${conversationProjectId}?draft_id=${encodeURIComponent(draftId)}`);},[associate,topicId,conversationProjectId,draftId]);
 const closed=topic.data?.topic.status==='completed'||topic.data?.topic.status==='cancelled';
 if(!mounted||!router.isReady)return null;
 return <AppShell title={title} contentMode='conversation' navigation={<ResearchNavigation selected={currentProject} current={current} recent={recent} onMove={setMoving} revision={membershipRevision}/>}>
  {moving&&<TopicProject target={moving} onClose={()=>setMoving(null)} onChange={refreshMembership}/>}
  <ResearchSplit key={topicId||"draft"} topic={topicId||""}>
  <div ref={workspaceRef} className={styles.workspace}><section className={styles.center}>
   {(topic.error||project.error)&&<div role='alert'><p>{topic.error||project.error}</p><Button onClick={()=>{void topic.refresh();void project.refresh();}}>{locale==='zh-CN'?'重新加载':'Reload'}</Button><Link href={projectId?`/research/projects/${projectId}`:'/research'}>{locale==='zh-CN'?'返回项目':'Back to projects'}</Link></div>}
   {currentProject&&<div className={styles.breadcrumb}><span>{locale==='zh-CN'?'所属项目':'Project'}: </span><Link href={`/research/projects/${projectId}`} title={currentProject.name}>{currentProject.name}</Link><span aria-hidden='true'> → </span><span>{title}</span>{topicId&&summary&&<TopicOrigin id={topicId} origin={summary.creation_origin}/>}</div>}
   {active&&current&&!projectId&&<div className={styles.breadcrumb}><span>{n.independent}</span><Button variant="ghost" onClick={()=>setMoving(current)}>{n.move}</Button></div>}
   {creating?<ResearchCreateForm key={router.asPath} projectId={routeProject||undefined} subjects={subjects} initialContext={initialContext} inlineMaterials={inlineMaterials} onMaterialsPanel={setMaterialsInline} sourceTopicId={queryText(router.query.sourceTopicId)||undefined}/>:active?<>
    <header className={styles.header}>
     <nav aria-label={m.details} className={styles.detailTabs}>
      {workspaceViews.map(value=><Button variant='ghost' key={value} ref={tab===value?selectedButton:undefined}
       aria-pressed={tab===value} disabled={!topicId&&value!=='overview'&&value!=='discussion'}
       onClick={()=>{if(tab!==value||linkedPlanId)panel(value);}}>{labels[value]}</Button>)}
     </nav>
    </header>
    {guide&&<div className={styles.process}>
     <div role="status"><strong>{g.stages[guide.stage]}</strong><p>{g.notices[guide.notice]}</p></div>
     {suggested!==tab&&<Button variant="primary" onClick={()=>panel(suggested)}>{locale==='zh-CN'?'查看':'View '}{labels[suggested]}</Button>}
    </div>}
    {topic.data?.topic.status==='completed'&&<div className={styles.process}><p>{archived?n.archivedHint:n.finished}</p>
     {!archived&&(!projectId||currentProject)&&<Link className={styles.source} href={continuationHref(topicId,projectId||null)}>{n.continue}</Link>}
    </div>}
    <div className={styles.chat} hidden={!discussing}><CodexChat visible={discussing} key={scope?.draftId||routeTopic} topicId={scope?.draftId||routeTopic} kind={scope?'projects':'topics'} draftScope={scope} inlineMaterials={inlineMaterials} onMaterialsPanel={setMaterialsInline} continuous expanded onExpandedChange={()=>{}} onState={setChat} onResearchStatus={setDraftNotice} onWorkspace={setWorkspace} membershipRevision={membershipRevision} onResearchChange={()=>{void topic.refresh();}} disabled={closed||!identity||archived||!!projectId&&!currentProject}/></div>
    <div ref={bodyScroll} className={styles.detailBody} hidden={discussing} role="region" aria-label={labels[shownPanel]}>
     <WorkspaceTabContext.Provider value={workspaceTab?{...workspaceTab,active:workspaceActive&&!discussing}:null}>
      {detail}
     </WorkspaceTabContext.Provider>
    </div>
   </>:projectId?<div className={styles.empty}><ProjectWorkbench projectId={projectId} onProjectChange={refreshMembership}/></div>:!topic.error&&!project.error?<p role='status'>{m.loading}</p>:null}
  </section>{materialsInline&&<div className={styles.materialSpacer} aria-hidden='true'/>}</div>
  </ResearchSplit>
 </AppShell>;
}
