import work from '@/components/backtests/Workbench.module.css';
import ResearchMarkdown from './ResearchMarkdown';
import Link from '@/components/workspace/WorkspaceLink';
import { useWorkspaceRouter as useRouter } from '@/components/workspace/WorkspaceTabContext';
import { useI18n } from '@/i18n/provider';
import { researchMessages, researchStatus, workspaceMessages } from '@/i18n/messages/research';
import type { TopicDetail } from '@/types/research-topics';
import { EvidenceCards, SelectionResults } from './WorkspacePanels';
import StudyResults from './StudyResults';
import styles from '@/styles/Research.module.css';

import {Runs,useBench} from "@/components/backtests/BacktestDirectory";
import {useEffect,useRef,useState} from "react";

function ExperimentRuns({id,selected}:{id:string;selected:boolean}){
  const [open,setOpen]=useState(selected),m=useBench();
  const ref=useRef<HTMLDetailsElement>(null);
  useEffect(()=>{
    if(selected){
      setOpen(true);
      ref.current?.scrollIntoView({block:"nearest"});
    }
  },[selected]);
  return <details ref={ref} open={open} onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary style={{cursor:"pointer",color:"var(--accent)"}}>{m.results}</summary>
    {open&&<Runs experiment={id} origin="topic"/>}
  </details>;
}
export function TopicConclusion({ data }: { data: TopicDetail }) {
  const { locale } = useI18n(); const m = researchMessages[locale];
  return <><h2>{m.conclusion}</h2><SelectionResults steps={data.steps}/>{data.conclusion_unavailable_reason&&<p role="alert">{data.conclusion_unavailable_reason}</p>}{data.conclusion ? <><ResearchMarkdown text={data.conclusion.text} topicId={data.topic.id}/><time>{new Date(data.conclusion.created_at).toLocaleString(locale)}</time><StudyResults topicId={data.topic.id} studies={data.studies||[]}/><EvidenceCards items={data.evidence.filter(e => data.conclusion?.evidence_refs.includes(e.uri))} /></> : <><p>{locale === 'zh-CN' ? '尚未保存结论。计算状态不代表假设已获支持，请检查已有实验与证据。' : 'No conclusion has been saved. Computation status does not establish support for the hypothesis. Inspect the available experiments and evidence.'}</p><StudyResults topicId={data.topic.id} studies={data.studies||[]}/><EvidenceCards items={data.evidence} /></>}</>;
}
export default function TopicEvidence({ data }: { data: TopicDetail }) {
  const { locale } = useI18n(); const m = researchMessages[locale], w = workspaceMessages[locale]; const router = useRouter();
  return <div className={styles.stack}><h2>{locale === 'zh-CN' ? '实验与比较' : 'Experiments & Comparison'}</h2>
    {data.summary.phase === 'cancelled' && <p>{locale === 'zh-CN' ? '研究已取消，已保存的结果仍可复核。' : 'Research was cancelled. Saved results remain available for review.'}</p>}
    <StudyResults topicId={data.topic.id} studies={data.studies||[]}/>{!data.experiments.length && !data.studies?.length ? <div>{data.summary.block_reason?<p role='alert' className={styles.error}>{data.summary.block_reason}</p>:<p>{data.plan?.approved_at?(locale==='zh-CN'?'方案已批准，尚未创建实验。请查看当前步骤状态。':'The plan is approved; no experiment has been created yet. Check the current step.') : m.noExperiments}</p>}{data.steps.filter(step=>step.status==='blocked').map(step=><div key={step.id}><p>{step.error_detail||step.error_code}</p><small>{step.id} · {step.started_at?new Date(step.started_at).toLocaleString(locale):'—'}</small></div>)}</div> : data.experiments.map((e, i) => <article className={work.experimentRow} key={e.id} data-selected={router.query.experiment === e.id}><div><strong>{m.experiments} {i + 1}</strong><p>{researchStatus(e.status, locale)} · {e.progress.completed || 0} / {e.progress.total || 0}</p></div><Link href={{pathname:`/research/experiments/${e.id}`,query:{returnTo:router.asPath}}}>{w.viewExperiment} →</Link><ExperimentRuns id={e.id} selected={router.query.experiment===e.id}/></article>)}
    <SelectionResults steps={data.steps}/><h2>{m.evidence}</h2><EvidenceCards items={data.evidence} />
  </div>;
}
