import { useCallback, useRef, useState } from 'react';
import { listEngineeringRuns, approveEngineeringRun, controlEngineeringRun, getRuntimeArtifact, getEngineeringEvidence } from '@/api/research-engineering';
import { useResearchQuery } from '@/hooks/useResearchQuery';
import { useI18n } from '@/i18n/provider';
import { engineeringMessages } from '@/i18n/messages/research-engineering';
import { Button } from '@/components/workspace/Button';
import { WorkspaceDialog, WorkspaceConfirmDialog } from '@/components/workspace/WorkspaceDialog';
import { Parameters } from './WorkspacePanels';
import EngineeringForm from './EngineeringForm';
import type { ResearchPlan } from '@/types/research-topics';
import type { EngineeringRun } from '@/types/research-engineering';
import type { ChatState } from '@/types/codex';
import styles from '@/styles/Research.module.css';

function Artifact({id}:{id:string}) {
  const {locale}=useI18n(),m=engineeringMessages[locale];const [open,setOpen]=useState(false);
  const fetcher=useCallback(()=>getRuntimeArtifact(id),[id]);const query=useResearchQuery(fetcher,()=>true,open);
  return <details onToggle={e=>setOpen(e.currentTarget.open)}><summary>{m.artifact}</summary>{query.error&&<p role='alert'>{query.error}</p>}{query.data&&<><p>{query.data.strategy_type} · {query.data.algorithm_revision}</p><p className={styles.small}>{m.source}: {query.data.source_commit}</p><p className={styles.small}>SHA256: {query.data.artifact_sha256}</p><Parameters values={query.data.manifest}/></>}</details>;
}
export function EngineeringEvidence({topicId,runId}:{topicId:string;runId:string}) {
  const {locale}=useI18n(),zh=locale==='zh-CN',m=engineeringMessages[locale];
  const [open,setOpen]=useState(false),[kind,setKind]=useState<'diff'|'build_log'>('diff'),[offset,setOffset]=useState(0);
  const fetcher=useCallback(()=>getEngineeringEvidence(topicId,runId,kind,offset),[topicId,runId,kind,offset]);const query=useResearchQuery(fetcher,()=>true,open);
  return <details onToggle={event=>setOpen(event.currentTarget.open)}><summary>{m.diff}</summary><div className={styles.toolbar}>{(['diff','build_log'] as const).map(value=><Button key={value} type='button' variant='secondary' aria-pressed={kind===value} onClick={()=>{setKind(value);setOffset(0);}}>{value==='diff'?(zh?'代码差异':'Code diff'):(zh?'构建与测试日志':'Build and test log')}</Button>)}<Button type='button' variant='secondary' disabled={query.loading} onClick={()=>void query.refresh()}>{m.refresh}</Button></div>{query.error&&<p role='alert' className={styles.error}>{query.error}</p>}{query.data&&<><pre className={styles.pre}>{query.data.text || (zh?'尚无记录':'No records yet')}</pre><p className={styles.small}>{query.data.offset}–{query.data.offset+query.data.text.length} / {query.data.total_chars}</p><div className={styles.toolbar}><Button type='button' variant='secondary' disabled={!offset||query.loading} onClick={()=>setOffset(Math.max(0,offset-20000))}>{zh?'上一页':'Previous'}</Button><Button type='button' variant='secondary' disabled={query.data.next_offset===null||query.loading} onClick={()=>setOffset(query.data?.next_offset??offset)}>{zh?'下一页':'Next'}</Button></div></>}</details>;
}
function Specification({run}:{run:EngineeringRun}) {
  const {locale}=useI18n(),m=engineeringMessages[locale],spec=run.spec,plan=spec.research_plan;
  return <><p className={styles.prose}>{spec.rules}</p><ul>{spec.acceptance_criteria.map((value,index)=><li key={index}>{value}</li>)}</ul>
    <dl className={styles.metrics}><div><dt>{m.model}</dt><dd>{spec.model} · {spec.effort}</dd></div><div><dt>{m.budget}</dt><dd>{m.turns}: {spec.max_turns} · {m.builds}: {spec.max_builds} · {m.duration}: {spec.max_duration_seconds}</dd></div><div><dt>{m.basket}</dt><dd>{plan.basket_id || '—'}</dd></div></dl>
    <p className={styles.small}>{m.base}: {spec.base_commit}</p><p className={styles.small}>{spec.allowed_paths.join(' · ')}</p><p>{spec.required_features.join(' · ')}</p>
    <h3>{m.experimentBudget}</h3>{plan.kind==='signal_effectiveness'?<><p>{plan.window.startDate} → {plan.window.endDate}</p><Parameters values={{...plan.budget}}/><Parameters values={{definitions:plan.definitions,statistics:plan.statistics,benchmark_symbol:plan.benchmark_symbol,sealed_holdout:plan.sealed_holdout}}/></>:plan.kind==='strategy_comparison'?<><p>{m.trials}: {plan.max_backtests}</p><Parameters values={{members:plan.members,in_sample:plan.in_sample,out_of_sample:plan.out_of_sample,costs:plan.cost_scenarios}}/></>:<><p>{m.trials}: {plan.search_policy.maxTrials} · {m.rounds}: {plan.search_policy.maxRounds}</p><p>{m.inStart}: {plan.in_sample.startDate} → {plan.in_sample.endDate}</p><p>{m.outStart}: {plan.out_of_sample.startDate} → {plan.out_of_sample.endDate}</p>{plan.sealed_holdout&&<p>{m.holdStart}: {plan.sealed_holdout.startDate} → {plan.sealed_holdout.endDate}</p>}<Parameters values={{parameter_space:plan.parameter_space,strategy_overrides:plan.strategy_overrides,costs:plan.cost_scenarios,initial_cash:plan.initial_cash,benchmark_symbol:plan.benchmark_symbol,objectives:plan.search_policy.objectives}}/></>}
    <details><summary>{m.advanced}</summary><Parameters values={spec.parameter_contract}/><Parameters values={{turn_timeout_seconds:spec.turn_timeout_seconds}}/></details>
  </>;
}

