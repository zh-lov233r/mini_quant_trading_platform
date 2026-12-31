import ScreenEvidence from './ScreenEvidence';
import { useWorkspaceDomId } from "@/components/workspace/WorkspaceTabContext";
import { Button } from "@/components/workspace/Button";
import WorkProgress from './WorkProgress';
import ResearchGuide from './ResearchGuide';
import TopicCandidates from './TopicCandidates';
import {researchGuideMessages} from '@/i18n/messages/research-guide';
import ResearchIdentity from './ResearchIdentity';
import EngineeringPanel from './EngineeringPanel';
import ResearchOutcomes from './ResearchOutcomes';
import {researchPathMessages} from '@/i18n/messages/research-paths';
import SavedAnalysis from './SavedAnalysis';
import ResearchPlanPersistence from './ResearchPlanPersistence';
import dockStyles from '@/styles/DiscussionDock.module.css';
import {flowMessages} from '@/i18n/messages/workbench';
import {useSavedScroll} from '@/components/backtests/detailState';
import TopicProject from './TopicProject';
import Link from '@/components/workspace/WorkspaceLink';
import { useWorkspaceRouter as useRouter } from '@/components/workspace/WorkspaceTabContext';
import { useCallback, useEffect, useRef, useState } from 'react';
import AppShell from '@/components/AppShell';
import { WorkspaceConfirmDialog } from '@/components/workspace/WorkspaceDialog';
import { BudgetSummary, PlannedTrialBudget, PlanReview, SourceIdentity } from '@/components/research/WorkspacePanels';
import { useI18n } from '@/i18n/provider';
import { researchMessages, researchStatus, workspaceMessages } from '@/i18n/messages/research';
import { retryResearchStep, approveResearchPlan, cancelResearch, getResearchTopic, getTaskAnalysis, getResearchPanel, getResearchPlanHistory } from '@/api/research-topics';
import { useResearchQuery } from '@/hooks/useResearchQuery';
import { phaseText } from '@/utils/researchWorkspace';
import CodexChat, {CodexApprovalSummary} from '@/components/research/CodexChat';
import {approveCodexPlan,sendCodexMessage,controlCodex} from '@/api/codex';
import type {ChatState} from '@/types/codex';
import {isAdaptiveResearchPlan} from '@/types/research-topics';
import type { PlanHistory, TopicState, TopicDetail } from '@/types/research-topics';
import styles from '@/styles/Research.module.css';
import TopicEvidence, { TopicConclusion } from './TopicEvidence';
import { researchTabs as tabs, defaultChatExpanded, safeResearchReturn, type ResearchTab } from '@/utils/researchNavigation';
export default function ResearchTopicWorkspace({topicId,embedded=false,selectedPanel,providedChat,onPanelChange,providedState,onRefresh,panelActive=true}:{topicId?:string;embedded?:boolean;selectedPanel?:ResearchTab;providedChat?:ChatState|null;providedState?:TopicState;onRefresh?:()=>Promise<void>;panelActive?:boolean;onPanelChange?:(panel:ResearchTab | 'discussion')=>void}={}) {
  const router = useRouter();
 const domId=useWorkspaceDomId(); const id = topicId || (typeof router.query.topicId === 'string' ? router.query.topicId : '');
  const { locale } = useI18n(); const m = researchMessages[locale], w = workspaceMessages[locale], f=flowMessages[locale], g=researchGuideMessages[locale];
  const fetcher = useCallback(() => getResearchTopic(id),[id]);
  const localQuery = useResearchQuery(fetcher, x => ['completed','cancelled'].includes(x.topic.status)&&x.summary.guide.notice!=='verifying',Boolean(id)&&!providedState&&panelActive);
  const state = providedState || localQuery.data;
  const query = {error:providedState?'':localQuery.error, loading:localQuery.loading,refresh:onRefresh||localQuery.refresh};
  const phase = state?.summary.phase, guide = state?.summary.guide;
  const tab = selectedPanel || tabs.find(name => name === router.query.tab) || 'overview';
  const [panelOffsets,setPanelOffsets]=useState<Record<string,number>>({});
  const [textOffset,setTextOffset]=useState(0);
  const offset=panelOffsets[tab]||0;
  const panelName=tab==='plan'?'overview':tab;
  const extraPanel=tab==='overview'?(guide?.stage==='execution'?'evidence':['conclusion','adoption'].includes(guide?.stage||'')?'conclusion':null):null;
  const panelQuery=useResearchQuery(useCallback(async()=>{
    const [primary,extra]=await Promise.all([getResearchPanel(id,panelName,offset,textOffset),extraPanel?getResearchPanel(id,extraPanel,offset,textOffset):Promise.resolve(null)]);
    return {primary,extra};
  },[id,panelName,extraPanel,offset,textOffset]),()=>true,!!state&&panelActive);
  const historyFetcher=useCallback(()=>getResearchPlanHistory(id),[id]);
  const historyQuery=useResearchQuery(historyFetcher,()=>true,Boolean(id)&&!!state?.plan&&panelActive);
  const plan=historyQuery.data?.items.find(item=>item.id===state?.topic.current_plan_id)||null;
  const panelData=panelQuery.data?.extra||panelQuery.data?.primary;
  const data:TopicDetail|null=state&&panelData?{...state,...panelData,
    topic:panelQuery.data?.primary.topic||{...state.topic,baseline_snapshot:null,creation_context:{}},
    plan,steps:panelData.steps.length?panelData.steps:state.steps}:null;
  const panelError=panelQuery.error||historyQuery.error;
  function setTab(next: ResearchTab) { if(onPanelChange){onPanelChange(next);return Promise.resolve(true);}return router.push({ pathname: router.pathname, query: { ...router.query, tab: next } }, undefined, { shallow: true, scroll: false }); }
  const [membershipOpen,setMembershipOpen]=useState(false);
  const [chatOverride, setChatOverride] = useState<boolean | null>(null);
  useEffect(() => { const saved = sessionStorage.getItem(`research-chat:${id}`); setChatOverride(saved === null ? null : saved === 'open'); }, [id]);
  const chatExpanded = chatOverride ?? (guide?.primary_target === 'discussion' || defaultChatExpanded(phase));
  function expandChat(open: boolean) { setChatOverride(open); sessionStorage.setItem(`research-chat:${id}`, open ? 'open' : 'closed'); }
  const [autoVerify,setAutoVerify]=useState(false);
  const [feedback, setFeedback] = useState(''), [error, setError] = useState(''), [busy, setBusy] = useState(false), [confirm, setConfirm] = useState<string | null>(null), [copied, setCopied] = useState(false), [handoff, setHandoff] = useState(false);
  const [persistenceDirty,setPersistenceDirty]=useState(false);
  const [historyPage, setHistoryPage] = useState<PlanHistory | null>(null); const operationKey = useRef({ payload: '', key: '' }); const locked = useRef(false);
  const [localChatState,setChatState]=useState<ChatState|null>(null);const chatState=embedded?providedChat||null:localChatState;
  const task = data?.summary.task;
  const blockedStep = data?.steps.find(step => step.id === data.summary.step_id);
  const retryHoldout = Boolean(plan?.approved_at && blockedStep?.plan_id === plan.id && blockedStep.step_type === 'holdout' && blockedStep.status === 'blocked' && blockedStep.error_code === 'sealed_holdout' && blockedStep.experiment_id === null);
  const retryLabel = retryHoldout ? (locale === 'zh-CN' ? '重新检查并启动留出' : 'Recheck and start holdout') : (locale === 'zh-CN' ? '重试信号计算' : 'Retry signal computation');
  const instruction = locale === 'zh-CN' ? `继续 Quant 研究 ${id}（方案 ${plan ? `v${plan.revision}` : '待拟定'}${task ? `，任务 ${task.id} v${task.version}` : ''}）。通过 Quant MCP 读取最新上下文，${phase === 'analysis' ? '分析本轮已保存的实验结果并回答原研究问题，给出下一轮候选或带证据引用的结论' : '提交具体、可验证的研究方案或处理当前受阻原因'}。遵守已批准的范围、预算和封存留出约束。` : `Continue Quant research ${id} (plan ${plan ? `v${plan.revision}` : 'pending'}${task ? `, task ${task.id} v${task.version}` : ''}). Read the latest Quant MCP context, ${phase === 'analysis' ? 'analyze the saved round against the research question and return next candidates or a cited conclusion' : 'propose a concrete validated plan or resolve the current blocker'}. Respect approved scope, budget and sealed holdout constraints.`;
  const canCopyRevision = phase === 'approval' || phase === 'revision' || phase === 'planning' || (phase === 'blocked' && !data?.summary.step_id);
  const revisionInstruction = `${instruction}\n${locale === 'zh-CN' ? '修改意见' : 'Requested changes'}: ${feedback}\n${locale === 'zh-CN' ? '请提交新方案版本，保存后等待用户在 Quant 中重新批准。' : 'Save a new plan revision and wait for the user to approve it in Quant.'}`;
  async function copy(text: string) { setHandoff(true); try { await navigator.clipboard.writeText(text); setCopied(true); } catch { setError(w.copyFailed); } }
  async function act() {
    if (!data || !confirm || locked.current) return; if (confirm.startsWith('approve:') && (!chatState || (chatState.driver === 'platform_codex' && !chatState.config))) { setError(w.unavailable); return; } if (confirm.startsWith('approve:') && confirm.slice(8) !== plan?.id) { setError(w.versionChanged); setConfirm(null); return; } if (confirm.startsWith('revise:') && (confirm.slice(7) !== data.summary.step_id || !['analysis', 'blocked'].includes(data.summary.phase))) { setError(w.versionChanged); setConfirm(null); return; } locked.current = true; setBusy(true); setError('');
    const payload = `${id}:${confirm}:${plan?.id}:${data.summary.step_id}:${chatState?.config?.id}:${autoVerify}`;
    if (operationKey.current.payload !== payload) operationKey.current = { payload, key: crypto.randomUUID() };
    try { const key = operationKey.current.key; if(confirm.startsWith('retry:'))await retryResearchStep(id,confirm.slice(6),key);else if (confirm?.startsWith('approve:') && plan) await (chatState?.driver==='platform_codex'&&chatState.config?approveCodexPlan(id,confirm.slice(8),chatState.config.id,key,autoVerify):approveResearchPlan(id, confirm.slice(8), key,autoVerify)); else if (confirm?.startsWith('revise:') && data.summary.step_id) {await cancelResearch(id, 'step', confirm.slice(7), key);if(chatState?.driver==='platform_codex'&&chatState.config)await sendCodexMessage(id,revisionInstruction,chatState.config.id,`${key}-revision`);} else await cancelResearch(id, 'topic', id, key); setConfirm(null); setHistoryPage(null); await Promise.all([query.refresh(),historyQuery.refresh()]); }
    catch (err) { setError(err instanceof Error ? err.message : String(err)); setConfirm(null); setHistoryPage(null); await Promise.all([query.refresh(),historyQuery.refresh()]); } finally { locked.current = false; setBusy(false); }
  }
  async function persistenceSaved(){setConfirm(null);setHistoryPage(null);await Promise.all([query.refresh(),historyQuery.refresh()]);}
  function showDiscussion() { if (onPanelChange) { onPanelChange('discussion'); return; } expandChat(true); requestAnimationFrame(() => document.getElementById(domId("research-chat"))?.scrollIntoView({behavior:'smooth',block:'start'})); }
  function primary() {
    if (!guide) return;
    if (guide.primary_action === 'resume_ai' && chatState?.config) {
      void controlCodex(id,'resume',chatState.config.id).then(()=>query.refresh()).catch(e=>setError(String(e))); return;
    }
    if (guide.primary_target === 'discussion') { showDiscussion(); return; }
    void setTab('overview').then(() => requestAnimationFrame(() => document.getElementById(domId("research-current-step"))?.scrollIntoView({behavior:'smooth',block:'start'})));
  }
  const history = historyPage || historyQuery.data;
  const approvalPanel=embedded&&phase==='approval'&&!!plan&&(tab==='plan'||tab==='overview'&&data?.summary.guide.engineering?.status!=='draft');
  const panelScroll=useSavedScroll(`quant.research.${id}.${tab}.${approvalPanel?'approval':'panel'}`,embedded&&panelActive&&!!data&&!!phase);
  const approvalBar=plan&&<div className={styles.stickyAction}><span className={styles.small}>{m.planRevision} v{plan.revision} · {data?.summary.budget.unit==='prefix_calls'?(locale==='zh-CN'?'前缀计算':'Prefix calls'):m.trialBudget}: {data?.summary.budget.limit}</span><Button type='button' variant='primary' disabled={busy || persistenceDirty || (isAdaptiveResearchPlan(plan)&&plan.snapshot.preflight?.status==='blocked') || !historyQuery.data || !chatState || (chatState.driver === 'platform_codex' && !chatState.config)} onClick={()=>{setAutoVerify(false);setConfirm(`approve:${plan.id}`);}}>{m.approve} · v{plan.revision}</Button></div>;
  const content = <>
    {(panelError||query.error)&&<Button onClick={()=>{void query.refresh();void panelQuery.refresh();void historyQuery.refresh();}}>{locale==='zh-CN'?'重新加载':'Reload'}</Button>}
    <WorkspaceConfirmDialog open={confirm !== null} onOpenChange={open => { if (!open && !busy) setConfirm(null); }} title={confirm?.startsWith('retry:')?retryLabel:confirm?.startsWith('approve:') ? m.approveTitle : confirm?.startsWith('revise:') ? w.stopRevise : m.confirmCancel} cancelLabel={m.cancelAction} confirmLabel={busy ? m.busy :confirm?.startsWith('retry:')?(locale==='zh-CN'?'在剩余预算内重试':'Retry within remaining budget'): confirm?.startsWith('approve:') ? m.approve : confirm?.startsWith('revise:') ? w.stopRevise : m.cancel} confirming={busy} onConfirm={() => void act()}>{confirm?.startsWith('approve:') ? <>{confirm?.slice(8) !== plan?.id ? w.versionChanged : m.approveNote}{data && plan && confirm?.slice(8) === plan.id && <>{isAdaptiveResearchPlan(plan)&&<>
        <ResearchPlanPersistence plan={plan}/>
        <label><input type="checkbox" checked={autoVerify} onChange={e=>setAutoVerify(e.target.checked)} disabled={busy}/>
          {locale==='zh-CN'?'授权结题后用预留预算自动复验一名符合条件的候选一次。采纳与发布仍须人工确认。':'Authorize one verification of an eligible candidate after conclusion using the reserved budget. Adoption and release remain manual.'}
        </label>
      </>}<BudgetSummary budget={data.summary.budget} cumulative={data.summary.cumulative_budget} /><PlannedTrialBudget plan={plan} cumulative={data.summary.cumulative_budget}/>{chatState?.driver==='platform_codex'&&<CodexApprovalSummary state={chatState}/>}</>}</> : confirm?.startsWith('retry:')?(locale==='zh-CN'?'将保留已保存证据，并使用原批准条件和剩余预算重新排队。':'Saved evidence is retained. Queue execution with the original approved conditions and remaining budget.'):confirm?.startsWith('revise:') ? w.stopReviseNote : m.cancelNote}</WorkspaceConfirmDialog>
    <div className={embedded?styles.embeddedLayout:dockStyles.layout}><div className={embedded?styles.embeddedInner:styles.stack}>{(error || query.error) && <p role='alert' className={styles.error}>{error || query.error}</p>}{!data || !phase ? <p role={panelError||query.error?'alert':'status'}>{panelError||query.error||m.loading}</p> : <>
      <section hidden={embedded} className={styles.panel}>{state?.topic.current_project_id&&<p><Link href={safeResearchReturn(router.query.returnTo,`/research/projects/${state?.topic.current_project_id}`)}>{locale==='zh-CN'?'返回所属项目':'Back to project'} →</Link></p>}<div className={styles.toolbar}><span className={styles.badge}>{phaseText(phase,locale)}</span>{plan&&<span>{m.planRevision} v{plan.revision}</span>}</div><span className={styles.badge}>{researchPathMessages[locale][data.topic.research_kind]}</span><SourceIdentity source={data.source}/>
      <ResearchGuide guide={data.summary.guide} onPrimary={primary}/>
      {data.summary.block_reason&&<p className={styles.error} role='alert'>{data.summary.block_reason}</p>}
      {plan&&<BudgetSummary budget={data.summary.budget} cumulative={data.summary.cumulative_budget} compact/>}
      {!embedded&&state&&<><Button onClick={()=>setMembershipOpen(true)}>{f.membership}</Button>
      {membershipOpen&&<TopicProject target={{title:data.topic.title,project_id:state.topic.project_id,
        current_project_id:state.topic.current_project_id,topic_id:id,draft_id:null,intake_project_id:null}}
        onClose={()=>setMembershipOpen(false)} onChange={()=>void query.refresh()}/>}</>}</section>
      <div hidden={embedded} className={styles.tabs} role='tablist' aria-label={m.title}>{tabs.map((name, i) => <Button type="submit" variant="secondary" key={name} id={domId(`tab-${name}`)} role='tab' aria-selected={tab === name} aria-controls={`panel-${name}`} tabIndex={tab === name ? 0 : -1} className={styles.button} onClick={() => setTab(name)} onKeyDown={e => { if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return; e.preventDefault(); const next = e.key === 'Home' ? 0 : e.key === 'End' ? tabs.length - 1 : (i + (e.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length; setTab(tabs[next]); document.getElementById(domId(`tab-${tabs[next]}`))?.focus(); }}>{name === 'overview' ? g.current : name === 'evidence' ? (locale === 'zh-CN' ? '实验与比较' : 'Experiments & Comparison') : w[name]}</Button>)}</div>
      <section ref={approvalPanel?undefined:panelScroll} className={`${embedded?styles.embeddedPanel:styles.panel} ${styles.tabPanel} ${approvalPanel?styles.approvalPanel:''}`} id={domId(`panel-${tab}`)} role='tabpanel' aria-labelledby={domId(`tab-${tab}`)} tabIndex={0}><div ref={approvalPanel?panelScroll:undefined} className={approvalPanel?styles.approvalScroll:undefined}>{panelError&&<p role='alert'>{panelError}</p>}
        {tab === 'overview' && <div id={domId("research-current-step")} className={styles.stack}>
          <h2>{g.stages[data.summary.guide.stage]}</h2>
          {data.summary.guide.stage === 'planning' && <><h3>{g.question}</h3><p className={styles.prose}>{data.topic.question}</p><p>{g.notices[data.summary.guide.notice]}</p>{data.summary.guide.primary_target === 'engineering' && <EngineeringPanel baselineId={data.topic.baseline_strategy_id} topicId={id} question={data.topic.question} plan={plan || null} chat={chatState} onChange={query.refresh}/>}</>}
          {data.summary.guide.stage === 'approval' && (data.summary.guide.engineering?.status === 'draft' ? <EngineeringPanel baselineId={data.topic.baseline_strategy_id} topicId={id} question={data.topic.question} plan={plan || null} chat={chatState} onChange={query.refresh}/> : plan && <><PlanReview plan={plan} previous={historyQuery.data?.previous_approved || null} onPersistenceSaved={data.topic.status==='waiting_user'?persistenceSaved:undefined} onPersistenceBusy={setBusy} onPersistenceDirty={setPersistenceDirty} disabled={busy}/><BudgetSummary budget={data.summary.budget} cumulative={data.summary.cumulative_budget}/>{chatState?.driver==='platform_codex'&&<CodexApprovalSummary state={chatState}/>}{!approvalPanel&&approvalBar}{historyQuery.error&&<p role='alert'>{historyQuery.error}</p>}</>)}
          {data.summary.guide.stage === 'execution' && <>{(!data.summary.guide.engineering || ['researching','awaiting_adoption'].includes(data.summary.guide.engineering.status))&&<WorkProgress summary={data.summary}/>} {data.summary.guide.engineering && <EngineeringPanel baselineId={data.topic.baseline_strategy_id} topicId={id} question={data.topic.question} plan={plan || null} chat={chatState} onChange={query.refresh}/>}<TopicEvidence data={data}/>{data.latest_analysis&&<><h3>{f.latestAnalysis}</h3><SavedAnalysis analysis={data.latest_analysis}/></>}</>}
          {['conclusion','adoption'].includes(data.summary.guide.stage) && <><TopicConclusion data={data}/>{data.topic.status==='completed'&&<TopicCandidates topicId={id} candidates={data.summary.guide.candidates} candidateCount={data.summary.guide.candidate_count} onChange={query.refresh}/>}<ResearchOutcomes topicId={id} onChange={query.refresh}/></>}
          <details><summary>{g.technical}</summary><ResearchIdentity topic={data.topic} plan={plan || null}/></details>
        </div>}
        {tab === 'plan' && <div className={styles.stack}>{data.steps.filter(s=>s.screen_processed!=null).map(s=><ScreenEvidence key={s.id} topic={id} step={s}/>)}{(data.summary.guide.engineering || phase==='engineering')&&<EngineeringPanel baselineId={data.topic.baseline_strategy_id} topicId={id} question={data.topic.question} plan={plan || null} chat={chatState} onChange={query.refresh}/>} {plan ? <><PlanReview plan={plan} previous={historyQuery.data?.previous_approved || null} onPersistenceSaved={data.topic.status==='waiting_user'?persistenceSaved:undefined} onPersistenceBusy={setBusy} onPersistenceDirty={setPersistenceDirty} disabled={busy}/>{!historyQuery.data && <p role='alert' className={styles.error}>{w.history}: {w.unavailable}</p>}<BudgetSummary budget={data.summary.budget} cumulative={data.summary.cumulative_budget} />{phase === 'approval' && !approvalPanel && approvalBar}</> : <p>{m.noPlan}</p>}{!['completed', 'cancelled'].includes(phase) && <div><h2>{w.revise}</h2><label className={styles.label}>{w.revise}<textarea className={styles.input} value={feedback} onChange={e => { setFeedback(e.target.value); setCopied(false); }} maxLength={4000} placeholder={w.revisePlaceholder} /></label><p>{phase === 'experiment' ? w.waitRound : w.reviseNote}</p>{phase === 'analysis' || (phase === 'blocked' && data.summary.step_id) ? <Button type="submit" variant="secondary" className={styles.button} disabled={busy || !feedback.trim()} onClick={() => setConfirm(`revise:${data.summary.step_id}`)}>{w.stopRevise}</Button> : <Button type="submit" variant="secondary" className={styles.button} disabled={phase === 'experiment' || !feedback.trim()} onClick={() => {if(chatState?.driver==='platform_codex'&&chatState.config){void sendCodexMessage(id,revisionInstruction,chatState.config.id,crypto.randomUUID()).then(()=>{setFeedback('');showDiscussion();}).catch(e=>setError(String(e)));}else void copy(revisionInstruction);}}>{chatState?.driver==='platform_codex'?(locale==='zh-CN'?'发送修改意见':'Send revision request'):w.copyRevision}</Button>}</div>}<details><summary>{w.history} ({history?.total ?? 0})</summary>{history?.items.map(p => <details key={p.id}><summary>v{p.revision} · {p.approved_at ? m.approved : w.proposal} · {new Date(p.created_at).toLocaleString(locale)}</summary><PlanReview plan={p} previous={null} /></details>)}<div className={styles.footer}><Button type="submit" variant="secondary" className={styles.button} disabled={!history?.offset} onClick={() => { void getResearchPlanHistory(id, Math.max(0, (history?.offset || 0) - (history?.limit || 1))).then(setHistoryPage).catch(e => setError(String(e))); }}>{m.previous}</Button><Button type="submit" variant="secondary" className={styles.button} disabled={!history || history.offset + history.items.length >= history.total} onClick={() => { void getResearchPlanHistory(id, (history?.offset || 0) + (history?.limit || 1)).then(setHistoryPage).catch(e => setError(String(e))); }}>{m.next}</Button></div></details></div>}
        {tab === 'evidence' && <><TopicEvidence data={data}/>{(data.topic.research_kind==='signal_effectiveness'||retryHoldout)&&data.summary.phase==='blocked'&&data.summary.step_id&&<Button disabled={busy} onClick={()=>setConfirm(`retry:${data.summary.step_id}`)}>{retryLabel}</Button>}</>}
        {tab === 'conclusion' && <><TopicConclusion data={data}/>{data.topic.status==='completed'&&<TopicCandidates topicId={id} candidates={data.summary.guide.candidates} candidateCount={data.summary.guide.candidate_count} onChange={query.refresh}/>}<ResearchOutcomes topicId={id} onChange={query.refresh}/></>}
        {tab === 'activity' && <><h2>{m.activity}</h2>{data.ai_tasks.map(t => <article key={t.id} className={styles.evidence}><strong>{t.task_type === 'plan' ? w.planning : w.analysis} · {researchStatus(t.status, locale)}</strong>{t.result?.unavailable_reason&&<p role='alert'>{f.unavailable}: {t.result.unavailable_reason}</p>}{t.result?.analysis && <p className={styles.prose}>{t.result.analysis}</p>}{t.result?.analysis_truncated && <TaskAnalysis topicId={id} taskId={t.id}/>} {t.error && <p className={styles.error}>{t.error.message}</p>}{t.result?.outcome === 'engineering' && <Button type='button' variant='secondary' onClick={()=>setTab('overview')}>{researchPathMessages[locale].rules}</Button>}<details><summary>{w.technical}</summary><code>{t.id} · v{t.version} · {t.executor_type}</code></details></article>)}<ol className={styles.timeline}>{data.events.map(e => <li key={e.id}><time>{new Date(e.at).toLocaleString(locale)}</time> · {({ plan_saved: w.planSaved, plan_approved: w.planApproved, round_finished: w.stepFinished, planning: w.planning, waiting_analysis: w.waitingExternal, ai_result: w.aiReceived, completed: w.completed, cancelled: w.cancelled } as Record<string, string>)[e.kind]}{e.revision && ` v${e.revision}`}{e.round && ` · R${e.round}`}{e.status && ` · ${researchStatus(e.status, locale)}`}<details><summary>{w.technical}</summary>{e.id}</details></li>)}</ol><details><summary>{w.technical}</summary><ol className={styles.timeline}>{data.activity.map(e => <li key={e.id}><time>{new Date(e.created_at).toLocaleString(locale)}</time> · {({ save_plan: w.planSaved, approve_plan: w.planApproved, ai_result: w.aiReceived, cancel: w.researchCancelled, approve_engineering: w.engineeringApproved } as Record<string, string>)[e.tool] || w.record}<details><summary>{w.technical}</summary>{e.tool} · {e.id} · {researchStatus(e.result_status, locale)} {e.error_code}</details></li>)}</ol></details></>}
      {panelData&&panelData.total>panelData.limit&&<div className={styles.toolbar}><Button disabled={!offset} onClick={()=>setPanelOffsets(value=>({...value,[tab]:Math.max(0,offset-panelData.limit)}))}>{m.previous}</Button><span>{offset+1}–{Math.min(offset+panelData.limit,panelData.total)} / {panelData.total}</span><Button disabled={offset+panelData.limit>=panelData.total} onClick={()=>setPanelOffsets(value=>({...value,[tab]:offset+panelData.limit}))}>{m.next}</Button></div>}
      {panelData&&panelData.text_total>4000&&<div className={styles.toolbar}><Button disabled={!textOffset} onClick={()=>setTextOffset(Math.max(0,textOffset-4000))}>{m.previous}</Button><span>{textOffset+1}–{Math.min(textOffset+4000,panelData.text_total)} / {panelData.text_total}</span><Button disabled={panelData.next_text_offset===null} onClick={()=>setTextOffset(panelData.next_text_offset!)}>{m.next}</Button></div>}
      </div>{approvalPanel&&approvalBar}</section>

      {chatState?.driver==='external_codex'&&!['completed', 'cancelled'].includes(phase) && <details className={styles.panel} open={handoff} onToggle={e => setHandoff(e.currentTarget.open)}><summary>{m.handoff}</summary><p>{w.noConnectionClaim}</p><p className={styles.small}>Topic ID: {id}</p>{task && <p className={styles.small}>{m.activeTask}: {task.type} · {task.id} · v{task.version}</p>}<code className={styles.instruction}>{feedback && canCopyRevision ? revisionInstruction : instruction}</code><Button type="submit" variant="secondary" className={styles.button} onClick={() => void copy(feedback && canCopyRevision ? revisionInstruction : instruction)}>{copied ? m.copied : m.copy}</Button></details>}
      {!['completed', 'cancelled'].includes(phase) && <div><Button type="submit" variant="danger" className={`${styles.button} ${styles.danger}`} disabled={busy} onClick={() => setConfirm('cancel')}>{f.cancelTopic}</Button></div>}
    </>}</div>{!embedded&&data&&phase&&      <CodexChat dock topicId={id} expanded={chatExpanded} onExpandedChange={expandChat} onState={setChatState} onResearchChange={query.refresh}/>}</div>
  </>;
  if(embedded)return content;
  return <AppShell title={data?.topic.question || m.title} actions={<><Link className={styles.button} href='/research'>{m.back}</Link><Button type="submit" variant="secondary" className={styles.button} disabled={query.loading} onClick={() => void query.refresh()}>{m.refresh}</Button></>}>{content}</AppShell>;
}

function TaskAnalysis({topicId,taskId}:{topicId:string;taskId:string}) {
 const {locale}=useI18n(); const [open,setOpen]=useState(false);
 const query=useResearchQuery(useCallback(()=>getTaskAnalysis(topicId,taskId),[topicId,taskId]),()=>true,open);
 return <details onToggle={event=>setOpen(event.currentTarget.open)}><summary>{locale==='zh-CN'?'阅读完整分析':'Read full analysis'}</summary>{query.error&&<p role='alert'>{query.error}</p>}{query.data&&<SavedAnalysis analysis={query.data}/>}</details>;
}
