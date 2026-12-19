import { beforeEach, describe, expect, it, vi } from "vitest";
vi.mock("./client", () => ({ default: vi.fn().mockResolvedValue({}), API_BASE: "" }));
import http from "./client";
import { getSignalChart, getSignalStocks, listSignalReports, startSignalScan } from "./signals";

beforeEach(() => vi.clearAllMocks());

describe("manual signal scans", () => {
  it("keeps the explicit enqueue request", async () => {
    const body = { name: "Manual", market: "US" as const, universe_mode: "basket" as const, basket_id: "basket", strategy_ids: ["strategy"], session_date: null };
    await startSignalScan(body);
    expect(http).toHaveBeenCalledWith("/api/signal-scans", expect.objectContaining({
      method: "POST",
      body: JSON.stringify(body),
      headers: expect.objectContaining({ "Content-Type": "application/json", "Idempotency-Key": expect.any(String) }),
    }));
  });
});

describe("signal report charts", () => {
  it("deduplicates identical immutable snapshot requests", async () => {
    await getSignalChart("same-id", 1, "strategy", "signal", 120);
    await getSignalChart("same-id", 1, "strategy", "signal", 120);
    expect(http).toHaveBeenCalledTimes(1);
    expect(vi.mocked(http).mock.calls[0]?.[0]).toBe(
      "/api/signal-reports/same-id/instruments/1/chart?strategy_run_id=strategy&signal_id=signal&limit=120"
    );
  });
});


describe("daily signal report queries", () => {
  it("sends market, date and plan filters before paginating reports", async () => {
    await listSignalReports({ market: "CN", session_date: "2026-10-16", plan_id: "plan", offset: 20 });
    const url = new URL(String(vi.mocked(http).mock.calls[0][0]), "https://example.invalid");
    expect(Object.fromEntries(url.searchParams)).toEqual({ market: "CN", session_date: "2026-10-16", plan_id: "plan", offset: "20" });
  });
  it("limits latest-market cards to available published reports", async () => {
    await listSignalReports({ market: "US", limit: 1, available: true });
    expect(http).toHaveBeenCalledWith("/api/signal-reports?offset=0&market=US&limit=1&available=true", { method: "GET" });
  });
  it("reads the deduplicated stock endpoint with server-side filters", async () => {
    await getSignalStocks("report", "limit=50&offset=50&q=AAPL&strategy_run_id=run");
    expect(http).toHaveBeenCalledWith("/api/signal-reports/report/stocks?limit=50&offset=50&q=AAPL&strategy_run_id=run", { method: "GET" });
  });
});
