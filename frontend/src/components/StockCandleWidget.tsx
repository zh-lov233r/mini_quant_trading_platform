import surface from "./StockCandleWidget.module.css";
import { Button } from "@/components/workspace/Button";
import dynamic from "next/dynamic";
import { useEffect, useRef, useState } from "react";
import type { FormEvent, PointerEvent as ReactPointerEvent, ReactNode } from "react";

import { getCandleSeries } from "@/api/quotes";
import type { CandleSeriesOut } from "@/types/quote";
import { useI18n } from "@/i18n/provider";
import motion from "@/styles/Motion.module.css";

const CandlestickLightweightChart = dynamic(
  () => import("@/components/charts/CandlestickLightweightChart"),
  { ssr: false },
);

interface CandleQueryForm {
  symbol: string;
  start_date: string;
  end_date: string;
}

interface PanelLayout {
  x: number;
  y: number;
  width: number;
  height: number;
}

interface ActiveGesture {
  mode: "drag" | "resize";
  originX: number;
  originY: number;
  startLayout: PanelLayout;
}

const DEFAULT_SYMBOL = "AAPL";
const PANEL_DEFAULT_WIDTH = 460;
const PANEL_DEFAULT_HEIGHT = 760;
const PANEL_MIN_WIDTH = 360;
const PANEL_MIN_HEIGHT = 420;
const VIEWPORT_MARGIN = 16;

