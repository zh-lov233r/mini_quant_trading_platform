import {useCallback,useRef,useState} from 'react';
import Link from '@/components/workspace/WorkspaceLink';
import {Button,buttonClassName} from '@/components/workspace/Button';
import {useWorkspaceRouter as useRouter} from '@/components/workspace/WorkspaceTabContext';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {getProject,updateProject,getProjectSummaries,selectProjectSummary,summarizeProject} from '@/api/research-projects';
import {getChatState} from '@/api/codex';
import {useI18n} from '@/i18n/provider';
import {projectWorkbenchMessages} from '@/i18n/messages/project-workbench';
import {researchNavigationMessages} from '@/i18n/messages/research-navigation';
import {projectMessages} from '@/i18n/messages/projects';
import ProjectSummary from './ProjectSummary';
import ProjectOverviewActivities from './ProjectOverviewActivities';
import ProjectForm from './ProjectForm';
import ResearchProjectTopics from './ResearchProjectTopics';
import ProjectStrategies from './ProjectStrategies';
import ProjectPaper from './ProjectPaper';
import KnowledgeItems from '@/components/knowledge/KnowledgeItems';
import KnowledgeJobs from '@/components/knowledge/KnowledgeJobs';
import type {ProjectOverview} from '@/types/project-workbench';
import styles from '@/styles/Research.module.css';

const tabs=['overview','research','strategies','paper','knowledge','settings'] as const;
function Metrics({value}:{value:ProjectOverview}){
 const {locale}=useI18n(),zh=locale==='zh-CN';
 return <div className={styles.stack}><dl className={styles.metrics}>
 <div><dt>{zh?'策略家族 / 版本':'Strategy families / versions'}</dt><dd>{value.strategies.family_count} / {value.strategies.version_count}</dd></div><div><dt>{zh?'算法不可执行的版本':'Versions with blocked execution'}</dt><dd>{value.strategies.unavailable_version_count}</dd></div>
 <div><dt>Paper · {zh?'草稿 / 活跃 / 归档':'Draft / active / archived'}</dt><dd>{value.paper.draft} / {value.paper.active} / {value.paper.archived}</dd></div><div><dt>Paper · {zh?'需关注':'Needs attention'}</dt><dd>{value.paper.attention_count}</dd></div>
 <div><dt>{zh?'计算 · 已计划 / 完成 / 失败 / 取消':'Calculations · scheduled / complete / failed / cancelled'}</dt><dd>{value.computation.scheduled} / {value.computation.completed} / {value.computation.failed} / {value.computation.cancelled}</dd></div>
 <div><dt>{zh?'知识 · 待审 / 已发布 / 过期 / 未处理':'Knowledge · pending / published / stale / unprocessed'}</dt><dd>{value.knowledge.pending_review} / {value.knowledge.published} / {value.knowledge.stale} / {value.knowledge.unprocessed_sources}</dd></div>
 </dl><div className={styles.tableScroll}><table className={styles.table}><caption>{zh?'实际模型用量（未知值单列）':'Actual model usage (unknown calls shown separately)'}</caption><thead><tr><th>{zh?'范围':'Scope'}</th><th>{zh?'回合':'Turns'}</th><th>Token</th><th>{zh?'未知用量':'Unknown usage'}</th></tr></thead><tbody>{(['automatic','manual','total'] as const).map(key=><tr key={key}><th>{({automatic:zh?'自动':'Automatic',manual:zh?'手动':'Manual',total:zh?'总计':'Total'})[key]}</th><td>{value.tokens[key].turns}</td><td>{value.tokens[key].total_tokens.toLocaleString(locale)}</td><td>{value.tokens[key].unknown_turns}</td></tr>)}</tbody></table></div></div>;
}

