import ResearchMarkdown from './ResearchMarkdown';
import {isAdaptiveResearchPlan} from '@/types/research-topics';
import { useCallback } from 'react';
import { getResearchExperiment, listExperimentCandidates, listExperimentRounds, listExperimentTrials } from '@/api/research';
import { getResearchTopic, getResearchPlanHistory, getResearchConclusionText, getExperimentWorkspace } from '@/api/research-topics';
import { getRuntimeArtifact } from '@/api/research-engineering';
import { useResearchQuery } from '@/hooks/useResearchQuery';
import { useI18n } from '@/i18n/provider';
import { researchPathMessages } from '@/i18n/messages/research-paths';
import { recordValue } from '@/utils/researchComparison';
import { flatten, parameterName, parameterValue } from '@/utils/researchWorkspace';
import type { ExperimentCandidate } from '@/types/research';
import type { ResearchOutcome } from '@/types/research-topics';
import CandidateComparison from './CandidateComparison';
import { EngineeringEvidence } from './EngineeringPanel';
import { Parameters } from './WorkspacePanels';
import styles from '@/styles/Research.module.css';

function ArtifactReview({id,topicId}:{id:string;topicId:string}) {
  const {locale}=useI18n(),m=researchPathMessages[locale];
  const fetcher=useCallback(()=>getRuntimeArtifact(id),[id]),query=useResearchQuery(fetcher,()=>true);
  return <section className={styles.stack}><h3>{m.implementationEvidence}</h3>{query.error&&<p role='alert' className={styles.error}>{query.error}</p>}{query.data&&<><p>{query.data.strategy_type} · {query.data.algorithm_revision}</p><p className={styles.small}>{query.data.source_commit} · SHA256 {query.data.artifact_sha256}</p><EngineeringEvidence topicId={topicId} runId={query.data.engineering_run_id}/><details><summary>{m.savedArtifact}</summary><Parameters values={query.data.manifest}/></details></>}</section>;
}

/** The same saved experiment evidence is reviewed before adoption and from an immutable outcome. */
export default function OutcomeReview({topicId,candidate,outcome}:{topicId:string;candidate?:ExperimentCandidate;outcome?:ResearchOutcome}) {
  const {locale}=useI18n(),m=researchPathMessages[locale];
  const review=outcome?.review,experimentId=candidate?.experimentId || (typeof review?.experiment_id==='string'?review.experiment_id:'');
  const fetcher=useCallback(async()=>{
    const [experiment,candidates,rounds,trials,topic,workspace,plans,conclusion]=await Promise.all([getResearchExperiment(experimentId),listExperimentCandidates(experimentId),listExperimentRounds(experimentId),listExperimentTrials(experimentId),outcome?Promise.resolve(null):getResearchTopic(topicId),outcome?Promise.resolve(null):getExperimentWorkspace(experimentId),outcome?Promise.resolve(null):getResearchPlanHistory(topicId),outcome?Promise.resolve(null):getResearchConclusionText(topicId)]);
    const plan=plans?.items.find(item=>item.id===topic?.topic.current_plan_id);
    const planMatches=workspace?.plan_id===topic?.topic.current_plan_id;
    return {experiment,candidates,rounds,trials,conclusion:planMatches?conclusion:null,holdout:planMatches&&plan&&isAdaptiveResearchPlan(plan)?plan.spec.sealed_holdout:null,universe:planMatches?plan?.snapshot.universe_summary:null};
  },[experimentId,topicId,outcome]);
  const query=useResearchQuery(fetcher,()=>true,Boolean(experimentId));
  if(!experimentId)return <p className={styles.muted}>{m.reviewUnavailable}</p>;
  if(!query.data)return <p role={query.error?'alert':'status'} className={query.error?styles.error:styles.muted}>{query.error||m.loadingReview}</p>;
  const {experiment,candidates,rounds,trials}=query.data;
  const selected=candidate||candidates.find(item=>item.id===outcome?.candidate_id),baselines=candidates.filter(item=>item.isBaseline);
  const before=flatten(recordValue(review?.baseline ? recordValue(review.baseline).params : experiment.runManifest.baseParams));
  const after=flatten(outcome?.rules||selected?.params||{});
  const changes=[...new Set([...Object.keys(before),...Object.keys(after)])].filter(path=>JSON.stringify(before[path])!==JSON.stringify(after[path]));
  const conclusion=outcome?(typeof review?.conclusion==='string'?review.conclusion:null):query.data.conclusion;
  const applicability=outcome?recordValue(review?.applicability):{in_sample:experiment.spec.inSample,out_of_sample:experiment.spec.outOfSample,sealed_holdout:query.data.holdout,initial_cash:experiment.spec.initialCash,benchmark_symbol:experiment.spec.benchmarkSymbol,cost_scenarios:experiment.spec.costScenarios,universe:query.data.universe};
  const artifactId=outcome?.runtime_artifact_id||(typeof experiment.runManifest.runtimeArtifactId==='string'?experiment.runManifest.runtimeArtifactId:null);
  const conditionLabels:Record<string,string>=m.conditionLabels;
  return <div className={styles.stack} aria-label={m.reviewOutcome}>
    <section><h3>{m.savedConclusion}</h3><ResearchMarkdown text={conclusion||m.noConclusion} topicId={topicId}/>{selected?.rationale&&<p>{selected.rationale}</p>}</section>
    <section><h3>{m.changes}</h3>{changes.length?<div className={styles.tableScroll}><table className={styles.table}><thead><tr><th>{m.rules}</th><th>{m.rulesBefore}</th><th>{m.candidate}</th></tr></thead><tbody>{changes.map(path=><tr key={path}><th>{parameterName(path,locale)}</th><td>{parameterValue(path,before[path],locale)}</td><td>{parameterValue(path,after[path],locale)}</td></tr>)}</tbody></table></div>:<p>{m.noChanges}</p>}</section>
    <section><h3>{m.applicability}</h3><p className={styles.muted}>{m.applicabilityNote}</p><dl className={styles.metrics}>{Object.entries(flatten(applicability)).map(([path,value])=><div key={path}><dt>{path.split('.').map(part=>conditionLabels[part]||part).join(' · ')}</dt><dd>{parameterValue(path,value,locale)}</dd></div>)}</dl>{typeof review?.data_fingerprint==='string'&&<p className={styles.small}>SHA256: {review.data_fingerprint}</p>}</section>
    {selected&&<CandidateComparison experiment={experiment} candidates={[...baselines,selected]} baselineCandidates={baselines} rounds={rounds} trials={trials} sample='' cost=''/>}
    {artifactId&&<ArtifactReview id={artifactId} topicId={topicId}/>}
  </div>;
}
