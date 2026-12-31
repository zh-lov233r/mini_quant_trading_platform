import {useDetailKey} from "@/components/backtests/detailState";
import {readPreference,writePreference} from "@/components/workspace/preferences";
import surface from "./EquityLightweightChart.module.css";
import { Button } from "@/components/workspace/Button";
import { chartColorWithAlpha, readChartTheme } from "./chartTheme";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import {
  AreaSeries,
  ColorType,
  createChart,
  createSeriesMarkers,
  LineSeries,
} from "lightweight-charts";
import type {
  AreaData,
  IChartApi,
  ISeriesApi,
  ISeriesMarkersPluginApi,
  LineData,
  LogicalRange,
  MouseEventParams,
  SeriesMarker,
  Time,
} from "lightweight-charts";

import type { ChartEventMarker, EquityChartPoint } from "@/components/charts/chartModels";

export interface EquityComparisonSeries {
  key: string;
  color: string;
  points: Array<{ time: string; value: number }>;
}

interface Props {
  points: EquityChartPoint[];
  comparisons: EquityComparisonSeries[];
  markers: ChartEventMarker[];
  strategyVisible: boolean;
  comparisonVisibility: Record<string, boolean>;
  markerVisibility: Record<ChartEventMarker["category"], boolean>;
  initialValue: number | null;
  locale: string;
}

type AreaApi = ISeriesApi<"Area">;
type LineApi = ISeriesApi<"Line">;

