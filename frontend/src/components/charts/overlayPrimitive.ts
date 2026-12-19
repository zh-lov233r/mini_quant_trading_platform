import type {
  AutoscaleInfo,
  IChartApiBase,
  IPrimitivePaneRenderer,
  IPrimitivePaneView,
  ISeriesApi,
  ISeriesPrimitive,
  Logical,
  PrimitiveHoveredItem,
  SeriesAttachedParameter,
  SeriesType,
  Time,
} from "lightweight-charts";

import {
  candleMarkerColor,
  chartColors,
  isLowerGutterMarkerTone,
  toChartTime,
} from "@/components/charts/chartModels";
import { chartColorWithAlpha } from "./chartTheme";
import type { ChartTheme } from "./chartTheme";
import type {
  CandleChartPoint,
  ChartGapOverlay,
  ChartOverlayMarker,
  ChartRegimeOverlay,
  ChartZoneOverlay,
} from "@/components/charts/chartModels";

type DrawingTarget = Parameters<IPrimitivePaneRenderer["draw"]>[0];

export class LifecycleOverlayPrimitive implements ISeriesPrimitive<Time> {
  private chart: IChartApiBase<Time> | null = null;
  private series: ISeriesApi<SeriesType, Time> | null = null;
  private requestUpdate: (() => void) | null = null;
  private readonly view: LifecycleOverlayView;

  constructor(
    gaps: ChartGapOverlay[],
    zones: ChartZoneOverlay[],
    regimes: ChartRegimeOverlay[],
    bars: CandleChartPoint[],
    theme: ChartTheme,
    leaderMarkers: ChartOverlayMarker[] = [],
  ) {
    this.view = new LifecycleOverlayView(
      gaps,
      zones,
      regimes,
      bars,
      leaderMarkers,
      theme,
      () => this.chart,
      () => this.series,
    );
  }

  attached(param: SeriesAttachedParameter<Time, SeriesType>) {
    this.chart = param.chart;
    this.series = param.series;
    this.requestUpdate = param.requestUpdate;
    this.requestUpdate();
  }

  detached() {
    this.chart = null;
    this.series = null;
    this.requestUpdate = null;
  }

  updateAllViews() {
    this.view.invalidate();
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return [this.view];
  }

  hitTest(x: number, y: number): PrimitiveHoveredItem | null {
    return this.view.hitTest(x, y);
  }

  selectZone(key: string | null) {
    this.view.selectZone(key);
    this.requestUpdate?.();
  }

  autoscaleInfo(startTimePoint: Logical, endTimePoint: Logical): AutoscaleInfo | null {
    if (!this.chart) return null;
    const zoneRange = visibleZonePriceRange(
      this.view.zones,
      this.view.bars,
      Number(startTimePoint),
      Number(endTimePoint),
      (time) => {
        const index = this.chart?.timeScale().timeToIndex(time, true);
        return index == null ? null : Number(index);
      },
    );
    const markerPrices = this.view.leaderMarkers.flatMap(marker => {
      const index = this.chart?.timeScale().timeToIndex(marker.date, false);
      return index != null && index >= startTimePoint && index <= endTimePoint
        && marker.price != null && Number.isFinite(marker.price) && marker.price > 0 ? [marker.price] : [];
    });
    if (zoneRange) markerPrices.push(zoneRange.minValue, zoneRange.maxValue);
    if (markerPrices.length === 0) return null;
    return {
      priceRange: { minValue: Math.max(0, Math.min(...markerPrices)), maxValue: Math.max(...markerPrices) },
      margins: { above: 0, below: 0 },
    };
  }
}

class LifecycleOverlayView implements IPrimitivePaneView {
  private readonly rendererValue: LifecycleOverlayRenderer;

  constructor(
    gaps: ChartGapOverlay[],
    readonly zones: ChartZoneOverlay[],
    readonly regimes: ChartRegimeOverlay[],
    readonly bars: CandleChartPoint[],
    readonly leaderMarkers: ChartOverlayMarker[],
    theme: ChartTheme,
    chart: () => IChartApiBase<Time> | null,
    series: () => ISeriesApi<SeriesType, Time> | null,
  ) {
    this.rendererValue = new LifecycleOverlayRenderer(gaps, zones, regimes, bars, leaderMarkers, theme, chart, series);
  }

  zOrder() {
    return "top" as const;
  }

  renderer() {
    return this.rendererValue;
  }

  invalidate() {
    this.rendererValue.invalidate();
  }

  selectZone(key: string | null) {
    this.rendererValue.selectedZone = key;
  }

