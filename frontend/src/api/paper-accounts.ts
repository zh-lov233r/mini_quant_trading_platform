import http from "@/api/client";
import {researchBrowser} from "./research-browser";
import type {
  DeleteResultOut,
  PaperReconcileOut,
  PaperTradingAccountCreate,
  PaperTradingAccountOut,
  PaperTradingAccountOverviewOut,
  PaperTradingAccountUpdate,
  PaperTradingWorkspaceOut,
  StrategyPortfolioCreate,
  StrategyPortfolioOut,
} from "@/types/paper-account";

export function listPaperAccounts(
  status?: string
): Promise<PaperTradingAccountOut[]> {
  const query = status ? `?status=${encodeURIComponent(status)}` : "";
  return http<PaperTradingAccountOut[]>(`/api/paper-accounts${query}`, {
    method: "GET",
  });
}

export function createPaperAccount(
  payload: PaperTradingAccountCreate
): Promise<PaperTradingAccountOut> {
  return http<PaperTradingAccountOut>("/api/paper-accounts", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updatePaperAccount(
  accountId: string,
  payload: PaperTradingAccountUpdate
): Promise<PaperTradingAccountOut> {
  return http<PaperTradingAccountOut>(`/api/paper-accounts/${accountId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function getPaperAccountOverview(
  accountId: string
): Promise<PaperTradingAccountOverviewOut> {
  return http<PaperTradingAccountOverviewOut>(
    `/api/paper-accounts/${accountId}/overview`,
    {
      method: "GET",
    }
  );
}

export function getPaperAccountWorkspace(
  accountId: string
): Promise<PaperTradingWorkspaceOut> {
  return http<PaperTradingWorkspaceOut>(
    `/api/paper-accounts/${accountId}/workspace`,
    {
      method: "GET",
    }
  );
}

export function deletePaperAccount(
  accountId: string
): Promise<DeleteResultOut> {
  return http<DeleteResultOut>(`/api/paper-accounts/${accountId}`, {
    method: "DELETE",
  });
}

export function listStrategyPortfolios(
  paperAccountId?: string,
  status?: string,
  options: {projectId?:string;unassigned?:boolean} = {}
): Promise<StrategyPortfolioOut[]> {
  const params = new URLSearchParams();
  if (paperAccountId) {
    params.set("paper_account_id", paperAccountId);
  }
  if (status) {
    params.set("status", status);
  }
  if(options.projectId)params.set('project_id',options.projectId);
  if(options.unassigned)params.set('unassigned','true');
  const query = params.toString();
  return http<StrategyPortfolioOut[]>(
    `/api/strategy-portfolios${query ? `?${query}` : ""}`,
    {
      method: "GET",
    }
  );
}

export function setPortfolioProject(portfolioId:string,previousProjectId:string|null,projectId:string|null,idempotencyKey?:string):Promise<StrategyPortfolioOut>{
 return researchBrowser<StrategyPortfolioOut>(`/api/strategy-portfolios/${encodeURIComponent(portfolioId)}/project`,{method:'PATCH',headers:idempotencyKey?{'Idempotency-Key':idempotencyKey}:{},body:JSON.stringify({previous_project_id:previousProjectId,project_id:projectId})});
}

export function createStrategyPortfolio(
  payload: StrategyPortfolioCreate,
  idempotencyKey?: string
): Promise<StrategyPortfolioOut> {
  const request:RequestInit={
    method: "POST",
    headers:{'Content-Type':'application/json',...(idempotencyKey?{'Idempotency-Key':idempotencyKey}:{})},
    body: JSON.stringify(payload),
  };
  return payload.project_id?researchBrowser<StrategyPortfolioOut>('/api/strategy-portfolios',request):http<StrategyPortfolioOut>('/api/strategy-portfolios',request);
}

export function deleteStrategyPortfolio(
  portfolioId: string
): Promise<DeleteResultOut> {
  return http<DeleteResultOut>(`/api/strategy-portfolios/${portfolioId}`, {
    method: "DELETE",
  });
}

export function reconcilePaperAccount(accountId: string, apply = false): Promise<PaperReconcileOut> {
  return http<PaperReconcileOut>(`/api/paper-accounts/${accountId}/reconcile`, {
    method: "POST", body: JSON.stringify({ apply }),
  });
}
