import http from "./client";
import {researchBrowser} from "./research-browser";
import type { ResearchTopic, TopicCreate, TopicDetail, ResearchPage, PlanHistory } from "@/types/research-topics";
function post(body?: unknown, key = crypto.randomUUID()): RequestInit {
  return {method: "POST", headers: {"Content-Type": "application/json", "Idempotency-Key": key}, ...(body === undefined ? {} : {body: JSON.stringify(body)})};
}
export interface ResearchQuery {project_id?:string;unassigned?:boolean;offset?:number;limit?:number;view?:'all'|'attention'|'running'|'completed';q?:string;source_type?:'strategy'|'backtest';source_id?:string;}
export function listResearchTopics(query:ResearchQuery = {}) {
  const params=new URLSearchParams({limit:String(query.limit??50),offset:String(query.offset??0),view:query.view??'all'});
  if(query.project_id)params.set('project_id',query.project_id);
  if(query.unassigned)params.set('unassigned','true');
  if(query.q)params.set('q',query.q);
  if(query.source_type&&query.source_id){params.set('source_type',query.source_type);params.set('source_id',query.source_id);}
  return http<ResearchPage>(`/api/research/topics?${params}`,{method:'GET'});
}
export function getResearchPlanHistory(id:string,offset=0) {
  return http<PlanHistory>(`/api/research/topics/${encodeURIComponent(id)}/plans?limit=10&offset=${offset}`,{method:'GET'});
}

export function createResearchTopic(payload: TopicCreate, key?: string) {
  return researchBrowser<ResearchTopic>("/api/research/topics", post(payload, key));
}
export function getResearchTopic(id: string) {
  return http<TopicDetail>(`/api/research/topics/${encodeURIComponent(id)}`, {method: "GET"});
}
export function approveResearchPlan(topicId: string, planId: string, key?: string) {
  return researchBrowser<{plan_id: string; status: string}>(`/api/research/topics/${encodeURIComponent(topicId)}/plans/${encodeURIComponent(planId)}/approve`, post(undefined,key));
}
export function cancelResearch(topicId: string, targetType: "topic" | "step" | "experiment" | "backtest" = "topic", targetId = topicId, key?: string) {
  return researchBrowser<{topic_id: string; status: string}>(`/api/research/topics/${encodeURIComponent(topicId)}/cancel`, post({target_type: targetType, target_id: targetId},key));
}

export function approveEngineering(topicId: string, taskId: string, key?: string) {
  return researchBrowser<{task_id: string; version: number; status: string}>(`/api/research/topics/${encodeURIComponent(topicId)}/ai-tasks/${encodeURIComponent(taskId)}/approve-engineering`, post(undefined,key));
}

export function assignResearchTopic(id:string,project_id:string|null,previous_project_id:string|null,key:string) {
 return researchBrowser<ResearchTopic>(`/api/research/topics/${encodeURIComponent(id)}/project`,{...post({project_id,previous_project_id},key),method:'PATCH'});
}

export function getTaskAnalysis(topicId: string, taskId: string, offset=0, signal?: AbortSignal): Promise<import('@/types/research-topics').AnalysisPage> {
  return http(`/api/research/topics/${encodeURIComponent(topicId)}/tasks/${encodeURIComponent(taskId)}/analysis?offset=${offset}&limit=2000`, {method:'GET',signal});
}
export function getExperimentWorkspace(id: string): Promise<import('@/types/research-topics').ExperimentWorkspace> {
  return http(`/api/research/experiments/${encodeURIComponent(id)}/workspace`, {method:'GET'});
}