  hitTest(x: number, y: number): PrimitiveHoveredItem | null {
    return this.rendererValue.hitTest(x, y);
  }
}

export function visibleZonePriceRange(
  zones: ChartZoneOverlay[],
  bars: CandleChartPoint[],
  visibleStartIndex: number,
  visibleEndIndex: number,
  timeToIndex: (time: string) => number | null,
): { minValue: number; maxValue: number } | null {
  const visibleBars = bars.filter((bar) => {
    const index = timeToIndex(bar.time);
    return index != null && index >= visibleStartIndex && index <= visibleEndIndex;
  });
  if (visibleBars.length === 0) return null;
  const candleMin = Math.min(...visibleBars.map((bar) => bar.low));
  const candleMax = Math.max(...visibleBars.map((bar) => bar.high));
  const candleSpan = Math.max(candleMax - candleMin, Math.abs(candleMax) * 0.02, 1);
  const proximityPadding = candleSpan * 0.25;
  const relevantMin = candleMin - proximityPadding;
  const relevantMax = candleMax + proximityPadding;
  const prices: number[] = [];
  zones.forEach((zone) => {
    const startIndex = timeToIndex(zone.startDate);
    const endIndex = timeToIndex(zone.endDate);
    if (startIndex == null || endIndex == null) return;
    if (endIndex < visibleStartIndex || startIndex > visibleEndIndex) return;
    const zonePrices = [
      zone.startLowerPrice,
      zone.startUpperPrice,
      zone.endLowerPrice,
      zone.endUpperPrice,
    ];
    const zoneMin = Math.min(...zonePrices);
    const zoneMax = Math.max(...zonePrices);
    if (zoneMax < relevantMin || zoneMin > relevantMax) return;
    prices.push(...zonePrices);
  });
  if (prices.length === 0) return null;
  return {
    minValue: Math.max(0, Math.min(...prices)),
    maxValue: Math.max(...prices),
  };
}

export interface MarkerLabelBounds {
  left: number;
  right: number;
}

interface MarkerLabelBox extends MarkerLabelBounds { top: number; bottom: number }

export function markerLabelCandidates(x: number, labelWidth: number | null, paneWidth: number): MarkerLabelBounds[] {
  const width = Math.min(paneWidth - 4, labelWidth == null ? 16 : labelWidth + 12);
  const candidates = [x + 10, x - width - 10].map(left => ({ left, right: left + width }));
  const inside = candidates.filter(bounds => bounds.left >= 2 && bounds.right <= paneWidth - 2);
  if (inside.length) return inside;
  const left = clamp(x - width / 2, 2, Math.max(2, paneWidth - width - 2));
  return [{ left, right: left + width }];
}

export function placeMarkerLabel(
  x: number, anchorY: number, labelWidth: number, paneWidth: number, paneHeight: number,
  below: boolean, occupied: MarkerLabelBox[],
): MarkerLabelBox {
  const candidates = markerLabelCandidates(x, labelWidth, paneWidth);
  const offsets = [0];
  for (let distance = 24; distance < paneHeight; distance += 24) {
    offsets.push(below ? distance : -distance, below ? -distance : distance);
  }
  for (const offset of offsets) {
    const y = clamp(anchorY + offset, 12, Math.max(12, paneHeight - 12));
    for (const bounds of candidates) {
      const box = { ...bounds, top: y - 11, bottom: y + 11 };
      if (occupied.every((item) => box.right + 4 <= item.left || box.left >= item.right + 4
        || box.bottom + 2 <= item.top || box.top >= item.bottom + 2)) return box;
    }
  }
  // Dense evidence can exceed the pane; its complete text remains in the detail list.
  return { ...candidates[0], top: 2, bottom: 24 };
}

class LifecycleOverlayRenderer implements IPrimitivePaneRenderer {
  selectedZone: string | null = null;
  private zoneHits: Array<{ key: string; x1: number; x2: number; upper1: number; upper2: number; lower1: number; lower2: number }> = [];
  private cacheKey = "";
  private readonly barByTime: Map<string, CandleChartPoint>;
  private markerHits: Array<{
    key: string;
    left: number;
    right: number;
    top: number;
    bottom: number;
    centerX: number;
    centerY: number;
  }> = [];

  constructor(
    private readonly gaps: ChartGapOverlay[],
    private readonly zones: ChartZoneOverlay[],
    private readonly regimes: ChartRegimeOverlay[],
    bars: CandleChartPoint[],
    private readonly leaderMarkers: ChartOverlayMarker[],
    private readonly theme: ChartTheme,
    private readonly chart: () => IChartApiBase<Time> | null,
    private readonly series: () => ISeriesApi<SeriesType, Time> | null,
  ) {
    this.barByTime = new Map(bars.map((bar) => [bar.time, bar]));
  }

