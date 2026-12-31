import { afterEach, describe, expect, it, vi } from "vitest";

import { cloneStrategy, createStrategyVersion, getStrategyUsage, listStrategies, listStrategyFamilies, setCurrentStrategy } from "./strategies";

afterEach(() => {
  vi.unstubAllGlobals();
});

it("sends family filters and pagination together, and reads switch impact without a mutation", async () => {
  const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ items: [] }) });
  vi.stubGlobal("fetch", fetchMock);
  await listStrategyFamilies({ q: "former name & key", strategyType: "trend", status: "draft", origin: "research", limit: 20, offset: 40 });
  const query = new URL(String(fetchMock.mock.calls[0][0])).searchParams;
  expect(Object.fromEntries(query)).toEqual({ limit: "20", offset: "40", q: "former name & key", strategy_type: "trend", status: "draft", origin: "research" });
  await getStrategyUsage("version/id");
  expect(fetchMock.mock.calls[1][0]).toContain("/api/strategies/version%2Fid/usage?limit=20");
  expect(fetchMock.mock.calls[1][1]).toMatchObject({ method: "GET" });
  expect(fetchMock.mock.calls[1][1].body).toBeUndefined();
});

it("derives a version with an explicit source and never patches its parameters", async () => {
  const fetchMock = vi.fn().mockResolvedValueOnce({ok: true, json: async () => ({csrf_token:"test-only"})})
    .mockResolvedValue({ ok: true, json: async () => ({ id: "new-version" }) });
  vi.stubGlobal("fetch", fetchMock);
  const payload = { params: { signal: { lookback_window: 10 } }, branch: "research/10", message: "Test 10 days" };
  await createStrategyVersion("source/id", payload, "request-id");
  expect(fetchMock.mock.calls[1][0]).toContain("/api/strategies/source%2Fid/versions");
  expect(fetchMock.mock.calls[1][1]).toMatchObject({ method: "POST", headers: { "Content-Type": "application/json", "Idempotency-Key": "request-id", "X-Research-CSRF":"test-only" }, body:JSON.stringify(payload) });
  await setCurrentStrategy("new-version", "snapshot", "approved");
  expect(fetchMock.mock.calls[2][0]).toContain("/api/strategies/new-version/set-current");
  expect(fetchMock.mock.calls[2][1]).toMatchObject({ method: "POST", credentials: "include", body: JSON.stringify({ preview_token:"snapshot",message:"approved" }) });
  await listStrategies({ currentOnly: true });
  expect(fetchMock.mock.calls[3][0]).toContain("/api/strategies?current_only=true");
});

describe("cloneStrategy", () => {
  it("posts only editable clone fields with an idempotency key", async () => {
    const response = {
      id: "clone-id",
      strategy_key: "Independent Copy",
      name: "Independent Copy",
      strategy_type: "trend",
      status: "draft",
      version: 1,
      params: {},

    };
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: vi.fn().mockResolvedValue(response),
    });
    vi.stubGlobal("fetch", fetchMock);

    await expect(cloneStrategy(
      "source/id",
      { name: "Independent Copy", description: "Edited", params: { signal: {} } },
      "clone-key",
    )).resolves.toEqual(response);

    expect(fetchMock).toHaveBeenCalledOnce();
    const [url, request] = fetchMock.mock.calls[0];
    expect(String(url)).toContain("/api/strategies/source%2Fid/clone");
    expect(request).toMatchObject({
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Idempotency-Key": "clone-key",
      },
    });
    expect(JSON.parse(request.body)).toEqual({
      name: "Independent Copy",
      description: "Edited",
      params: { signal: {} },
    });
  });
});
