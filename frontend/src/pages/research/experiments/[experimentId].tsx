import { DateRange } from '@/components/workspace/DateRange';
import ResearchSplit from "@/components/backtests/ResearchSplit";
import { useWorkspaceDomId } from "@/components/workspace/WorkspaceTabContext";
import surface from "./[experimentId].module.css";
import { Button } from "@/components/workspace/Button";
import WorkProgress from '@/components/research/WorkProgress';
import SavedAnalysis from '@/components/research/SavedAnalysis';
import CodexChat from '@/components/research/CodexChat';
import {BudgetSummary} from '@/components/research/WorkspacePanels';
import {getExperimentWorkspace} from '@/api/research-topics';
import {flowMessages} from '@/i18n/messages/workbench';
import dockStyles from '@/styles/DiscussionDock.module.css';
import ResearchReport from '@/components/research/ResearchReport';
import CandidateComparison from '@/components/research/CandidateComparison';
import CandidateAdoption from '@/components/research/CandidateAdoption';
import {researchPathMessages} from '@/i18n/messages/research-paths';
import { selectedCandidates, toggleCandidate } from '@/utils/researchComparison';
import { pageOffset, queryText, safeResearchReturn } from '@/utils/researchNavigation';
import { useResearchQuery } from "@/hooks/useResearchQuery";
import { Parameters } from "@/components/research/WorkspacePanels";
import { metricName, metricValue, metricUnavailableReason } from "@/utils/researchWorkspace";
import { SelectControl } from "@/components/workspace/SelectControl";
import styles from "@/styles/Research.module.css";
import { researchStatus } from "@/i18n/messages/research";
import type { CSSProperties } from "react";
import Link from "@/components/workspace/WorkspaceLink";
import { useWorkspaceRouter as useRouter } from "@/components/workspace/WorkspaceTabContext";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { cancelResearch, retryArtifactTrial } from "@/api/research-topics";
import {
  getResearchExperiment,
  deleteResearchBacktest,
  listExperimentChildren,
  listExperimentCandidates,
  listExperimentRounds,
  listExperimentTrials,
  researchArtifactUrl,
} from "@/api/research";
import AppShell from "@/components/AppShell";
import Badge from "@/components/Badge";
import { DialogGroup as ContextGroup, DialogLink as ContextLink, DialogLinks as ContextLinks, DialogStack as ContextStack, DialogStat as ContextStat, DialogStats as ContextStats, WorkspaceConfirmDialog, WorkspaceDialog } from "@/components/workspace/WorkspaceDialog";
import { DenseDataTable } from "@/components/workspace/DenseDataTable";
import { researchNavigationMessages } from "@/i18n/messages/research-navigation";
import { useI18n } from "@/i18n/provider";
import type {
  ExperimentCandidate,
  ExperimentTrial,
  ResearchExperiment,
} from "@/types/research";

const TERMINAL = new Set(["completed", "partially_failed", "failed", "cancelled"]);

