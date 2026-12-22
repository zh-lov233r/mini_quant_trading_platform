import { detectLocale, translate, type Locale } from "@/i18n";

export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000";

export class ApiError extends Error {
  status: number;
  detail?: string;
  code?: string;

  constructor(message: string, status: number, detail?: string, code?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.code = code;
  }
}

function mapConflictMessage(detail: string, path: string, locale: Locale): string {
  const normalized = detail.toLowerCase();

  if (normalized.includes("paper account name already exists")) {
    return translate(locale, "apiErrors.paperAccountNameExists");
  }
  if (normalized.includes("strategy portfolio name already exists")) {
    return translate(locale, "apiErrors.portfolioNameExists");
  }
  if (normalized.includes("target strategy name already exists")) {
    return translate(locale, "apiErrors.strategyNameExists");
  }
  if (
    normalized.includes("duplicate key") ||
    normalized.includes("already exists") ||
    normalized.includes("unique constraint")
  ) {
    if (path.includes("/api/strategies")) {
      return translate(locale, "apiErrors.strategyConflict");
    }
    return translate(locale, "apiErrors.resourceConflict");
  }

  return translate(locale, "apiErrors.saveFailed", { detail });
}

function mapApiErrorMessage(status: number, detail: string, path: string, code?: string): string {
  if (status === 503 && detail.includes("signal_schema_missing")) {
    return detectLocale() === "zh-CN" ? "信号中心数据库表尚未部署，请先完成数据库预检和授权建表。" : "Signal Center schema is not installed. Preflight and authorize schema installation first.";
  }
  const normalizedDetail = detail.trim();
  const locale = detectLocale();

  if (status === 503 && code === "research_schema_missing") {
    return locale === "zh-CN" ? "研究数据库结构尚未升级。请先完成数据库预检并授权升级。" : "The research schema needs an upgrade. Preflight the database and authorize the upgrade first.";
  }
  if (status === 503 && (code === "project_center_schema_missing" || code === "codex_schema_missing")) {
    return locale === "zh-CN" ? "项目中心或聊天数据库结构尚未升级。请先完成项目中心数据库预检并授权升级。" : "The project center or chat schema needs an upgrade. Preflight the project center database and authorize the upgrade first.";
  }
  if (status === 503 && code === "research_context_schema_missing") {
    return locale === "zh-CN" ? "研究资料数据库结构尚未升级。请先完成研究资料数据库预检并授权升级。" : "The research context schema needs an upgrade. Preflight the research context database and authorize the upgrade first.";
  }
  if (path.startsWith('/api/research/') && status === 413) {
    return locale === 'zh-CN' ? '研究资料超过单次读取上限，请重新加载或返回项目后按分区查看。' : 'Research data exceeds the response limit. Reload or return to the project and open an individual section.';
  }
  if (path.startsWith('/api/research/') && status === 404) {
    return locale === 'zh-CN' ? '该研究或资料已不存在，请返回项目选择其他研究。' : 'This research or resource no longer exists. Return to the project to choose another research.';
  }
  if (status === 409) {
    return mapConflictMessage(normalizedDetail, path, locale);
  }

  if (status === 404) {
    return normalizedDetail || translate(locale, "apiErrors.notFound");
  }

  if (status === 422) {
    return normalizedDetail || translate(locale, "apiErrors.validationFailed");
  }

  if (normalizedDetail) {
    return normalizedDetail;
  }

  return translate(locale, "apiErrors.requestFailed", { status });
}

export async function readApiError(res: Response, path: string): Promise<ApiError> {
  const raw = await res.text().catch(() => "");
  let detail = raw.trim();
  let code: string | undefined;

  if (detail) {
    try {
      const parsed = JSON.parse(detail) as { detail?: unknown };
      if (typeof parsed.detail === "string" && parsed.detail.trim()) {
        detail = parsed.detail.trim();
      } else if (
        parsed.detail &&
        typeof parsed.detail === "object" &&
        "message" in parsed.detail &&
        typeof parsed.detail.message === "string"
      ) {
        detail = parsed.detail.message.trim();
        if ("error_code" in parsed.detail && typeof parsed.detail.error_code === "string") {
          code = parsed.detail.error_code;
        }
      }
    } catch {
      // keep original response text
    }
  }

  return new ApiError(
    mapApiErrorMessage(res.status, detail, path, code),
    res.status,
    detail || undefined,
    code
  );
}

async function http<T>(path: string, init: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: { "Content-Type": "application/json", ...(init.headers || {}) },
    ...init,
  });
  if (!res.ok) {
    throw await readApiError(res, path);
  }
  return res.json() as Promise<T>;
}

export default http;
