import http from "@/api/client";
import { researchBrowser } from "./research-browser";
import type { StrategyReplay } from "@/types/strategy";
import type {
  ExperimentCandidate,
  ExperimentRound,
  ExperimentTrial,
  ResearchExperiment,
  ResearchWorkerStatus,
} from "@/types/research";
import type { BacktestDeleteResult } from "@/types/backtest";

export function replayResearchBacktest(topicId: string, runId: string, key: string) {
  return researchBrowser<StrategyReplay>(`/api/research/topics/${encodeURIComponent(topicId)}/replays`, {
    method: "POST", headers: { "Idempotency-Key": key }, body: JSON.stringify({ run_id: runId }),
  });
}

export function listResearchExperiments(): Promise<ResearchExperiment[]> {
  return http<ResearchExperiment[]>("/api/research/experiments", { method: "GET" });
}

export function getResearchWorkerStatus(signal?: AbortSignal): Promise<ResearchWorkerStatus> {
  return http<ResearchWorkerStatus>("/api/research/worker-status", { method: "GET", signal });
}

export function cancelResearchTrial(experimentId: string, trialId: string): Promise<ExperimentTrial> {
  return http<ExperimentTrial>(
    `/api/research/experiments/${encodeURIComponent(experimentId)}/trials/${encodeURIComponent(trialId)}/cancel`,
    { method: "POST" },
  );
}

export function getResearchExperiment(id: string): Promise<ResearchExperiment> {
  return http<ResearchExperiment>(`/api/research/experiments/${encodeURIComponent(id)}`, {
    method: "GET",
  });
}

export function listExperimentChildren(id: string): Promise<ResearchExperiment[]> {
  return http<ResearchExperiment[]>(
    `/api/research/experiments/${encodeURIComponent(id)}/children`,
    { method: "GET" },
  );
}

export type ResearchArtifactKind = "json" | "markdownZh" | "markdownEn" | "pdfZh" | "pdfEn";

export function researchArtifactUrl(id: string, kind: ResearchArtifactKind): string {
  return `/api/research/experiments/${encodeURIComponent(id)}/report-artifacts/${kind}`;
}

async function readExperimentRows<T>(id:string,section:"trials"|"candidates"):Promise<T[]> {
  const rows:T[]=[];
  const limit=250;
  while(true){
    const page=await http<T[]>(`/api/research/experiments/${encodeURIComponent(id)}/${section}?offset=${rows.length}&limit=${limit}`,{method:"GET"});
    rows.push(...page);
    if(page.length<limit)return rows;
  }
}

export function listExperimentTrials(id: string): Promise<ExperimentTrial[]> {
  return readExperimentRows<ExperimentTrial>(id,"trials");
}

export function listExperimentRounds(id: string): Promise<ExperimentRound[]> {
  return http<ExperimentRound[]>(
    `/api/research/experiments/${encodeURIComponent(id)}/rounds`,
    { method: "GET" },
  );
}

export function listExperimentCandidates(id: string): Promise<ExperimentCandidate[]> {
  return readExperimentRows<ExperimentCandidate>(id,"candidates").then(rows=>
    rows.sort((a,b)=>(a.paretoRank??Infinity)-(b.paretoRank??Infinity)||a.paramsHash.localeCompare(b.paramsHash)));
}

export function deleteResearchBacktest(
  experimentId: string,
  runId: string,
): Promise<BacktestDeleteResult> {
  return http<BacktestDeleteResult>(
    `/api/research/experiments/${encodeURIComponent(experimentId)}/backtests/${encodeURIComponent(runId)}`,
    { method: "DELETE" },
  );
}

export function getReportSection(id: string, source: import('@/types/research').ReportSource, path: string[], offset: number, signal?: AbortSignal): Promise<import('@/types/research').ReportSection> {
  const query = new URLSearchParams({ source, offset: String(offset), limit: '20' });
  path.forEach(key => query.append('path', key));
  return http(`/api/research/experiments/${encodeURIComponent(id)}/report/sections?${query}`, { method: 'GET', signal });
}