  invalidate() {
    this.cacheKey = "";
    this.markerHits = [];
  }

  hitTest(x: number, y: number): PrimitiveHoveredItem | null {
    let closest: (typeof this.markerHits)[number] | null = null;
    let closestDistance = Number.POSITIVE_INFINITY;
    for (const hit of this.markerHits) {
      if (x < hit.left || x > hit.right || y < hit.top || y > hit.bottom) continue;
      const distance = Math.hypot(x - hit.centerX, y - hit.centerY);
      if (distance < closestDistance) {
        closest = hit;
        closestDistance = distance;
      }
    }
    if (!closest) {
      const hits = this.zoneHits.flatMap((hit) => {
        if (x < hit.x1 - 2 || x > hit.x2 + 2) return [];
        const ratio = hit.x2 === hit.x1 ? 0 : Math.max(0, Math.min(1, (x - hit.x1) / (hit.x2 - hit.x1)));
        const upper = hit.upper1 + (hit.upper2 - hit.upper1) * ratio;
        const lower = hit.lower1 + (hit.lower2 - hit.lower1) * ratio;
        return y >= Math.min(upper, lower) - 2 && y <= Math.max(upper, lower) + 2
          ? [{ key: hit.key, distance: Math.abs(y - (upper + lower) / 2) }] : [];
      }).sort((a, b) => a.distance - b.distance || a.key.localeCompare(b.key));
      return hits.length ? { externalId: `zone:${hits[0].key}`, zOrder: "top", cursorStyle: "pointer" } : null;
    }
    return {
      externalId: this.selectedZone && this.zones.some((zone) =>
        zone.zoneKey === this.selectedZone && zone.evidenceMarkers?.some((marker) => marker.key === closest.key))
        ? `zone:${this.selectedZone}` : closest.key,
      zOrder: "top",
      cursorStyle: "pointer",
      itemType: "marker",
      hitTestPriority: 2,
      distance: closestDistance,
    };
  }