export default function ResearchExperimentPage() {
  const router = useRouter();
 const domId=useWorkspaceDomId();
  const { locale } = useI18n();
  const isZh = locale === "zh-CN"; const f=flowMessages[locale], r=researchPathMessages[locale];
  const id = typeof router.query.experimentId === "string" ? router.query.experimentId : "";
  const [reviewCandidate,setReviewCandidate]=useState<ExperimentCandidate|null>(null);
  const [cancelOpen,setCancelOpen]=useState(false),[cancelling,setCancelling]=useState(false);
  const [error, setError] = useState<string | null>(null);
  const [deletingRunId, setDeletingRunId] = useState<string | null>(null);
  const [pendingDeleteRunId, setPendingDeleteRunId] = useState<string | null>(null);
  const [pendingRetry,setPendingRetry]=useState<ExperimentTrial|null>(null),[retrying,setRetrying]=useState(false),[retryError,setRetryError]=useState('');
  const retryRequest=useRef({attempt:'',key:''}),retryLocked=useRef(false);

  const [chatExpanded,setChatExpanded]=useState(false);
  const workFetcher=useCallback(()=>getExperimentWorkspace(id),[id]);
  const workQuery=useResearchQuery(workFetcher,x=>TERMINAL.has(x.status),Boolean(id));
  const work=workQuery.data;
  const experimentTabs=['progress','results','comparison','runs'] as const;
  const [initialTab,setInitialTab]=useState<{id:string;tab:'progress'|'results'}|null>(null);
  useEffect(()=>{if(work&&initialTab?.id!==id)setInitialTab({id,tab:TERMINAL.has(work.status)?'results':'progress'});},[work,id,initialTab]);
  const tab=experimentTabs.find(t=>t===router.query.tab)||(router.query.compare==='1'?'comparison':initialTab?.id===id?initialTab.tab:'progress');
  const chatTopic=work?.topic_id, chatPhase=work?.summary.phase;
  const chatOwner=useRef('');
  useEffect(()=>{if(chatTopic&&chatOwner.current!==chatTopic){chatOwner.current=chatTopic;const saved=sessionStorage.getItem(`research-chat:${chatTopic}`);setChatExpanded(saved==='open'||(saved===null&&['planning','revision','analysis'].includes(chatPhase||'')));}},[chatTopic,chatPhase]);
  function expandChat(open:boolean){setChatExpanded(open);if(work)sessionStorage.setItem(`research-chat:${work.topic_id}`,open?'open':'closed');}
  const fetcher=useCallback(async()=>{
    const lists=tab==='comparison'||tab==='runs';
    const [experiment,trials,rounds,candidates,children]=await Promise.allSettled([getResearchExperiment(id),lists?listExperimentTrials(id):Promise.resolve([]),lists?listExperimentRounds(id):Promise.resolve([]),lists?listExperimentCandidates(id):Promise.resolve([]),tab==='results'?listExperimentChildren(id):Promise.resolve([])]);
    if (experiment.status === 'rejected') throw experiment.reason;
    return {experiment: experiment.value, trials: trials.status === 'fulfilled' ? trials.value : [], rounds: rounds.status === 'fulfilled' ? rounds.value : [], candidates: candidates.status === 'fulfilled' ? candidates.value : [], children: children.status === 'fulfilled' ? children.value : [], partialErrors: [trials,rounds,candidates,children].flatMap(result => result.status === 'rejected' ? [String(result.reason)] : [])};
  },[id,tab]);
  const query=useResearchQuery(fetcher,x=>TERMINAL.has(x.experiment.status),Boolean(work)&&tab!=='progress');
  const refreshWork=workQuery.refresh, refreshDetails=query.refresh;
  const refresh=useCallback(async()=>{await Promise.all([refreshWork(),refreshDetails()]);},[refreshWork,refreshDetails]);
  const experiment=query.data?.experiment;
  const trials=query.data?.trials||[],rounds=query.data?.rounds||[],candidates=query.data?.candidates||[],children=query.data?.children||[];
  const selectedRound = queryText(router.query.round) || 'latest';
  const sample = queryText(router.query.sample), cost = queryText(router.query.cost);
  const selected = selectedCandidates(router.query.candidates, candidates);
  const selectedIds = selected.map(c => c.id);
  function changeQuery(values: Record<string, string>) { const reset=['round','sample','cost'].some(key=>key in values)?{trialOffset:'0',candidateOffset:'0',costOffset:'0'}:{}; void router.push({ pathname: router.pathname, query: { ...router.query,...reset, ...values } }, undefined, { shallow: true, scroll: false }); }
  function setSelectedRound(round: string) { changeQuery({ round, trialOffset:'0', candidateOffset:'0' }); }
  function tablePaging(key:string){return {pagination:{pageIndex:pageOffset(router.query[key])/20,pageSize:20},onPaginationChange:(update:import('@tanstack/react-table').Updater<import('@tanstack/react-table').PaginationState>)=>{const before={pageIndex:pageOffset(router.query[key])/20,pageSize:20};const next=typeof update==='function'?update(before):update;changeQuery({[key]:String(next.pageIndex*20)});},pageSizeOptions:[20]};}
  const backtestHref = useCallback((runId: string) => ({ pathname: `/backtests/${runId}`, query: { returnTo: router.asPath } }), [router.asPath]);
  const roundId=selectedRound==='latest'?[...rounds].sort((a,b)=>b.ordinal-a.ordinal)[0]?.id:selectedRound==='all'?undefined:selectedRound;
  const visibleCandidates=candidates.filter(c=>c.isBaseline||!roundId||c.roundId===roundId).sort((a,b)=>(a.paretoRank??Infinity)-(b.paretoRank??Infinity)||a.ordinal-b.ordinal);
  const candidateIds=new Set(visibleCandidates.map(c=>c.id));
  const visibleTrials=trials.filter(t=>(!roundId||(t.candidateId&&candidateIds.has(t.candidateId)))&&(!sample||t.sampleKind===sample)&&(!cost||t.costScenario===cost)).sort((a,b)=>Number(b.sampleKind==='out_of_sample')-Number(a.sampleKind==='out_of_sample')||a.ordinal-b.ordinal);

  async function cancelExperiment() {
    if (!work) return;
    try {
      await cancelResearch(work.topic_id,"experiment",work.id);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function retryInterruptedTrial() {
    if(!pendingRetry||!work||retryLocked.current)return;
    retryLocked.current=true;setRetrying(true);setRetryError('');
    const attempt=`${pendingRetry.id}:${pendingRetry.attempt}`;
    if(retryRequest.current.attempt!==attempt)retryRequest.current={attempt,key:crypto.randomUUID()};
    try {await retryArtifactTrial(work.topic_id,pendingRetry.id,retryRequest.current.key);setPendingRetry(null);await refresh();}
    catch(err){setRetryError(err instanceof Error?err.message:String(err));}
    finally {retryLocked.current=false;setRetrying(false);}
  }

  const deleteExperimentBacktest = useCallback(async () => {
    const runId = pendingDeleteRunId;
    if (!runId) return;
    if (!experiment || !TERMINAL.has(experiment.status)) return;
    setDeletingRunId(runId);
    try {
      await deleteResearchBacktest(experiment.id, runId);
      await refresh();
      setPendingDeleteRunId(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setDeletingRunId(null);
    }
  }, [experiment, pendingDeleteRunId, refresh]);

  const report = experiment?.report || {};
  const termination = report.termination;
  const counts = report.counts || experiment?.progress || {};
  const bestTrial = report.bestOutOfSampleTrial;
  const isEffectivenessStudy = experiment?.studyKind === "support_resistance_effectiveness_v3";
  const reportArtifacts = asRecord(asRecord(experiment?.runManifest).reportArtifacts);
  const artifactFiles = asRecord(reportArtifacts.files);
  const trialColumns = useMemo(() => [
    { id: "ordinal", header: "#", accessor: (trial: ExperimentTrial) => trial.ordinal, sortable: true, width: 70 },
    { id: "status", header: isZh ? "状态" : "Status", accessor: (trial: ExperimentTrial) => researchStatus(trial.status,isZh?"zh-CN":"en-US"), sortable: true, width: 130 },
    { id: "sample", header: isZh ? "样本" : "Sample", accessor: (trial: ExperimentTrial) => isZh ? (trial.sampleKind==="in_sample"?"样本内":"样本外") : trial.sampleKind, sortable: true, width: 120 },
    { id: "cost", header: isZh ? "成本" : "Cost", accessor: (trial: ExperimentTrial) => trial.costScenario, sortable: true, width: 120 },
    { id: "window", header: isZh ? "窗口" : "Window", accessor: (trial: ExperimentTrial) => `${trial.windowStart} → ${trial.windowEnd}`, width: 230 },
    { id: "return", header: isZh ? "收益" : "Return", accessor: (trial: ExperimentTrial) => trial.metrics.total_return, cell: (value: unknown) => metricValue("total_return",value,locale), sortable: true, width: 110 },
    { id: "sharpe", header: "Sharpe", accessor: (trial: ExperimentTrial) => trial.metrics.sharpe, cell: (value: unknown) => formatMetric(value), sortable: true, width: 110 },
    { id: "trade_count", header: f.trades, accessor: (trial: ExperimentTrial) => trial.metrics.trade_count, cell: (value: unknown) => metricValue("trade_count",value,locale), width: 120 },
    {
      id: "closed_lots", width: isZh ? 240 : 364,
      header: ["closed_batch_count", "win_rate", "profit_factor"].map(key => metricName(key, locale)).join(" / "),
      accessor: (trial: ExperimentTrial) => trial.metrics.closed_batch_count,
      cell: (value: unknown, { metrics }: ExperimentTrial) => {
        const reason = metrics.metric_unavailable_reasons?.profit_factor ?? metrics.metric_unavailable_reasons?.win_rate;
        const hint = metricUnavailableReason(reason, locale);
        const factor = reason === "no_losing_trades" ? hint : metricValue("profit_factor", metrics.profit_factor, locale);
        return <span title={hint || undefined}>{metricValue("closed_batch_count", value, locale)} / {metricValue("win_rate", metrics.win_rate, locale)} / {factor}</span>;
      },
    },
    { id: "delisting_sensitivity", header: isZh ? "退市末价敏感性" : "Delisting last-close sensitivity", accessor: (trial: ExperimentTrial) => trial.metrics.delisting_last_close_sensitivity, cell: (value: unknown, trial: ExperimentTrial) => <>{metricValue('delisting_last_close_sensitivity',value,locale)}<p>{metricUnavailableReason(asRecord(trial.metrics.metric_unavailable_reasons).delisting_last_close_sensitivity,locale)}</p></>, width: 250 },
    { id: "attempt", header: r.attempts, accessor: (trial: ExperimentTrial) => trial.attempt, width: 110 },
    { id: "failure", header: isZh ? "失败原因" : "Failure reason", accessor: (trial: ExperimentTrial) => trial.errorMessage || trial.errorCode || "—", cell: (value:unknown,trial:ExperimentTrial)=><><span>{String(value)}</span>{typeof experiment?.runManifest.runtimeArtifactId==='string'&&trial.status==='failed'&&trial.errorCode==='artifact_trial_interrupted'&&<p><Button type='button' variant='secondary' onClick={()=>{setRetryError('');setPendingRetry(trial);}}>{r.retryTrial}</Button></p>}</>, width: 240 },
    { id: "backtest", header: isZh ? "回测" : "Backtest", accessor: (trial: ExperimentTrial) => trial.backtestRunId || "", cell: (_value: unknown, trial: ExperimentTrial) => trial.backtestRunId ? <span className={surface.surface1}><Link href={backtestHref(trial.backtestRunId)} className={surface.surface2}>{trial.backtestRunId.slice(0, 8)}</Link>{experiment && TERMINAL.has(experiment.status) ? <Button variant="danger" type="button" disabled={deletingRunId === trial.backtestRunId} onClick={() => setPendingDeleteRunId(trial.backtestRunId)} className={surface.tableDeleteButton}>{deletingRunId === trial.backtestRunId ? "…" : (isZh ? "删除" : "Delete")}</Button> : null}</span> : trial.backtestDeletedAt ? <span title={trial.backtestDeletedAt}>{isZh ? "已删除" : "Deleted"}</span> : "—", width: 180 },
  ], [deletingRunId, experiment, isZh,locale,backtestHref,f.trades,r.attempts,r.retryTrial]);
  const childColumns = useMemo(() => [
    { id: "phase", header: isZh ? "阶段" : "Phase", accessor: (child: ResearchExperiment) => String(child.spec.validationPhase || child.studyKind), sortable: true, filterable: true, width: 180 },
    { id: "status", header: isZh ? "状态" : "Status", accessor: (child: ResearchExperiment) => child.status, sortable: true, filterable: true, width: 130 },
    { id: "progress", header: isZh ? "进度" : "Progress", accessor: (child: ResearchExperiment) => `${Number(child.progress.completed || 0)} / ${Number(child.progress.total || 0)}`, width: 130 },
    { id: "id", header: "ID", accessor: (child: ResearchExperiment) => child.id, cell: (_: unknown, child: ResearchExperiment) => <Link href={`/research/experiments/${child.id}`} className={surface.surface2}>{child.id.slice(0, 8)}</Link>, width: 120 },
  ], [isZh]);
  const candidateColumns = [
    {id:'adoption',header:r.reviewOutcome,accessor:(candidate:ExperimentCandidate)=>candidate.id,cell:(_:unknown,candidate:ExperimentCandidate)=>candidate.isBaseline?<span>{r.baseline}</span>:<Button type='button' variant='secondary' onClick={()=>setReviewCandidate(candidate)}>{r.reviewOutcome}</Button>,width:180},
    { id: 'select', header: isZh ? '比较' : 'Compare', accessor: (candidate: ExperimentCandidate) => candidate.id, cell: (_: unknown, candidate: ExperimentCandidate) => <input type='checkbox' aria-label={candidate.isBaseline ? r.baseline : `${isZh ? '选择候选' : 'Select candidate'} ${candidate.ordinal + 1}`} checked={selectedIds.includes(candidate.id)} disabled={!selectedIds.includes(candidate.id) && selectedIds.length >= 4} onChange={() => changeQuery({ candidates: toggleCandidate(selectedIds, candidate.id).join(',') })} />, width: 70 },
    { id: "rank", header: isZh ? "排名" : "Rank", accessor: (candidate: ExperimentCandidate) => candidate.paretoRank ?? Number.MAX_SAFE_INTEGER, cell: (value: unknown) => Number(value) === Number.MAX_SAFE_INTEGER ? "—" : String(value), sortable: true, width: 90 },
    { id: "candidate", header: isZh ? "候选" : "Candidate", accessor: (candidate: ExperimentCandidate) => candidate.isBaseline ? r.baseline : String(candidate.ordinal+1), sortable: true, width: 120 },
    { id: "overrides", header: isZh ? "参数覆盖" : "Overrides", accessor: (candidate: ExperimentCandidate) => candidate.overrides, cell: (_value: unknown,candidate:ExperimentCandidate) => <Parameters values={candidate.overrides}/>, width: 280 },
    { id: "return", header: isZh ? "样本外收益" : "OOS return", accessor: (candidate: ExperimentCandidate) => candidate.aggregateMetrics.oos_total_return, cell: (value: unknown) => metricValue("total_return",value,locale), sortable: true, width: 130 },
    { id: "sharpe", header: "Sharpe", accessor: (candidate: ExperimentCandidate) => candidate.aggregateMetrics.oos_sharpe, cell: (value: unknown) => formatMetric(value), sortable: true, width: 110 },
    { id: "drawdown", header: isZh ? "回撤" : "Drawdown", accessor: (candidate: ExperimentCandidate) => candidate.aggregateMetrics.oos_max_drawdown, cell: (value: unknown) => metricValue("max_drawdown",value,locale), sortable: true, width: 130 },
    { id: "verification", header: isZh ? "验证回测" : "Verification", accessor: (candidate: ExperimentCandidate) => verificationRunId(candidate), cell: (_value: unknown, candidate: ExperimentCandidate) => { const runId = verificationRunId(candidate); const deletedAt = verificationDeletedAt(candidate); return runId ? <span className={surface.surface1}><Link href={backtestHref(runId)} className={surface.surface2}>{runId.slice(0, 8)}</Link>{experiment && TERMINAL.has(experiment.status) ? <Button variant="danger" type="button" disabled={deletingRunId === runId} onClick={() => setPendingDeleteRunId(runId)} className={surface.tableDeleteButton}>{deletingRunId === runId ? "…" : (isZh ? "删除" : "Delete")}</Button> : null}</span> : deletedAt ? <span title={deletedAt}>{isZh ? "已删除" : "Deleted"}</span> : "—"; }, width: 180 },
    { id: "draft", header: isZh ? "已保存 draft" : "Saved draft", accessor: (candidate: ExperimentCandidate) => candidate.promotedStrategyId || "", cell: (_: unknown, candidate: ExperimentCandidate) => candidate.promotedStrategyId ? <Link href={`/strategies/${candidate.promotedStrategyId}`} className={surface.surface2}>{candidate.promotedStrategyId.slice(0, 8)}</Link> : "—", width: 150 },
  ];

  return (
    <AppShell appearance="research" contentMode="conversation"
      title={work?.name||(isZh?"研究实验":"Research experiment")}
      subtitle={work?.topic_title||id}
      actions={experiment ? (
        <>
          <Link href={safeResearchReturn(router.query.returnTo,`/research/${experiment.researchTopicId}`)} className={surface.linkButton}>{isZh ? "查看研究问题" : "View research topic"}</Link>
          <WorkspaceDialog layer={1400} triggerLabel={isZh ? "实验详情" : "Experiment Details"} title={isZh ? "实验上下文" : "Experiment Context"}>
            <ContextStack>
              <ContextGroup title={isZh ? "当前状态" : "Current Status"}>
                <ContextStats>
                  <ContextStat label={isZh ? "状态" : "Status"} value={experiment.status} />
                  <ContextStat label={isZh ? "进度" : "Progress"} value={`${experiment.progress.completed ?? "—"} / ${experiment.progress.total ?? "—"}`} />
                  <ContextStat label={f.currentRound} value={work?.round_progress?`R${work.round_progress.ordinal}`:"—"} />
                </ContextStats>
              </ContextGroup>
              <ContextGroup title={isZh ? "快速入口" : "Quick Links"}>
                <ContextLinks><ContextLink href={safeResearchReturn(router.query.returnTo,`/research/${experiment.researchTopicId}`)}>{isZh ? "查看研究问题" : "View research topic"}</ContextLink><ContextLink href="/research">{isZh ? "返回研究列表" : "Back to research"}</ContextLink></ContextLinks>
              </ContextGroup>
            </ContextStack>
          </WorkspaceDialog>
        </>
      ) : undefined}
    >
      <CandidateAdoption topicId={work?.topic_id || ''} candidate={reviewCandidate} onClose={()=>setReviewCandidate(null)} onChange={refresh}/>
      <WorkspaceConfirmDialog open={!!pendingRetry} onOpenChange={open=>{if(!open&&!retrying)setPendingRetry(null);}} title={r.retryTrial} confirmLabel={r.retryTrial} cancelLabel={r.close} confirming={retrying} onConfirm={()=>void retryInterruptedTrial()}><p>{r.retryTrialNote}</p><p>{r.attempts}: {pendingRetry?.attempt}</p>{retryError&&<p role='alert' className={styles.error}>{retryError}</p>}</WorkspaceConfirmDialog>
      <WorkspaceConfirmDialog layer={1400} open={cancelOpen} onOpenChange={setCancelOpen} title={f.cancelExperiment} cancelLabel={isZh?'返回':'Back'} confirmLabel={f.cancelExperiment} confirming={cancelling} onConfirm={async()=>{setCancelling(true);try{await cancelExperiment();setCancelOpen(false);}finally{setCancelling(false);}}}>{isZh?'取消本实验的未完成计算，保留已保存结果。':'Cancel unfinished computations in this experiment and retain saved results.'}</WorkspaceConfirmDialog>
      <WorkspaceConfirmDialog layer={1400}
        open={pendingDeleteRunId !== null}
        onOpenChange={(open) => {
          if (!open) setPendingDeleteRunId(null);
        }}
        title={isZh ? "删除研究回测" : "Delete research backtest"}
        description={pendingDeleteRunId || undefined}
        cancelLabel={isZh ? "取消" : "Cancel"}
        confirmLabel={deletingRunId ? (isZh ? "删除中…" : "Deleting…") : (isZh ? "确认删除" : "Delete backtest")}
        confirming={deletingRunId !== null}
        onConfirm={() => void deleteExperimentBacktest()}
      >
        {isZh
          ? "将删除这条回测的运行数据。Trial 参数、指标、候选证据和已生成报告会继续保留，并记录删除时间。"
          : "This deletes the run data. Trial parameters, metrics, candidate evidence, and generated reports remain available with a deletion timestamp."}
      </WorkspaceConfirmDialog>
      {error||query.error||workQuery.error ? <p role="alert" className={surface.surface3}>{error||query.error||workQuery.error}</p> : null}
      {query.data?.partialErrors.map((message,index)=><p role="alert" className={styles.error} key={index}>{message}</p>)}
      {!work ? <p>{workQuery.error||f.loading}</p> : <ResearchSplit topic={work.topic_id} experiment><div className={dockStyles.layout}><div className={styles.stack}>
        <nav className={styles.contextBar} aria-label={f.source}><Link href='/research'>{isZh?'研究':'Research'}</Link>{work.project_id?<Link href={`/research/projects/${work.project_id}`}>{work.project_name}</Link>:<span>{researchNavigationMessages[locale].independent}</span>}<Link href={safeResearchReturn(router.query.returnTo,`/research/${work.topic_id}`)}>{work.topic_title}</Link><span>{f.currentRound} R{work.round_progress?.ordinal??'—'} · {isZh?'方案':'Plan'} v{work.plan_revision??'—'}</span></nav>
        {!work.is_current_plan&&<p role='status'>{f.history}</p>}
        <nav className={styles.tabs} role='tablist' aria-label={work.name}>{experimentTabs.map((value,i)=><Button type="submit" variant="secondary" key={value} id={domId(`experiment-tab-${value}`)} role='tab' aria-selected={tab===value} aria-controls={domId(`experiment-panel-${tab}`)} tabIndex={tab===value?0:-1} className={styles.button} onClick={()=>changeQuery({tab:value})} onKeyDown={event=>{if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;event.preventDefault();const next=event.key==='Home'?0:event.key==='End'?3:(i+(event.key==='ArrowRight'?1:3))%4;changeQuery({tab:experimentTabs[next]});document.getElementById(domId(`experiment-tab-${experimentTabs[next]}`))?.focus();}}>{f[value]}</Button>)}</nav>
        <div role='tabpanel' id={domId(`experiment-panel-${tab}`)} aria-labelledby={domId(`experiment-tab-${tab}`)} className={styles.stack}>
        <div className={styles.toolbar}><Badge>{researchStatus(work.status,locale)}</Badge><Button type="submit" variant="secondary" className={styles.button} disabled={workQuery.loading||query.loading} onClick={()=>void refresh()}>{isZh?'刷新':'Refresh'}</Button></div>
        {tab==='progress'&&<section className={styles.panel}><WorkProgress summary={work.summary} round={work.round_progress}/><h2>{f.budget}</h2><BudgetSummary budget={work.summary.budget}/>{work.error_message&&<p role='alert' className={styles.error}>{work.error_code}: {work.error_message}</p>}<h2>{f.planned}</h2>{!work.next_steps.length?<p>{f.noNext}</p>:work.next_steps.map(step=><p key={step.id}>{step.type==='holdout'?(isZh?'留出验证':'Holdout validation'):(isZh?'实验':'Experiment')} · {researchStatus(step.status,locale)} {step.experiment_id&&<Link href={`/research/experiments/${step.experiment_id}`}>{f.viewProgress}</Link>}</p>)}<h2>{f.recent}</h2>{work.events.map((event,i)=><p key={i}>R{event.round} · {researchStatus(event.status,locale)} · {event.at?new Date(event.at).toLocaleString(locale):'—'}</p>)}{!TERMINAL.has(work.status)&&<Button type="submit" variant="danger" className={styles.danger} onClick={()=>setCancelOpen(true)}>{f.cancelExperiment}</Button>}</section>}
        {tab==='results'&&<section className={styles.panel}><h2>{f.latestAnalysis}</h2><SavedAnalysis analysis={work.analysis}/>{work.analysis?.outcome==='continue'&&<p>{f.continued}</p>}{work.analysis?.outcome==='engineering'&&<p>{f.proposed}</p>}<h3>{f.planned}</h3>{work.next_steps.length?work.next_steps.map(step=><p key={step.id}>{step.type==='holdout'?(isZh?'留出验证':'Holdout validation'):(isZh?'实验':'Experiment')} · {researchStatus(step.status,locale)}</p>):<p>{f.noNext}</p>}</section>}
        {tab!=='progress'&&!experiment&&<p>{query.error||f.loading}</p>}
        {experiment&&<>
          {tab==='results'&&<>
          {isEffectivenessStudy ? (
            <section className={surface.surface4}>
              <h2 className={surface.surface5}>{isZh ? "预注册有效性判定" : "Pre-registered effectiveness decision"}</h2>
              <div className={surface.summaryGrid}>
                <MetricCard label={isZh ? "最终判定" : "Final decision"} value={String(report.decision || (isZh ? "待完成" : "Pending"))} />
                <MetricCard label={isZh ? "当前阶段" : "Current phase"} value={String(experiment.progress.phase || "—")} />
                <MetricCard label={isZh ? "回测预算" : "Backtest budget"} value={`${Number(experiment.progress.scheduled || 0)} / 200`} />
                <MetricCard label={isZh ? "报告状态" : "Report status"} value={String(reportArtifacts.status || "pending")} />
              </div>
              {children.length ? (
                <div className={surface.surface6}><DenseDataTable columns={childColumns} rows={children} getRowId={(child) => child.id} emptyText={isZh ? "尚无子实验。" : "No child experiments."} ariaLabel={isZh ? "子实验" : "Child experiments"} /></div>
              ) : null}
              {Object.keys(artifactFiles).length ? (
                <div className={surface.surface7}>
                  {([
                    ["markdownZh", "Markdown 中文"], ["markdownEn", "Markdown EN"],
                    ["pdfZh", "PDF 中文"], ["pdfEn", "PDF EN"],
                  ] as const).map(([kind, label]) => artifactFiles[kind] ? (
                    <a key={kind} href={researchArtifactUrl(experiment.id, kind)} className={surface.linkButton}>{label}</a>
                  ) : null)}
                </div>
              ) : null}
            </section>
          ) : null}

          <section className={surface.surface4}>
            <h2 className={surface.surface5}>{isZh ? "执行摘要" : "Execution summary"}</h2>
            <div className={surface.summaryGrid}>
              <MetricCard label={isZh ? "完成 Trial" : "Completed trials"} value={`${counts.completed ?? "—"} / ${counts.total ?? "—"}`} />
              <MetricCard label={isZh ? "失败" : "Failed"} value={String(counts.failed ?? "—")} />
              <MetricCard label={isZh ? "策略停止" : "Termination"} value={termination?.reason ? terminationLabel(termination.reason, isZh) : "—"} />
            </div>
            {bestTrial ? (
              <div><p>{f.window}: {experiment.spec.outOfSample?.startDate||"—"} — {experiment.spec.outOfSample?.endDate||"—"} · {f.cost}: {bestTrial.costScenario||"—"} · {f.trades}: {metricValue("trade_count",bestTrial.metrics?.trade_count,locale)} · Sharpe: {metricValue('sharpe',bestTrial.metrics?.sharpe,locale)} · {isZh?'最大回撤':'Maximum drawdown'}: {metricValue('max_drawdown',bestTrial.metrics?.max_drawdown,locale)}</p><p className={surface.surface8}>
                {isZh ? "最佳样本外 Trial：" : "Best out-of-sample trial: "}
                {bestTrial.backtestRunId ? (
                  <Link href={backtestHref(bestTrial.backtestRunId)} className={surface.surface2}>
                    {bestTrial.trialId.slice(0, 8)} · {metricValue("total_return",bestTrial.metrics?.total_return,locale)}
                  </Link>
                ) : bestTrial.trialId.slice(0, 8)}
              </p></div>
            ) : null}
          </section>

          </>}
          {(tab==='comparison'||tab==='runs')&&<>
          <section className={surface.surface4}>
            <h2 className={surface.surface5}>{isZh ? "自适应轮次与 Pareto 候选" : "Adaptive rounds and Pareto candidates"}</h2>
            {rounds.length ? (
              <div className={surface.surface9}>
                <SelectControl aria-label={isZh?"轮次":"Round"} value={selectedRound} onValueChange={setSelectedRound} options={[{value:"latest",label:isZh?"最新轮次":"Latest round"},{value:"all",label:isZh?"全部轮次":"All rounds"},...rounds.map(round=>({value:round.id,label:`R${round.ordinal} · ${researchStatus(round.status,locale)}`}))]}/>
              </div>
            ) : <p className={surface.surface10}>{isZh ? "尚无已提交轮次。" : "No rounds have been submitted yet."}</p>}
            {candidates.length ? (
              <><div className={styles.toolbar}>
                {tab==='comparison'&&<><Button type="submit" variant="secondary" className={styles.button} disabled={selected.length < 2} onClick={() => changeQuery({ compare: '1' })}>{isZh ? '比较所选' : 'Compare selected'} ({selected.length}/4)</Button>
                <Button type="submit" variant="secondary" className={styles.button} disabled={!selected.length} onClick={() => changeQuery({ candidates: '', compare: '' })}>{isZh ? '清空选择' : 'Clear selection'}</Button></>}
                <SelectControl aria-label={isZh ? '样本筛选' : 'Sample filter'} value={sample ? `sample:${sample}` : 'all'} onValueChange={value => changeQuery({ sample: value === 'all' ? '' : value.slice(7) })} options={[{value:'all',label:isZh?'全部样本':'All samples'},...Array.from(new Set(trials.map(t=>t.sampleKind))).sort().map(value=>({value:`sample:${value}`,label:value==='in_sample'?(isZh?'样本内':'In sample'):value==='out_of_sample'?(isZh?'样本外':'Out of sample'):value}))]} />
                <SelectControl aria-label={isZh ? '成本筛选' : 'Cost filter'} value={cost ? `cost:${cost}` : 'all'} onValueChange={value => changeQuery({ cost: value === 'all' ? '' : value.slice(5) })} options={[{value:'all',label:isZh?'全部成本':'All costs'},...Array.from(new Set(trials.map(t=>t.costScenario))).sort().map(value=>({value:`cost:${value}`,label:value}))]} />
              </div>
              {tab==='comparison'&&<DenseDataTable {...tablePaging("candidateOffset")} columns={candidateColumns} rows={visibleCandidates} getRowId={(candidate) => candidate.id} emptyText={isZh ? "尚无 Pareto 候选。" : "No Pareto candidates."} ariaLabel={isZh ? "Pareto 候选" : "Pareto candidates"} />}</>
            ) : null}
          </section>

          {tab==='comparison'&&router.query.compare === '1' && selected.length >= 2 && <CandidateComparison baselineCandidates={candidates.filter(c=>c.isBaseline)} experiment={experiment} candidates={selected} rounds={rounds} trials={trials} sample={sample} cost={cost} onReference={id => changeQuery({ candidates: [id, ...selectedIds.filter(value => value !== id)].join(',') })} />}
          {tab==='comparison'&&<section className={surface.surface4}><h2>{isZh?'样本外成本敏感性':'Out-of-sample cost sensitivity'}</h2><div className={styles.tableScroll}><table className={styles.table}><thead><tr><th>{isZh?'候选':'Candidate'}</th><th>{isZh?'样本窗口与成本':'Sample window & costs'}</th><th>{isZh?'收益率':'Return'}</th><th>Sharpe</th><th>{isZh?'回撤':'Drawdown'}</th><th>{isZh?'成交笔数':'Fill count'}</th><th>{isZh?'状态':'Status'}</th></tr></thead><tbody>{visibleTrials.filter(t=>t.sampleKind==='out_of_sample').slice(pageOffset(router.query.costOffset),pageOffset(router.query.costOffset)+20).map(t=><tr key={t.id}><th>{t.candidateId?(candidates.find(c=>c.id===t.candidateId)?.isBaseline?r.baseline:(candidates.find(c=>c.id===t.candidateId)?.ordinal??-1)+1):'—'}</th><td><DateRange start={t.windowStart} end={t.windowEnd} /><br/>{t.costScenario}</td><td>{metricValue('total_return',t.metrics.total_return,locale)}</td><td>{metricValue('sharpe',t.metrics.sharpe,locale)}</td><td>{metricValue('max_drawdown',t.metrics.max_drawdown,locale)}</td><td>{metricValue('trade_count',t.metrics.trade_count,locale)}</td><td>{researchStatus(t.status,locale)}</td></tr>)}</tbody></table></div><div className={styles.toolbar}><Button type="submit" variant="secondary" className={styles.button} disabled={!pageOffset(router.query.costOffset)} onClick={()=>changeQuery({costOffset:String(Math.max(0,pageOffset(router.query.costOffset)-20))})}>{f.previous}</Button><Button type="submit" variant="secondary" className={styles.button} disabled={pageOffset(router.query.costOffset)+20>=visibleTrials.filter(t=>t.sampleKind==='out_of_sample').length} onClick={()=>changeQuery({costOffset:String(pageOffset(router.query.costOffset)+20)})}>{f.next}</Button></div></section>}

          {tab==='runs'&&<section className={surface.surface4}>
            <h2 className={surface.surface5}>{isZh ? "Trial 明细" : "Trial details"}</h2>
            <DenseDataTable {...tablePaging("trialOffset")} columns={trialColumns} rows={visibleTrials} getRowId={(trial) => trial.id} emptyText={isZh ? "尚无 Trial。" : "No trials yet."} ariaLabel={isZh ? "Trial 明细" : "Trial details"} />
          </section>}
          </>}

          {tab==='results'&&<>
          <section className={surface.surface4}>
            <h2 className={surface.surface5}>{isZh ? "稳健性报告" : "Robustness report"}</h2>
            {Object.keys(report).length ? (
              <>
                {report.disclaimer ? <p className={surface.surface3}>{report.disclaimer}</p> : null}
                <ResearchReport key={id} id={id} />
              </>
            ) : <p className={surface.surface10}>{isZh ? "报告将在实验结束或自动停止后生成。" : "The report is generated after completion or an automatic stop."}</p>}
          </section>

          <section className={surface.surface4}>
            <ResearchReport key={`spec:${id}`} id={id} source="spec" />
            <ResearchReport key={`manifest:${id}`} id={id} source="manifest" />
          </section>
          </>}
        </>}
        </div></div><CodexChat key={work.topic_id} dock topicId={work.topic_id} expanded={chatExpanded} onExpandedChange={expandChat} onState={()=>{}} onResearchChange={refresh}/></div></ResearchSplit>
      }
    </AppShell>
  );
}

function formatMetric(value: unknown) {
  return typeof value === "number" && Number.isFinite(value) ? value.toFixed(4) : "—";
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {};
}

function verificationRunId(candidate: ExperimentCandidate): string {
  const runId = asRecord(candidate.aggregateMetrics.verification).runId;
  return typeof runId === "string" ? runId : "";
}

function verificationDeletedAt(candidate: ExperimentCandidate): string {
  const deletedAt = asRecord(candidate.aggregateMetrics.verification).deletedAt;
  return typeof deletedAt === "string" ? deletedAt : "";
}

function terminationLabel(reason: string, isZh: boolean) {
  const labels: Record<string, [string, string]> = {
    running: ["运行中", "Running"],
    all_trials_completed: ["全部 Trial 完成", "All trials completed"],
    time_limit_reached: ["达到运行时间上限", "Time limit reached"],
    target_reached: ["达到目标指标", "Target metric reached"],
    max_rounds_reached: ["达到轮数上限", "Round limit reached"],
    max_trials_reached: ["达到 Backtest 上限", "Backtest limit reached"],
    no_valid_candidates: ["没有有效候选", "No valid candidates"],
    no_novel_candidates: ["没有新候选", "No novel candidates"],
    controller_failed: ["研究控制器失败", "Research controller failed"],
  };
  const label = labels[reason];
  return label ? label[isZh ? 0 : 1] : reason;
}

function MetricCard({ label, value }: { label: string; value: string }) {
  return <div className={surface.metricCard}><span className={surface.surface10}>{label}</span><strong className={surface.surface11}>{value}</strong></div>;
}

const linkButton: CSSProperties = { padding: "10px 16px", borderRadius: "var(--radius-control)", background: "var(--selected)", color: "var(--ink)", textDecoration: "none", fontWeight: 800 };

const tableDeleteButton: CSSProperties = { padding: "4px 7px", border: "1px solid var(--control-line)", borderRadius: "var(--radius-control)", background: "var(--danger-bg)", color: "var(--danger)", fontWeight: 700, cursor: "pointer" };