export default function ProjectWorkbench({projectId,onProjectChange}:{projectId:string;onProjectChange:()=>void}){
 const {locale}=useI18n(),m=projectWorkbenchMessages[locale],p=projectMessages[locale],zh=locale==='zh-CN',router=useRouter();
 const tab=tabs.find(value=>value===router.query.project_tab)??'overview';
 const [busy,setBusy]=useState(false),[error,setError]=useState(''),[historyOpen,setHistoryOpen]=useState(false),[historyOffset,setHistoryOffset]=useState(0);const summaryKey=useRef('');
 const query=useResearchQuery(useCallback(()=>getProject(projectId),[projectId]),()=>false);
 const history=useResearchQuery(useCallback(()=>getProjectSummaries(projectId,historyOffset),[projectId,historyOffset]),()=>true,historyOpen);
 const chat=useResearchQuery(useCallback(()=>getChatState(projectId,'projects'),[projectId]),()=>true,tab==='overview');
 const project=query.data?.project,archived=!!project?.archived_at;
 async function act(action:()=>Promise<unknown>){setBusy(true);setError('');try{await action();await query.refresh();onProjectChange();}catch(err){setError(String(err));}finally{setBusy(false);}}
 return <div className={styles.stack}><nav aria-label={zh?'项目工作台':'Project workbench'} className={styles.tabs}>{tabs.map(value=><Button key={value} aria-pressed={tab===value} onClick={()=>void router.push({pathname:router.pathname,query:{projectId,project_tab:value}},undefined,{shallow:true,scroll:false})}>{m[value]}</Button>)}</nav>
 {(error||query.error)&&<p role='alert'>{error||query.error}</p>}{query.loading&&!project&&<p role='status'>{m.loading}</p>}
 {project&&<>{archived&&<p role='status'>{m.archived}</p>}
 {tab==='overview'&&<><h2>{m.overview}</h2><p className={styles.prose}>{project.goal}</p>{query.data&&<><Metrics value={query.data.overview}/><ProjectOverviewActivities projectId={projectId} previews={query.data.previews} pendingReview={query.data.overview.knowledge.pending_review}/></>}<h3>{p.summary}</h3><ProjectSummary summary={query.data?.current_summary??null}/>{chat.error&&<p role='alert'>{chat.error}</p>}<Button disabled={busy||archived||!chat.data?.config} onClick={()=>void act(async()=>{if(!chat.data?.config)return;summaryKey.current ||= crypto.randomUUID();await summarizeProject(projectId,chat.data.config.id,summaryKey.current);summaryKey.current='';})}>{p.summarize}</Button>
 <details onToggle={e=>setHistoryOpen(e.currentTarget.open)}><summary>{zh?'摘要历史':'Summary history'}</summary>{history.error&&<p role='alert'>{history.error}</p>}{history.data?.items.map(summary=><details key={summary.id}><summary>v{summary.revision} · {new Date(summary.created_at).toLocaleString(locale)}</summary><ProjectSummary summary={summary}/><Button disabled={busy||archived||project.current_summary_id===summary.id} onClick={()=>void act(()=>selectProjectSummary(projectId,summary.id,crypto.randomUUID()))}>{zh?'设为当前摘要':'Set as current summary'}</Button></details>)}{history.data&&<div className={styles.toolbar}><Button disabled={!historyOffset} onClick={()=>setHistoryOffset(Math.max(0,historyOffset-10))}>{m.previous}</Button><Button disabled={historyOffset+10>=history.data.total} onClick={()=>setHistoryOffset(historyOffset+10)}>{m.next}</Button></div>}</details></>}
 {tab==='research'&&<>{!archived&&<Link className={buttonClassName('primary')} href={`/research/new?project_id=${projectId}`}>{researchNavigationMessages[locale].create}</Link>}<ResearchProjectTopics projectId={projectId}/></>}
 {tab==='strategies'&&<ProjectStrategies projectId={projectId} archived={archived}/>}
 {tab==='paper'&&<ProjectPaper projectId={projectId} archived={archived}/>}
 {tab==='knowledge'&&<><p>{m.knowledgeScope}</p><Link href={`/knowledge?project_id=${projectId}`}>{m.openKnowledge}</Link><KnowledgeItems projectId={projectId} readOnly/><KnowledgeJobs projectId={projectId}/></>}
 {tab==='settings'&&<><h2>{m.settings}</h2><ProjectForm key={project.revision} initial={project} onSave={async(input,key)=>{await updateProject(projectId,{...input,revision:project.revision,archived},key);await query.refresh();onProjectChange();}}/><Button disabled={busy} onClick={()=>void act(()=>updateProject(projectId,{name:project.name,goal:project.goal,background:project.background,scope:project.scope,revision:project.revision,archived:!archived},crypto.randomUUID()))}>{archived?m.restore:m.archive}</Button></>}
 </>}
 <Button disabled={query.loading} onClick={()=>void query.refresh()}>{m.retry}</Button>
 </div>;
}
