import { expect, it } from "vitest";
import type { ChartSnapshot } from "@/types/signals";
import { signalLayers } from "./signalPresentation";

it("uses semantic signal and anchor tones so observation charts share the platform palette", () => {
  const snapshot: ChartSnapshot = {
    report_id: null, scan_id: "scan", snapshot_id: "snapshot", instrument_id: 1, symbol_as_of: "AAA",
    market: "US", session_timezone: "America/New_York", price_semantics: "unadjusted",
    as_of_session: "2025-01-02", available_from: "2025-01-02", available_to: "2025-01-02", next_cursor: null,
    bars: [{ trade_date: "2025-01-02", open: 10, high: 12, low: 9, close: 11, price_source: "fixture" }],
    indicator_series: [], observation: { id: "event", strategy_run_id: "run", instrument_id: 1, symbol_as_of: "AAA",
      session_date: "2025-01-02", strategy_name: "Fixture", strategy_type: "trend", strategy_version: 1,
      event_type: "buy", event_kind: "signal", direction: "bullish", passes_signal_filters: true,
      strategy_rank: 1, strength: null, evidence: { setup: { anchors: { bottom: "2025-01-02" } } } },
  };
  for (const [eventType, tone] of [["buy", "buy_signal"], ["SELL", "sell_signal"], ["setup", "mark"]]) {
    const layers = signalLayers({ ...snapshot, observation: { ...snapshot.observation, event_type: eventType } });
    expect(layers.markers.map(marker => marker.tone)).toEqual([tone, "neckline"]);
    expect(layers.markers[0].price).toBe(11);
    expect(layers.markers[1].price).toBe(9);
  }
});
