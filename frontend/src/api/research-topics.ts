import http from "./client";
import type { ResearchTopic, TopicCreate, TopicDetail } from "@/types/research-topics";
function post(body?: unknown, key = crypto.randomUUID()): RequestInit {
  return {method: "POST", headers: {"Content-Type": "application/json", "Idempotency-Key": key}, ...(body === undefined ? {} : {body: JSON.stringify(body)})};
}
export function listResearchTopics(offset = 0, status = "") {
  return http<{items: ResearchTopic[]; offset: number; limit: number}>(`/api/research/topics?limit=50&offset=${offset}${status ? `&status=${encodeURIComponent(status)}` : ""}`, {method: "GET"});
}
export function createResearchTopic(payload: TopicCreate, key?: string) {
  return http<ResearchTopic>("/api/research/topics", post(payload, key));
}
export function getResearchTopic(id: string) {
  return http<TopicDetail>(`/api/research/topics/${encodeURIComponent(id)}`, {method: "GET"});
}
export function approveResearchPlan(topicId: string, planId: string, key?: string) {
  return http<{plan_id: string; status: string}>(`/api/research/topics/${encodeURIComponent(topicId)}/plans/${encodeURIComponent(planId)}/approve`, post(undefined,key));
}
export function cancelResearch(topicId: string, targetType: "topic" | "step" | "experiment" | "backtest" = "topic", targetId = topicId, key?: string) {
  return http<{topic_id: string; status: string}>(`/api/research/topics/${encodeURIComponent(topicId)}/cancel`, post({target_type: targetType, target_id: targetId},key));
}

export function approveEngineering(topicId: string, taskId: string, key?: string) {
  return http<{task_id: string; version: number; status: string}>(`/api/research/topics/${encodeURIComponent(topicId)}/ai-tasks/${encodeURIComponent(taskId)}/approve-engineering`, post(undefined,key));
}
