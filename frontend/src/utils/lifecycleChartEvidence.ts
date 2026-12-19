import type { ChartOverlayMarker } from "@/components/charts/chartModels";
import type { SupportResistanceRunEventOut } from "@/types/backtest";
import type { CandleBarOut } from "@/types/quote";

function finitePrice(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value > 0 ? value : null;
}

export function lifecycleSignalClose(features: Record<string, unknown> | null | undefined): number | null {
  return finitePrice(features?.close);
}

// A signal stores a point-in-time risk decision, not a daily stop/target series.
export function lifecycleRiskMarkers(
  entryDate: string | null, entryFeatures: Record<string, unknown> | null | undefined,
  exitDate: string | null, exitFeatures: Record<string, unknown> | null | undefined,
  locale: string,
): ChartOverlayMarker[] {
  const isZh = locale === "zh-CN";
  return [
    { date: entryDate, features: entryFeatures, prefix: "", label: isZh ? "入场信号" : "Entry signal" },
    { date: exitDate, features: exitFeatures, prefix: "exit_", label: isZh ? "离场信号" : "Exit signal" },
  ].flatMap(({ date, features, prefix, label }) => {
    const sr = features?.support_resistance;
    if (!date || sr == null || typeof sr !== "object" || Array.isArray(sr)) return [];
    const risk = sr as Record<string, unknown>;
    return (["stop", "target"] as const).flatMap((kind) => {
      const price = finitePrice(risk[`${prefix}${kind}_price`]);
      const name = kind === "stop" ? (isZh ? "止损" : "Stop") : (isZh ? "目标" : "Target");
      return [{ key: `risk-${date}-${kind}`, label: `${name} ${price == null ? (isZh ? "未知" : "Unknown") : price.toFixed(2)}`, date, price,
        tone: `risk_${kind}`, showText: true,
        description: price == null
          ? `${date} · ${label} · ${name}: ${isZh ? "未知，缺少已保存证据" : "Unknown; no saved evidence"}`
          : `${date} · ${label} · ${name} ${price.toFixed(4)} · ${isZh ? "已保存决策点，非保证成交价" : "Saved decision point, not a guaranteed fill"}` }];
    });
  });
}

export function largestLifecycleOpeningGap(bars: CandleBarOut[], entryDate: string | null, endDate: string | null) {
  if (!entryDate || !endDate) return null;
  return bars.flatMap((bar, index) => {
    const previous = bars[index - 1];
    if (!previous || bar.trade_date <= entryDate || bar.trade_date > endDate || previous.close <= 0) return [];
    return [{ date: bar.trade_date, previousDate: previous.trade_date, previousClose: previous.close,
      open: bar.open, change: bar.open / previous.close - 1 }];
  }).sort((a, b) => Math.abs(b.change) - Math.abs(a.change) || a.date.localeCompare(b.date))[0] ?? null;
}

export function lifecyclePhaseEndNotes(
  events: SupportResistanceRunEventOut[], tradeZoneKeys: Set<string>, locale: string,
): string[] {
  const isZh = locale === "zh-CN";
  const reasons: Record<string, string> = {
    zone_conflict: isZh ? "区域冲突" : "Zone conflict",
    zone_broken: isZh ? "区域被突破" : "Zone broken",
  };
  return [...new Set(events.filter(event => event.event_type === "invalidation"
    && event.zone_key && tradeZoneKeys.has(event.zone_key)).map(event => {
    const reason = String(event.payload.reason ?? event.payload.reason_code ?? (isZh ? "未知" : "Unknown"));
    const effectiveTo = String(event.payload.effective_to ?? (isZh ? "未知" : "Unknown"));
    return isZh
      ? `${event.event_date} 阶段终止：${reasons[reason] || reason}；有效区域止于 ${effectiveTo}。`
      : `${event.event_date} phase ended: ${reasons[reason] || reason}; active zones end on ${effectiveTo}.`;
  }))];
}
