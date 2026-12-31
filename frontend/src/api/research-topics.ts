import http from "./client";
import {researchBrowser} from "./research-browser";
import type { BatchSearch, ScreenPage, ResearchTopic, TopicCreate, TopicState, ResearchPanel, ResearchPage, PlanHistory } from "@/types/research-topics";
import type {BacktestPersistLevel} from '@/types/backtest';
function post(body?: unknown, key = crypto.randomUUID()): RequestInit {
  return {method: "POST", headers: {"Content-Type": "application/json", "Idempotency-Key": key}, ...(body === undefined ? {} : {body: JSON.stringify(body)})};
}
export type ResearchQuery = {offset?:number;limit?:number;view?:'all'|'attention'|'running'|'completed';q?:string} & (
  {project_id:string;source_type?:never;source_id?:never} |
  {project_id?:string;source_type:'strategy'|'backtest';source_id:string}
);
export function listResearchTopics(query:ResearchQuery) {
  const params=new URLSearchParams({limit:String(query.limit??50),offset:String(query.offset??0),view:query.view??'all'});
  if(query.project_id)params.set('project_id',query.project_id);
  if(query.q)params.set('q',query.q);
  if(query.source_type&&query.source_id){params.set('source_type',query.source_type);params.set('source_id',query.source_id);}
  return http<ResearchPage>(`/api/research/topics?${params}`,{method:'GET'});
}
export function getResearchPlanHistory(id: string, offset = 0, planId?: string) {
  const query = new URLSearchParams({ limit: '1', offset: String(offset) });
  if (planId) query.set('plan_id', planId);
  return http<PlanHistory>(`/api/research/topics/${encodeURIComponent(id)}/plans?${query}`, { method: 'GET' });
}

export function createResearchTopic(payload: TopicCreate, key?: string) {
  return researchBrowser<ResearchTopic>("/api/research/topics", post(payload, key));
}
export function getResearchTopic(id: string) {
  return http<TopicState>(`/api/research/topics/${encodeURIComponent(id)}`, {method: "GET"});
}
export function approveResearchPlan(topicId: string, planId: string, key?: string, autoVerify=false) {
  return researchBrowser<{plan_id: string; status: string}>(`/api/research/topics/${encodeURIComponent(topicId)}/plans/${encodeURIComponent(planId)}/approve${autoVerify?'?auto_verify=true':''}`, post(undefined,key));
}
export function saveResearchPlanPersistLevel(topicId:string,planId:string,persist_level:BacktestPersistLevel,key:string,options?:{batch_search:BatchSearch|null;max_trials:number}) {
  return researchBrowser<{plan_id:string;revision:number;status:string}>(`/api/research/topics/${encodeURIComponent(topicId)}/plans/${encodeURIComponent(planId)}/persist-level`,post({persist_level,...options},key));
}
export function getScreenPage(topic:string,step:string,offset:number) {
  return http<ScreenPage>(`/api/research/topics/${encodeURIComponent(topic)}/steps/${encodeURIComponent(step)}/screen?offset=${offset}&limit=50`,{method:'GET'});
}
export function cancelResearch(topicId: string, targetType: "topic" | "step" | "experiment" | "backtest" = "topic", targetId = topicId, key?: string) {
  return researchBrowser<{topic_id: string; status: string}>(`/api/research/topics/${encodeURIComponent(topicId)}/cancel`, post({target_type: targetType, target_id: targetId},key));
}


export function assignResearchTopic(id:string,project_id:string,previous_project_id:string,key:string) {
 return researchBrowser<Pick<ResearchTopic,'id'|'project_id'>>(`/api/research/topics/${encodeURIComponent(id)}/project`,{...post({project_id,previous_project_id},key),method:'PATCH'});
}