export default function StockCandleWidget() {
  const { messages, locale } = useI18n();
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [series, setSeries] = useState<CandleSeriesOut | null>(null);
  const [form, setForm] = useState<CandleQueryForm>({
    symbol: DEFAULT_SYMBOL,
    start_date: "",
    end_date: "",
  });
  const autoRequestedRef = useRef(false);
  const initializedRef = useRef(false);
  const [panelLayout, setPanelLayout] = useState<PanelLayout | null>(null);
  const [gesture, setGesture] = useState<ActiveGesture | null>(null);

  useEffect(() => {
    if (initializedRef.current) {
      return;
    }
    initializedRef.current = true;

    const endDate = new Date();
    const startDate = new Date(endDate);
    startDate.setDate(startDate.getDate() - 90);

    setForm({
      symbol: DEFAULT_SYMBOL,
      start_date: formatDateInput(startDate),
      end_date: formatDateInput(endDate),
    });
  }, []);

  useEffect(() => {
    if (!open) {
      return;
    }

    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setOpen(false);
      }
    }

    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  useEffect(() => {
    if (!open || panelLayout) {
      return;
    }
    setPanelLayout(getDefaultPanelLayout());
  }, [open, panelLayout]);

  useEffect(() => {
    if (typeof window === "undefined") {
      return;
    }

    function handleViewportResize() {
      setPanelLayout((current) => {
        if (!current) {
          return current;
        }
        return clampPanelLayout(current, window.innerWidth, window.innerHeight);
      });
    }

    window.addEventListener("resize", handleViewportResize);
    window.addEventListener("workspace-layout-change", handleViewportResize);
    return () => {
      window.removeEventListener("resize", handleViewportResize);
      window.removeEventListener("workspace-layout-change", handleViewportResize);
    };
  }, []);

  useEffect(() => {
    if (!gesture) {
      return;
    }

    const activeGesture = gesture;
    const previousUserSelect = document.body.style.userSelect;
    const previousCursor = document.body.style.cursor;
    document.body.style.userSelect = "none";
    document.body.style.cursor = activeGesture.mode === "drag" ? "grabbing" : "nwse-resize";

    function handlePointerMove(event: PointerEvent) {
      event.preventDefault();
      const deltaX = event.clientX - activeGesture.originX;
      const deltaY = event.clientY - activeGesture.originY;

      if (activeGesture.mode === "drag") {
        setPanelLayout(
          clampPanelLayout({
            ...activeGesture.startLayout,
            x: activeGesture.startLayout.x + deltaX,
            y: activeGesture.startLayout.y + deltaY,
          })
        );
        return;
      }

      setPanelLayout(
        clampPanelLayout({
          ...activeGesture.startLayout,
          width: activeGesture.startLayout.width + deltaX,
          height: activeGesture.startLayout.height + deltaY,
        })
      );
    }

    function handlePointerUp() {
      setGesture(null);
    }

    window.addEventListener("pointermove", handlePointerMove);
    window.addEventListener("pointerup", handlePointerUp);
    window.addEventListener("pointercancel", handlePointerUp);

    return () => {
      window.removeEventListener("pointermove", handlePointerMove);
      window.removeEventListener("pointerup", handlePointerUp);
      window.removeEventListener("pointercancel", handlePointerUp);
      document.body.style.userSelect = previousUserSelect;
      document.body.style.cursor = previousCursor;
    };
  }, [gesture]);

  useEffect(() => {
    if (!open || autoRequestedRef.current) {
      return;
    }
    if (!form.symbol.trim() || !form.start_date || !form.end_date) {
      return;
    }
    if (form.start_date > form.end_date) {
      autoRequestedRef.current = true;
      setError(messages.marketViewer.invalidRange);
      setSeries(null);
      return;
    }

    autoRequestedRef.current = true;
    let active = true;
    const normalizedSymbol = form.symbol.trim().toUpperCase();

    setLoading(true);
    setError(null);

    void getCandleSeries({
      symbol: normalizedSymbol,
      start_date: form.start_date,
      end_date: form.end_date,
    })
      .then((nextSeries) => {
        if (!active) {
          return;
        }
        setForm((current) => ({
          ...current,
          symbol: normalizedSymbol,
        }));
        setSeries(nextSeries);
      })
      .catch((err) => {
        if (!active) {
          return;
        }
        setSeries(null);
        setError(err instanceof Error ? err.message : messages.marketViewer.loadFailed);
      })
      .finally(() => {
        if (active) {
          setLoading(false);
        }
      });

    return () => {
      active = false;
    };
  }, [
    form.end_date,
    form.start_date,
    form.symbol,
    messages.marketViewer.invalidRange,
    messages.marketViewer.loadFailed,
    open,
  ]);

  async function loadSeries(nextForm: CandleQueryForm) {
    const normalizedSymbol = nextForm.symbol.trim().toUpperCase();
    if (!normalizedSymbol) {
      setError(messages.marketViewer.loadFailed);
      setSeries(null);
      return;
    }
    if (nextForm.start_date > nextForm.end_date) {
      setError(messages.marketViewer.invalidRange);
      setSeries(null);
      return;
    }

    setLoading(true);
    setError(null);

    try {
      const nextSeries = await getCandleSeries({
        symbol: normalizedSymbol,
        start_date: nextForm.start_date,
        end_date: nextForm.end_date,
      });
      setForm((current) => ({
        ...current,
        symbol: normalizedSymbol,
      }));
      setSeries(nextSeries);
    } catch (err) {
      setSeries(null);
      setError(err instanceof Error ? err.message : messages.marketViewer.loadFailed);
    } finally {
      setLoading(false);
    }
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    await loadSeries(form);
  }

  function handleDragStart(event: ReactPointerEvent<HTMLDivElement>) {
    if (event.button !== 0 || !panelLayout) {
      return;
    }
    event.preventDefault();
    setGesture({
      mode: "drag",
      originX: event.clientX,
      originY: event.clientY,
      startLayout: panelLayout,
    });
  }

  function handleResizeStart(event: ReactPointerEvent<HTMLDivElement>) {
    if (event.button !== 0 || !panelLayout) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    setGesture({
      mode: "resize",
      originX: event.clientX,
      originY: event.clientY,
      startLayout: panelLayout,
    });
  }

  const bars = series?.bars ?? [];
  const firstBar = bars[0] ?? null;
  const latestBar = bars[bars.length - 1] ?? null;
  const lowestLow = bars.length ? Math.min(...bars.map((bar) => bar.low)) : null;
  const highestHigh = bars.length ? Math.max(...bars.map((bar) => bar.high)) : null;
  const intervalReturn =
    firstBar && latestBar && firstBar.close > 0
      ? (latestBar.close - firstBar.close) / firstBar.close
      : null;
  const isDragging = gesture?.mode === "drag";
  const isResizing = gesture?.mode === "resize";

  return (
    <>
      <Button variant="secondary"
        type="button"
        aria-label={messages.marketViewer.title}
        title={messages.marketViewer.title}
        className={[`${motion.control} workspace-market-trigger`, surface.inline1].join(" ")}
        onClick={() => setOpen((current) => !current)}
        aria-expanded={open}
      >
        <svg
          viewBox="0 0 24 24"
          width="16"
          height="16"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.9"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <path d="M6 19V8" />
          <path d="M18 16V5" />
          <path d="M12 21V3" />
          <path d="M4.5 8h3" />
          <path d="M10.5 11h3" />
          <path d="M16.5 6h3" />
          <path d="M10.5 16h3" />
          <path d="M16.5 13h3" />
        </svg>
        <span className="workspace-market-trigger-label">{messages.marketViewer.trigger}</span>
      </Button>

      {open && panelLayout ? (
        <section
          role="dialog"
          aria-modal="false"
          aria-label={messages.marketViewer.title}
          className={surface.inline2} style={{ top: panelLayout.y, left: panelLayout.x, width: panelLayout.width, height: panelLayout.height, maxWidth: `calc(100vw - ${VIEWPORT_MARGIN * 2}px)`, maxHeight: `calc(100vh - ${VIEWPORT_MARGIN * 2}px)` }}
        >
          <div className={surface.surface1}>
            <div
              className={surface.surface2}
            >
              <div
                onPointerDown={handleDragStart}
                className={surface.inline3} style={{ cursor: isDragging ? "grabbing" : "grab" }}
              >
                <div
                  className={surface.surface3}
                >
                  <span className={surface.dragGripStatic} />
                  <span className={surface.dragGripStatic} />
                  <span className={surface.dragGripStatic} />
                </div>
                <div
                  className={surface.surface4}
                >
                  {messages.marketViewer.title}
                </div>
                <div
                  className={surface.surface5}
                >
                  {messages.marketViewer.subtitle}
                </div>
              </div>

              <Button variant="secondary"

                className={[motion.control, surface.surface6].filter(Boolean).join(" ")}
                type="button"
                aria-label={messages.marketViewer.closeWindow}
                title={messages.marketViewer.closeWindow}
                onClick={() => setOpen(false)}
                onPointerDown={(event) => event.stopPropagation()}

              >
                ×
              </Button>
            </div>

            <form onSubmit={handleSubmit} className={surface.surface7}>
              <div
                className={surface.surface8}
              >
                <FieldLabel label={messages.marketViewer.symbol}>
                  <input
                    type="text"
                    value={form.symbol}
                    autoComplete="off"
                    spellCheck={false}
                    placeholder={messages.marketViewer.symbolPlaceholder}
                    onChange={(event) =>
                      setForm((current) => ({
                        ...current,
                        symbol: event.target.value.toUpperCase(),
                      }))
                    }
                    className={surface.inputStatic}
                  />
                </FieldLabel>

                <div
                  className={surface.surface9}
                >
                  <FieldLabel label={messages.marketViewer.startDate}>
                    <input
                      type="date"
                      value={form.start_date}
                      onChange={(event) =>
                        setForm((current) => ({
                          ...current,
                          start_date: event.target.value,
                        }))
                      }
                      className={surface.inputStatic}
                    />
                  </FieldLabel>

                  <FieldLabel label={messages.marketViewer.endDate}>
                    <input
                      type="date"
                      value={form.end_date}
                      onChange={(event) =>
                        setForm((current) => ({
                          ...current,
                          end_date: event.target.value,
                        }))
                      }
                      className={surface.inputStatic}
                    />
                  </FieldLabel>
                </div>
              </div>

              <Button variant="secondary"

                className={[motion.control, surface.inline4].join(" ")}
                type="submit"
                disabled={loading}
                style={{ cursor: loading ? "progress" : "pointer" }}
              >
                {loading ? messages.marketViewer.loading : messages.marketViewer.load}
              </Button>
            </form>

            {error ? (
              <div
                className={surface.surface10}
              >
                {error}
              </div>
            ) : null}

            <div
              className={surface.surface11}
            >
              {messages.marketViewer.initialHint}
            </div>

            {series ? (
              <>
                <div
                  className={surface.surface12}
                >
                  <StatCard
                    label={messages.marketViewer.latestClose}
                    value={latestBar ? formatPrice(latestBar.close, locale) : "-"}
                  />
                  <StatCard
                    label={messages.marketViewer.intervalReturn}
                    value={formatPercent(intervalReturn, locale)}
                    tone={intervalReturn}
                  />
                  <StatCard
                    label={messages.marketViewer.priceRange}
                    value={
                      lowestLow !== null && highestHigh !== null
                        ? `${formatPrice(lowestLow, locale)} - ${formatPrice(highestHigh, locale)}`
                        : "-"
                    }
                  />
                  <StatCard
                    label={messages.marketViewer.barCount}
                    value={String(series.bar_count)}
                  />
                </div>

                {bars.length ? (
                  <>
                    <div
                      className={surface.surface13}
                    >
                      <span>
                        {series.symbol} · {messages.marketViewer.dailyHint}
                      </span>
                      <span>
                        {series.start_date} - {series.end_date}
                      </span>
                    </div>

                    <CandlestickLightweightChart
                      bars={bars}
                      viewKey={series.symbol}
                      resetKey={`${series.start_date}:${series.end_date}`}
                      locale={locale}
                      showVolume={false}
                      height={300}
                      ariaLabel={messages.marketViewer.dailyHint}
                    />

                    {latestBar ? (
                      <div
                        className={surface.surface14}
                      >
                        <div className={surface.surface15}>
                          {messages.marketViewer.latestBar}: {latestBar.trade_date}
                        </div>
                        <div>
                          {messages.marketViewer.openPrice} {formatPrice(latestBar.open, locale)} ·{" "}
                          {messages.marketViewer.highPrice} {formatPrice(latestBar.high, locale)} ·{" "}
                          {messages.marketViewer.lowPrice} {formatPrice(latestBar.low, locale)} ·{" "}
                          {messages.marketViewer.closePrice} {formatPrice(latestBar.close, locale)} ·{" "}
                          {messages.marketViewer.volume} {formatVolume(latestBar.volume, locale)}
                        </div>
                      </div>
                    ) : null}
                  </>
                ) : (
                  <EmptyState
                    title={messages.marketViewer.empty}
                    description={messages.marketViewer.emptyHint}
                  />
                )}
              </>
            ) : loading ? null : (
              <EmptyState
                title={messages.marketViewer.title}
                description={messages.marketViewer.initialHint}
              />
            )}
          </div>
          <div
            onPointerDown={handleResizeStart}
            className={surface.inline5} style={{ background: isResizing ? "var(--selected)" : "var(--panel)" }}
          >
            <svg
              viewBox="0 0 24 24"
              width="14"
              height="14"
              fill="none"
              stroke="var(--muted)"
              strokeWidth="1.8"
              strokeLinecap="round"
              aria-hidden="true"
            >
              <path d="M8 16h8" />
              <path d="M12 12h4" />
              <path d="M16 8h0" />
            </svg>
          </div>
        </section>
      ) : null}
    </>
  );
}