  drawBackground(target: DrawingTarget) {
    const chart = this.chart();
    const series = this.series();
    if (!chart || !series) return;
    target.useMediaCoordinateSpace(({ context, mediaSize }) => {
      const nextKey = `${mediaSize.width}:${mediaSize.height}:${this.gaps.length}:${this.zones.length}:${this.regimes.length}`;
      this.cacheKey = nextKey;
      const regimeColors = {
        uptrend: { fill: chartColorWithAlpha(this.theme.resolveColor(chartColors.buy), 0.075), stroke: chartColorWithAlpha(this.theme.resolveColor(chartColors.buy), 0.52) },
        downtrend: { fill: chartColorWithAlpha(this.theme.resolveColor(chartColors.sell), 0.075), stroke: chartColorWithAlpha(this.theme.resolveColor(chartColors.sell), 0.52) },
        range: { fill: chartColorWithAlpha(this.theme.resolveColor(chartColors.flat), 0.07), stroke: chartColorWithAlpha(this.theme.resolveColor(chartColors.flat), 0.52) },
        transition: { fill: chartColorWithAlpha(this.theme.muted, 0.06), stroke: chartColorWithAlpha(this.theme.muted, 0.42) },
      } as const;
      const halfBar = Math.max(1, Number(chart.timeScale().options().barSpacing || 2) / 2);
      this.regimes.forEach((regime) => {
        const startCoordinate = chart.timeScale().timeToCoordinate(regime.startDate);
        const endCoordinate = chart.timeScale().timeToCoordinate(regime.endDate);
        if (startCoordinate == null || endCoordinate == null) return;
        const left = Math.max(0, startCoordinate - halfBar);
        const right = Math.min(mediaSize.width, endCoordinate + halfBar);
        const width = Math.max(1, right - left);
        const colors = regimeColors[regime.regime];
        context.fillStyle = colors.fill;
        context.fillRect(left, 0, width, mediaSize.height);
        context.strokeStyle = colors.stroke;
        context.lineWidth = 1;
        context.setLineDash([3, 4]);
        context.beginPath();
        context.moveTo(left, 0);
        context.lineTo(left, mediaSize.height);
        context.stroke();
        if (width >= 80) {
          context.setLineDash([]);
          context.font = `600 ${chart.options().layout.fontSize}px ${chart.options().layout.fontFamily}`;
          context.fillStyle = colors.stroke;
          context.fillText(`${regime.label} · ${regime.sessionCount}`, left + 6, 17, width - 12);
        }
      });
      this.zoneHits = [];
      this.zones.forEach((zone) => {
        const startX = chart.timeScale().timeToCoordinate(zone.startDate);
        const endX = zone.endDate ? chart.timeScale().timeToCoordinate(zone.endDate) : mediaSize.width;
        const startUpperY = series.priceToCoordinate(zone.startUpperPrice);
        const startLowerY = series.priceToCoordinate(zone.startLowerPrice);
        const endUpperY = series.priceToCoordinate(zone.endUpperPrice);
        const endLowerY = series.priceToCoordinate(zone.endLowerPrice);
        if ([startX, endX, startUpperY, startLowerY, endUpperY, endLowerY].some((value) => value == null)) return;
        this.zoneHits.push({ key: zone.zoneKey || zone.key, x1: startX!, x2: endX!,
          upper1: startUpperY!, upper2: endUpperY!, lower1: startLowerY!, lower2: endLowerY! });
        const support = zone.role === "support";
        const channel = zone.role === "entry_channel";
        const zoneColor = this.theme.resolveColor(channel ? chartColors.accent : support ? chartColors.buy : chartColors.sell);
        context.fillStyle = chartColorWithAlpha(zoneColor, channel ? 0.09 : support ? 0.14 : 0.13);
        context.strokeStyle = zoneColor;
        context.globalAlpha = zone.retrospective ? 0.4 : 1;
        context.lineWidth = this.selectedZone === (zone.zoneKey || zone.key) ? 2.5 : 1.25;
        context.setLineDash(zone.retrospective ? [6, 4] : []);
        context.beginPath();
        context.moveTo(startX!, startUpperY!);
        context.lineTo(endX!, endUpperY!);
        context.lineTo(endX!, endLowerY!);
        context.lineTo(startX!, startLowerY!);
        context.closePath();
        if (!zone.retrospective) context.fill();
        context.stroke();
        context.globalAlpha = 1;
      });

      this.gaps.forEach((gap) => {
        const leftX = chart.timeScale().timeToCoordinate(gap.referenceDate);
        const rightX = chart.timeScale().timeToCoordinate(gap.anchorDate);
        const upperY = series.priceToCoordinate(gap.highPrice);
        const lowerY = series.priceToCoordinate(gap.lowPrice);
        if (leftX == null || rightX == null || upperY == null || lowerY == null) return;
        const x = Math.min(leftX, rightX);
        const width = Math.max(3, Math.abs(rightX - leftX));
        const y = Math.min(upperY, lowerY);
        const height = Math.max(3, Math.abs(lowerY - upperY));
        const leftGap = gap.tone === "left_gap";
        const gapColor = this.theme.resolveColor(leftGap ? chartColors.flat : chartColors.accent);
        context.fillStyle = chartColorWithAlpha(gapColor, 0.14);
        context.strokeStyle = gapColor;
        context.lineWidth = 1.3;
        context.setLineDash([5, 4]);
        context.fillRect(x, y, width, height);
        context.strokeRect(x, y, width, height);
      });
      context.setLineDash([]);
    });
  }

