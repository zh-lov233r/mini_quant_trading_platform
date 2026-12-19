import surface from "./CandlestickLightweightChart.module.css";
import { Button } from "@/components/workspace/Button";
import { chartColorWithAlpha, readChartTheme } from "./chartTheme";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import {
  CandlestickSeries,
  ColorType,
  createChart,
  HistogramSeries,
  LineSeries,
} from "lightweight-charts";
import type {
  CandlestickData,
  HistogramData,
  IChartApi,
  ISeriesApi,
  MouseEventParams,
  Time,
} from "lightweight-charts";

import {
  buildLifecycleLeaderMarkers,
  chartColors,
  normalizeGapOverlays,
  normalizeCandleBars,
  normalizeRegimeOverlays,
  normalizeZoneOverlays,
} from "@/components/charts/chartModels";
import type {
  ChartGapOverlay,
  ChartOverlayMarker,
  ChartRegimeOverlay,
  ChartZoneOverlay,
} from "@/components/charts/chartModels";
import { LifecycleOverlayPrimitive } from "@/components/charts/overlayPrimitive";
import { SelectControl } from "@/components/workspace/SelectControl";
import type { CandleBarOut } from "@/types/quote";

import type { Indicator } from "@/types/signals";

interface Props {
  indicators?: Indicator[];
  viewKey: string;
  resetKey: string;
  bars: CandleBarOut[];
  markers?: ChartOverlayMarker[];
  gaps?: ChartGapOverlay[];
  zones?: ChartZoneOverlay[];
  regimes?: ChartRegimeOverlay[];
  requireRegimeCoverage?: boolean;
  regimeCoverageStart?: string | null;
  regimeCoverageEnd?: string | null;
  locale: string;
  showVolume?: boolean;
  height?: number;
  ariaLabel?: string;
  framed?: boolean;
}

type CandleApi = ISeriesApi<"Candlestick">;
type VolumeApi = ISeriesApi<"Histogram">;
const EMPTY_MARKERS: ChartOverlayMarker[] = [];
const EMPTY_GAPS: ChartGapOverlay[] = [];
const EMPTY_ZONES: ChartZoneOverlay[] = [];
const EMPTY_REGIMES: ChartRegimeOverlay[] = [];

const EMPTY_INDICATORS: Indicator[] = [];

