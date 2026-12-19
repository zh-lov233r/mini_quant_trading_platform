import http, { API_BASE, readApiError } from "@/api/client";
import {researchBrowser} from './research-browser';
import type {
  StrategyCatalogItem,
  StrategyCloneCreate,
  StrategyVersionCreate,
  StrategyStatus,
  StrategyCreate,
  StrategyDeleteOut,
  StrategyFeatureSupport,
  StrategyRename,
  StrategyOut,
  StrategyRuntimeOut,
  StrategyValidation,
  StrategyFamilyPage,
  StrategyOriginKind,
  StrategyType,
  StrategyUsage,
} from "@/types/strategy";

export const STRATEGY_DELETE_CLOSE_REQUIRED_PREFIX =
  "strategy_delete_requires_position_close:";
export const STRATEGY_DELETE_MANUAL_RECONCILE_PREFIX =
  "strategy_delete_requires_manual_reconcile:";

export async function createStrategy(
  payload: StrategyCreate,
  idempotencyKey?: string
): Promise<StrategyOut> {
  if(payload.project_id)return researchBrowser<StrategyOut>('/api/strategies',{method:'POST',headers:idempotencyKey?{'Idempotency-Key':idempotencyKey}:{},body:JSON.stringify(payload)});
  const res = await fetch(`${API_BASE}/api/strategies`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...(idempotencyKey ? { "Idempotency-Key": idempotencyKey } : {}),
    },
    body: JSON.stringify(payload),
  });

  if (!res.ok) {
    throw await readApiError(res, "/api/strategies");
  }
  return res.json() as Promise<StrategyOut>;
}

export async function cloneStrategy(
  sourceStrategyId: string,
  payload: StrategyCloneCreate,
  idempotencyKey?: string,
): Promise<StrategyOut> {
  const res = await fetch(`${API_BASE}/api/strategies/${encodeURIComponent(sourceStrategyId)}/clone`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...(idempotencyKey ? { "Idempotency-Key": idempotencyKey } : {}),
    },
    body: JSON.stringify(payload),
  });

  if (!res.ok) {
    throw await readApiError(res, `/api/strategies/${sourceStrategyId}/clone`);
  }
  return res.json() as Promise<StrategyOut>;
}

export function validateStrategy(payload: StrategyCreate): Promise<StrategyValidation> {
  return http<StrategyValidation>("/api/strategies/validate", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function listStrategies(options?: { currentOnly?: boolean }): Promise<StrategyOut[]> {
  return http<StrategyOut[]>(`/api/strategies${options?.currentOnly ? "?current_only=true" : ""}`, { method: "GET" });
}

export function listStrategyFamilies(options: {
  q?: string;
  strategyType?: StrategyType;
  status?: StrategyStatus;
  origin?: StrategyOriginKind;
  limit?: number;
  offset?: number;
} = {}): Promise<StrategyFamilyPage> {
  const query = new URLSearchParams({ limit: String(options.limit ?? 20), offset: String(options.offset ?? 0) });
  if (options.q?.trim()) query.set("q", options.q.trim());
  if (options.strategyType) query.set("strategy_type", options.strategyType);
  if (options.status) query.set("status", options.status);
  if (options.origin) query.set("origin", options.origin);
  return http<StrategyFamilyPage>(`/api/strategies/families?${query}`, { method: "GET" });
}

export function getStrategyUsage(strategyId: string): Promise<StrategyUsage> {
  return http<StrategyUsage>(`/api/strategies/${encodeURIComponent(strategyId)}/usage?limit=20`, { method: "GET" });
}

export function getStrategyCatalog(): Promise<StrategyCatalogItem[]> {
  return http<StrategyCatalogItem[]>("/api/strategies/catalog", {
    method: "GET",
  });
}

export function getStrategyFeatureSupport(): Promise<StrategyFeatureSupport> {
  return http<StrategyFeatureSupport>("/api/strategies/feature-support", {
    method: "GET",
  });
}

export function getStrategy(strategyId: string): Promise<StrategyOut> {
  return http<StrategyOut>(`/api/strategies/${strategyId}`, { method: "GET" });
}

export function getStrategyRuntime(strategyId: string): Promise<StrategyRuntimeOut> {
  return http<StrategyRuntimeOut>(`/api/strategies/${strategyId}/runtime`, {
    method: "GET",
  });
}

export function renameStrategy(
  strategyId: string,
  payload: StrategyRename
): Promise<StrategyOut> {
  return http<StrategyOut>(`/api/strategies/${strategyId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function listStrategyVersions(strategyId: string): Promise<StrategyOut[]> {
  return http<StrategyOut[]>(`/api/strategies/${encodeURIComponent(strategyId)}/versions`, { method: "GET" });
}

export function createStrategyVersion(
  strategyId: string, payload: StrategyVersionCreate, idempotencyKey: string,
): Promise<StrategyOut> {
  return http<StrategyOut>(`/api/strategies/${encodeURIComponent(strategyId)}/versions`, {
    method: "POST", headers: { "Content-Type": "application/json", "Idempotency-Key": idempotencyKey }, body: JSON.stringify(payload),
  });
}

export function setCurrentStrategy(strategyId: string): Promise<StrategyOut> {
  return http<StrategyOut>(`/api/strategies/${encodeURIComponent(strategyId)}/set-current`, { method: "POST" });
}

export function updateStrategyStatus(strategyId: string, status: StrategyStatus): Promise<StrategyOut> {
  return http<StrategyOut>(`/api/strategies/${encodeURIComponent(strategyId)}/status`, {
    method: "PATCH", body: JSON.stringify({ status }),
  });
}

export function deleteStrategy(
  strategyId: string,
  options?: { closePositions?: boolean }
): Promise<StrategyDeleteOut> {
  const params = new URLSearchParams();
  if (options?.closePositions) {
    params.set("close_positions", "true");
  }
  const query = params.toString();
  return http<StrategyDeleteOut>(`/api/strategies/${strategyId}${query ? `?${query}` : ""}`, {
    method: "DELETE",
  });
}

export function isStrategyDeleteCloseRequired(detail?: string | null): boolean {
  return String(detail || "")
    .trim()
    .toLowerCase()
    .startsWith(STRATEGY_DELETE_CLOSE_REQUIRED_PREFIX);
}

export function extractStrategyDeleteConflictMessage(detail?: string | null): string {
  const raw = String(detail || "").trim();
  if (!raw) {
    return "";
  }

  const lower = raw.toLowerCase();
  if (lower.startsWith(STRATEGY_DELETE_CLOSE_REQUIRED_PREFIX)) {
    return raw.slice(STRATEGY_DELETE_CLOSE_REQUIRED_PREFIX.length).trim();
  }
  if (lower.startsWith(STRATEGY_DELETE_MANUAL_RECONCILE_PREFIX)) {
    return raw.slice(STRATEGY_DELETE_MANUAL_RECONCILE_PREFIX.length).trim();
  }
  return raw;
}

export function getStrategyEvidence(ids: string[]) {
  const query = new URLSearchParams(); ids.forEach(id => query.append('strategy_id', id));
  return http<{ items: import('@/types/dashboard').DashboardStrategyEvidence[] }>(`/api/strategies/evidence?${query}`, { method: 'GET' });
}