  draw(target: DrawingTarget) {
    const chart = this.chart();
    const series = this.series();
    if (!chart || !series) return;
    target.useMediaCoordinateSpace(({ context, mediaSize }) => {
      this.markerHits = [];
      const occupied: Array<{ left: number; right: number }> = [];
      this.gaps.forEach((gap) => {
        const leftX = chart.timeScale().timeToCoordinate(gap.referenceDate);
        const rightX = chart.timeScale().timeToCoordinate(gap.anchorDate);
        const upperY = series.priceToCoordinate(gap.highPrice);
        if (leftX == null || rightX == null || upperY == null) return;
        const centerX = (leftX + rightX) / 2;
        const width = Math.max(58, gap.label.length * 7 + 18);
        let left = clamp(centerX - width / 2, 2, Math.max(2, mediaSize.width - width - 2));
        for (const item of occupied) {
          if (left < item.right + 4 && left + width > item.left - 4) {
            left = clamp(item.right + 4, 2, Math.max(2, mediaSize.width - width - 2));
          }
        }
        occupied.push({ left, right: left + width });
        const top = 6;
        const color = this.theme.resolveColor(gap.tone === "left_gap" ? chartColors.flat : chartColors.accent);
        context.strokeStyle = color;
        context.lineWidth = 1.2;
        context.setLineDash([4, 4]);
        context.beginPath();
        context.moveTo(centerX, Math.max(top + 22, upperY - 7));
        context.lineTo(left + width / 2, top + 20);
        context.stroke();
        context.setLineDash([]);
        roundedRect(context, left, top, width, 20, 10);
        context.fillStyle = this.theme.raised;
        context.fill();
        context.strokeStyle = color;
        context.stroke();
        context.fillStyle = chart.options().layout.textColor;
        context.font = `600 ${chart.options().layout.fontSize}px ${chart.options().layout.fontFamily}`;
        context.textAlign = "center";
        context.textBaseline = "middle";
        context.fillText(gap.label, left + width / 2, top + 10);
      });

      const occupiedMarkerLabels: MarkerLabelBox[] = [];
      const evidence = this.zones.find((zone) => (zone.zoneKey || zone.key) === this.selectedZone)?.evidenceMarkers || [];
      [...this.leaderMarkers, ...evidence].forEach((marker) => {
        const time = toChartTime(marker.date);
        const bar = time ? this.barByTime.get(time) : null;
        const x = time ? chart.timeScale().timeToCoordinate(time) : null;
        if (!bar || x == null) return;
        const lowerGutter = isLowerGutterMarkerTone(marker.tone);
        if (marker.price == null || !Number.isFinite(marker.price)) return;
        const anchorY = series.priceToCoordinate(marker.price);
        if (anchorY == null || x < 0 || x > mediaSize.width || anchorY < 0 || anchorY > mediaSize.height) return;

        const color = this.theme.resolveColor(candleMarkerColor(marker.tone));
        context.save();
        context.font = `600 ${chart.options().layout.fontSize}px ${chart.options().layout.fontFamily}`;
        const showText = marker.showText !== false;
        const labelWidth = showText ? context.measureText(marker.label).width : 0;
        context.restore();
        const placement = placeMarkerLabel(x, anchorY, labelWidth, mediaSize.width, mediaSize.height,
          lowerGutter, occupiedMarkerLabels);
        if (showText) occupiedMarkerLabels.push(placement);
        const labelY = (placement.top + placement.bottom) / 2;
        const labelX = placement.left + 6;
        const markerY = anchorY;

        if (showText) {
          context.save();
          context.strokeStyle = color;
          context.lineWidth = 1;
          context.globalAlpha = 0.7;
          context.setLineDash([3, 3]);
          context.beginPath();
          context.moveTo(x, anchorY);
          context.lineTo(clamp(x, placement.left, placement.right), labelY);
          context.stroke();
          context.restore();
        }

        const fillArrow = marker.tone === "buy" || marker.tone === "sell";
        context.save();
        context.fillStyle = color;
        context.strokeStyle = this.theme.panel;
        context.lineWidth = 2;
        if (!fillArrow) {
          context.beginPath();
          context.arc(x, markerY, 6, 0, Math.PI * 2);
          context.fill();
          context.stroke();
        } else {
          context.beginPath();
          const direction = marker.tone === "buy" ? 1 : -1;
          context.moveTo(x, anchorY);
          context.lineTo(x - 6, anchorY + direction * 7);
          context.lineTo(x - 2, anchorY + direction * 7);
          context.lineTo(x - 2, anchorY + direction * 13);
          context.lineTo(x + 2, anchorY + direction * 13);
          context.lineTo(x + 2, anchorY + direction * 7);
          context.lineTo(x + 6, anchorY + direction * 7);
          context.closePath();
          context.fill();
          context.stroke();
        }

        if (showText) {
          context.font = `600 ${chart.options().layout.fontSize}px ${chart.options().layout.fontFamily}`;
          context.textBaseline = "middle";
          context.textAlign = "left";
          context.lineWidth = 3;
          context.strokeStyle = this.theme.panel;
          context.strokeText(marker.label, labelX, labelY);
          context.fillStyle = color;
          context.fillText(marker.label, labelX, labelY);
        }
        context.restore();

        this.markerHits.push({ key: marker.key, left: x - 8, right: x + 8,
          top: anchorY - 13, bottom: anchorY + 13, centerX: x, centerY: anchorY });
        if (showText) this.markerHits.push({
          key: marker.key,
          left: placement.left,
          right: placement.right,
          top: placement.top,
          bottom: placement.bottom,
          centerX: (placement.left + placement.right) / 2,
          centerY: labelY,
        });
      });
    });
  }
}

function roundedRect(
  context: CanvasRenderingContext2D,
  x: number,
  y: number,
  width: number,
  height: number,
  radius: number,
) {
  const safeRadius = Math.min(radius, width / 2, height / 2);
  context.beginPath();
  context.roundRect(x, y, width, height, safeRadius);
}

function clamp(value: number, min: number, max: number) {
  return Math.max(min, Math.min(max, value));
}