export function getTaskAnalysis(topicId: string, taskId: string, offset=0, signal?: AbortSignal): Promise<import('@/types/research-topics').AnalysisPage> {
  return http(`/api/research/topics/${encodeURIComponent(topicId)}/tasks/${encodeURIComponent(taskId)}/analysis?offset=${offset}&limit=2000`, {method:'GET',signal});
}
export function getExperimentWorkspace(id: string): Promise<import('@/types/research-topics').ExperimentWorkspace> {
  return http(`/api/research/experiments/${encodeURIComponent(id)}/workspace`, {method:'GET'});
}

const candidatePath = (topicId: string, candidateId: string) => `/api/research/topics/${encodeURIComponent(topicId)}/candidates/${encodeURIComponent(candidateId)}`;
export const getCandidateAdoption = (topicId: string, candidateId: string) => http<import('@/types/research-topics').CandidateAdoption>(`${candidatePath(topicId, candidateId)}/adoption`, {method: 'GET'});
export const verifyResearchCandidate = (topicId: string, candidateId: string, key: string) => researchBrowser<import('@/types/research-topics').CandidateAdoption>(`${candidatePath(topicId, candidateId)}/verification`, post(undefined, key));
export const adoptResearchCandidate = (topicId: string, candidateId: string, name: string | undefined, key: string) => researchBrowser<import('@/types/research-topics').CandidateAdoption>(`${candidatePath(topicId, candidateId)}/adopt`, post(name ? {name} : {}, key));

export const listResearchOutcomes = (topicId:string) => http<import("@/types/research-topics").ResearchOutcome[]>(`/api/research/topics/${encodeURIComponent(topicId)}/outcomes`, {method:"GET"});
export const integrateResearchOutcome = (topicId:string,outcomeId:string,name:string|undefined,key:string) => researchBrowser<import("@/types/research-topics").ResearchOutcome>(`/api/research/topics/${encodeURIComponent(topicId)}/outcomes/${encodeURIComponent(outcomeId)}/integrate`,post(name?{name}:{},key));


export const retryArtifactTrial = (topicId:string,trialId:string,key:string) => researchBrowser<import('@/types/research').ArtifactTrialRetry>(`/api/research/topics/${encodeURIComponent(topicId)}/artifact-trials/${encodeURIComponent(trialId)}/retry`,post(undefined,key));

export const retryResearchStep = (topicId:string,stepId:string,key:string) => researchBrowser<{step_id:string;status:string}>(`/api/research/topics/${encodeURIComponent(topicId)}/steps/${encodeURIComponent(stepId)}/retry`,post(undefined,key));
export const getResearchSignalEvents=(topicId:string,stepId:string,offset=0)=>http<import('@/types/research-topics').SignalEventPage>(`/api/research/topics/${encodeURIComponent(topicId)}/steps/${encodeURIComponent(stepId)}/signals?offset=${offset}&limit=50`,{method:'GET'});

export const getResearchStudy=(topicId:string,stepId:string,signal?:AbortSignal)=>http<import('@/types/research-topics').ResearchStudy>(`/api/research/topics/${encodeURIComponent(topicId)}/steps/${encodeURIComponent(stepId)}/study`,{method:'GET',signal});

export function getResearchPanel(id:string,panel:ResearchPanel['panel'],offset=0,textOffset=0) {
  return http<ResearchPanel>(`/api/research/topics/${encodeURIComponent(id)}/panels/${panel}?limit=10&offset=${offset}&text_offset=${textOffset}`,{method:'GET'});
}

/** Outcome review must read the whole saved conclusion, not silently use its first page. */
export async function getResearchConclusionText(id:string):Promise<string|null> {
 let page=await getResearchPanel(id,'conclusion');
 if(!page.conclusion)return null;
 const createdAt=page.conclusion.created_at;
 let text=page.conclusion.text;
 while(page.next_text_offset!==null){
  page=await getResearchPanel(id,'conclusion',0,page.next_text_offset);
  if(!page.conclusion||page.conclusion.created_at!==createdAt)throw new Error('Conclusion changed; reload the review.');
  text+=page.conclusion.text;
 }
 return text;
}