function EmptyState({
  title,
  description,
}: {
  title: string;
  description: string;
}) {
  return (
    <div
      className={surface.surface17}
    >
      <div className={surface.surface18}>{title}</div>
      <div className={surface.surface19}>
        {description}
      </div>
    </div>
  );
}

function FieldLabel({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
}) {
  return (
    <label
      className={surface.surface20}
    >
      <span>{label}</span>
      {children}
    </label>
  );
}

function StatCard({
  label,
  value,
  tone,
}: {
  label: string;
  value: string;
  tone?: number | null;
}) {
  const color =
    tone == null
      ? "var(--ink)"
      : tone > 0
        ? "var(--success)"
        : tone < 0
          ? "var(--danger)"
          : "var(--ink)";

  return (
    <div
      className={surface.surface21}
    >
      <div
        className={surface.surface22}
      >
        {label}
      </div>
      <div className={surface.inline6} style={{ color: color }}>{value}</div>
    </div>
  );
}

function formatDateInput(value: Date) {
  const year = value.getFullYear();
  const month = `${value.getMonth() + 1}`.padStart(2, "0");
  const day = `${value.getDate()}`.padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function formatPrice(value: number, locale: string) {
  return new Intl.NumberFormat(locale, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(value);
}

function formatPercent(value: number | null, locale: string) {
  if (value == null || !Number.isFinite(value)) {
    return "-";
  }

  const formatted = new Intl.NumberFormat(locale, {
    style: "percent",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
    signDisplay: "always",
  }).format(value);
  return formatted.replace("+0.00%", "0.00%");
}

function formatVolume(value: number | null | undefined, locale: string) {
  if (value == null) {
    return "-";
  }
  return new Intl.NumberFormat(locale, {
    notation: "compact",
    maximumFractionDigits: 1,
  }).format(value);
}

function getDefaultPanelLayout(): PanelLayout {
  const bounds = getWorkspaceBounds(window.innerWidth);
  return clampPanelLayout({
    x: bounds.left,
    y: 72,
    width: PANEL_DEFAULT_WIDTH,
    height: Math.min(PANEL_DEFAULT_HEIGHT, window.innerHeight - 88),
  });
}

function clampPanelLayout(
  layout: PanelLayout,
  viewportWidth = window.innerWidth,
  viewportHeight = window.innerHeight
): PanelLayout {
  const bounds = getWorkspaceBounds(viewportWidth);
  const maxWidth = Math.max(240, viewportWidth - bounds.left - bounds.right);
  const maxHeight = Math.max(280, viewportHeight - VIEWPORT_MARGIN * 2);
  const minWidth = Math.min(PANEL_MIN_WIDTH, maxWidth);
  const minHeight = Math.min(PANEL_MIN_HEIGHT, maxHeight);
  const width = clampNumber(layout.width, minWidth, maxWidth);
  const height = clampNumber(layout.height, minHeight, maxHeight);
  const maxX = Math.max(bounds.left, viewportWidth - width - bounds.right);
  const maxY = Math.max(VIEWPORT_MARGIN, viewportHeight - height - VIEWPORT_MARGIN);

  return {
    x: clampNumber(layout.x, bounds.left, maxX),
    y: clampNumber(layout.y, VIEWPORT_MARGIN, maxY),
    width,
    height,
  };
}

function getWorkspaceBounds(viewportWidth: number): { left: number; right: number } {
  if (viewportWidth < 768) {
    return { left: VIEWPORT_MARGIN, right: VIEWPORT_MARGIN };
  }
  const shell = document.querySelector("[data-workspace-tab]:not([hidden]) [data-workspace-sidebar-collapsed], body > [data-workspace-sidebar-collapsed]");
  const sidebarWidth = shell ? Number.parseFloat(getComputedStyle(shell).getPropertyValue("--workspace-sidebar-width")) : 0;
  return {
    left: sidebarWidth + VIEWPORT_MARGIN,
    right: VIEWPORT_MARGIN,
  };
}

function clampNumber(value: number, min: number, max: number) {
  const lower = Math.min(min, max);
  const upper = Math.max(min, max);
  return Math.min(Math.max(value, lower), upper);
}
