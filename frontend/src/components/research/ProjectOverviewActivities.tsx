import {useCallback} from 'react';
import Link from '@/components/workspace/WorkspaceLink';
import {Button} from '@/components/workspace/Button';
import {getProjectPaper} from '@/api/project-workbench';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {useI18n} from '@/i18n/provider';
import {projectWorkbenchMessages} from '@/i18n/messages/project-workbench';
import {researchActionHref} from '@/utils/researchNavigation';
import {navigationStatus} from '@/utils/researchNavigationStatus';
import {paperExecutionLabel,paperExecutionCountsLabel} from '@/utils/paperExecution';
import type {ProjectDetail} from '@/types/research-projects';
import styles from '@/styles/Research.module.css';

export default function ProjectOverviewActivities({projectId,previews,pendingReview}:{projectId:string;previews:ProjectDetail['previews'];pendingReview:number}){
 const {locale}=useI18n(),m=projectWorkbenchMessages[locale],zh=locale==='zh-CN';
 const paper=useResearchQuery(useCallback(()=>getProjectPaper(projectId,0,3),[projectId]),()=>true);
 const projectHref=`/research/projects/${projectId}`;
 const groups=[['attention',m.attention],['progressing',m.progressing],['conclusions',m.recentConclusions]] as const;
 const actionLabels={discussion:m.continueDiscussion,plan:m.reviewPlan,engineering:m.reviewEngineering,progress:m.viewProgress,conclusion:m.viewConclusion};
 return <section className={styles.stack} aria-label={m.projectActivity}>
  <h3>{m.projectActivity}</h3>
  {groups.map(([key,label])=><section key={key} className={styles.panel} aria-label={label}>
   <div className={styles.toolbar}><h3>{label}</h3><Link href={`${projectHref}?project_tab=research`}>{m.viewAll}</Link></div>
   {!(previews[key]?.length)&&<p>{m.noActivity}</p>}
   {previews[key]?.slice(0,3).map(topic=><article key={topic.id} className={styles.evidence}>
    <Link href={`/research/${topic.id}${key==='conclusions'?'?tab=conclusion':''}`}>{topic.title}</Link>
    <p>{navigationStatus(topic.summary.guide.notice,locale)}</p>
    {topic.summary.block_reason&&<p role='status'>{topic.summary.block_reason}</p>}
    {topic.conclusion_preview&&<p className={styles.prose}>{topic.conclusion_preview.text}</p>}
    <Link href={researchActionHref(topic.id,topic.summary.guide.primary_target)}>{actionLabels[topic.summary.guide.primary_target]}</Link>
   </article>)}
  </section>)}
  <section className={styles.panel} aria-label={m.recentPaper}>
   <div className={styles.toolbar}><h3>{m.recentPaper}</h3><Link href={`${projectHref}?project_tab=paper`}>{m.viewAll}</Link></div>
   {paper.loading&&!paper.data&&<p role='status'>{m.loading}</p>}
   {paper.error&&<div role='alert'><p>{paper.error}</p><Button onClick={()=>void paper.refresh()}>{m.retry}</Button></div>}
   {paper.data&&!paper.data.total&&<p>{m.emptyPaper}</p>}
   {paper.data?.items.map(portfolio=><article key={portfolio.id} className={styles.evidence}>
    <div className={styles.toolbar}><strong>{portfolio.name}</strong><span>{portfolio.status==='draft'?m.draft:portfolio.status}</span><Link href={`/paper-trading/portfolios/${portfolio.id}?accountId=${portfolio.paper_account_id}`}>{m.viewPortfolio}</Link></div>
    {portfolio.latest_run?<>
     <p><Link href={`/backtests/${portfolio.latest_run.id}`}>{m.paperRun} · {portfolio.latest_run.trade_date??new Date(portfolio.latest_run.requested_at).toLocaleString(locale)}</Link> · <Link href={`/strategies/${portfolio.latest_run.strategy_id}`}>{m.version} v{portfolio.latest_run.strategy_version}</Link></p>
     <p>{portfolio.latest_run.status} · {paperExecutionLabel(portfolio.latest_run.execution_status,locale)} · {paperExecutionCountsLabel(portfolio.latest_run.execution_counts,locale)}</p>
     {portfolio.latest_run.execution_errors.length>0&&<p role='status'>{portfolio.latest_run.execution_errors.join('; ')}</p>}
    </>:<p>{m.noPaperRun}</p>}
    <p>{m.savedReconciliation}: {portfolio.reconciliation.status??'—'} · {portfolio.reconciliation.isolation_status??'—'} · {portfolio.reconciliation.checked_at?new Date(portfolio.reconciliation.checked_at).toLocaleString(locale):m.noReconciliation}</p>
    {(portfolio.reconciliation.isolation_status==='blocked'||portfolio.reconciliation.error)&&<p role='alert'>{m.paperBlocked} {portfolio.reconciliation.error}</p>}
   </article>)}
   <p className={styles.small}>{zh?'这里只读取已保存的单策略运行和账户对账状态。':'This preview reads saved single-strategy runs and account reconciliation facts.'}</p>
  </section>
  <Link href={`${projectHref}?project_tab=knowledge`}>{m.pendingKnowledge} · {pendingReview}</Link>
 </section>;
}
