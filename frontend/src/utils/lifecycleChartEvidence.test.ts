import { describe, expect, it } from "vitest";
import { largestLifecycleOpeningGap, lifecyclePhaseEndNotes, lifecycleRiskMarkers, lifecycleSignalClose } from "./lifecycleChartEvidence";

describe("saved lifecycle price evidence", () => {
  it("uses the signal close and never the next fill or nested entry close", () => {
    expect(lifecycleSignalClose({ close: 1.4, support_resistance: { entry_close: 9.17 } })).toBe(1.4);
    expect(lifecycleSignalClose({ support_resistance: { entry_close: 9.17 } })).toBeNull();
  });
  it("shows only persisted decision points, with exit values instead of stale entry thresholds", () => {
    const markers = lifecycleRiskMarkers("2025-12-01", { support_resistance: { stop_price: 8.4364, target_price: 12.9355485291 } },
      "2025-12-11", { support_resistance: { stop_price: 8.4364, exit_stop_price: 9.16458 } }, "en-US");
    expect(markers.map(marker => [marker.date, marker.price])).toEqual([
      ["2025-12-01", 8.4364], ["2025-12-01", 12.9355485291], ["2025-12-11", 9.16458], ["2025-12-11", null],
    ]);
    expect(lifecycleRiskMarkers(null, null, "2025-12-11", { support_resistance: { stop_price: 8.4364 } }, "zh-CN")
      .map(marker => marker.price)).toEqual([null, null]);
  });
  it("measures the RZLT opening gap against the previous session close, not the entry fill", () => {
    const gap = largestLifecycleOpeningGap([
      { trade_date: "2025-12-10", open: 9.91, high: 11.165, low: 9.8601, close: 10.94 },
      { trade_date: "2025-12-11", open: 1.225, high: 1.61, low: 1.07, close: 1.4 },
      { trade_date: "2025-12-12", open: 1.46, high: 1.8, low: 1.46, close: 1.8 },
    ], "2025-12-02", "2025-12-12");
    expect(gap?.date).toBe("2025-12-11");
    expect(gap?.change).toBeCloseTo(-0.8880255941, 10);
  });
  it("explains a linked phase ending and excludes unrelated zones", () => {
    const event = { id: "end", instrument_id: 71, symbol: "RZLT", selected: false, event_date: "2025-12-10", event_type: "invalidation", zone_key: "entry",
      payload: { reason: "zone_conflict", effective_to: "2025-12-09" } };
    expect(lifecyclePhaseEndNotes([event, { ...event, id: "other", zone_key: "other" }], new Set(["entry"]), "zh-CN"))
      .toEqual(["2025-12-10 阶段终止：区域冲突；有效区域止于 2025-12-09。"]);
  });
});
