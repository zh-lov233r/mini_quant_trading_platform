import { describe, expect, it, vi } from "vitest";
import type { SeriesAttachedParameter, Time } from "lightweight-charts";
import { LifecycleOverlayPrimitive } from "./overlayPrimitive";
import { normalizeCandleBars } from "./chartModels";

describe("lifecycle exact-price anchors", () => {
  it("anchors fills and signals to supplied prices, even when labels collide, and leaves missing prices unplotted", () => {
    const arcs: number[][] = [];
    const moves: number[][] = [];
    const context = new Proxy({
      measureText: () => ({ width: 60 }),
      arc: (...args: number[]) => arcs.push(args),
      moveTo: (...args: number[]) => moves.push(args),
    }, { get: (target, key) => key in target ? target[key as keyof typeof target] : vi.fn(), set: () => true });
    const bars = normalizeCandleBars([{ trade_date: "2025-12-11", open: 1.225, high: 1.61, low: 1.07, close: 1.4 }]);
    const primitive = new LifecycleOverlayPrimitive([], [], [], bars, {
      panel: "#111923", raised: "#182330", ink: "#e6edf5", muted: "#9aaabd", line: "#293646", accent: "#22d3ee",
      font: "sans-serif", fontSize: 12,
      resolveColor: color => color === "var(--chart-sell)" ? "#fb7185" : "#fbbf24",
    }, [
      { key: "signal", date: "2025-12-11", price: 1.4, label: "Sell signal", tone: "sell_signal", description: "signal close" },
      { key: "fill", date: "2025-12-11", price: 1.45927, label: "Sell", tone: "sell", description: "fill" },
      { key: "missing", date: "2025-12-11", price: null, label: "Unknown", tone: "buy_signal", description: "unknown" },
    ]);
    primitive.attached({ chart: {
      timeScale: () => ({ timeToCoordinate: () => 100 }),
      options: () => ({ layout: { fontSize: 12, fontFamily: "sans-serif" } }),
    }, series: { priceToCoordinate: (price: number) => 300 - price * 100 }, requestUpdate: vi.fn() } as unknown as SeriesAttachedParameter<Time>);
    const renderer = primitive.paneViews()[0].renderer()!;
    renderer.draw({ useMediaCoordinateSpace: (draw: (scope: unknown) => void) =>
      draw({ context, mediaSize: { width: 400, height: 300 } }) } as Parameters<typeof renderer.draw>[0]);
    expect(arcs).toHaveLength(1);
    expect(arcs[0].slice(0, 2)).toEqual([100, 160]);
    expect(moves.some(([x, y]) => x === 100 && Math.abs(y - 154.073) < 1e-9)).toBe(true);
    expect(primitive.hitTest(100, 160)?.externalId).toBe("signal");
  });
});