export default function CandlestickLightweightChart({
  bars,
  indicators = EMPTY_INDICATORS,
  viewKey,
  resetKey,
  markers = EMPTY_MARKERS,
  gaps = EMPTY_GAPS,
  zones = EMPTY_ZONES,
  regimes = EMPTY_REGIMES,
  requireRegimeCoverage = false,
  regimeCoverageStart = null,
  regimeCoverageEnd = null,
  locale,
  showVolume = true,
  height = 384,
  ariaLabel,
  framed = true,
}: Props) {
  const isZh = locale === "zh-CN";
  const interactionHintId = useId();
  const groupRef = useRef<HTMLDivElement | null>(null);
  const [interactionActive, setInteractionActive] = useState(false);
  const pressOrigin = useRef<{ id: number; x: number; y: number } | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const tooltipRef = useRef<HTMLDivElement | null>(null);
  const previousViewRef = useRef<string | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleRef = useRef<CandleApi | null>(null);
  const volumeRef = useRef<VolumeApi | null>(null);
  const primitiveRef = useRef<LifecycleOverlayPrimitive | null>(null);
  const [pinnedMarker, setPinnedMarker] = useState<ChartOverlayMarker | null>(null);
  const [pinnedRegime, setPinnedRegime] = useState<ChartRegimeOverlay | null>(null);
  const [activeZoneKey, setActiveZoneKey] = useState<string | null>(null);
  const pinnedZoneRef = useRef<string | null>(null);
  const zoneByKey = useMemo(() => new Map(zones.map((zone) => [zone.zoneKey || zone.key, zone])), [zones]);
  const zoneByKeyRef = useRef(zoneByKey);
  zoneByKeyRef.current = zoneByKey;
  const activeZone = activeZoneKey ? zoneByKey.get(activeZoneKey) : null;
  const normalizedBars = useMemo(() => normalizeCandleBars(bars), [bars]);
  const normalizedGaps = useMemo(
    () => normalizeGapOverlays(gaps, new Set(normalizedBars.map((bar) => bar.time))),
    [gaps, normalizedBars],
  );
  const availableTimes = useMemo(
    () => new Set(normalizedBars.map((bar) => bar.time)),
    [normalizedBars],
  );
  const normalizedZones = useMemo(
    () => normalizeZoneOverlays(zones, availableTimes),
    [availableTimes, zones],
  );
  const normalizedRegimeResult = useMemo(
    () => normalizeRegimeOverlays(
      regimes,
      normalizedBars.map((bar) => bar.time),
      requireRegimeCoverage,
      { startDate: regimeCoverageStart, endDate: regimeCoverageEnd },
    ),
    [normalizedBars, regimes, regimeCoverageEnd, regimeCoverageStart, requireRegimeCoverage],
  );
  const normalizedRegimes = normalizedRegimeResult.intervals;
  const regimeByDate = useMemo(() => {
    const output = new Map<string, ChartRegimeOverlay>();
    normalizedBars.forEach((bar) => {
      const regime = normalizedRegimes.find(
        (item) => bar.time >= item.startDate && bar.time <= item.endDate,
      );
      if (regime) output.set(bar.time, regime);
    });
    return output;
  }, [normalizedBars, normalizedRegimes]);
  // One primitive owns exact-price anchors, label collision handling and hit tests.
  const leaderMarkers = useMemo(() => buildLifecycleLeaderMarkers(markers), [markers]);
  const initialHeight = useRef(height);
  const markerById = useMemo(
    () => new Map(leaderMarkers.map((marker) => [marker.key, marker])),
    [leaderMarkers],
  );
  const markerByIdRef = useRef(markerById);
  const regimeByDateRef = useRef(regimeByDate);
  const localeRef = useRef(locale);
  markerByIdRef.current = markerById;
  regimeByDateRef.current = regimeByDate;
  localeRef.current = locale;

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const theme = readChartTheme(container);
    const chart = createChart(container, {
      autoSize: true,
      height: initialHeight.current,
      layout: {
        attributionLogo: true,
        background: { type: ColorType.Solid, color: theme.panel },
        textColor: theme.muted,
        fontFamily: theme.font,
        fontSize: theme.fontSize,
        panes: {
          enableResize: false,
          separatorColor: theme.line,
          separatorHoverColor: theme.accent,
        },
      },
      grid: {
        vertLines: { color: theme.line },
        horzLines: { color: theme.line },
      },
      rightPriceScale: {
        borderColor: theme.line,
        scaleMargins: { top: 0.08, bottom: 0 },
      },
      timeScale: {
        borderColor: theme.line,
        rightOffset: 2,
        shiftVisibleRangeOnNewBar: false,
        barSpacing: 9,
        // Allow long daily ranges to fit even in the narrow floating chart.
        minBarSpacing: 0.01,
      },
      crosshair: {
        vertLine: { color: theme.muted, labelBackgroundColor: theme.raised },
        horzLine: { color: theme.muted, labelBackgroundColor: theme.raised },
      },
      handleScroll: false,
      handleScale: false,
    });
    const candle = chart.addSeries(CandlestickSeries, {
      upColor: chartColorWithAlpha(theme.resolveColor(chartColors.buy), 0.32),
      downColor: chartColorWithAlpha(theme.resolveColor(chartColors.sell), 0.32),
      borderUpColor: theme.resolveColor(chartColors.buy),
      borderDownColor: theme.resolveColor(chartColors.sell),
      wickUpColor: theme.resolveColor(chartColors.buy),
      wickDownColor: theme.resolveColor(chartColors.sell),
      priceLineVisible: false,
    }, 0);
    let volume: VolumeApi | null = null;
    if (showVolume) {
      volume = chart.addSeries(HistogramSeries, {
        priceFormat: { type: "volume" },
        priceLineVisible: false,
        lastValueVisible: false,
      }, 1);
      chart.panes()[1]?.setHeight(82);
    }
    chartRef.current = chart;
    candleRef.current = candle;
    volumeRef.current = volume;

    const onCrosshairMove = (param: MouseEventParams<Time>) => {
      const zoneKey = typeof param.hoveredObjectId === "string" && param.hoveredObjectId.startsWith("zone:")
        ? param.hoveredObjectId.slice(5) : null;
      if (!pinnedZoneRef.current) setActiveZoneKey(zoneKey);
      const tooltip = tooltipRef.current;
      if (!tooltip || !param.point || !param.time) {
        if (tooltip) tooltip.style.display = "none";
        return;
      }
      const candleData = param.seriesData.get(candle) as CandlestickData<Time> | undefined;
      if (!candleData || !("open" in candleData)) {
        tooltip.style.display = "none";
        return;
      }
      const marker = typeof param.hoveredObjectId === "string"
        ? markerByIdRef.current.get(param.hoveredObjectId)
        : null;
      const regime = regimeByDateRef.current.get(String(param.time));
      const activeLocale = localeRef.current;
      tooltip.replaceChildren();
      const title = document.createElement("div");
      title.style.fontWeight = "800";
      title.style.marginBottom = "4px";
      title.textContent = (zoneKey ? zoneByKeyRef.current.get(zoneKey)?.description : null)
        || marker?.description || regime?.description || String(param.time);
      tooltip.appendChild(title);
      const row = document.createElement("div");
      row.textContent = `O ${formatPrice(candleData.open, activeLocale)}  H ${formatPrice(candleData.high, activeLocale)}  L ${formatPrice(candleData.low, activeLocale)}  C ${formatPrice(candleData.close, activeLocale)}`;
      tooltip.appendChild(row);
      const volumeRow = document.createElement("div");
      const volumeData = volume ? param.seriesData.get(volume) : null;
      volumeRow.textContent = `V ${volumeData && "value" in volumeData && typeof volumeData.value === "number" ? volumeData.value.toLocaleString(activeLocale) : activeLocale === "zh-CN" ? "缺失" : "Missing"}`;
      tooltip.appendChild(volumeRow);
      if (regime && marker) {
        const regimeRow = document.createElement("div");
        regimeRow.style.marginTop = "4px";
        regimeRow.style.color = "var(--muted)";
        regimeRow.textContent = regime.description;
        tooltip.appendChild(regimeRow);
      }
      tooltip.style.display = "block";
      tooltip.style.left = `${Math.min(param.point.x + 14, Math.max(8, container.clientWidth - 340))}px`;
      tooltip.style.top = `${Math.max(8, param.point.y - 68)}px`;
    };
    chart.subscribeCrosshairMove(onCrosshairMove);
    const onClick = (param: MouseEventParams<Time>) => {
      const key = typeof param.hoveredObjectId === "string" && param.hoveredObjectId.startsWith("zone:")
        ? param.hoveredObjectId.slice(5) : null;
      pinnedZoneRef.current = key;
      setActiveZoneKey(key);
      const marker = typeof param.hoveredObjectId === "string"
        ? markerByIdRef.current.get(param.hoveredObjectId) || null
        : null;
      setPinnedMarker(marker);
      setPinnedRegime(marker || !param.time ? null : regimeByDateRef.current.get(String(param.time)) || null);
    };
    chart.subscribeClick(onClick);

    return () => {
      chart.unsubscribeCrosshairMove(onCrosshairMove);
      chart.unsubscribeClick(onClick);
      // Disconnect Lightweight Charts' ResizeObserver before its canvas
      // bindings are disposed. A queued observer callback can otherwise race
      // with remove() when lifecycle rows are switched quickly.
      chart.applyOptions({ autoSize: false });
      chart.remove();
      chartRef.current = null;
      candleRef.current = null;
      volumeRef.current = null;
      primitiveRef.current = null;
    };
  }, [showVolume]);

  useEffect(() => {
    chartRef.current?.applyOptions({
      handleScroll: interactionActive,
      handleScale: interactionActive,
      layout: { panes: { enableResize: interactionActive && showVolume } },
    });
    const group = groupRef.current;
    if (!interactionActive || !group) return;

    const deactivate = () => setInteractionActive(false);
    // The canvas blurs the focused element when a drag starts. Only transfer
    // control when a pointer or focus actually moves outside this chart.
    const deactivateOutside = (event: Event) => {
      if (!event.composedPath().includes(group)) deactivate();
    };
    document.addEventListener("pointerdown", deactivateOutside, true);
    document.addEventListener("focusin", deactivateOutside, true);
    window.addEventListener("blur", deactivate);
    return () => {
      document.removeEventListener("pointerdown", deactivateOutside, true);
      document.removeEventListener("focusin", deactivateOutside, true);
      window.removeEventListener("blur", deactivate);
    };
  }, [interactionActive, showVolume]);



  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      if (interactionActive) {
        // Leave zoom mode before the floating window handles its close shortcut.
        event.stopPropagation();
        setInteractionActive(false);
      }
      pinnedZoneRef.current = null;
      setActiveZoneKey(null);
      setPinnedMarker(null);
      setPinnedRegime(null);
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [interactionActive]);

  useEffect(() => {
    const chart = chartRef.current;
    const candle = candleRef.current;
    const container = containerRef.current;
    if (!chart || !candle || !container) return;
    const theme = readChartTheme(container);
    chart.applyOptions({
      localization: {
        locale,
        priceFormatter: (value: number) => formatPrice(value, locale),
      },
    });
    const timeScale = chart.timeScale();
    const visible = timeScale.getVisibleRange();
    candle.setData(normalizedBars.map((bar) => ({
      time: bar.time,
      open: bar.open,
      high: bar.high,
      low: bar.low,
      close: bar.close,
      color: bar.close === bar.open ? theme.resolveColor(bar.color)
        : chartColorWithAlpha(theme.resolveColor(bar.color), 0.32),
      borderColor: theme.resolveColor(bar.borderColor),
      wickColor: theme.resolveColor(bar.wickColor),
    })));
    volumeRef.current?.setData(normalizedBars.filter(bar => bar.volume !== null).map((bar) => ({
      time: bar.time,
      value: bar.volume,
      color: chartColorWithAlpha(theme.resolveColor(bar.color), bar.close === bar.open ? 0.82 : 0.78),
    } as HistogramData<Time>)));
    const target = `${viewKey}:${resetKey}`;
    if (previousViewRef.current !== target || !visible) {
      chart.panes().forEach(pane => pane.priceScale("right").setAutoScale(true));
      timeScale.fitContent();
    }
    previousViewRef.current = target;
  }, [locale, normalizedBars, viewKey, resetKey, showVolume]);

  useEffect(() => {
    const chart = chartRef.current;
    const container = containerRef.current;
    if (!chart || !container) return;
    const theme = readChartTheme(container);
    const units = Array.from(new Set(indicators.filter(i => i.pane !== "price").map(i => i.unit)));
    const series = indicators.map(indicator => {
      const pane = indicator.pane === "price" ? 0 : (showVolume ? 2 : 1) + units.indexOf(indicator.unit);
      const line = chart.addSeries(LineSeries, { title: indicator.key, color: theme.resolveColor(chartColors.flat), lineWidth: 1, priceLineVisible: false }, pane);
      indicator.thresholds?.forEach(price => line.createPriceLine({price,color:theme.muted,lineWidth:1,lineStyle:2,axisLabelVisible:true,title:""}));
      line.setData(indicator.values.filter(v => v.value !== null).map(v => ({ time: v.time, value: v.value! })));
      if (pane > 0) chart.panes()[pane]?.setHeight(100);
      return line;
    });
    return () => { if (chartRef.current === chart) [...series].reverse().forEach(line => chart.removeSeries(line)); };
  }, [indicators, showVolume, height]);

  useEffect(() => {
    const candle = candleRef.current;
    const container = containerRef.current;
    if (!candle || !container) return;
    if (primitiveRef.current) candle.detachPrimitive(primitiveRef.current);
    const primitive = new LifecycleOverlayPrimitive(
      normalizedGaps,
      normalizedZones,
      normalizedRegimes,
      normalizedBars,
      readChartTheme(container),
      leaderMarkers,
    );
    primitiveRef.current = primitive;
    primitive.selectZone(pinnedZoneRef.current);
    candle.attachPrimitive(primitive);
    return () => {
      if (candleRef.current !== candle || chartRef.current == null) {
        if (primitiveRef.current === primitive) primitiveRef.current = null;
        return;
      }
      try {
        candle.detachPrimitive(primitive);
      } catch {
        // The chart may already be removed during the parent cleanup.
      }
      if (primitiveRef.current === primitive) primitiveRef.current = null;
    };
  }, [leaderMarkers, normalizedBars, normalizedGaps, normalizedRegimes, normalizedZones]);

  useEffect(() => {
    primitiveRef.current?.selectZone(activeZoneKey);
  }, [activeZoneKey]);

  return (
    <div
      ref={groupRef}
      role="group"
      tabIndex={0}
      aria-label={ariaLabel || (isZh ? "交互式蜡烛图" : "Interactive candlestick chart")}
      aria-describedby={interactionHintId}
      data-chart-interaction={interactionActive ? "active" : "inactive"}
      onKeyDown={(event) => {
        if (event.target === event.currentTarget && (event.key === "Enter" || event.key === " ")) {
          event.preventDefault();
          setInteractionActive(true);
        }
      }}
      className={surface.inline1} style={{ minHeight: height, borderRadius: framed ? "var(--radius-panel)" : 0, border: framed ? "1px solid var(--line)" : "none" }}
    >
      <span id={interactionHintId} hidden>
        {interactionActive
          ? (isZh ? "已选中。按 Esc 退出缩放。" : "Selected. Press Escape to leave zoom mode.")
          : (isZh ? "点击图表，或按 Enter 或空格启用缩放。" : "Click the chart or press Enter or Space to enable zoom.")}
      </span>
      <div
        ref={containerRef}
        className={surface.inline2}
        style={{ height }}
        onPointerDown={(event) => {
          // The library can combine two clicks on this canvas even when the user
          // clicked another chart in between. Select on a completed press here.
          pressOrigin.current = !interactionActive && event.isPrimary && event.button === 0
            ? { id: event.pointerId, x: event.clientX, y: event.clientY } : null;
        }}
        onPointerMove={(event) => {
          const start = pressOrigin.current;
          if (start && Math.abs(event.clientX - start.x) + Math.abs(event.clientY - start.y) >= 5) {
            pressOrigin.current = null;
          }
        }}
        onPointerCancel={() => { pressOrigin.current = null; }}
        onPointerLeave={() => { pressOrigin.current = null; }}
        onPointerUp={(event) => {
          const start = pressOrigin.current;
          pressOrigin.current = null;
          if (start?.id === event.pointerId) {
            groupRef.current?.focus({ preventScroll: true });
            setInteractionActive(true);
          }
        }}
      />
      <div ref={tooltipRef} className={surface.tooltip} />
      {zoneByKey.size > 0 ? (
        <div className={surface.surface1}>
          <label>
            {isZh ? "区域明细（点击固定，Esc 清除）：" : "Zone details (click to pin, Esc to clear): "}
            <SelectControl className={surface.surface2} density="compact"
              placeholder={isZh ? "选择区域" : "Select zone"}
              aria-label={isZh ? "区域明细（点击固定，Esc 清除）" : "Zone details (click to pin, Esc to clear)"}
              value={activeZoneKey || ""} onValueChange={(value) => {
              const key = value || null;
              pinnedZoneRef.current = key;
              setActiveZoneKey(key);
            }} options={[
              { value: "", label: isZh ? "选择区域" : "Select zone" },
              ...[...zoneByKey].map(([key, zone]) => ({ value: key, label: zone.description })),
            ]} />
          </label>
          {activeZone ? <div aria-live="polite" className={surface.surface3}>
            {(activeZone.details || [activeZone.description]).map((detail, index) => <div key={index}>{detail}</div>)}
          </div> : null}
        </div>
      ) : null}
      {normalizedRegimeResult.error ? (
        <div role="alert" className={surface.regimeError}>
          {isZh ? "市场状态区间数据不完整，已停止绘制状态背景：" : "Regime interval data is invalid; background rendering was stopped: "}
          {normalizedRegimeResult.error}
        </div>
      ) : null}
      {pinnedMarker ? (
        <div role="dialog" aria-label={pinnedMarker.label} className={surface.detailCard}>
          <Button variant="secondary"
            type="button"
            onClick={() => setPinnedMarker(null)}
            aria-label={isZh ? "关闭详情" : "Close details"}
            className={surface.detailClose}
          >
            ×
          </Button>
          <div className={surface.surface4}>{pinnedMarker.label}</div>
          <div className={surface.surface5}>
            {pinnedMarker.date}{pinnedMarker.price == null ? "" : ` · ${formatPrice(pinnedMarker.price, locale)}`}
          </div>
          {(pinnedMarker.details || [pinnedMarker.description]).map((detail, index) => (
            <div key={`${pinnedMarker.key}:${index}`} style={{ marginTop: index ? 5 : 0 }}>
              {detail}
            </div>
          ))}
        </div>
      ) : pinnedRegime ? (
        <div role="dialog" aria-label={pinnedRegime.label} className={surface.detailCard}>
          <Button variant="secondary"
            type="button"
            onClick={() => setPinnedRegime(null)}
            aria-label={isZh ? "关闭详情" : "Close details"}
            className={surface.detailClose}
          >
            ×
          </Button>
          <div className={surface.surface4}>{pinnedRegime.label}</div>
          <div className={surface.surface5}>
            {pinnedRegime.startDate} - {pinnedRegime.endDate} · {pinnedRegime.sessionCount} {isZh ? "个交易日" : "sessions"}
          </div>
          <div>{pinnedRegime.description}</div>
        </div>
      ) : null}
    </div>
  );
}

function formatPrice(value: number, locale: string) {
  return value.toLocaleString(locale, {
    minimumFractionDigits: value >= 100 ? 0 : 2,
    maximumFractionDigits: 2,
  });
}