export default function EquityLightweightChart({
  points,
  comparisons,
  markers,
  strategyVisible,
  comparisonVisibility,
  markerVisibility,
  initialValue,
  locale,
}: Props) {
  const isZh = locale === "zh-CN";
  const detailKey=useDetailKey();
  const interactionHintId = useId();
  const groupRef = useRef<HTMLDivElement | null>(null);
  const [interactionActive, setInteractionActive] = useState(false);
  const pressOrigin = useRef<{ id: number; x: number; y: number } | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const tooltipRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const initialRangeAppliedRef = useRef(false);
  const strategyRef = useRef<AreaApi | null>(null);
  const comparisonRefs = useRef<Record<string, LineApi>>({});
  const markerPluginRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const referenceLineRef = useRef<ReturnType<AreaApi["createPriceLine"]> | null>(null);
  const resolveColorRef = useRef<(color: string) => string>((color) => color);
  const [visibleWindow, setVisibleWindow] = useState<{ from: string; to: string; count: number } | null>(null);
  const markerById = useMemo(() => new Map(markers.map((marker) => [marker.id, marker])), [markers]);
  const markerByIdRef = useRef(markerById);
  const pointsRef = useRef(points);
  const localeRef = useRef(locale);
  const isZhRef = useRef(isZh);
  markerByIdRef.current = markerById;
  pointsRef.current = points;
  localeRef.current = locale;
  isZhRef.current = isZh;

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const theme = readChartTheme(container);
    resolveColorRef.current = theme.resolveColor;
    const equityColor = theme.resolveColor("var(--chart-equity)");
    const chart = createChart(container, {
      autoSize: true,
      height: 380,
      layout: {
        attributionLogo: true,
        background: { type: ColorType.Solid, color: theme.panel },
        textColor: theme.muted,
        fontFamily: theme.font,
        fontSize: theme.fontSize,
      },
      grid: {
        vertLines: { color: theme.line },
        horzLines: { color: theme.line },
      },
      rightPriceScale: {
        borderColor: theme.line,
        scaleMargins: { top: 0.08, bottom: 0.12 },
      },
      timeScale: {
        borderColor: theme.line,
        rightOffset: 1,
        timeVisible: false,
      },
      crosshair: {
        vertLine: { color: theme.muted, labelBackgroundColor: theme.raised },
        horzLine: { color: theme.muted, labelBackgroundColor: theme.raised },
      },
      handleScroll: false,
      handleScale: false,
    });
    const strategy = chart.addSeries(AreaSeries, {
      lineColor: equityColor,
      lineWidth: 3,
      topColor: chartColorWithAlpha(equityColor, 0.32),
      bottomColor: chartColorWithAlpha(equityColor, 0.02),
      priceLineVisible: false,
      lastValueVisible: true,
    });
    chartRef.current = chart;
    strategyRef.current = strategy;
    comparisonRefs.current = {};
    markerPluginRef.current = createSeriesMarkers(strategy, []);

    const onCrosshairMove = (param: MouseEventParams<Time>) => {
      const tooltip = tooltipRef.current;
      if (!tooltip || !param.point || !param.time) {
        if (tooltip) tooltip.style.display = "none";
        return;
      }
      const hoveredId = typeof param.hoveredObjectId === "string" ? param.hoveredObjectId : null;
      const marker = hoveredId ? markerByIdRef.current.get(hoveredId) : null;
      const strategyData = param.seriesData.get(strategy) as AreaData<Time> | undefined;
      const value = strategyData && "value" in strategyData ? strategyData.value : null;
      const time = String(param.time);
      tooltip.replaceChildren();
      const title = document.createElement("div");
      title.style.fontWeight = "800";
      title.style.marginBottom = "4px";
      title.textContent = marker?.title || time;
      tooltip.appendChild(title);
      if (marker) {
        marker.details.slice(0, 12).forEach((detail) => {
          const row = document.createElement("div");
          row.textContent = detail;
          tooltip.appendChild(row);
        });
      } else if (typeof value === "number") {
        const row = document.createElement("div");
        row.textContent = `${isZhRef.current ? "权益" : "Equity"}: ${formatCurrency(value, localeRef.current)}`;
        tooltip.appendChild(row);
      }
      tooltip.style.display = "block";
      tooltip.style.left = `${Math.min(param.point.x + 14, Math.max(8, container.clientWidth - 300))}px`;
      tooltip.style.top = `${Math.max(8, param.point.y - 72)}px`;
    };
    chart.subscribeCrosshairMove(onCrosshairMove);

    const onRange = (range: LogicalRange | null) => {
      if (!range) return;
      const activePoints = pointsRef.current;
      const fromIndex = Math.max(0, Math.floor(range.from));
      const toIndex = Math.min(activePoints.length - 1, Math.ceil(range.to));
      if (!activePoints[fromIndex] || !activePoints[toIndex]) return;
      if(detailKey && initialRangeAppliedRef.current) writePreference(detailKey+'.zoom', [range.from,range.to].join(','));
      setVisibleWindow({
        from: activePoints[fromIndex].time,
        to: activePoints[toIndex].time,
        count: Math.max(0, toIndex - fromIndex + 1),
      });
    };
    chart.timeScale().subscribeVisibleLogicalRangeChange(onRange);

    return () => {
      chart.unsubscribeCrosshairMove(onCrosshairMove);
      chart.timeScale().unsubscribeVisibleLogicalRangeChange(onRange);
      chart.remove();
      chartRef.current = null;
      initialRangeAppliedRef.current = false;
      strategyRef.current = null;
      comparisonRefs.current = {};
      markerPluginRef.current = null;
      referenceLineRef.current = null;
    };
  }, [detailKey]); // Create the imperative chart once; prop updates are handled below.

  useEffect(() => {
    chartRef.current?.applyOptions({ handleScroll: interactionActive, handleScale: interactionActive });
    const group = groupRef.current;
    if (!interactionActive || !group) return;

    const deactivate = () => setInteractionActive(false);
    const deactivateOutside = (event: Event) => {
      if (!event.composedPath().includes(group)) deactivate();
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !event.defaultPrevented) {
        event.stopPropagation();
        deactivate();
      }
    };
    document.addEventListener("pointerdown", deactivateOutside, true);
    document.addEventListener("focusin", deactivateOutside, true);
    document.addEventListener("keydown", onKeyDown);
    window.addEventListener("blur", deactivate);
    return () => {
      document.removeEventListener("pointerdown", deactivateOutside, true);
      document.removeEventListener("focusin", deactivateOutside, true);
      document.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("blur", deactivate);
    };
  }, [interactionActive]);

  useEffect(() => {
    const chart = chartRef.current;
    const strategy = strategyRef.current;
    if (!chart || !strategy) return;
    chart.applyOptions({
      localization: {
        locale,
        priceFormatter: (value: number) => formatCurrency(value, locale),
      },
    });
    const visibleRange = chart.timeScale().getVisibleLogicalRange();
    strategy.setData(points.map((point) => ({ time: point.time, value: point.value })));
    const activeKeys = new Set(comparisons.map((comparison) => comparison.key));
    Object.entries(comparisonRefs.current).forEach(([key, series]) => {
      if (!activeKeys.has(key)) {
        chart.removeSeries(series);
        delete comparisonRefs.current[key];
      }
    });
    comparisons.forEach((comparison) => {
      const series = comparisonRefs.current[comparison.key] || chart.addSeries(LineSeries, {
        color: resolveColorRef.current(comparison.color),
        lineWidth: 2,
        priceLineVisible: false,
        lastValueVisible: false,
      });
      comparisonRefs.current[comparison.key] = series;
      series.applyOptions({ color: resolveColorRef.current(comparison.color) });
      series.setData(
        comparison.points.map((point) => ({ time: point.time, value: point.value } as LineData<Time>)),
      );
    });
    if (referenceLineRef.current) {
      strategy.removePriceLine(referenceLineRef.current);
      referenceLineRef.current = null;
    }
    if (typeof initialValue === "number" && Number.isFinite(initialValue)) {
      referenceLineRef.current = strategy.createPriceLine({
        price: initialValue,
        color: chartColorWithAlpha(resolveColorRef.current("var(--muted)"), 0.52),
        lineWidth: 1,
        lineStyle: 2,
        axisLabelVisible: true,
        title: isZh ? "起始资金" : "Starting Capital",
      });
    }
    if (!initialRangeAppliedRef.current && points.length > 0) {
      const [from,to]=(readPreference(detailKey+'.zoom')||'').split(',').map(Number);
      if(detailKey && Number.isFinite(from) && Number.isFinite(to) && from<to && to>=0 && from<points.length)
        chart.timeScale().setVisibleLogicalRange({from,to});
      else chart.timeScale().fitContent();
      initialRangeAppliedRef.current = true;
    } else if (visibleRange) {
      chart.timeScale().setVisibleLogicalRange(visibleRange);
    }
  }, [comparisons, detailKey, initialValue, isZh, locale, points]);

  useEffect(() => {
    strategyRef.current?.applyOptions({ visible: strategyVisible });
    Object.entries(comparisonRefs.current).forEach(([key, series]) => {
      series.applyOptions({ visible: comparisonVisibility[key] ?? true });
    });
  }, [comparisonVisibility, strategyVisible]);

  useEffect(() => {
    const visibleMarkers = markers.filter((marker) => markerVisibility[marker.category]);
    const mapped: SeriesMarker<Time>[] = visibleMarkers.map((marker) => ({
      id: marker.id,
      time: marker.time,
      price: marker.price,
      position: marker.position,
      shape: marker.shape,
      color: resolveColorRef.current(marker.color),
      text: marker.text,
      size: 1,
    }));
    markerPluginRef.current?.setMarkers(mapped);
  }, [markerVisibility, markers]);

  const changeZoom = (factor: number) => {
    const timeScale = chartRef.current?.timeScale();
    const range = timeScale?.getVisibleLogicalRange();
    if (!timeScale || !range) return;
    const center = (range.from + range.to) / 2;
    const half = Math.max(2, ((range.to - range.from) * factor) / 2);
    timeScale.setVisibleLogicalRange({ from: center - half, to: center + half });
  };

  return (
    <div
      ref={groupRef}
      role="group"
      tabIndex={0}
      aria-label={isZh ? "回测权益曲线交互图" : "Interactive backtest equity chart"}
      aria-describedby={interactionHintId}
      data-chart-interaction={interactionActive ? "active" : "inactive"}
      onKeyDown={(event) => {
        if (event.target === event.currentTarget && (event.key === "Enter" || event.key === " ")) {
          event.preventDefault();
          setInteractionActive(true);
        }
      }}
      className={surface.chartGroup}
    >
      <span id={interactionHintId} hidden>
        {interactionActive
          ? (isZh ? "已选中。按 Esc 退出缩放。" : "Selected. Press Escape to leave zoom mode.")
          : (isZh ? "点击图表，或按 Enter 或空格启用缩放。" : "Click the chart or press Enter or Space to enable zoom.")}
      </span>
      <div className={surface.surface1}>
        <span className={surface.surface2}>
          {visibleWindow
            ? `${isZh ? "当前窗口" : "Current Window"}: ${visibleWindow.from} → ${visibleWindow.to} · ${visibleWindow.count}/${points.length}`
            : isZh ? "正在初始化图表" : "Initializing chart"}
        </span>
        <div className={surface.surface3}>
          <Button variant="secondary" type="button" className={surface.button} onClick={() => changeZoom(1.3)}>{isZh ? "缩小" : "Zoom Out"}</Button>
          <Button variant="secondary" type="button" className={surface.button} onClick={() => chartRef.current?.timeScale().fitContent()}>{isZh ? "还原" : "Reset"}</Button>
          <Button variant="secondary" type="button" className={surface.button} onClick={() => changeZoom(0.75)}>{isZh ? "放大" : "Zoom In"}</Button>
        </div>
      </div>
      <div
        role="img"
        aria-label={isZh ? "回测权益曲线交互图" : "Interactive backtest equity chart"}
        className={surface.surface4}
      >
        <div
          ref={containerRef}
          className={surface.surface5}
          onPointerDown={(event) => {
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
      </div>
    </div>
  );
}

function formatCurrency(value: number, locale: string) {
  return new Intl.NumberFormat(locale, {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 2,
  }).format(value);
}