export default function EngineeringPanel({topicId,question,plan,chat,baselineId,onChange}:{topicId:string;question:string;plan:ResearchPlan|null;baselineId:string|null;chat:ChatState|null;onChange:()=>Promise<unknown>}) {
  const {locale}=useI18n(),m=engineeringMessages[locale];const [creating,setCreating]=useState(false),[pending,setPending]=useState<{run:EngineeringRun;action:'approve'|'cancel'|'retry'}|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
  const request=useRef({payload:'',key:''}),locked=useRef(false);const fetcher=useCallback(()=>listEngineeringRuns(topicId),[topicId]);
  const query=useResearchQuery(fetcher,()=>false);const runs=query.data?.items || [];
  async function act(){if(!pending || locked.current)return;locked.current=true;setBusy(true);setError('');const payload=`${pending.run.id}:${pending.action}`;if(request.current.payload!==payload)request.current={payload,key:crypto.randomUUID()};try{if(pending.action==='approve')await approveEngineeringRun(topicId,pending.run.id,request.current.key);else await controlEngineeringRun(topicId,pending.run.id,pending.action,request.current.key);setPending(null);await query.refresh();await onChange();}catch(err){setError(err instanceof Error?err.message:String(err));}finally{locked.current=false;setBusy(false);}}
  return <section className={styles.stack} aria-label={m.title}><div className={styles.toolbar}><h2>{m.title}</h2><Button type='button' variant='secondary' disabled={query.loading} onClick={()=>void query.refresh()}>{m.refresh}</Button>{query.data&&<WorkspaceDialog triggerLabel={m.create} title={m.create} size='form' open={creating} onOpenChange={setCreating}><EngineeringForm baselineId={baselineId} topicId={topicId} question={question} plan={plan} preparation={query.data.preparation} chat={chat} onSaved={async()=>{setCreating(false);await query.refresh();await onChange();}}/></WorkspaceDialog>}</div>
    {(error||query.error)&&<p role='alert' className={styles.error}>{error||query.error}</p>}{!runs.length&&<p className={styles.muted}>{m.noRuns}</p>}
    {runs.map(run=><article key={run.id} className={styles.evidence}><div className={styles.toolbar}><strong>{run.spec.name} · v{run.revision}</strong><span className={styles.badge}>{m[run.status]}</span></div><p>{m.turns}: {run.turn_count} / {run.spec.max_turns} · {m.builds}: {run.build_count} / {run.spec.max_builds}</p>{run.error_message&&<p role='alert' className={styles.error}>{run.error_code}: {run.error_message}</p>}
      <details open={run.status==='draft'}><summary>{m.plan}</summary><Specification run={run}/></details>
      {typeof run.result.artifact_id==='string'&&<Artifact id={run.result.artifact_id}/>}
      <EngineeringEvidence topicId={topicId} runId={run.id}/>
      <div className={styles.toolbar}>{run.status==='draft'&&<Button type='button' variant='primary' disabled={busy} onClick={()=>setPending({run,action:'approve'})}>{m.approve}</Button>}{['failed','cancelled'].includes(run.status)&&run.approved_at&&<Button type='button' variant='secondary' disabled={busy} onClick={()=>setPending({run,action:'retry'})}>{m.retry}</Button>}{['queued','developing','validating','ready','researching','uncertain'].includes(run.status)&&<Button type='button' variant='danger' disabled={busy} onClick={()=>setPending({run,action:'cancel'})}>{m.cancel}</Button>}</div>
    </article>)}
    <WorkspaceConfirmDialog open={!!pending} onOpenChange={open=>{if(!open&&!busy)setPending(null);}} title={pending?.action==='approve'?m.approve:pending?.action==='retry'?m.retry:m.cancel} confirmLabel={pending?.action==='approve'?m.approve:pending?.action==='retry'?m.retry:m.cancel} cancelLabel={m.close} confirming={busy} onConfirm={()=>void act()}>{error&&<p role='alert' className={styles.error}>{error}</p>}{pending?.action==='approve'?<><p>{m.approvalNote}</p><Specification run={pending.run}/></>:pending?.action==='retry'?(locale==='zh-CN'?'重新核对已保存的执行状态，并在原批准预算内重试。':'Reconcile saved execution state and retry within the original approved budget.'):(locale==='zh-CN'?'停止未完成研发，保留已保存代码、日志和证据。':'Stop unfinished development and retain saved code, logs, and evidence.')}</WorkspaceConfirmDialog>
  </section>;
}
