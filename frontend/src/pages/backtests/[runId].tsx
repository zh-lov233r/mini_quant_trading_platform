import { useWorkspaceDomId } from "@/components/workspace/WorkspaceTabContext";
import surface from "./[runId].module.css";
import { Button } from "@/components/workspace/Button";
import BacktestResearchContext from '@/components/research/BacktestResearchContext';
import RelatedResearch from "@/components/research/RelatedResearch";
import ResearchLaunchButton from "@/components/research/ResearchLaunchButton";
import dynamic from "next/dynamic";
import { useWorkspaceRouter as useRouter } from "@/components/workspace/WorkspaceTabContext";
import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";

import {
  getBacktestComparisonCurves,
  getBacktestEquity,
  getBacktestSignals,
  getBacktestSummary,
  getBacktestSupportResistance,
  getBacktestTransactions,
  getBacktestWorkerStatus,
} from "@/api/backtests";
import { getCandleSeries } from "@/api/quotes";
import AppShell, { PageActionLink } from "@/components/AppShell";
import Badge from "@/components/Badge";
import BacktestWorkerCapacity from "@/components/BacktestWorkerCapacity";
import BacktestProgressBar from "@/components/BacktestProgressBar";
import BacktestPerformanceProbe from "@/components/charts/BacktestPerformanceProbe";
import BacktestOverview from "@/components/backtests/BacktestOverview";
import BacktestEventRiskPanel from "@/components/backtests/BacktestEventRiskPanel";
import styles from "@/styles/BacktestDetail.module.css";
import { DialogGroup as ContextGroup, DialogLink as ContextLink, DialogLinks as ContextLinks, DialogNote as ContextNote, DialogStack as ContextStack, DialogStat as ContextStat, DialogStats as ContextStats, WorkspaceDialog } from "@/components/workspace/WorkspaceDialog";
import type { BacktestTransactionDenseRow } from "@/components/workspace/BacktestTransactionsDenseTable";
import { useI18n } from "@/i18n/provider";
import type {
  BacktestComparisonCurvePoint,
  BacktestDetailOut,
  BacktestEquityPoint,
  BacktestSnapshotPoint,
  BacktestSignalOut,
  BacktestTransactionOut,
  BacktestWorkerStatus,
  SupportResistanceBacktestOut,
  SupportResistanceRunEventOut,
} from "@/types/backtest";
import type { CandleBarOut, CandleSeriesOut } from "@/types/quote";
import { formatDateTime, formatDurationMs, formatPercent } from "@/utils/strategy";
import { compactBacktestPositions } from "@/utils/backtestPositions";
import { lifecycleChartDisplayState } from "@/utils/backtestLifecycleView";
import { lifecycleSignalClose, lifecycleRiskMarkers, largestLifecycleOpeningGap, lifecyclePhaseEndNotes } from "@/utils/lifecycleChartEvidence";
import { lifecycleSignalFeatures, lifecycleTradeZoneKeys, lifecycleZoneBands } from "@/utils/supportResistanceLifecycle";
import { comparisonCurveLabel, comparisonCurveReturn } from "@/utils/comparisonCurves";
import { shouldLoadBacktestDetails } from "@/utils/backtestProgress";
import {
  BACKTEST_REVIEW_TABS,
  DEFAULT_BACKTEST_REVIEW_TAB,
  backtestReviewTabLabel,
  nextBacktestReviewTab,
} from "@/utils/backtestReviewTabs";
import type { BacktestReviewTab, BacktestReviewTabKey } from "@/utils/backtestReviewTabs";
import { toTradeDateKey } from "@/utils/tradingDate";
import {
  signalStrengthLevelLabel,
  signalStrengthResultLabel,
  sortBuySignalsByStrength,
} from "@/utils/signalStrength";
import {
  BacktestTransactionPageError,
  INITIAL_TRANSACTION_PAGE_SIZE,
  LIFECYCLE_ROW_BATCH_SIZE,
  mergeBacktestTransactions,
  formatBacktestQuantity,
  matchBacktestPositionLifecycles,
  remainingBacktestQuantity,
  sortTransactionsChronologically,
  nextVisibleItemCount,
  streamBacktestTransactionPages,
  TRANSACTION_TABLE_BATCH_SIZE,
  TRANSACTION_TAIL_PAGE_SIZE,
} from "@/utils/backtestTransactions";
import {
  buildEquityEventMarkers,
  buildSupportResistancePivotMarkers,
  candleMarkerColor,
  isDisplayableSupportResistanceEventType,
  latestVisibleZoneOverlaysByRole,
  normalizeEquityPoints,
} from "@/components/charts/chartModels";
import type {
  ChartGapOverlay,
  ChartOverlayMarker,
  ChartZoneOverlay,
} from "@/components/charts/chartModels";
import {
  buildPatternLifecycleMarkers,
  earliestPatternAnchorDate,
  selectLifecyclePattern,
} from "@/utils/patternLifecycle";

// Keep the chart engine out of the shared application and server-rendered bundles.
const EquityLightweightChart = dynamic(
  () => import("@/components/charts/EquityLightweightChart"),
  { ssr: false },
);
const CandlestickLightweightChart = dynamic(
  () => import("@/components/charts/CandlestickLightweightChart"),
  { ssr: false },
);
const BacktestTransactionsDenseTable = dynamic(
  () => import("@/components/workspace/BacktestTransactionsDenseTable"),
  { ssr: false }
);

function metricNumber(summary: Record<string, unknown>, key: string): number | null {
  const value = summary[key];
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function BacktestReviewWindow({
  activeTab,
  onTabChange,
  children,
}: {
  activeTab: BacktestReviewTab;
  onTabChange: (tab: BacktestReviewTab) => void;
  children: ReactNode;
}) {
  const domId=useWorkspaceDomId();
  const { locale } = useI18n();
  const isZh = locale === "zh-CN";

  const moveFocus = (nextTab: BacktestReviewTab) => {
    onTabChange(nextTab);
    requestAnimationFrame(() => {
      document.getElementById(domId(`backtest-review-tab-${nextTab}`))?.focus();
    });
  };

  return (
    <section className={styles.section}>
      <div className={surface.surface1}>
        <h2 className={surface.surface2}>
          {isZh ? "回测复盘工作台" : "Backtest Review Workbench"}
        </h2>
        <p className={surface.sectionSubtitleStatic}>
          {isZh
            ? "在一个窗口内切换个股结果、信号、持仓生命周期、成交和期末持仓。"
            : "Switch between symbol results, signals, position lifecycles, fills, and ending positions in one window."}
        </p>
      </div>

      <div>
        <div
          role="tablist"
          aria-label={isZh ? "回测复盘模块" : "Backtest review modules"}
          className={styles.reviewTabs}
        >
          {BACKTEST_REVIEW_TABS.map((tab) => {
            const active = tab === activeTab;
            return (
              <Button variant="secondary"
                key={tab}
                id={domId(`backtest-review-tab-${tab}`)}
                type="button"
                role="tab"
                aria-selected={active}
                aria-controls={domId("backtest-review-panel")}
                tabIndex={active ? 0 : -1}
                onClick={() => onTabChange(tab)}
                onKeyDown={(event) => {
                  if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
                  event.preventDefault();
                  moveFocus(nextBacktestReviewTab(activeTab, event.key as BacktestReviewTabKey));
                }}
                className={surface.reviewTabButtonBase} style={reviewTabButtonStyle(active)}
              >
                {backtestReviewTabLabel(tab, locale)}
              </Button>
            );
          })}
        </div>

        <div
          id={domId("backtest-review-panel")}
          role="tabpanel"
          aria-labelledby={domId(`backtest-review-tab-${activeTab}`)}
          tabIndex={0}
          className={styles.reviewPanel}
        >
          {children}
        </div>
      </div>
    </section>
  );
}

function BuySignalStrengthPanel({
  signals,
  transactions,
  locale,
}: {
  signals: BacktestSignalOut[];
  transactions: BacktestTransactionOut[];
  locale: string;
}) {
  const isZh = locale === "zh-CN";
  const rows = sortBuySignalsByStrength(signals);
  if (rows.length === 0) {
    return (
      <div className={surface.emptyStateStatic}>
        {isZh ? "这次回测没有可排名的 BUY 信号" : "This backtest has no BUY signals to rank"}
      </div>
    );
  }

  const filledSignalKeys = new Set(
    transactions
      .filter((transaction) => transaction.side === "BUY")
      .map((transaction) => `${transaction.symbol.toUpperCase()}|${String(transaction.meta?.signal_ts || "")}`),
  );
  return (
    <div>
      <h2 className={surface.surface3}>{isZh ? "BUY 信号强度排名" : "BUY Signal Strength Ranking"}</h2>
      <p className={surface.surface4}>
        {isZh
          ? "排名在 T 日收盘冻结；低于阈值的信号保留审计记录，但不会进入 T+1 开盘选仓。"
          : "Ranks are frozen at the T-day close. Signals below threshold remain auditable but cannot enter T+1 open selection."}
      </p>
      <div className={surface.surface5}>
        <table className={surface.surface6}>
          <thead><tr>{[
            isZh ? "信号时间" : "Signal Time",
            isZh ? "股票" : "Symbol",
            isZh ? "强度" : "Strength",
            isZh ? "等级" : "Level",
            isZh ? "排名" : "Rank",
            isZh ? "阈值" : "Threshold",
            isZh ? "结果" : "Result",
          ].map((label) => <th key={label} className={surface.surface7}>{label}</th>)}</tr></thead>
          <tbody>{rows.map((signal) => {
            const strength = signal.strength;
            const filled = filledSignalKeys.has(`${signal.symbol.toUpperCase()}|${String(signal.ts || "")}`);
            return <tr key={signal.id}>
              <td className={surface.surface8}>{formatDateTime(signal.ts, locale)}</td>
              <td className={surface.surface9}>{signal.symbol}</td>
              <td className={surface.surface8}>{strength ? strength.score.toFixed(2) : "-"}</td>
              <td className={surface.surface8}>{signalStrengthLevelLabel(strength?.level, locale)}</td>
              <td className={surface.surface8}>{strength?.rank ?? "-"}</td>
              <td className={surface.surface8}>{strength?.threshold ?? "-"}</td>
              <td className={surface.inline1} style={{ color: filled ? "var(--accent)" : strength?.passes_threshold === false ? "var(--danger)" : "var(--ink)" }}>
                {signalStrengthResultLabel(strength, filled, locale)}
              </td>
            </tr>;
          })}</tbody>
        </table>
      </div>
    </div>
  );
}

const BACKTEST_DETAIL_LOAD_FAILED = "__BACKTEST_DETAIL_LOAD_FAILED__";
const BACKTEST_EQUITY_LOAD_FAILED = "__BACKTEST_EQUITY_LOAD_FAILED__";
const BACKTEST_COMPARISON_CURVES_LOAD_FAILED = "__BACKTEST_COMPARISON_CURVES_LOAD_FAILED__";
const BACKTEST_SIGNALS_LOAD_FAILED = "__BACKTEST_SIGNALS_LOAD_FAILED__";
const BACKTEST_TRANSACTIONS_LOAD_FAILED = "__BACKTEST_TRANSACTIONS_LOAD_FAILED__";

interface TransactionCollectionState {
  total: number;
  nextCursor: string | null;
  loading: boolean;
  complete: boolean;
  error: string | null;
}

const EMPTY_TRANSACTION_COLLECTION: TransactionCollectionState = {
  total: 0,
  nextCursor: null,
  loading: false,
  complete: false,
  error: null,
};

function detailErrorMessage(error: string, isZh: boolean): string {
  if (error === BACKTEST_EQUITY_LOAD_FAILED) {
    return isZh ? "加载权益曲线失败" : "Failed to load equity curve";
  }
  if (error === BACKTEST_COMPARISON_CURVES_LOAD_FAILED) {
    return isZh ? "加载大盘对比曲线失败" : "Failed to load market comparison curves";
  }
  if (error === BACKTEST_SIGNALS_LOAD_FAILED) {
    return isZh ? "加载信号失败" : "Failed to load signals";
  }
  if (error === BACKTEST_TRANSACTIONS_LOAD_FAILED) {
    return isZh ? "加载交易明细失败" : "Failed to load transactions";
  }
  return error;
}

function formatCurrency(value?: number | null, locale = "en-US"): string {
  if (typeof value !== "number" || Number.isNaN(value)) {
    return "-";
  }
  return value.toLocaleString(locale, { maximumFractionDigits: 2 });
}

function getMetaText(meta: Record<string, unknown> | undefined, key: string): string | null {
  const value = meta?.[key];
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function getMetaNumber(meta: Record<string, unknown> | undefined, key: string): number | null {
  const value = meta?.[key];
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function getObjectValue(value: unknown): Record<string, unknown> | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return null;
  }
  return value as Record<string, unknown>;
}

function getRecordText(record: Record<string, unknown> | null, key: string): string | null {
  const value = record?.[key];
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function getRecordNumber(record: Record<string, unknown> | null, key: string): number | null {
  const value = record?.[key];
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function buildLinePath(
  values: number[],
  width: number,
  height: number,
  paddingX: number,
  paddingTop: number,
  paddingBottom: number,
  minValue?: number,
  maxValue?: number
): string {
  if (values.length === 0) {
    return "";
  }

  const min = typeof minValue === "number" ? minValue : Math.min(...values);
  const max = typeof maxValue === "number" ? maxValue : Math.max(...values);
  const xStep = values.length > 1 ? (width - paddingX * 2) / (values.length - 1) : 0;
  const yRange = max - min || 1;
  const usableHeight = height - paddingTop - paddingBottom;

  return values
    .map((value, index) => {
      const x = paddingX + index * xStep;
      const y = height - paddingBottom - ((value - min) / yRange) * usableHeight;
      return `${index === 0 ? "M" : "L"} ${x.toFixed(2)} ${y.toFixed(2)}`;
    })
    .join(" ");
}

function buildAreaPath(
  values: number[],
  width: number,
  height: number,
  paddingX: number,
  paddingTop: number,
  paddingBottom: number,
  minValue?: number,
  maxValue?: number
): string {
  if (values.length === 0) {
    return "";
  }

  const linePath = buildLinePath(
    values,
    width,
    height,
    paddingX,
    paddingTop,
    paddingBottom,
    minValue,
    maxValue
  );
  const xStep = values.length > 1 ? (width - paddingX * 2) / (values.length - 1) : 0;
  const lastX = paddingX + (values.length - 1) * xStep;
  const baseY = height - paddingBottom;
  return `${linePath} L ${lastX.toFixed(2)} ${baseY.toFixed(2)} L ${paddingX.toFixed(
    2
  )} ${baseY.toFixed(2)} Z`;
}

function projectValueToChartY(
  value: number,
  height: number,
  paddingTop: number,
  paddingBottom: number,
  minValue: number,
  maxValue: number
): number {
  const yRange = maxValue - minValue || 1;
  const usableHeight = height - paddingTop - paddingBottom;
  return height - paddingBottom - ((value - minValue) / yRange) * usableHeight;
}

function buildYAxisTicks(
  min: number,
  max: number,
  height: number,
  paddingTop: number,
  paddingBottom: number,
  count = 5
) {
  if (!Number.isFinite(min) || !Number.isFinite(max) || count < 2) {
    return [];
  }

  let visibleMin = min;
  let visibleMax = max;
  if (visibleMin === visibleMax) {
    const delta = Math.max(Math.abs(visibleMin) * 0.02, 1);
    visibleMin -= delta;
    visibleMax += delta;
  }

  const range = visibleMax - visibleMin || 1;
  const usableHeight = height - paddingTop - paddingBottom;
  return Array.from({ length: count }, (_, index) => {
    const ratio = index / (count - 1);
    const value = visibleMax - ratio * range;
    const y = paddingTop + ratio * usableHeight;
    return { value, y };
  });
}

type ChartMarker = {
  key: string;
  x: number;
  y: number;
  category: "buy_signal" | "sell_signal" | "buy_fill" | "sell_fill";
  shape: "circle" | "triangle-up" | "triangle-down";
  stroke: string;
  fill: string;
  title: string;
  details: string[];
};

type MarkerVisibility = Record<ChartMarker["category"], boolean>;

type SymbolPnlRow = {
  symbol: string;
  realizedPnl: number;
  unrealizedPnl: number;
  totalPnl: number;
  netQty: number;
  marketValue: number;
  lastPrice: number | null;
  tradeCount: number;
};

type PositionLifecycleRow = {
  key: string;
  symbol: string;
  sequence: number;
  status: "closed" | "open";
  qty: number;
  entryTs: string | null;
  entrySignalTs: string | null;
  entrySignalFeatures: Record<string, unknown> | null;
  exitTs: string | null;
  exitSignalTs: string | null;
  markTs: string | null;
  entryTradeDate: string | null;
  entrySignalTradeDate: string | null;
  exitTradeDate: string | null;
  exitSignalTradeDate: string | null;
  markTradeDate: string | null;
  entryPrice: number;
  exitPrice: number | null;
  markPrice: number | null;
  pnl: number | null;
  returnPct: number | null;
  holdingDays: number | null;
  entryReason: string | null;
  exitReason: string | null;
};

type PositionLifecyclePnlFilter = "all" | "profit" | "loss" | "flat";

type PositionLifecycleSortKey =
  | "symbol"
  | "entryTime"
  | "endTime"
  | "qty"
  | "entryPrice"
  | "endPrice"
  | "pnl"
  | "returnPct"
  | "holdingDays";

type PositionLifecycleSortDirection = "asc" | "desc";

type LifecycleChartMarker = {
  key: string;
  label: string;
  date: string;
  price: number | null;
  tone:
    | "buy"
    | "buy_signal"
    | "sell"
    | "sell_signal"
    | "mark"
    | "neckline"
    | "breakout"
    | "left_bottom"
    | "right_bottom";
  description: string;
};

type LifecycleZoneOverlay = ChartZoneOverlay;

type IslandReversalGapSetup = {
  leftGapTradeDate: string;
  breakoutTradeDate: string;
  islandHigh: number;
  breakoutGapLow: number;
  leftGapPct: number | null;
  breakoutGapPct: number | null;
};

type LifecycleGapOverlay = {
  key: string;
  label: string;
  referenceDate: string;
  anchorDate: string;
  lowPrice: number;
  highPrice: number;
  tone: "left_gap" | "right_gap";
  description: string;
};


type CurveVisibility = Record<string, boolean> & { strategy: boolean };

const LIFECYCLE_PRE_ENTRY_LOOKBACK_TRADING_DAYS = 30;
const LIFECYCLE_POST_EXIT_LOOKAHEAD_DAYS = 0;
const LIFECYCLE_PRE_ENTRY_FETCH_BUFFER_DAYS = 90;
const LIFECYCLE_PRE_ENTRY_LOOKBACK_MIN = 0;
const LIFECYCLE_PRE_ENTRY_LOOKBACK_MAX = 240;
const LIFECYCLE_PRE_ENTRY_LOOKBACK_PRESETS = [10, 30, 60, 120];
const LIFECYCLE_POST_EXIT_LOOKAHEAD_PRESETS = [0, 10, 30, 60];

function toTimeValue(value?: string | null): number | null {
  if (!value) {
    return null;
  }
  const time = new Date(value).getTime();
  return Number.isFinite(time) ? time : null;
}

function formatTradeDate(value?: string | null, locale = "en-US"): string {
  const tradeDate = toTradeDateKey(value);
  if (!tradeDate) {
    return "-";
  }

  const [year, month, day] = tradeDate.split("-").map((part) => Number(part));
  const parsed = new Date(Date.UTC(year, month - 1, day));
  if (Number.isNaN(parsed.getTime())) {
    return tradeDate;
  }

  return new Intl.DateTimeFormat(locale, {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    timeZone: "UTC",
  }).format(parsed);
}

function formatLifecycleEventMoment(
  ts: string | null | undefined,
  tradeDate: string | null | undefined,
  locale = "en-US"
): string {
  if (tradeDate) {
    return formatTradeDate(tradeDate, locale);
  }
  return formatDateTime(ts, locale);
}

function normalizePositionPayload(value: unknown): { qty: number; close: number; marketValue: number } | null {
  if (!value || typeof value !== "object") {
    return null;
  }
  const payload = value as Record<string, unknown>;
  const qty = typeof payload.qty === "number" ? payload.qty : null;
  const close = typeof payload.close === "number" ? payload.close : null;
  const marketValue = typeof payload.market_value === "number" ? payload.market_value : null;
  if (qty == null || close == null || marketValue == null) {
    return null;
  }
  return { qty, close, marketValue };
}


function holdingDaysBetween(startTradeDate: string | null, endTradeDate: string | null): number | null {
  if (!startTradeDate || !endTradeDate) {
    return null;
  }

  const start = Date.parse(`${startTradeDate}T00:00:00Z`);
  const end = Date.parse(`${endTradeDate}T00:00:00Z`);
  if (!Number.isFinite(start) || !Number.isFinite(end)) {
    return null;
  }
  return Math.max(0, Math.round((end - start) / 86_400_000));
}

function shiftDateKey(dateKey: string | null, deltaDays: number): string | null {
  if (!dateKey) {
    return null;
  }

  const base = new Date(`${dateKey}T00:00:00Z`);
  if (!Number.isFinite(base.getTime())) {
    return null;
  }

  base.setUTCDate(base.getUTCDate() + deltaDays);
  return base.toISOString().slice(0, 10);
}

function trimLifecycleBars(
  bars: CandleBarOut[],
  entryTradeDate: string | null,
  endTradeDate: string | null,
  lookbackTradingDays: number,
  lookaheadTradingDays = 0
) {
  if (!entryTradeDate || !endTradeDate || bars.length === 0) {
    return bars;
  }

  const entryIndex = bars.findIndex((bar) => bar.trade_date >= entryTradeDate);
  let exitIndex = -1;
  for (let index = bars.length - 1; index >= 0; index -= 1) {
    if (bars[index].trade_date <= endTradeDate) {
      exitIndex = index;
      break;
    }
  }

  if (entryIndex < 0 || exitIndex < 0 || exitIndex < entryIndex) {
    return bars;
  }

  const startIndex = Math.max(0, entryIndex - lookbackTradingDays);
  const finalEndIndex = Math.min(
    bars.length - 1,
    exitIndex + Math.max(0, lookaheadTradingDays)
  );
  return bars.slice(startIndex, finalEndIndex + 1);
}

function normalizeLifecycleLookbackDays(value: number) {
  if (!Number.isFinite(value)) {
    return LIFECYCLE_PRE_ENTRY_LOOKBACK_TRADING_DAYS;
  }
  return Math.round(
    Math.min(
      LIFECYCLE_PRE_ENTRY_LOOKBACK_MAX,
      Math.max(LIFECYCLE_PRE_ENTRY_LOOKBACK_MIN, value)
    )
  );
}

function estimateLifecycleFetchBufferDays(lookbackTradingDays: number) {
  const estimatedCalendarDays = Math.ceil(lookbackTradingDays * 1.8) + 20;
  return Math.max(LIFECYCLE_PRE_ENTRY_FETCH_BUFFER_DAYS, estimatedCalendarDays);
}

function buildPositionLifecycleRows(run: BacktestDetailOut): PositionLifecycleRow[] {
  const latestSnapshotTs = run.latest_snapshot?.ts || run.finished_at || run.window_end || null;
  const latestSnapshotTradeDate = toTradeDateKey(latestSnapshotTs);
  const latestPositions = run.latest_snapshot?.positions || {};
  const cycleCountBySymbol = new Map<string, number>();
  const rows = matchBacktestPositionLifecycles(run.transactions).map(({ entry, exit, qty, entryFee, exitFee }): PositionLifecycleRow => {
    const symbol = entry.symbol.toUpperCase();
    const sequence = (cycleCountBySymbol.get(symbol) || 0) + 1;
    cycleCountBySymbol.set(symbol, sequence);
    const entrySignalTs = getMetaText(entry.meta, "signal_ts");
    const exitSignalTs = exit ? getMetaText(exit.meta, "signal_ts") : null;
    const entryTradeDate = getMetaText(entry.meta, "execution_trade_date") || toTradeDateKey(entry.ts);
    const exitTradeDate = exit ? getMetaText(exit.meta, "execution_trade_date") || toTradeDateKey(exit.ts) : null;
    const markPrice = exit ? null : normalizePositionPayload(latestPositions[symbol])?.close ?? null;
    const entryCost = qty * entry.price + entryFee;
    const endValue = exit ? qty * exit.price - exitFee : markPrice != null ? qty * markPrice : null;
    const pnl = endValue != null ? endValue - entryCost : null;
    return {
      key: `${symbol}-${sequence}-${entry.id}-${exit?.id || "open"}`,
      symbol,
      sequence,
      status: exit ? "closed" : "open",
      qty,
      entryTs: entry.ts || null,
      entrySignalTs,
      entrySignalFeatures: getObjectValue(entry.meta?.entry_signal_features),
      exitTs: exit?.ts || null,
      exitSignalTs,
      markTs: exit ? null : latestSnapshotTs,
      entryTradeDate,
      entrySignalTradeDate: toTradeDateKey(entrySignalTs),
      exitTradeDate,
      exitSignalTradeDate: toTradeDateKey(exitSignalTs),
      markTradeDate: exit ? null : latestSnapshotTradeDate,
      entryPrice: entry.price,
      exitPrice: exit?.price ?? null,
      markPrice,
      pnl,
      returnPct: pnl != null && entryCost > 0 ? pnl / entryCost : null,
      holdingDays: holdingDaysBetween(entryTradeDate, exit ? exitTradeDate : latestSnapshotTradeDate),
      entryReason: getMetaText(entry.meta, "reason"),
      exitReason: exit ? getMetaText(exit.meta, "reason") : null,
    };
  });
  return rows.sort((left, right) => {
    const rightTime = toTimeValue(right.exitTs || right.markTs || right.entryTs) || 0;
    const leftTime = toTimeValue(left.exitTs || left.markTs || left.entryTs) || 0;
    if (rightTime !== leftTime) {
      return rightTime - leftTime;
    }
    return left.symbol.localeCompare(right.symbol);
  });
}

function getLifecycleDisplayEndTs(row: PositionLifecycleRow): string | null {
  return row.exitTs || row.markTs || null;
}

function getLifecycleDisplayEndPrice(row: PositionLifecycleRow): number | null {
  return row.exitPrice ?? row.markPrice;
}

function getLifecycleSortFallbackTime(row: PositionLifecycleRow): number | null {
  return toTimeValue(getLifecycleDisplayEndTs(row) || row.entryTs);
}

function defaultLifecycleSortDirection(
  key: PositionLifecycleSortKey
): PositionLifecycleSortDirection {
  return key === "symbol" ? "asc" : "desc";
}

function compareNullableNumbers(
  left: number | null | undefined,
  right: number | null | undefined,
  direction: PositionLifecycleSortDirection
): number {
  const leftValue = typeof left === "number" && Number.isFinite(left) ? left : null;
  const rightValue = typeof right === "number" && Number.isFinite(right) ? right : null;

  if (leftValue == null && rightValue == null) {
    return 0;
  }
  if (leftValue == null) {
    return 1;
  }
  if (rightValue == null) {
    return -1;
  }
  return direction === "asc" ? leftValue - rightValue : rightValue - leftValue;
}

function compareStrings(
  left: string,
  right: string,
  direction: PositionLifecycleSortDirection
): number {
  return direction === "asc" ? left.localeCompare(right) : right.localeCompare(left);
}

function comparePositionLifecycleRows(
  left: PositionLifecycleRow,
  right: PositionLifecycleRow,
  sortKey: PositionLifecycleSortKey,
  sortDirection: PositionLifecycleSortDirection
): number {
  let result = 0;

  switch (sortKey) {
    case "symbol":
      result = compareStrings(left.symbol, right.symbol, sortDirection);
      break;
    case "entryTime":
      result = compareNullableNumbers(toTimeValue(left.entryTs), toTimeValue(right.entryTs), sortDirection);
      break;
    case "endTime":
      result = compareNullableNumbers(getLifecycleSortFallbackTime(left), getLifecycleSortFallbackTime(right), sortDirection);
      break;
    case "qty":
      result = compareNullableNumbers(left.qty, right.qty, sortDirection);
      break;
    case "entryPrice":
      result = compareNullableNumbers(left.entryPrice, right.entryPrice, sortDirection);
      break;
    case "endPrice":
      result = compareNullableNumbers(getLifecycleDisplayEndPrice(left), getLifecycleDisplayEndPrice(right), sortDirection);
      break;
    case "pnl":
      result = compareNullableNumbers(left.pnl, right.pnl, sortDirection);
      break;
    case "returnPct":
      result = compareNullableNumbers(left.returnPct, right.returnPct, sortDirection);
      break;
    case "holdingDays":
      result = compareNullableNumbers(left.holdingDays, right.holdingDays, sortDirection);
      break;
  }

  if (result !== 0) {
    return result;
  }

  const fallbackByRecentEnd = compareNullableNumbers(
    getLifecycleSortFallbackTime(left),
    getLifecycleSortFallbackTime(right),
    "desc"
  );
  if (fallbackByRecentEnd !== 0) {
    return fallbackByRecentEnd;
  }

  const fallbackBySymbol = left.symbol.localeCompare(right.symbol);
  if (fallbackBySymbol !== 0) {
    return fallbackBySymbol;
  }

  return left.sequence - right.sequence;
}

function buildSymbolPnlRows(run: BacktestDetailOut): SymbolPnlRow[] {
  const positions = run.latest_snapshot?.positions || {};
  const bySymbol = new Map<
    string,
    { qty: number; avgCost: number; realizedPnl: number; tradeCount: number }
  >();

  const orderedTransactions = sortTransactionsChronologically(run.transactions);

  orderedTransactions.forEach((txn) => {
    const symbol = txn.symbol.toUpperCase();
    const state = bySymbol.get(symbol) || { qty: 0, avgCost: 0, realizedPnl: 0, tradeCount: 0 };
    const fee = typeof txn.fee === "number" ? txn.fee : 0;
    state.tradeCount += 1;

    if (txn.side === "BUY") {
      const currentCost = state.qty * state.avgCost;
      const boughtCost = txn.qty * txn.price + fee;
      const newQty = state.qty + txn.qty;
      state.avgCost = newQty > 0 ? (currentCost + boughtCost) / newQty : 0;
      state.qty = newQty;
      bySymbol.set(symbol, state);
      return;
    }

    if (txn.side === "SELL") {
      const sellQty = Math.min(state.qty, txn.qty);
      const proceeds = sellQty * txn.price - fee;
      const costBasis = sellQty * state.avgCost;
      state.realizedPnl += proceeds - costBasis;
      state.qty = remainingBacktestQuantity(state.qty, sellQty);
      if (state.qty === 0) {
        state.qty = 0;
        state.avgCost = 0;
      }
      bySymbol.set(symbol, state);
    }
  });

  const rows: SymbolPnlRow[] = [];
  bySymbol.forEach((state, symbol) => {
    const positionPayload = normalizePositionPayload(positions[symbol]);
    const netQty = positionPayload?.qty ?? state.qty;
    const marketValue = positionPayload?.marketValue ?? 0;
    const lastPrice = positionPayload?.close ?? null;
    const unrealizedPnl = netQty > 0 ? marketValue - netQty * state.avgCost : 0;
    rows.push({
      symbol,
      realizedPnl: state.realizedPnl,
      unrealizedPnl,
      totalPnl: state.realizedPnl + unrealizedPnl,
      netQty,
      marketValue,
      lastPrice,
      tradeCount: state.tradeCount,
    });
  });

  return rows.sort((left, right) => {
    const leftPositive = left.totalPnl >= 0;
    const rightPositive = right.totalPnl >= 0;

    if (leftPositive !== rightPositive) {
      return leftPositive ? -1 : 1;
    }

    if (leftPositive && rightPositive) {
      return right.totalPnl - left.totalPnl;
    }

    return left.totalPnl - right.totalPnl;
  });
}

function buildEventMarkers(
  normalizedPoints: Array<{ ts: string; equity: number }>,
  width: number,
  height: number,
  paddingLeft: number,
  paddingTop: number,
  paddingBottom: number,
  minValue: number,
  maxValue: number,
  signals: BacktestSignalOut[],
  transactions: BacktestTransactionOut[],
  locale: string
): ChartMarker[] {
  if (normalizedPoints.length === 0) {
    return [];
  }

  const xStep = normalizedPoints.length > 1 ? (width - paddingLeft * 2) / (normalizedPoints.length - 1) : 0;
  const pointTimes = normalizedPoints.map((point) => toTimeValue(point.ts));
  const pointDateKeys = normalizedPoints.map((point) => toTradeDateKey(point.ts));
  const firstPointTime = pointTimes[0] ?? null;
  const lastPointTime = pointTimes[pointTimes.length - 1] ?? null;
  const indexByDateKey = new Map<string, number>();
  const occupancy = new Map<string, number>();

  pointDateKeys.forEach((dateKey, index) => {
    if (dateKey && !indexByDateKey.has(dateKey)) {
      indexByDateKey.set(dateKey, index);
    }
  });

  const indexForTime = (rawTs?: string | null) => {
    const dateKey = toTradeDateKey(rawTs);
    if (dateKey) {
      const exactIndex = indexByDateKey.get(dateKey);
      if (typeof exactIndex === "number") {
        return exactIndex;
      }
    }

    const target = toTimeValue(rawTs);
    if (target == null) {
      return null;
    }
    if (firstPointTime != null && target < firstPointTime) {
      return null;
    }
    if (lastPointTime != null && target > lastPointTime) {
      return null;
    }
    let bestIndex = -1;
    let bestDistance = Number.POSITIVE_INFINITY;
    for (let index = 0; index < pointTimes.length; index += 1) {
      const candidate = pointTimes[index];
      if (candidate == null) {
        continue;
      }
      const distance = Math.abs(candidate - target);
      if (distance < bestDistance) {
        bestDistance = distance;
        bestIndex = index;
      }
    }
    return bestIndex >= 0 ? bestIndex : null;
  };

  const pointPosition = (index: number) => {
    const x = paddingLeft + index * xStep;
    const y = projectValueToChartY(
      normalizedPoints[index].equity,
      height,
      paddingTop,
      paddingBottom,
      minValue,
      maxValue
    );
    return { x, y };
  };

  const markerY = (baseY: number, direction: "above" | "below", offset: number) => {
    const rawY = direction === "above" ? baseY - offset : baseY + offset;
    const minY = paddingTop + 8;
    const maxY = height - paddingBottom - 8;
    return Math.max(minY, Math.min(maxY, rawY));
  };

  const markers: ChartMarker[] = [];

  const groupedSignals = new Map<
    string,
    { ts: string; signal: "BUY" | "SELL"; items: BacktestSignalOut[] }
  >();
  signals.forEach((signal) => {
    if (signal.signal !== "BUY" && signal.signal !== "SELL") {
      return;
    }
    const dateKey = toTradeDateKey(signal.ts);
    if (!dateKey || !signal.ts) {
      return;
    }
    const groupKey = `${dateKey}-${signal.signal}`;
    const existing = groupedSignals.get(groupKey);
    if (existing) {
      existing.items.push(signal);
      return;
    }
    groupedSignals.set(groupKey, {
      ts: signal.ts,
      signal: signal.signal,
      items: [signal],
    });
  });

  Array.from(groupedSignals.values())
    .sort((left, right) => (toTimeValue(left.ts) || 0) - (toTimeValue(right.ts) || 0))
    .forEach((group) => {
      const index = indexForTime(group.ts);
      if (index == null) {
        return;
      }
      const isBuy = group.signal === "BUY";
      const stackKey = `signal-${isBuy ? "buy" : "sell"}-${index}`;
      const stack = occupancy.get(stackKey) || 0;
      occupancy.set(stackKey, stack + 1);
      const position = pointPosition(index);
      markers.push({
        key: `signal-${group.signal}-${group.ts}`,
        x: position.x,
        y: markerY(position.y, isBuy ? "above" : "below", 8 + stack * 8),
        category: isBuy ? "buy_signal" : "sell_signal",
        shape: "circle",
        stroke: isBuy ? "var(--chart-buy-signal)" : "var(--chart-sell-signal)",
        fill: "var(--raised)",
        title:
          locale === "zh-CN"
            ? `${group.signal} 信号 ${group.items.length} 个`
            : `${group.signal} Signals (${group.items.length})`,
        details: group.items.map((signal) =>
          signal.reason ? `${signal.symbol}: ${signal.reason}` : signal.symbol
        ),
      });
    });

  const groupedTransactions = new Map<
    string,
    { ts: string; side: "BUY" | "SELL"; stageIndex: number | null; items: BacktestTransactionOut[] }
  >();
  transactions.forEach((txn) => {
    if (txn.side !== "BUY" && txn.side !== "SELL") {
      return;
    }
    const dateKey = toTradeDateKey(txn.ts);
    if (!dateKey || !txn.ts) {
      return;
    }
    const stageIndex = txn.side === "BUY" ? getMetaNumber(txn.meta, "stage_index") : null;
    const groupKey = `${dateKey}-${txn.side}-${stageIndex || 0}`;
    const existing = groupedTransactions.get(groupKey);
    if (existing) {
      existing.items.push(txn);
      return;
    }
    groupedTransactions.set(groupKey, {
      ts: txn.ts,
      side: txn.side,
      stageIndex,
      items: [txn],
    });
  });

  Array.from(groupedTransactions.values())
    .sort((left, right) => (toTimeValue(left.ts) || 0) - (toTimeValue(right.ts) || 0))
    .forEach((group) => {
      const index = indexForTime(group.ts);
      if (index == null) {
        return;
      }
      const isBuy = group.side === "BUY";
      const stagedBuy = isBuy && group.stageIndex != null;
      const stageColor = "var(--chart-buy)";
      const stackKey = `transaction-${isBuy ? "buy" : "sell"}-${index}`;
      const stack = occupancy.get(stackKey) || 0;
      occupancy.set(stackKey, stack + 1);
      const position = pointPosition(index);
      markers.push({
        key: `transaction-${group.side}-${group.stageIndex || 0}-${group.ts}`,
        x: position.x,
        y: markerY(position.y, isBuy ? "below" : "above", 12 + stack * 7),
        category: isBuy ? "buy_fill" : "sell_fill",
        shape: stagedBuy && group.stageIndex === 1 ? "circle" : isBuy ? "triangle-up" : "triangle-down",
        stroke: isBuy ? stageColor : "var(--chart-sell)",
        fill: isBuy ? stageColor : "var(--chart-sell)",
        title:
          stagedBuy
            ? locale === "zh-CN"
              ? `${group.stageIndex === 1 ? "试仓" : group.stageIndex === 2 ? "加仓" : "确认仓"}成交 ${group.items.length} 个`
              : `${group.stageIndex === 1 ? "Probe" : group.stageIndex === 2 ? "Add" : "Confirmed"} fills (${group.items.length})`
            : locale === "zh-CN" ? `${group.side} 成交 ${group.items.length} 个` : `${group.side} Fills (${group.items.length})`,
        details: group.items.map(
          (txn) =>
            `${txn.symbol} ${formatBacktestQuantity(txn.qty, locale)} @ ${txn.price.toLocaleString(locale, {
              maximumFractionDigits: 2,
            })}${getMetaText(txn.meta, "stage_key") ? ` · ${getMetaText(txn.meta, "stage_key")}` : ""}`
        ),
      });
    });

  return markers;
}

function SymbolPnlCard({ rows }: { rows: SymbolPnlRow[] }) {
  const { locale } = useI18n();
  const isZh = locale === "zh-CN";
  const [showAllSymbols, setShowAllSymbols] = useState(false);
  const visibleRows = showAllSymbols ? rows : rows.slice(0, 20);

  return (
    <div>
      <div
        className={surface.surface10}
      >
        <div>
          <h3 className={surface.surface2}>
            {isZh ? "个股盈亏" : "Per-Symbol PnL"}
          </h3>
          <p className={surface.sectionSubtitleStatic}>
            {isZh
              ? "按单只股票汇总本次策略运行期间的已实现和未实现盈亏，未平仓按最后一天价格估值"
              : "Summarize realized and unrealized PnL by symbol across this run, valuing open positions with the last available price."}
          </p>
        </div>
        {rows.length > 20 ? (
          <Button variant="secondary"
            type="button"
            onClick={() => setShowAllSymbols((current) => !current)}
            className={surface.tableToggleButtonStatic}
          >
            {showAllSymbols
              ? isZh
                ? "收起到前 20 支"
                : "Show Top 20"
              : isZh
                ? "展开全部"
                : "Show All"}
          </Button>
        ) : null}
      </div>

      {rows.length === 0 ? (
        <div className={surface.emptyStateStatic}>
          {isZh
            ? "这次回测还没有可统计的个股盈亏"
            : "This backtest does not have symbol-level PnL to summarize yet"}
        </div>
      ) : (
        <>
          <div className={surface.surface11}>
            {isZh
              ? `当前显示 ${visibleRows.length} / ${rows.length} 支股票，先按盈利从大到小，再按亏损从小到大排序。`
              : `Showing ${visibleRows.length} / ${rows.length} symbols, with winners first from highest gain to lowest, followed by losers from most negative to least negative.`}
          </div>
          <div className={styles.tableScroll}>
            <table
              className={surface.surface12}
            >
              <thead>
                <tr
                  className={surface.surface13}
                >
                  {(isZh
                    ? ["标的", "总盈亏", "已实现", "未实现", "持仓数量", "最新价格", "持仓市值", "交易次数"]
                    : ["Symbol", "Total PnL", "Realized", "Unrealized", "Net Qty", "Last Price", "Market Value", "Trades"]
                  ).map((label) => (
                    <th
                      key={label}
                      className={surface.surface14}
                    >
                      {label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {visibleRows.map((row) => {
                  const totalTone = row.totalPnl >= 0 ? "var(--success)" : "var(--danger)";
                  return (
                    <tr key={row.symbol} className={surface.surface15}>
                      <td className={surface.cellStatic}>{row.symbol}</td>
                      <td className={surface.inline2} style={{ color: totalTone }}>{formatCurrency(row.totalPnl, locale)}</td>
                      <td className={surface.cellStatic}>{formatCurrency(row.realizedPnl, locale)}</td>
                      <td className={surface.cellStatic}>{formatCurrency(row.unrealizedPnl, locale)}</td>
                      <td className={surface.cellStatic}>{row.netQty.toLocaleString(locale, { maximumFractionDigits: 4 })}</td>
                      <td className={surface.cellStatic}>{formatCurrency(row.lastPrice, locale)}</td>
                      <td className={surface.cellStatic}>{formatCurrency(row.marketValue, locale)}</td>
                      <td className={surface.cellStatic}>{row.tradeCount}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}

function EquityCurveCard({
  run,
  points,
  signals,
  transactions,
  initialCash,
}: {
  run: BacktestDetailOut;
  points: BacktestSnapshotPoint[];
  signals: BacktestSignalOut[];
  transactions: BacktestTransactionOut[];
  initialCash?: number | null;
}) {
  const domId=useWorkspaceDomId();
  const { locale } = useI18n();
  const isZh = locale === "zh-CN";
  const [hoveredMarkerKey, setHoveredMarkerKey] = useState<string | null>(null);
  const [chartZoom, setChartZoom] = useState(1);
  const [windowOffset, setWindowOffset] = useState(0);
  const [curveVisibility, setCurveVisibility] = useState<CurveVisibility>({
    strategy: true,
    SPY: true,
    QQQ: true,
  });
  const [markerVisibility, setMarkerVisibility] = useState<MarkerVisibility>({
    buy_signal: false,
    sell_signal: false,
    buy_fill: true,
    sell_fill: true,
  });
  const normalizedPoints = points.filter(
    (point): point is BacktestSnapshotPoint & { ts: string; equity: number } =>
      typeof point.ts === "string" &&
      typeof point.equity === "number" &&
      Number.isFinite(point.equity)
  );
  const values = normalizedPoints.map((point) => point.equity);
  const comparisonCurves = useMemo(() => run.comparison_curves || {}, [run.comparison_curves]);
  const normalizedComparisonCurves = useMemo(() => {
    const buildMap = (pointsInput: BacktestComparisonCurvePoint[] | undefined) =>
      new Map(
        (pointsInput || [])
          .filter(
            (point): point is BacktestComparisonCurvePoint & { ts: string; equity: number } =>
              typeof point.ts === "string" &&
              typeof point.equity === "number" &&
              Number.isFinite(point.equity)
          )
          .map((point) => [point.ts, point.equity])
      );

    return {
      SPY: buildMap(comparisonCurves.SPY),
      QQQ: buildMap(comparisonCurves.QQQ),
    };
  }, [comparisonCurves.QQQ, comparisonCurves.SPY]);
  const spyTotalReturn = useMemo(() => {
    return comparisonCurveReturn(comparisonCurves.SPY);
  }, [comparisonCurves.SPY]);
  const qqqTotalReturn = useMemo(() => {
    return comparisonCurveReturn(comparisonCurves.QQQ);
  }, [comparisonCurves.QQQ]);
  const benchmarkSymbol =
    run.benchmark_symbol ||
    normalizedPoints.find((point) => typeof point.benchmark_symbol === "string")?.benchmark_symbol ||
    null;
  const benchmarkTotalReturn = metricNumber(run.summary_metrics || {}, "benchmark_total_return");
  const excessReturn = metricNumber(run.summary_metrics || {}, "excess_return");

  const startValue = values[0] ?? initialCash ?? null;
  const endValue = values.length > 0 ? values[values.length - 1] : null;
  const peakValue = values.length > 0 ? Math.max(...values) : null;
  const troughValue = values.length > 0 ? Math.min(...values) : null;

  if (values.length < 2) {
    return (
      <section className={surface.sectionCardStatic}>
        <div className={surface.surface16}>
          <h2 className={surface.surface2}>{isZh ? "权益曲线" : "Equity Curve"}</h2>
          <p className={surface.sectionSubtitleStatic}>
            {isZh
              ? "当前还没有足够的快照点来绘制曲线"
              : "There are not enough snapshot points yet to draw the curve"}
          </p>
        </div>
        <div className={surface.emptyStateStatic}>
          {isZh
            ? "至少需要两条 portfolio snapshot 才能看到走势"
            : "You need at least two portfolio snapshots to see the trend"}
        </div>
      </section>
    );
  }

  const width = 1640;
  const height = 380;
  const axisLeftPadding = 96;
  const axisRightPadding = 28;
  const chartTopPadding = 26;
  const chartBottomPadding = 42;
  const latestPoint = normalizedPoints[normalizedPoints.length - 1];
  const visiblePointCount = Math.max(2, Math.floor(normalizedPoints.length / chartZoom));
  const maxWindowOffset = Math.max(0, normalizedPoints.length - visiblePointCount);
  const safeWindowOffset = Math.min(windowOffset, maxWindowOffset);
  const visiblePoints = normalizedPoints.slice(safeWindowOffset, safeWindowOffset + visiblePointCount);
  const visibleValues = visiblePoints.map((point) => point.equity);
  const visibleSpyValues = visiblePoints
    .map((point) => normalizedComparisonCurves.SPY.get(point.ts))
    .filter((value): value is number => typeof value === "number" && Number.isFinite(value));
  const visibleQqqValues = visiblePoints
    .map((point) => normalizedComparisonCurves.QQQ.get(point.ts))
    .filter((value): value is number => typeof value === "number" && Number.isFinite(value));
  const combinedVisibleValues = [...visibleValues, ...visibleSpyValues, ...visibleQqqValues];
  const min = Math.min(...combinedVisibleValues);
  const max = Math.max(...combinedVisibleValues);
  const yRange = max - min || 1;
  const linePath = buildLinePath(
    visibleValues,
    width,
    height,
    axisLeftPadding,
    chartTopPadding,
    chartBottomPadding,
    min,
    max
  );
  const areaPath = buildAreaPath(
    visibleValues,
    width,
    height,
    axisLeftPadding,
    chartTopPadding,
    chartBottomPadding,
    min,
    max
  );
  const spyCurvePoints = visiblePoints.filter((point) =>
    normalizedComparisonCurves.SPY.has(point.ts)
  );
  const qqqCurvePoints = visiblePoints.filter((point) =>
    normalizedComparisonCurves.QQQ.has(point.ts)
  );
  const spyLinePath =
    spyCurvePoints.length > 1
      ? buildLinePath(
          spyCurvePoints.map((point) => normalizedComparisonCurves.SPY.get(point.ts) as number),
          width,
          height,
          axisLeftPadding,
          chartTopPadding,
          chartBottomPadding,
          min,
          max
        )
      : "";
  const qqqLinePath =
    qqqCurvePoints.length > 1
      ? buildLinePath(
          qqqCurvePoints.map((point) => normalizedComparisonCurves.QQQ.get(point.ts) as number),
          width,
          height,
          axisLeftPadding,
          chartTopPadding,
          chartBottomPadding,
          min,
          max
        )
      : "";
  const referenceValue = typeof startValue === "number" ? startValue : null;
  const referenceLineY =
    referenceValue == null
      ? null
      : projectValueToChartY(
          referenceValue,
          height,
          chartTopPadding,
          chartBottomPadding,
          min,
          max
        );
  const visibleWindowStart = visiblePoints[0]?.ts || null;
  const visibleWindowEnd = visiblePoints[visiblePoints.length - 1]?.ts || null;
  const yAxisTicks = buildYAxisTicks(min, max, height, chartTopPadding, chartBottomPadding);
  const markers = buildEventMarkers(
    visiblePoints,
    width,
    height,
    axisLeftPadding,
    chartTopPadding,
    chartBottomPadding,
    min,
    max,
    signals,
    transactions,
    locale
  );
  const visibleMarkers = markers.filter((marker) => markerVisibility[marker.category]);
  const hoveredMarker = hoveredMarkerKey
    ? visibleMarkers.find((marker) => marker.key === hoveredMarkerKey) || null
    : null;
  const buySignalCount = signals.filter((item) => item.signal === "BUY").length;
  const sellSignalCount = signals.filter((item) => item.signal === "SELL").length;
  const buyCount = transactions.filter((item) => item.side === "BUY").length;
  const sellCount = transactions.filter((item) => item.side === "SELL").length;
  const setAllMarkers = (visible: boolean) => {
    setMarkerVisibility({
      buy_signal: visible,
      sell_signal: visible,
      buy_fill: visible,
      sell_fill: visible,
    });
    if (!visible) {
      setHoveredMarkerKey(null);
    }
  };
  const toggleMarkerCategory = (category: keyof MarkerVisibility) => {
    setMarkerVisibility((current) => ({
      ...current,
      [category]: !current[category],
    }));
  };
  const zoomOut = () => {
    setChartZoom((current) => Math.max(1, Number((current - 0.25).toFixed(2))));
    setHoveredMarkerKey(null);
  };
  const zoomIn = () => {
    setChartZoom((current) => Math.min(6, Number((current + 0.25).toFixed(2))));
    setHoveredMarkerKey(null);
  };
  const resetZoom = () => {
    setChartZoom(1);
    setWindowOffset(0);
    setHoveredMarkerKey(null);
  };

  return (
    <section className={surface.sectionCardStatic}>
      <div
        className={surface.surface17}
      >
        <div>
          <h2 className={surface.surface2}>{isZh ? "权益曲线" : "Equity Curve"}</h2>
        </div>
      </div>

      <div
        className={surface.surface18}
      >
        <div className={surface.surface19}>
          {isZh
            ? "放大后会只显示更短的一段时间窗口; 虚线表示起始资金基准线"
            : "Zooming in shows a shorter time window so you can inspect local moves and events more clearly; the dashed line marks the starting capital reference."}
        </div>
        <div className={surface.surface20}>
          <Button variant="secondary" type="button" className={surface.tableToggleButtonStatic} onClick={zoomOut}>
            {isZh ? "缩小" : "Zoom Out"}
          </Button>
          <Button variant="secondary" type="button" className={surface.tableToggleButtonStatic} onClick={resetZoom}>
            {isZh ? "还原" : "Reset"}
          </Button>
          <Button variant="secondary" type="button" className={surface.tableToggleButtonStatic} onClick={zoomIn}>
            {isZh ? "放大" : "Zoom In"}
          </Button>
          <span className={surface.surface19}>
            {isZh ? "缩放" : "Zoom"} {Math.round(chartZoom * 100)}%
          </span>
        </div>
      </div>

      <div
        className={surface.surface21}
        >
        <div
          className={surface.surface22}
        >
          <span>
            {isZh ? "当前窗口" : "Current Window"}: {formatDateTime(visibleWindowStart, locale)} {"->"}{" "}
            {formatDateTime(visibleWindowEnd, locale)}
          </span>
          <span>
            {isZh
              ? `显示 ${visiblePoints.length} / ${normalizedPoints.length} 个快照点`
              : `Showing ${visiblePoints.length} / ${normalizedPoints.length} snapshot points`}
          </span>
        </div>
        <input
          type="range"
          min={0}
          max={maxWindowOffset}
          step={1}
          value={safeWindowOffset}
          disabled={maxWindowOffset === 0}
          onChange={(event) => {
            setWindowOffset(Number(event.target.value));
            setHoveredMarkerKey(null);
          }}
          className={surface.surface23}
        />
      </div>

      <div
        className={surface.surface24}
      >
        <Button variant="secondary"
          type="button"
          className={surface.markerToggleChipBase} style={markerToggleChipStyle(curveVisibility.strategy, "var(--chart-equity)")}
          onClick={() =>
            setCurveVisibility((current) => ({ ...current, strategy: !current.strategy }))
          }
        >
          {isZh ? "策略曲线" : "Strategy Curve"}
        </Button>
        <Button variant="secondary"
          type="button"
          className={surface.markerToggleChipBase} style={markerToggleChipStyle(curveVisibility.SPY, "var(--chart-benchmark-1)")}
          onClick={() => setCurveVisibility((current) => ({ ...current, SPY: !current.SPY }))}
        >
          SPY
        </Button>
        <Button variant="secondary"
          type="button"
          className={surface.markerToggleChipBase} style={markerToggleChipStyle(curveVisibility.QQQ, "var(--chart-benchmark-2)")}
          onClick={() => setCurveVisibility((current) => ({ ...current, QQQ: !current.QQQ }))}
        >
          QQQ
        </Button>
        <Button variant="secondary" type="button" className={surface.markerToggleButtonBase} style={markerToggleButtonStyle(true)} onClick={() => setAllMarkers(true)}>
          {isZh ? "全部开启" : "Enable All"}
        </Button>
        <Button variant="secondary" type="button" className={surface.markerToggleButtonBase} style={markerToggleButtonStyle(false)} onClick={() => setAllMarkers(false)}>
          {isZh ? "全部关闭" : "Disable All"}
        </Button>
        <Button variant="secondary"
          type="button"
          className={surface.markerToggleChipBase} style={markerToggleChipStyle(markerVisibility.buy_signal, "var(--chart-buy-signal)")}
          onClick={() => toggleMarkerCategory("buy_signal")}
        >
          {isZh ? "BUY 信号" : "BUY Signals"}
        </Button>
        <Button variant="secondary"
          type="button"
          className={surface.markerToggleChipBase} style={markerToggleChipStyle(markerVisibility.sell_signal, "var(--chart-sell-signal)")}
          onClick={() => toggleMarkerCategory("sell_signal")}
        >
          {isZh ? "SELL 信号" : "SELL Signals"}
        </Button>
        <Button variant="secondary"
          type="button"
          className={surface.markerToggleChipBase} style={markerToggleChipStyle(markerVisibility.buy_fill, "var(--chart-buy)")}
          onClick={() => toggleMarkerCategory("buy_fill")}
        >
          {isZh ? "BUY 成交" : "BUY Fills"}
        </Button>
        <Button variant="secondary"
          type="button"
          className={surface.markerToggleChipBase} style={markerToggleChipStyle(markerVisibility.sell_fill, "var(--chart-sell)")}
          onClick={() => toggleMarkerCategory("sell_fill")}
        >
          {isZh ? "SELL 成交" : "SELL Fills"}
        </Button>
      </div>

      <div
        className={surface.surface25}
      >
        <svg viewBox={`0 0 ${width} ${height}`} className={surface.surface26}>
          <defs>
            <linearGradient id={domId("equityFill")} x1="0" x2="0" y1="0" y2="1">
              <stop offset="0%" stopColor="var(--chart-equity)" stopOpacity={0.28} />
              <stop offset="100%" stopColor="var(--chart-equity)" stopOpacity={0.02} />
            </linearGradient>
          </defs>
          {yAxisTicks.map((tick) => (
            <g key={`y-axis-${tick.y}`}>
              <line
                x1={axisLeftPadding}
                x2={width - axisRightPadding}
                y1={tick.y}
                y2={tick.y}
                stroke="var(--line)"
                strokeWidth="1"
              />
              <text
                x={axisLeftPadding - 12}
                y={tick.y + 4}
                textAnchor="end"
                fill="var(--muted)"
                fontSize="11"
                fontWeight="600"
                fontFamily="Avenir Next, Segoe UI, Helvetica Neue, sans-serif"
              >
                {formatCurrency(tick.value, locale)}
              </text>
            </g>
          ))}
          {referenceLineY != null ? (
            <g>
              <line
                x1={axisLeftPadding}
                x2={width - axisRightPadding}
                y1={referenceLineY}
                y2={referenceLineY}
                stroke="var(--line)"
                strokeDasharray="7 6"
                strokeOpacity="0.32"
                strokeWidth="1.5"
              />
              <text
                x={width - axisRightPadding}
                y={referenceLineY - 8}
                textAnchor="end"
                fill="var(--raised)"
                fillOpacity="0.62"
                fontSize="12"
                fontWeight="700"
                fontFamily="Avenir Next, Segoe UI, Helvetica Neue, sans-serif"
              >
                {isZh ? "起始资金" : "Starting Capital"} {formatCurrency(referenceValue, locale)}
              </text>
            </g>
          ) : null}
          {curveVisibility.strategy ? <path d={areaPath} fill={`url(#${domId("equityFill")})`} /> : null}
          {curveVisibility.SPY && spyLinePath ? (
            <path
              d={spyLinePath}
              fill="none"
              stroke="var(--chart-benchmark-1)"
              strokeWidth="3"
              strokeLinecap="round"
              strokeLinejoin="round"
              opacity="0.9"
            />
          ) : null}
          {curveVisibility.QQQ && qqqLinePath ? (
            <path
              d={qqqLinePath}
              fill="none"
              stroke="var(--chart-benchmark-2)"
              strokeWidth="3"
              strokeLinecap="round"
              strokeLinejoin="round"
              opacity="0.9"
            />
          ) : null}
          {curveVisibility.strategy ? (
            <path
              d={linePath}
              fill="none"
              stroke="var(--chart-equity)"
              strokeWidth="4"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          ) : null}
          {visibleMarkers.map((marker) => {
            if (marker.shape === "circle") {
              return (
                <g
                  key={marker.key}
                  onMouseEnter={() => setHoveredMarkerKey(marker.key)}
                  onMouseLeave={() => setHoveredMarkerKey((current) => (current === marker.key ? null : current))}
                  onFocus={() => setHoveredMarkerKey(marker.key)}
                  onBlur={() => setHoveredMarkerKey((current) => (current === marker.key ? null : current))}
                  className={surface.surface27}
                >
                  <circle
                    cx={marker.x}
                    cy={marker.y}
                    r="5"
                    fill={marker.fill}
                    stroke={marker.stroke}
                    strokeWidth="2.5"
                  />
                  <title>{[marker.title, ...marker.details].join("\n")}</title>
                </g>
              );
            }

            const pointsText =
              marker.shape === "triangle-up"
                ? `${marker.x},${marker.y - 6} ${marker.x - 6},${marker.y + 6} ${marker.x + 6},${marker.y + 6}`
                : `${marker.x},${marker.y + 6} ${marker.x - 6},${marker.y - 6} ${marker.x + 6},${marker.y - 6}`;
            return (
              <g
                key={marker.key}
                onMouseEnter={() => setHoveredMarkerKey(marker.key)}
                onMouseLeave={() => setHoveredMarkerKey((current) => (current === marker.key ? null : current))}
                onFocus={() => setHoveredMarkerKey(marker.key)}
                onBlur={() => setHoveredMarkerKey((current) => (current === marker.key ? null : current))}
                className={surface.surface27}
              >
                <polygon points={pointsText} fill={marker.fill} stroke={marker.stroke} strokeWidth="1.5" />
                <title>{[marker.title, ...marker.details].join("\n")}</title>
              </g>
            );
          })}
        </svg>
        {hoveredMarker ? (
          <div
            style={{
              position: "absolute",
              top: `${(hoveredMarker.y / height) * 100}%`,
              ...(hoveredMarker.x / width > 0.68
                ? {
                    right: `${100 - (hoveredMarker.x / width) * 100}%`,
                    transform: "translate(-12px, -100%)",
                  }
                : {
                    left: `${(hoveredMarker.x / width) * 100}%`,
                    transform: "translate(12px, -100%)",
                  }),
              maxWidth: 360,
              maxHeight: 240,
              overflowY: "auto",
              padding: 12,
              borderRadius: "var(--radius-panel)",
              border: "1px solid var(--line)",
              background: "var(--panel)",
              color: "var(--ink)",
              boxShadow: "none",
              fontSize: "var(--font-meta)",
              lineHeight: 1.5,
              pointerEvents: "none",
              zIndex: 2,
              fontFamily: "var(--font-ui)",
            }}
          >
            <div className={surface.surface28}>{hoveredMarker.title}</div>
            <div className={surface.surface29}>
              {hoveredMarker.details.map((detail) => (
                <div key={`${hoveredMarker.key}-${detail}`}>{detail}</div>
              ))}
            </div>
          </div>
        ) : null}
      </div>

      <div
        className={surface.surface30}
      >
        {curveVisibility.strategy ? (
          <span className={surface.legendItemStatic}>
            <span className={surface.legendLineBase} style={legendLineStyle("var(--chart-equity)")} />
            {isZh ? "策略曲线" : "Strategy Curve"}
          </span>
        ) : null}
        {curveVisibility.SPY && spyLinePath ? (
          <span className={surface.legendItemStatic}>
            <span className={surface.legendLineBase} style={legendLineStyle("var(--chart-benchmark-1)")} />
            SPY
          </span>
        ) : null}
        {curveVisibility.QQQ && qqqLinePath ? (
          <span className={surface.legendItemStatic}>
            <span className={surface.legendLineBase} style={legendLineStyle("var(--chart-benchmark-2)")} />
            QQQ
          </span>
        ) : null}
        <span className={surface.legendItemStatic}>
          <span className={surface.static1} />
          {isZh ? "BUY 信号" : "BUY Signals"} {buySignalCount}
        </span>
        <span className={surface.legendItemStatic}>
          <span className={surface.static1} />
          {isZh ? "SELL 信号" : "SELL Signals"} {sellSignalCount}
        </span>
        <span className={surface.legendItemStatic}>
          <span className={surface.legendTriangleUpStatic} />
          {isZh ? "BUY 成交" : "BUY Fills"} {buyCount}
        </span>
        <span className={surface.legendItemStatic}>
          <span className={surface.legendTriangleDownStatic} />
          {isZh ? "SELL 成交" : "SELL Fills"} {sellCount}
        </span>
      </div>

      <div
        className={surface.surface31}
      >
        <div className={styles.stat}>
          <div className={surface.labelStatic}>{isZh ? "快照点数" : "Snapshots"}</div>
          <div className={surface.miniMetricValueStatic}>{normalizedPoints.length}</div>
        </div>
        <div className={styles.stat}>
          <div className={surface.labelStatic}>{isZh ? "曲线峰值" : "Peak Equity"}</div>
          <div className={surface.miniMetricValueStatic}>{formatCurrency(peakValue, locale)}</div>
        </div>
        <div className={styles.stat}>
          <div className={surface.labelStatic}>{isZh ? "曲线谷值" : "Lowest Equity"}</div>
          <div className={surface.miniMetricValueStatic}>{formatCurrency(troughValue, locale)}</div>
        </div>
        <div className={styles.stat}>
          <div className={surface.labelStatic}>SPY {isZh ? "收益" : "Return"}</div>
          <div className={surface.miniMetricValueStatic}>{formatPercent(spyTotalReturn, 2)}</div>
        </div>
        <div className={styles.stat}>
          <div className={surface.labelStatic}>QQQ {isZh ? "收益" : "Return"}</div>
          <div className={surface.miniMetricValueStatic}>{formatPercent(qqqTotalReturn, 2)}</div>
        </div>
        {benchmarkSymbol ? (
          <div className={styles.stat}>
            <div className={surface.labelStatic}>
              {isZh ? "基准收益" : "Benchmark Return"} {benchmarkSymbol ? `(${benchmarkSymbol})` : ""}
            </div>
            <div className={surface.miniMetricValueStatic}>{formatPercent(benchmarkTotalReturn, 2)}</div>
          </div>
        ) : null}
        {benchmarkSymbol ? (
          <div className={styles.stat}>
            <div className={surface.labelStatic}>{isZh ? "超额收益" : "Excess Return"}</div>
            <div className={surface.miniMetricValueStatic}>{formatPercent(excessReturn, 2)}</div>
          </div>
        ) : null}
          <div className={styles.stat}>
            <div className={surface.labelStatic}>{isZh ? "最后快照" : "Last Snapshot"}</div>
            <div className={surface.miniMetricValueStatic}>{formatDateTime(latestPoint?.ts || null, locale)}</div>
          </div>
        </div>

    </section>
  );
}

function EquityCurveCardLightweight({
  run,
  points,
  signals,
  transactions,
  initialCash,
}: {
  run: BacktestDetailOut;
  points: BacktestEquityPoint[];
  signals: BacktestSignalOut[];
  transactions: BacktestTransactionOut[];
  initialCash?: number | null;
}) {
  const { locale } = useI18n();
  const isZh = locale === "zh-CN";
  const [curveVisibility, setCurveVisibility] = useState<CurveVisibility>({
    strategy: true,
  });
  const [markerVisibility, setMarkerVisibility] = useState<MarkerVisibility>({
    buy_signal: false,
    sell_signal: false,
    buy_fill: true,
    sell_fill: true,
  });
  const normalizedPoints = useMemo(() => normalizeEquityPoints(points), [points]);
  const values = normalizedPoints.map((point) => point.value);
  const comparisonCurves = useMemo(() => run.comparison_curves || {}, [run.comparison_curves]);
  const comparisonSymbols = useMemo(
    () => Object.keys(comparisonCurves).slice(0, 2),
    [comparisonCurves],
  );
  const comparisons = useMemo(
    () => comparisonSymbols.map((symbol, index) => ({
      key: symbol,
      color: index === 0 ? "var(--chart-benchmark-1)" : "var(--chart-benchmark-2)",
      points: (comparisonCurves[symbol] || [])
        .map((point) => ({ time: toTradeDateKey(point.ts), value: point.equity }))
        .filter((point): point is { time: string; value: number } =>
          Boolean(point.time) && typeof point.value === "number" && Number.isFinite(point.value)),
    })),
    [comparisonCurves, comparisonSymbols],
  );
  const markers = useMemo(
    () => buildEquityEventMarkers(
      normalizedPoints,
      signals.map((signal) => ({
        id: signal.id,
        ts: signal.ts,
        symbol: signal.symbol,
        action: signal.signal,
        reason: [
          signal.reason,
          signal.strength
            ? `${locale === "zh-CN" ? "强度" : "Strength"} ${signal.strength.score.toFixed(2)} · #${signal.strength.rank ?? "-"}`
            : null,
        ].filter(Boolean).join(" · "),
      })),
      transactions.map((transaction) => ({
        id: transaction.id,
        ts: transaction.ts,
        symbol: transaction.symbol,
        action: transaction.side,
        reason: `${formatCurrency(transaction.price, locale)} × ${formatBacktestQuantity(transaction.qty, locale)}`,
        stageIndex: getMetaNumber(transaction.meta, "stage_index"),
        stageKey: getMetaText(transaction.meta, "stage_key"),
      })),
      locale,
    ),
    [locale, normalizedPoints, signals, transactions],
  );
  const setAllMarkers = (visible: boolean) => setMarkerVisibility({
    buy_signal: visible,
    sell_signal: visible,
    buy_fill: visible,
    sell_fill: visible,
  });
  const startValue = values[0] ?? initialCash ?? null;
  const peakValue = values.length ? Math.max(...values) : null;
  const troughValue = values.length ? Math.min(...values) : null;
  const latestPoint = normalizedPoints[normalizedPoints.length - 1];
  const benchmarkSymbol = run.benchmark_symbol || points.find((point) => point.benchmark_symbol)?.benchmark_symbol || null;
  const benchmarkTotalReturn = metricNumber(run.summary_metrics || {}, "benchmark_total_return");
  const excessReturn = metricNumber(run.summary_metrics || {}, "excess_return");
  const comparisonReturn = (symbol: string) => {
    return comparisonCurveReturn(comparisonCurves[symbol]);
  };

  if (normalizedPoints.length < 2) {
    return (
      <div>
        <div className={surface.emptyStateStatic}>
          {isZh ? "至少需要两个有效权益点才能绘图" : "At least two valid equity points are required"}
        </div>
      </div>
    );
  }

  return (
    <div>
      <div className={surface.surface32}>
        <Button variant="secondary" type="button" className={surface.markerToggleChipBase} style={markerToggleChipStyle(curveVisibility.strategy, "var(--chart-equity)")} onClick={() => setCurveVisibility((current) => ({ ...current, strategy: !current.strategy }))}>
          {isZh ? "策略曲线" : "Strategy Curve"}
        </Button>
        {comparisons.map((comparison) => (
          <Button variant="secondary" key={comparison.key} type="button" className={surface.markerToggleChipBase} style={markerToggleChipStyle(curveVisibility[comparison.key] ?? true, comparison.color)} onClick={() => setCurveVisibility((current) => ({ ...current, [comparison.key]: !(current[comparison.key] ?? true) }))}>
            {comparisonCurveLabel(comparison.key, locale)}
          </Button>
        ))}
        <Button variant="secondary" type="button" className={surface.markerToggleButtonBase} style={markerToggleButtonStyle(true)} onClick={() => setAllMarkers(true)}>{isZh ? "全部开启" : "Enable All"}</Button>
        <Button variant="secondary" type="button" className={surface.markerToggleButtonBase} style={markerToggleButtonStyle(false)} onClick={() => setAllMarkers(false)}>{isZh ? "全部关闭" : "Disable All"}</Button>
        {([
          ["buy_signal", isZh ? "BUY 信号" : "BUY Signals", "var(--chart-buy-signal)"],
          ["sell_signal", isZh ? "SELL 信号" : "SELL Signals", "var(--chart-sell-signal)"],
          ["buy_fill", isZh ? "BUY 成交" : "BUY Fills", "var(--chart-buy)"],
          ["sell_fill", isZh ? "SELL 成交" : "SELL Fills", "var(--chart-sell)"],
        ] as const).map(([key, label, color]) => (
          <Button variant="secondary" key={key} type="button" className={surface.markerToggleChipBase} style={markerToggleChipStyle(markerVisibility[key], color)} onClick={() => setMarkerVisibility((current) => ({ ...current, [key]: !current[key] }))}>
            {label}
          </Button>
        ))}
      </div>
      <EquityLightweightChart
        points={normalizedPoints}
        comparisons={comparisons}
        markers={markers}
        strategyVisible={curveVisibility.strategy}
        comparisonVisibility={curveVisibility}
        markerVisibility={markerVisibility}
        initialValue={startValue}
        locale={locale}
      />
      <div className={styles.stats}>
        <div className={styles.stat}><div className={surface.labelStatic}>{isZh ? "快照点数" : "Snapshots"}</div><div className={surface.miniMetricValueStatic}>{normalizedPoints.length}</div></div>
        <div className={styles.stat}><div className={surface.labelStatic}>{isZh ? "曲线峰值" : "Peak Equity"}</div><div className={surface.miniMetricValueStatic}>{formatCurrency(peakValue, locale)}</div></div>
        <div className={styles.stat}><div className={surface.labelStatic}>{isZh ? "曲线谷值" : "Lowest Equity"}</div><div className={surface.miniMetricValueStatic}>{formatCurrency(troughValue, locale)}</div></div>
        {comparisons.map((comparison) => (
          <div key={`${comparison.key}-return`} className={styles.stat}>
            <div className={surface.labelStatic}>{comparisonCurveLabel(comparison.key, locale)} {isZh ? "收益" : "Return"}</div>
            <div className={surface.miniMetricValueStatic}>{formatPercent(comparisonReturn(comparison.key), 2)}</div>
          </div>
        ))}
        {benchmarkSymbol ? <div className={styles.stat}><div className={surface.labelStatic}>{isZh ? "基准收益" : "Benchmark Return"} ({benchmarkSymbol})</div><div className={surface.miniMetricValueStatic}>{formatPercent(benchmarkTotalReturn, 2)}</div></div> : null}
        {benchmarkSymbol ? <div className={styles.stat}><div className={surface.labelStatic}>{isZh ? "超额收益" : "Excess Return"}</div><div className={surface.miniMetricValueStatic}>{formatPercent(excessReturn, 2)}</div></div> : null}
        <div className={styles.stat}><div className={surface.labelStatic}>{isZh ? "最后快照交易日" : "Last Snapshot Trading Date"}</div><div className={surface.miniMetricValueStatic}>{latestPoint?.time || "—"}</div></div>
      </div>
    </div>
  );
}

function markerToggleButtonStyle(isPrimary: boolean) {
  return { background: isPrimary ? "var(--selected)" : "var(--panel)", color: isPrimary ? "var(--ink)" : "var(--ink)" } as const;
}

function markerToggleChipStyle(active: boolean, accent: string) {
  return { "--series-color": accent, borderColor: active ? "var(--accent)" : "var(--control-line)", background: active ? "var(--selected)" : "var(--panel)", color: "var(--ink)" } as const;
}

function lifecyclePnlFilterChipStyle(active: boolean) {
  return { border: `1px solid ${active ? "var(--control-line)" : "var(--control-line)"}`, background: active ? "var(--selected)" : "var(--panel)", color: active ? "var(--ink)" : "var(--ink)" } as const;
}

function lifecycleLookbackChipStyle(active: boolean) {
  return { borderColor: active ? "var(--accent)" : "var(--control-line)", background: active ? "var(--selected)" : "var(--panel)" } as const;
}

function classifyLifecyclePnl(row: PositionLifecycleRow): Exclude<PositionLifecyclePnlFilter, "all"> {
  const pnl = row.pnl ?? 0;
  if (pnl > 0) {
    return "profit";
  }
  if (pnl < 0) {
    return "loss";
  }
  return "flat";
}

function buildLifecycleChartMarkers(
  row: PositionLifecycleRow,
  locale: string,
  isZh: boolean,
  entryClose: number | null,
  exitClose: number | null,
): LifecycleChartMarker[] {
  const markers: LifecycleChartMarker[] = [];

  if (row.entrySignalTradeDate) {
    markers.push({
      key: `buy-signal-${row.key}`,
      label: isZh ? "买信号" : "Buy Signal",
      date: row.entrySignalTradeDate,
      price: entryClose,
      tone: "buy_signal",
      description: `${isZh ? "买入信号" : "Buy Signal"} ${row.symbol} · ${formatLifecycleEventMoment(
        row.entrySignalTs,
        row.entrySignalTradeDate,
        locale
      )}${
        ` · ${isZh ? "信号日收盘" : "Signal-day close"}: ${entryClose == null ? (isZh ? "未知" : "Unknown") : formatCurrency(entryClose, locale)}`
      }`,
    });
  }

  if (row.entryTradeDate) {
    markers.push({
      key: `buy-${row.key}`,
      label: isZh ? "买入" : "Buy",
      date: row.entryTradeDate,
      price: row.entryPrice,
      tone: "buy",
      description: `${isZh ? "买入" : "Buy"} ${row.symbol} · ${formatLifecycleEventMoment(
        row.entryTs,
        row.entryTradeDate,
        locale
      )} · ${formatCurrency(row.entryPrice, locale)}`,
    });
  }

  if (row.exitSignalTradeDate) {
    markers.push({
      key: `sell-signal-${row.key}`,
      label: isZh ? "卖信号" : "Sell Signal",
      date: row.exitSignalTradeDate,
      price: exitClose,
      tone: "sell_signal",
      description: `${isZh ? "卖出信号" : "Sell Signal"} ${row.symbol} · ${formatLifecycleEventMoment(
        row.exitSignalTs,
        row.exitSignalTradeDate,
        locale
      )}${
        ` · ${isZh ? "信号日收盘" : "Signal-day close"}: ${exitClose == null ? (isZh ? "未知" : "Unknown") : formatCurrency(exitClose, locale)}`
      }`,
    });
  }

  if (row.exitTradeDate && row.exitPrice != null) {
    markers.push({
      key: `sell-${row.key}`,
      label: isZh ? "卖出" : "Sell",
      date: row.exitTradeDate,
      price: row.exitPrice,
      tone: "sell",
      description: `${isZh ? "卖出" : "Sell"} ${row.symbol} · ${formatLifecycleEventMoment(
        row.exitTs,
        row.exitTradeDate,
        locale
      )} · ${formatCurrency(row.exitPrice, locale)}`,
    });
  } else if (row.markTradeDate && row.markPrice != null) {
    markers.push({
      key: `mark-${row.key}`,
      label: isZh ? "标记" : "Mark",
      date: row.markTradeDate,
      price: row.markPrice,
      tone: "mark",
      description: `${isZh ? "标记价格" : "Marked Price"} ${row.symbol} · ${formatLifecycleEventMoment(
        row.markTs,
        row.markTradeDate,
        locale
      )} · ${formatCurrency(row.markPrice, locale)}`,
    });
  }

  return markers;
}

function findLifecycleSignal(
  signals: BacktestSignalOut[],
  row: PositionLifecycleRow,
  action: "BUY" | "SELL"
) {
  const signalTs = action === "BUY" ? row.entrySignalTs : row.exitSignalTs;
  const signalTradeDate = toTradeDateKey(signalTs);
  const symbol = row.symbol.toUpperCase();

  const exactMatch = signals.find(
    (signal) =>
      signal.symbol.toUpperCase() === symbol
      && signal.signal === action
      && signal.ts === signalTs
  );
  if (exactMatch) {
    return exactMatch;
  }

  if (!signalTradeDate) {
    return null;
  }

  return (
    signals.find(
      (signal) =>
        signal.symbol.toUpperCase() === symbol
        && signal.signal === action
        && toTradeDateKey(signal.ts) === signalTradeDate
    ) || null
  );
}

function extractIslandReversalGapSetup(signal: BacktestSignalOut | null): IslandReversalGapSetup | null {
  const features = getObjectValue(signal?.features);
  const setup = getObjectValue(features?.setup);
  if (!setup) {
    return null;
  }

  const leftGapTradeDate = getRecordText(setup, "left_gap_trade_date");
  const breakoutTradeDate = getRecordText(setup, "breakout_trade_date");
  const islandHigh = getRecordNumber(setup, "island_high");
  const breakoutGapLow = getRecordNumber(setup, "breakout_gap_low");

  if (!leftGapTradeDate || !breakoutTradeDate || islandHigh == null || breakoutGapLow == null) {
    return null;
  }

  return {
    leftGapTradeDate,
    breakoutTradeDate,
    islandHigh,
    breakoutGapLow,
    leftGapPct: getRecordNumber(setup, "left_gap_pct"),
    breakoutGapPct: getRecordNumber(setup, "breakout_gap_pct"),
  };
}

function buildSupportResistanceMarkers(
  events: SupportResistanceRunEventOut[],
  locale: string,
  isZh: boolean
): LifecycleChartMarker[] {
  return events
    .filter((event) => isDisplayableSupportResistanceEventType(event.event_type))
    .map((event) => {
      const zone = getObjectValue(event.payload?.zone);
      const price = event.upper_price ?? event.lower_price
        ?? (zone ? getRecordNumber(zone, "upper") : null);
      const label = isZh ? "触碰" : "Touch";
      return {
        key: `sr-${event.id}`,
        label,
        date: event.event_date,
        price,
        tone: "neckline",
        description: [label, event.event_date, price == null ? null : formatCurrency(price, locale)]
          .filter(Boolean).join(" · "),
      };
    });
}

function buildLifecycleGapOverlays(
  bars: CandleBarOut[],
  setup: IslandReversalGapSetup | null,
  locale: string,
  isZh: boolean
): LifecycleGapOverlay[] {
  if (!setup || bars.length === 0) {
    return [];
  }

  const overlays: LifecycleGapOverlay[] = [];
  const leftGapIndex = bars.findIndex((bar) => bar.trade_date === setup.leftGapTradeDate);

  if (leftGapIndex > 0) {
    const previousBar = bars[leftGapIndex - 1];
    const leftGapBar = bars[leftGapIndex];
    const lowPrice = leftGapBar.high;
    const highPrice = previousBar.low;

    if (highPrice > lowPrice) {
      overlays.push({
        key: `left-gap-${setup.leftGapTradeDate}`,
        label: isZh ? "左缺口" : "Left Gap",
        referenceDate: previousBar.trade_date,
        anchorDate: leftGapBar.trade_date,
        lowPrice,
        highPrice,
        tone: "left_gap",
        description: [
          isZh ? "左侧向下缺口" : "Left Gap Down",
          `${previousBar.trade_date} -> ${leftGapBar.trade_date}`,
          `${formatCurrency(lowPrice, locale)} - ${formatCurrency(highPrice, locale)}`,
          setup.leftGapPct != null ? formatPercent(setup.leftGapPct, 2) : null,
        ]
          .filter(Boolean)
          .join(" · "),
      });
    }
  }

  const breakoutIndex = bars.findIndex((bar) => bar.trade_date === setup.breakoutTradeDate);
  if (breakoutIndex > 0) {
    const previousBar = bars[breakoutIndex - 1];
    const breakoutBar = bars[breakoutIndex];
    const lowPrice = previousBar.high;
    const highPrice = breakoutBar.low;

    if (highPrice > lowPrice) {
      overlays.push({
        key: `right-gap-${setup.breakoutTradeDate}`,
        label: isZh ? "右缺口" : "Right Gap",
        referenceDate: previousBar.trade_date,
        anchorDate: breakoutBar.trade_date,
        lowPrice,
        highPrice,
        tone: "right_gap",
        description: [
          isZh ? "右侧向上缺口" : "Right Gap Up",
          `${previousBar.trade_date} -> ${breakoutBar.trade_date}`,
          `${formatCurrency(lowPrice, locale)} - ${formatCurrency(highPrice, locale)}`,
          setup.breakoutGapPct != null ? formatPercent(setup.breakoutGapPct, 2) : null,
        ]
          .filter(Boolean)
          .join(" · "),
      });
    }
  }

  return overlays;
}

function LifecycleDetailPanel({
  runId,
  row,
  signals,
}: {
  runId: string;
  row: PositionLifecycleRow;
  signals: BacktestSignalOut[];
}) {
  const { locale, t } = useI18n();
  const isZh = locale === "zh-CN";
  const resolvedEntryTradeDate = row.entryTradeDate || toTradeDateKey(row.entryTs);
  const persistedEntrySignal: BacktestSignalOut | null = row.entrySignalFeatures
    ? {
        id: `entry-${row.key}`,
        ts: row.entrySignalTs,
        symbol: row.symbol,
        signal: "BUY",
        features: row.entrySignalFeatures,
      }
    : null;
  const initialEntrySignal = persistedEntrySignal || findLifecycleSignal(signals, row, "BUY");
  const initialPatternAnchorDate = earliestPatternAnchorDate(initialEntrySignal);
  const initialLookbackDays = (() => {
    if (!initialPatternAnchorDate || !resolvedEntryTradeDate) {
      return LIFECYCLE_PRE_ENTRY_LOOKBACK_TRADING_DAYS;
    }

    const anchorTime = Date.parse(`${initialPatternAnchorDate}T00:00:00Z`);
    const entryTime = Date.parse(`${resolvedEntryTradeDate}T00:00:00Z`);
    if (!Number.isFinite(anchorTime) || !Number.isFinite(entryTime) || entryTime <= anchorTime) {
      return LIFECYCLE_PRE_ENTRY_LOOKBACK_TRADING_DAYS;
    }

    const calendarDaySpan = Math.ceil((entryTime - anchorTime) / 86_400_000) + 5;
    return normalizeLifecycleLookbackDays(
      Math.max(LIFECYCLE_PRE_ENTRY_LOOKBACK_TRADING_DAYS, calendarDaySpan)
    );
  })();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [candleWindow, setCandleWindow] = useState<{
    series: CandleSeriesOut;
    lookbackTradingDays: number;
    postExitTradingDays: number;
  } | null>(null);
  const series = candleWindow?.series;
  const [supportResistanceDetail, setSupportResistanceDetail] = useState<SupportResistanceBacktestOut | null>(null);
  const [supportResistanceLoading, setSupportResistanceLoading] = useState(false);
  const [supportResistanceError, setSupportResistanceError] = useState<string | null>(null);
  const [showAllZones, setShowAllZones] = useState(false);
  const [patternSignals, setPatternSignals] = useState<BacktestSignalOut[]>(signals);
  const [patternSignalError, setPatternSignalError] = useState<string | null>(null);
  const [lookbackTradingDays, setLookbackTradingDays] = useState(
    initialLookbackDays
  );
  const [lookbackInput, setLookbackInput] = useState(
    String(initialLookbackDays)
  );
  const [postExitTradingDays, setPostExitTradingDays] = useState(
    LIFECYCLE_POST_EXIT_LOOKAHEAD_DAYS
  );
  const [postExitInput, setPostExitInput] = useState(
    String(LIFECYCLE_POST_EXIT_LOOKAHEAD_DAYS)
  );
  const entryTradeDate = row.entryTradeDate || toTradeDateKey(row.entryTs);
  const exitTradeDate = row.exitTradeDate || null;
  const fetchBufferDays = estimateLifecycleFetchBufferDays(lookbackTradingDays);
  const fetchStartDate =
    shiftDateKey(entryTradeDate, -fetchBufferDays) || entryTradeDate;
  const baseEndDate =
    row.exitTradeDate || row.markTradeDate || entryTradeDate || fetchStartDate;
  const fetchForwardBufferDays =
    row.status === "closed" && postExitTradingDays > 0
      ? estimateLifecycleFetchBufferDays(postExitTradingDays)
      : 0;
  const fetchEndDate =
    row.status === "closed" && exitTradeDate && fetchForwardBufferDays > 0
      ? shiftDateKey(exitTradeDate, fetchForwardBufferDays) || baseEndDate
      : baseEndDate;
  const entrySignal = initialEntrySignal;
  const exitSignal = useMemo(() => findLifecycleSignal(signals, row, "SELL"), [row, signals]);
  const patternSelection = useMemo(
    () => selectLifecyclePattern(patternSignals, entrySignal, row.symbol, row.exitSignalTs || row.markTs),
    [entrySignal, patternSignals, row.exitSignalTs, row.markTs, row.symbol]
  );

  useEffect(() => {
    let active = true;
    setPatternSignals(signals.filter((signal) => signal.symbol.toUpperCase() === row.symbol.toUpperCase()));
    setPatternSignalError(null);
    void (async () => {
      const items: BacktestSignalOut[] = [];
      let cursor: string | null = null;
      do {
        const page = await getBacktestSignals(runId, { symbol: row.symbol, limit: 500, cursor });
        if (!active) return;
        items.push(...page.items);
        setPatternSignals([...items]);
        cursor = page.next_cursor ?? null;
        const hasEntry = row.entrySignalFeatures || !row.entrySignalTs
          || lifecycleSignalFeatures(items, row.symbol, "BUY", row.entrySignalTs);
        const hasExit = !row.exitSignalTs
          || lifecycleSignalFeatures(items, row.symbol, "SELL", row.exitSignalTs);
        if (hasEntry && hasExit) break;
      } while (cursor);
    })()
      .catch((err) => {
        if (!active) return;
        setPatternSignalError(err instanceof Error ? err.message : (isZh ? "加载形态阶段失败" : "Failed to load pattern stages"));
      });
    return () => { active = false; };
  }, [isZh, row.symbol, row.entrySignalFeatures, row.entrySignalTs, row.exitSignalTs, runId, signals]);

  function applyLookbackDays(nextValue: number) {
    const normalized = normalizeLifecycleLookbackDays(nextValue);
    setLookbackTradingDays(normalized);
    setLookbackInput(String(normalized));
  }

  function applyPostExitDays(nextValue: number) {
    const normalized = normalizeLifecycleLookbackDays(nextValue);
    setPostExitTradingDays(normalized);
    setPostExitInput(String(normalized));
  }

  useEffect(() => {
    if (!fetchStartDate || !fetchEndDate) {
      setError(isZh ? "缺少生命周期对应的交易日期，暂时无法绘图" : "Lifecycle dates are missing, so the chart cannot be drawn yet.");
      setCandleWindow(null);
      setLoading(false);
      return;
    }
    if (fetchStartDate > fetchEndDate) {
      setError(isZh ? "生命周期日期区间无效" : "The lifecycle date range is invalid.");
      setCandleWindow(null);
      setLoading(false);
      return;
    }

    let active = true;
    if (
      candleWindow?.series.adjusted
      && candleWindow.series.symbol.toUpperCase() === row.symbol.toUpperCase()
      && candleWindow.series.start_date <= fetchStartDate
      && candleWindow.series.end_date >= fetchEndDate
    ) {
      if (candleWindow.lookbackTradingDays !== lookbackTradingDays || candleWindow.postExitTradingDays !== postExitTradingDays) {
        setCandleWindow({ ...candleWindow, lookbackTradingDays, postExitTradingDays });
      }
      setLoading(false);
      setError(null);
      return () => {
        active = false;
      };
    }

    setLoading(true);
    setError(null);

    void getCandleSeries({
      symbol: row.symbol,
      start_date: fetchStartDate,
      end_date: fetchEndDate,
      adjusted: true,
    })
      .then((nextSeries) => {
        if (!active) {
          return;
        }
        setCandleWindow({ series: nextSeries, lookbackTradingDays, postExitTradingDays });
      })
      .catch((err) => {
        if (!active) {
          return;
        }
        setCandleWindow(null);
        setError(err instanceof Error ? err.message : isZh ? "加载生命周期蜡烛图失败" : "Failed to load the lifecycle candlestick chart.");
      })
      .finally(() => {
        if (active) {
          setLoading(false);
        }
      });

    return () => {
      active = false;
    };
  }, [fetchEndDate, fetchStartDate, isZh, row.symbol, candleWindow, lookbackTradingDays, postExitTradingDays]);

  const bars = useMemo(
    () => candleWindow
      ? trimLifecycleBars(
        candleWindow.series.bars,
        entryTradeDate,
        baseEndDate,
        candleWindow.lookbackTradingDays,
        row.status === "closed" ? candleWindow.postExitTradingDays : 0
      )
      : [],
    [baseEndDate, entryTradeDate, row.status, candleWindow]
  );
  const entryFeatures = row.entrySignalFeatures || lifecycleSignalFeatures(patternSignals, row.symbol, "BUY", row.entrySignalTs);
  const exitFeatures = lifecycleSignalFeatures(patternSignals, row.symbol, "SELL", row.exitSignalTs);
  const riskMarkers = useMemo(() => lifecycleRiskMarkers(
    row.entrySignalTradeDate, entryFeatures, row.exitSignalTradeDate, exitFeatures, locale,
  ), [row.entrySignalTradeDate, entryFeatures, row.exitSignalTradeDate, exitFeatures, locale]);
  const openingGap = useMemo(() => largestLifecycleOpeningGap(bars, entryTradeDate, baseEndDate), [bars, entryTradeDate, baseEndDate]);
  const markers = useMemo(
    () => [
      ...buildLifecycleChartMarkers(row, locale, isZh, lifecycleSignalClose(entryFeatures), lifecycleSignalClose(exitFeatures)),
      ...riskMarkers,
      ...(supportResistanceDetail?.materialization ? [] : buildPatternLifecycleMarkers(patternSelection, bars, locale)),
    ],
    [bars, isZh, locale, patternSelection, row, supportResistanceDetail?.materialization, entryFeatures, exitFeatures, riskMarkers]
  );
  const visibleStartDate = bars[0]?.trade_date || fetchStartDate;
  const visibleEndDate = bars[bars.length - 1]?.trade_date || baseEndDate;
  const chartDisplayState = lifecycleChartDisplayState({
    loading,
    error,
    barCount: bars.length,
  });
  useEffect(() => {
    if (!visibleStartDate || !visibleEndDate || bars.length === 0) {
      setSupportResistanceDetail(null);
      setSupportResistanceLoading(false);
      setSupportResistanceError(null);
      return;
    }
    let active = true;
    setSupportResistanceLoading(true);
    setSupportResistanceError(null);
    void getBacktestSupportResistance(runId, {
      symbol: row.symbol,
      start_date: visibleStartDate,
      end_date: visibleEndDate,
    })
      .then((detail) => {
        if (active) setSupportResistanceDetail(detail);
      })
      .catch((err) => {
        if (!active) return;
        setSupportResistanceDetail(null);
        setSupportResistanceError(err instanceof Error ? err.message : (isZh ? "加载支撑压力审计数据失败" : "Failed to load support/resistance audit data"));
      })
      .finally(() => {
        if (active) setSupportResistanceLoading(false);
      });
    return () => { active = false; };
  }, [bars.length, isZh, row.symbol, runId, visibleEndDate, visibleStartDate]);
  const gapSetup = useMemo(
    () => extractIslandReversalGapSetup(patternSelection?.latestSignal || entrySignal || exitSignal),
    [entrySignal, exitSignal, patternSelection]
  );
  const requiredPatternLookback = useMemo(() => {
    const earliestAnchorDate = earliestPatternAnchorDate(patternSelection?.latestSignal || entrySignal);
    if (!earliestAnchorDate || !entryTradeDate || !series?.bars?.length) {
      return null;
    }

    const leftBottomIndex = series.bars.findIndex(
      (bar) => bar.trade_date === earliestAnchorDate
    );
    const entryIndex = series.bars.findIndex(
      (bar) => bar.trade_date >= entryTradeDate
    );
    if (leftBottomIndex < 0 || entryIndex < 0 || entryIndex <= leftBottomIndex) {
      return null;
    }

    return normalizeLifecycleLookbackDays(
      Math.max(LIFECYCLE_PRE_ENTRY_LOOKBACK_TRADING_DAYS, entryIndex - leftBottomIndex + 3)
    );
  }, [entrySignal, entryTradeDate, patternSelection, series?.bars]);
  const gapOverlays = useMemo(
    () => buildLifecycleGapOverlays(bars, gapSetup, locale, isZh),
    [bars, gapSetup, isZh, locale]
  );
  const tradeZoneKeys = useMemo(() => lifecycleTradeZoneKeys(
    row.entrySignalFeatures || lifecycleSignalFeatures(patternSignals, row.symbol, "BUY", row.entrySignalTs),
    lifecycleSignalFeatures(patternSignals, row.symbol, "SELL", row.exitSignalTs),
  ), [patternSignals, row.entrySignalFeatures, row.entrySignalTs, row.exitSignalTs, row.symbol]);
  const zoneOverlays = useMemo<LifecycleZoneOverlay[]>(() => {
    return lifecycleZoneBands(
      supportResistanceDetail?.zone_versions || [],
      bars.map((bar) => bar.trade_date), tradeZoneKeys, showAllZones,
    )
      .filter((version) => {
        const geometry = version.geometry;
        return geometry.end_date >= (visibleStartDate || "")
          && geometry.start_date <= (visibleEndDate || "");
      })
      .map((version) => {
        const geometry = version.geometry!;
        const normalizedSlope = version.atr_width > 0
          ? geometry.slope_per_session / version.atr_width
          : null;
        const direction = geometry.slope_per_session > 0
          ? (isZh ? "上倾" : "Rising")
          : geometry.slope_per_session < 0
            ? (isZh ? "下倾" : "Falling")
            : (isZh ? "水平" : "Flat");
        return {
        key: `sr-zone-${version.id}-${version.retrospective ? "fit" : "active"}`,
        zoneKey: version.zone_key,
        retrospective: version.retrospective,
        details: [
          `${isZh ? "阶段起点" : "Phase start"}: ${String(version.source_metadata.phase_start)}`,
          `${isZh ? "确认日" : "Confirmed"}: ${String(version.source_metadata.valid_from)}`,
          ...lifecyclePhaseEndNotes(supportResistanceDetail?.events || [], new Set([version.zone_key]), locale),
          isZh ? "虚线为事后拟合，当时尚未生效；平仓后允许再次满足条件入场。" : "Dashed history is retrospective, not active at that time; qualifying re-entry after exit is allowed.",
          `Pivot: ${Array.isArray(version.source_metadata.pivot_keys) ? version.source_metadata.pivot_keys.join(", ") : ""}`,
          ...((supportResistanceDetail?.events || [])
            .filter((event) => event.zone_key === version.zone_key && event.event_type === "touch")
            .map((event) => `${isZh ? "真实触碰" : "Recorded touch"}: ${event.event_date}`)),
        ],
        evidenceMarkers: [
          ...buildSupportResistancePivotMarkers(
            (supportResistanceDetail?.zone_versions || []).filter((item) => item.id === version.id), bars, locale),
          ...buildSupportResistanceMarkers(
            (supportResistanceDetail?.events || []).filter((event) => event.zone_key === version.zone_key && event.event_type === "touch"), locale, isZh),
        ],
        startDate: geometry.start_date,
        endDate: geometry.end_date,
        startCenterPrice: geometry.start_center_price,
        startLowerPrice: geometry.start_lower_price,
        startUpperPrice: geometry.start_upper_price,
        endCenterPrice: geometry.end_center_price,
        endLowerPrice: geometry.end_lower_price,
        endUpperPrice: geometry.end_upper_price,
        slopePerSession: geometry.slope_per_session,
        slopeAtrPerSession: normalizedSlope,
        role: version.role,
        description: [
          version.retrospective ? (isZh ? "事后拟合" : "Retrospective fit") : null,
          version.role === "support" ? (isZh ? "支撑区" : "Support Zone") : (isZh ? "压力区" : "Resistance Zone"),
          `${formatCurrency(geometry.end_lower_price, locale)} - ${formatCurrency(geometry.end_upper_price, locale)}`,
          direction,
          normalizedSlope == null ? null : `${normalizedSlope.toFixed(3)} ATR/${isZh ? "日" : "session"}`,
        ].filter(Boolean).join(" · "),
      };
    });
  }, [bars, isZh, locale, supportResistanceDetail?.events, supportResistanceDetail?.zone_versions, visibleEndDate, visibleStartDate, tradeZoneKeys, showAllZones]);
  const zoneLegendItems = useMemo(
    () => latestVisibleZoneOverlaysByRole(zoneOverlays.filter((zone) => !zone.retrospective)),
    [zoneOverlays],
  );

  useEffect(() => {
    if (
      requiredPatternLookback == null
      || lookbackTradingDays !== initialLookbackDays
      || requiredPatternLookback <= lookbackTradingDays
    ) {
      return;
    }

    applyLookbackDays(requiredPatternLookback);
  }, [initialLookbackDays, lookbackTradingDays, requiredPatternLookback]);

  return (
    <div
      className={surface.surface33}
    >
      <div
        className={surface.surface34}
      >
        <div>
          <div className={surface.surface35}>
            {row.symbol} #{row.sequence} · {isZh ? "生命周期图" : "Lifecycle Chart"}
          </div>
        </div>
        <div className={surface.surface37}>
          <Badge tone={row.status === "closed" ? "neutral" : "warning"}>
            {row.status === "closed"
              ? isZh
                ? "已平仓"
                : "Closed"
              : isZh
                ? "持有中"
                : "Open"}
          </Badge>
          <Badge tone="neutral">
            {isZh ? "股数" : "Qty"} {formatBacktestQuantity(row.qty, locale)}
          </Badge>
          <Badge tone="info">
            {isZh ? "收益率" : "Return"} {formatPercent(row.returnPct, 2)}
          </Badge>
          {initialEntrySignal?.strength ? (
            <Badge tone={initialEntrySignal.strength.passes_threshold ? "success" : "warning"}>
              {isZh ? "入场强度" : "Entry Strength"} {initialEntrySignal.strength.score.toFixed(2)} · #{initialEntrySignal.strength.rank ?? "-"}
            </Badge>
          ) : null}
        </div>
      </div>

      <div className={styles.lifecycleControls}>
        <div className={surface.surface38}>
          <div className={surface.surface39}>
            {isZh ? "买入前显示范围" : "Pre-entry Window"}
          </div>
          <div className={surface.surface37}>
            {LIFECYCLE_PRE_ENTRY_LOOKBACK_PRESETS.map((days) => (
              <Button variant="secondary"
                key={days}
                type="button"
                onClick={() => applyLookbackDays(days)}
                className={surface.lifecycleLookbackChipBase} style={lifecycleLookbackChipStyle(lookbackTradingDays === days)}
              >
                {days}
                {isZh ? " 日" : "d"}
              </Button>
            ))}
            <label
              className={surface.surface40}
            >
              <span>{isZh ? "自定义" : "Custom"}</span>
              <input
                type="number"
                min={LIFECYCLE_PRE_ENTRY_LOOKBACK_MIN}
                max={LIFECYCLE_PRE_ENTRY_LOOKBACK_MAX}
                inputMode="numeric"
                value={lookbackInput}
                onChange={(event) => setLookbackInput(event.target.value)}
                onBlur={() =>
                  applyLookbackDays(
                    lookbackInput.trim() === "" ? lookbackTradingDays : Number(lookbackInput)
                  )
                }
                onKeyDown={(event) => {
                  if (event.key !== "Enter") {
                    return;
                  }
                  event.preventDefault();
                  applyLookbackDays(
                    lookbackInput.trim() === "" ? lookbackTradingDays : Number(lookbackInput)
                  );
                }}
                className={surface.lifecycleLookbackInputStatic}
              />
              <span className={surface.surface41}>
                {isZh ? "交易日" : "days"}
              </span>
            </label>
          </div>
        </div>
        <div className={surface.surface38}>
          <div className={surface.surface39}>
            {isZh ? "卖出后显示范围" : "Post-exit Window"}
          </div>
          {row.status === "closed" ? (
            <div className={surface.surface37}>
              {LIFECYCLE_POST_EXIT_LOOKAHEAD_PRESETS.map((days) => (
                <Button variant="secondary"
                  key={days}
                  type="button"
                  onClick={() => applyPostExitDays(days)}
                  className={surface.lifecycleLookbackChipBase} style={lifecycleLookbackChipStyle(postExitTradingDays === days)}
                >
                  {days}
                  {isZh ? " 日" : "d"}
                </Button>
              ))}
              <label
                className={surface.surface40}
              >
                <span>{isZh ? "自定义" : "Custom"}</span>
                <input
                  type="number"
                  min={LIFECYCLE_PRE_ENTRY_LOOKBACK_MIN}
                  max={LIFECYCLE_PRE_ENTRY_LOOKBACK_MAX}
                  inputMode="numeric"
                  value={postExitInput}
                  onChange={(event) => setPostExitInput(event.target.value)}
                  onBlur={() =>
                    applyPostExitDays(
                      postExitInput.trim() === "" ? postExitTradingDays : Number(postExitInput)
                    )
                  }
                  onKeyDown={(event) => {
                    if (event.key !== "Enter") {
                      return;
                    }
                    event.preventDefault();
                    applyPostExitDays(
                      postExitInput.trim() === "" ? postExitTradingDays : Number(postExitInput)
                    );
                  }}
                  className={surface.lifecycleLookbackInputStatic}
                />
                <span className={surface.surface41}>
                  {isZh ? "交易日" : "days"}
                </span>
              </label>
            </div>
          ) : (
            <div className={surface.surface36}>
              {isZh ? "这段生命周期还没有卖出，所以暂时没有卖出后范围。" : "This lifecycle is still open, so there is no post-exit window yet."}
            </div>
          )}
        </div>
      </div>

      <div
        className={styles.stats}
      >
        <div className={styles.stat}>
          <div className={surface.labelStatic}>{isZh ? "买入交易日" : "Buy Trade Date"}</div>
          <div className={surface.miniMetricValueStatic}>
            {formatLifecycleEventMoment(row.entryTs, row.entryTradeDate, locale)}
          </div>
        </div>
        <div className={styles.stat}>
          <div className={surface.labelStatic}>
            {row.status === "closed"
              ? isZh ? "卖出交易日" : "Sell Trade Date"
              : isZh ? "期末估值日（未卖出）" : "Valuation Date (Not Sold)"}
          </div>
          <div className={surface.miniMetricValueStatic}>
            {formatLifecycleEventMoment(row.exitTs || row.markTs, row.exitTradeDate || row.markTradeDate, locale)}
          </div>
        </div>
        <div className={styles.stat}>
          <div className={surface.labelStatic}>{isZh ? "买入价" : "Buy Price"}</div>
          <div className={surface.miniMetricValueStatic}>{formatCurrency(row.entryPrice, locale)}</div>
        </div>
        <div className={styles.stat}>
          <div className={surface.labelStatic}>
            {row.status === "closed"
              ? isZh
                ? "卖出价"
                : "Sell Price"
              : isZh
                ? "标记价"
                : "Mark Price"}
          </div>
          <div className={surface.miniMetricValueStatic}>
            {formatCurrency(row.exitPrice ?? row.markPrice, locale)}
          </div>
        </div>
      </div>

      {supportResistanceDetail?.materialization ? (
        <div className={surface.surface42}>
          <label className={surface.surface43}>
            <input type="checkbox" checked={showAllZones} onChange={(event) => setShowAllZones(event.target.checked)} />
            {t("lifecycleZones.showAll")}
          </label>
          <span role="status" className={surface.surface44}>
            {showAllZones ? t("lifecycleZones.all")
              : tradeZoneKeys.size === 0 ? t("lifecycleZones.noAssociation")
                : zoneOverlays.length === 0 ? t("lifecycleZones.outsideWindow")
                  : t("lifecycleZones.tradeOnly")}
          </span>
          <span className={surface.surface41}>{isZh ? "浅色虚线：事后拟合（尚未生效）；实线：冻结有效段。窗口外 Pivot 仅列日期。" : "Faint dashed: retrospective fit (not yet active); solid: frozen active segment. Off-window Pivots are listed by date only."}</span>
        </div>
      ) : null}
      <div className={surface.surface44}>
        {isZh
          ? "点和箭头尖端对应真实价格，文字可避让；信号按当日收盘，成交按已保存成交价。背景 K 线来自当前本地行情（优先复权，缺失回退原始价），可能随行情修订；信号、成交和 SR 区域来自本次回测已保存证据。"
          : "Dots and arrow tips mark actual prices; labels may move. Signals use signal-day closes; fills use saved execution prices. Background candles use current local market data (adjusted preferred, raw fallback) and may change after revisions; signals, fills and SR zones use this run’s saved evidence."}
      </div>
      {supportResistanceDetail?.materialization ? (
        <div className={surface.surface44}>
          <p>{riskMarkers.length
            ? (isZh ? "止损/目标仅标注已保存信号时点；期间逐日轨迹未知，不连线或向前延伸。止损是收盘判定阈值，触发后下一有效交易日开盘成交，不能保证阈值成交。" : "Stop/target markers show saved signal-time decisions only. The daily path between them is unknown and is not connected or extended. Stops are checked at the close and filled at the next valid session’s open, not guaranteed at the threshold.")
            : (isZh ? "历史止损/目标：未知，未保存足够证据。" : "Historical stop/target: unknown; insufficient saved evidence.")}</p>
          {lifecyclePhaseEndNotes(supportResistanceDetail.events, tradeZoneKeys, locale).map(note => <p key={note}>{note}</p>)}
        </div>
      ) : null}
      {openingGap ? <p className={surface.surface44}>
        {isZh ? "持仓区间最大开盘跳空" : "Largest opening gap during this holding"}: {openingGap.date} · {openingGap.previousClose.toLocaleString(locale, { maximumFractionDigits: 4 })} → {openingGap.open.toLocaleString(locale, { maximumFractionDigits: 4 })} · {formatPercent(openingGap.change, 2)}
        {isZh ? "（前一有效交易日收盘至当日开盘；当前背景行情）" : " (previous valid session close to open; current background data)"}
      </p> : null}
      {chartDisplayState === "loading" ? (
        <div className={surface.lifecycleChartPlaceholderStatic}>{isZh ? "正在加载这段生命周期的蜡烛图..." : "Loading the candlestick chart for this lifecycle..."}</div>
      ) : chartDisplayState === "error" ? (
        <div className={surface.static2}>{error}</div>
      ) : chartDisplayState === "empty" || !candleWindow ? (
        <div className={surface.lifecycleChartPlaceholderStatic}>
          {isZh ? "这个生命周期区间内没有可用的日线数据" : "There are no daily bars available inside this lifecycle window"}
        </div>
      ) : (
        <>
          <div className={surface.surface45}>
            <CandlestickLightweightChart
              framed={false}
              bars={bars}
              viewKey={row.key}
              resetKey={`${candleWindow.lookbackTradingDays}:${candleWindow.postExitTradingDays}`}
              markers={markers as ChartOverlayMarker[]}
              gaps={gapOverlays as ChartGapOverlay[]}
              zones={zoneOverlays}
              locale={locale}
              showVolume
              height={460}
              ariaLabel={isZh ? "生命周期蜡烛图" : "Lifecycle candlestick chart"}
            />
            {loading ? (
              <div role="status" aria-live="polite" className={surface.lifecycleChartReloadingStatic}>
                {isZh ? "正在更新图表..." : "Updating chart..."}
              </div>
            ) : null}
            {supportResistanceLoading ? (
              <div role="status" aria-live="polite" className={surface.lifecycleChartReloadingStatic}>
                {isZh ? "正在加载支撑/压力区..." : "Loading support/resistance zones..."}
              </div>
            ) : null}
          </div>
          <div
            className={surface.surface46}
          >
            {zoneLegendItems.map((zone) => (
              <span key={zone.key} className={surface.legendItemStatic} title={zone.description}>
                <span
                  className={surface.inline3} style={{ background: zone.role === "support" ? "var(--success-bg)" : zone.role === "entry_channel" ? "var(--selected)" : "var(--danger-bg)" }}
                />
                {zone.description}
              </span>
            ))}
            {gapOverlays.map((overlay) => (
              <span key={overlay.key} className={surface.legendItemStatic}>
                <span
                  className={surface.inline4} style={{ background: overlay.tone === "left_gap" ? "var(--danger-bg)" : "var(--selected)" }}
                />
                {overlay.description}
              </span>
            ))}
            {markers.map((marker) => (
              <span key={marker.key} className={surface.legendItemStatic}>
                <span
                  className={surface.inline5} style={{ background: candleMarkerColor(marker.tone) }}
                />
                {marker.description}
              </span>
            ))}
          </div>
          {supportResistanceError ? (
            <div className={surface.surface47}>
              {supportResistanceError}
            </div>
          ) : null}
          {patternSignalError ? (
            <div className={surface.surface47}>
              {patternSignalError}
            </div>
          ) : null}
        </>
      )}
    </div>
  );
}

function PositionLifecycleCard({ run }: { run: BacktestDetailOut }) {
  const { locale } = useI18n();
  const isZh = locale === "zh-CN";
  const [visibleRowCount, setVisibleRowCount] = useState(LIFECYCLE_ROW_BATCH_SIZE);
  const [expandedRowKey, setExpandedRowKey] = useState<string | null>(null);
  const [pnlFilter, setPnlFilter] = useState<PositionLifecyclePnlFilter>("all");
  const [sortKey, setSortKey] = useState<PositionLifecycleSortKey>("endTime");
  const [sortDirection, setSortDirection] = useState<PositionLifecycleSortDirection>("desc");
  const rows = useMemo(() => buildPositionLifecycleRows(run), [run]);

  useEffect(() => {
    setVisibleRowCount(LIFECYCLE_ROW_BATCH_SIZE);
    setExpandedRowKey(null);
  }, [run.id]);

  const closedRows = rows.filter((row) => row.status === "closed");
  const openRows = rows.filter((row) => row.status === "open");
  const winningClosedRows = closedRows.filter((row) => (row.pnl ?? 0) > 0);
  const rowsWithHoldingDays = rows.filter((row) => row.holdingDays != null);
  const totalPnl = rows.reduce((sum, row) => sum + (row.pnl ?? 0), 0);
  const averageHoldingDays =
    rowsWithHoldingDays.length > 0
      ? rowsWithHoldingDays.reduce((sum, row) => sum + (row.holdingDays ?? 0), 0) / rowsWithHoldingDays.length
      : null;
  const winRate =
    closedRows.length > 0 ? winningClosedRows.length / closedRows.length : null;
  const pnlFilterCounts = useMemo(
    () => ({
      profit: rows.filter((row) => classifyLifecyclePnl(row) === "profit").length,
      loss: rows.filter((row) => classifyLifecyclePnl(row) === "loss").length,
      flat: rows.filter((row) => classifyLifecyclePnl(row) === "flat").length,
    }),
    [rows]
  );
  const filteredRows = useMemo(() => {
    if (pnlFilter === "all") {
      return rows;
    }
    return rows.filter((row) => classifyLifecyclePnl(row) === pnlFilter);
  }, [pnlFilter, rows]);
  const sortedRows = useMemo(
    () => [...filteredRows].sort((left, right) => comparePositionLifecycleRows(left, right, sortKey, sortDirection)),
    [filteredRows, sortDirection, sortKey]
  );
  const visibleRows = sortedRows.slice(0, visibleRowCount);
  const canLoadMore = visibleRowCount < sortedRows.length;
  const loadMoreRows = () => setVisibleRowCount(current => nextVisibleItemCount(
    current, sortedRows.length, LIFECYCLE_ROW_BATCH_SIZE,
  ));

  const lifecycleSortLabels: Record<PositionLifecycleSortKey, string> = {
    symbol: isZh ? "标的" : "symbol",
    entryTime: isZh ? "入场时间" : "entry time",
    endTime: isZh ? "卖出 / 估值时间" : "sell / valuation time",
    qty: isZh ? "股数" : "quantity",
    entryPrice: isZh ? "入场价" : "entry price",
    endPrice: isZh ? "卖出 / 估值价" : "sell / valuation price",
    pnl: isZh ? "盈亏" : "PnL",
    returnPct: isZh ? "收益率" : "return",
    holdingDays: isZh ? "持有天数" : "days held",
  };

  const lifecycleColumns: Array<{
    key: string;
    label: string;
    sortKey?: PositionLifecycleSortKey;
  }> = [
    { key: "symbol", label: isZh ? "标的" : "Symbol", sortKey: "symbol" },
    { key: "sequence", label: isZh ? "周期" : "Cycle" },
    { key: "status", label: isZh ? "状态" : "Status" },
    { key: "entryTime", label: isZh ? "入场时间" : "Entry Time", sortKey: "entryTime" },
    { key: "endTime", label: isZh ? "卖出 / 估值时间" : "Sell / Valuation Time", sortKey: "endTime" },
    { key: "qty", label: isZh ? "股数" : "Qty", sortKey: "qty" },
    { key: "entryPrice", label: isZh ? "入场价" : "Entry Px", sortKey: "entryPrice" },
    { key: "endPrice", label: isZh ? "卖出 / 估值价" : "Sell / Valuation Px", sortKey: "endPrice" },
    { key: "pnl", label: isZh ? "盈亏" : "PnL", sortKey: "pnl" },
    { key: "returnPct", label: isZh ? "收益率" : "Return", sortKey: "returnPct" },
    { key: "holdingDays", label: isZh ? "持有天数" : "Days Held", sortKey: "holdingDays" },
    { key: "entryReason", label: isZh ? "入场原因" : "Entry Reason" },
    { key: "exitReason", label: isZh ? "出场原因" : "Exit Reason" },
  ];

  const toggleSort = (nextSortKey: PositionLifecycleSortKey) => {
    if (sortKey === nextSortKey) {
      setSortDirection((current) => (current === "desc" ? "asc" : "desc"));
      return;
    }
    setSortKey(nextSortKey);
    setSortDirection(defaultLifecycleSortDirection(nextSortKey));
  };

  useEffect(() => {
    if (!expandedRowKey) {
      return;
    }
    if (!filteredRows.some((row) => row.key === expandedRowKey)) {
      setExpandedRowKey(null);
    }
  }, [expandedRowKey, filteredRows]);

  const pnlFilterOptions: Array<{
    value: PositionLifecyclePnlFilter;
    label: string;
    count: number;
  }> = [
    {
      value: "all",
      label: isZh ? "全部" : "All",
      count: rows.length,
    },
    {
      value: "profit",
      label: isZh ? "盈利" : "Profit",
      count: pnlFilterCounts.profit,
    },
    {
      value: "loss",
      label: isZh ? "亏损" : "Loss",
      count: pnlFilterCounts.loss,
    },
    {
      value: "flat",
      label: isZh ? "持平" : "Flat",
      count: pnlFilterCounts.flat,
    },
  ];

  return (
    <div>
      {rows.length === 0 ? (
        <div className={surface.emptyStateStatic}>
          {isZh
            ? "这次回测还没有形成可识别的持仓生命周期"
            : "This backtest does not have identifiable position lifecycles yet"}
        </div>
      ) : (
        <>
          <div className={styles.lifecycleSummary}>
            <div className={styles.lifecycleStats}>
              <div className={styles.stat}>
                <div className={surface.labelStatic}>{isZh ? "已闭环" : "Closed"}</div>
                <div className={surface.miniMetricValueStatic}>{closedRows.length}</div>
              </div>
              <div className={styles.stat}>
                <div className={surface.labelStatic}>{isZh ? "仍持有" : "Open"}</div>
                <div className={surface.miniMetricValueStatic}>{openRows.length}</div>
              </div>
              <div className={styles.stat}>
                <div className={surface.labelStatic}>{isZh ? "胜率" : "Win Rate"}</div>
                <div className={surface.miniMetricValueStatic}>{formatPercent(winRate, 2)}</div>
              </div>
              <div className={styles.stat}>
                <div className={surface.labelStatic}>{isZh ? "平均持有天数" : "Avg Hold Days"}</div>
                <div className={surface.miniMetricValueStatic}>
                  {averageHoldingDays == null ? "-" : averageHoldingDays.toLocaleString(locale, { maximumFractionDigits: 1 })}
                </div>
              </div>
              <div className={styles.stat}>
                <div className={surface.labelStatic}>{isZh ? "生命周期盈亏" : "Lifecycle PnL"}</div>
                <div className={surface.miniMetricValueStatic}>{formatCurrency(totalPnl, locale)}</div>
              </div>
            </div>
            <div className={styles.lifecycleToolbar}>
              <div className={styles.lifecycleFilters}>
                {pnlFilterOptions.map((option) => (
                  <Button variant="secondary"
                    key={option.value}
                    type="button"
                    onClick={() => setPnlFilter(option.value)}
                    className={surface.lifecyclePnlFilterChipBase} style={lifecyclePnlFilterChipStyle(pnlFilter === option.value)}
                  >
                    {option.label} {option.count}
                  </Button>
                ))}
              </div>
              <div className={styles.lifecycleActions}>
                <Badge tone="info">
                  {rows.length} {isZh ? "段生命周期" : rows.length === 1 ? "lifecycle" : "lifecycles"}
                </Badge>
                {canLoadMore ? (
                  <Button variant="secondary" type="button" onClick={loadMoreRows} className={surface.tableToggleButtonStatic}>
                    {isZh ? "再显示 12 段" : "Show 12 More"}
                  </Button>
                ) : null}
              </div>
            </div>
            <div className={styles.lifecycleScope}>
              {isZh
                ? `当前显示 ${visibleRows.length} / ${filteredRows.length} 段生命周期${
                    pnlFilter === "all" ? "" : `（总计 ${rows.length} 段）`
                  }；基于完整周期 ${run.transactions.length} / ${run.transaction_count} 笔成交，按${lifecycleSortLabels[sortKey]}${sortDirection === "desc" ? "降序" : "升序"}排列，可点击表头切换。`
                : `Showing ${visibleRows.length} / ${filteredRows.length} lifecycles${
                    pnlFilter === "all" ? "" : ` (${rows.length} total)`
                  }, based on all ${run.transactions.length} / ${run.transaction_count} full-period transactions and sorted by ${lifecycleSortLabels[sortKey]} in ${
                    sortDirection === "desc" ? "descending" : "ascending"
                  } order. Click a sortable header to reorder.`}
            </div>
          </div>

          {filteredRows.length === 0 ? (
            <div className={surface.emptyStateStatic}>
              {isZh ? "当前筛选条件下没有匹配的生命周期" : "No lifecycles match the current filter."}
            </div>
          ) : (
          <div className={`${styles.tableScroll} ${surface.lifecycleTableScroll}`}>
            <table
              className={surface.surface48}
            >
              <thead>
                <tr
                  className={surface.surface13}
                >
                  {lifecycleColumns.map((column) => (
                    <th
                      key={column.key}
                      aria-sort={
                        column.sortKey
                          ? sortKey === column.sortKey
                            ? sortDirection === "asc"
                              ? "ascending"
                              : "descending"
                            : "none"
                          : undefined
                      }
                      className={surface.static3}
                    >
                      {column.sortKey ? (
                        <Button variant="secondary"
                          type="button"
                          onClick={() => toggleSort(column.sortKey!)}
                          className={surface.lifecycleSortButtonBase} style={lifecycleSortButtonStyle(sortKey === column.sortKey)}
                        >
                          <span>{column.label}</span>
                          <span className={surface.lifecycleSortIndicatorBase} style={lifecycleSortIndicatorStyle(sortKey === column.sortKey)}>
                            {sortKey === column.sortKey ? (sortDirection === "desc" ? "↓" : "↑") : "↕"}
                          </span>
                        </Button>
                      ) : (
                        column.label
                      )}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {visibleRows.map((row) => {
                  const displayEndTs = getLifecycleDisplayEndTs(row);
                  const displayEndPrice = getLifecycleDisplayEndPrice(row);
                  const pnlTone = (row.pnl ?? 0) >= 0 ? "var(--success)" : "var(--danger)";
                  const statusLabel =
                    row.status === "closed"
                      ? isZh
                        ? "平仓"
                        : "Closed"
                      : isZh
                        ? "持有"
                        : "Open";
                  const expanded = expandedRowKey === row.key;

                  return (
                    <Fragment key={row.key}>
                      <tr
                        tabIndex={0}
                        aria-expanded={expanded}
                        onClick={() =>
                          setExpandedRowKey((current) => (current === row.key ? null : row.key))
                        }
                        onKeyDown={(event) => {
                          if (event.key !== "Enter" && event.key !== " ") {
                            return;
                          }
                          event.preventDefault();
                          setExpandedRowKey((current) => (current === row.key ? null : row.key));
                        }}
                        className={surface.inline6} style={{ borderBottom: expanded
                            ? "1px solid var(--line)"
                            : "1px solid var(--line)", background: expanded ? "var(--panel)" : "transparent" }}
                      >
                        <td className={surface.cellStatic}>
                          <span className={surface.lifecyclePrimaryCellStatic}>
                            <span className={surface.lifecycleChevronBase} style={lifecycleChevronStyle(expanded)}>{expanded ? "▾" : "▸"}</span>
                            <span>{row.symbol}</span>
                          </span>
                        </td>
                        <td className={surface.cellStatic}>#{row.sequence}</td>
                        <td className={surface.lifecycleStatusCellStatic}>
                          <Badge
                            tone={row.status === "closed" ? "neutral" : "warning"}
                            className={surface.lifecycleStatusBadgeStatic}
                          >
                            {statusLabel}
                          </Badge>
                        </td>
                        <td className={surface.cellStatic}>{formatDateTime(row.entryTs, locale)}</td>
                        <td className={surface.cellStatic}>
                          {displayEndTs ? (
                            <span className={surface.surface49}>
                              <span>{formatLifecycleEventMoment(displayEndTs, row.exitTradeDate || row.markTradeDate, locale)}</span>
                              <span className={surface.surface50}>
                                {row.status === "open"
                                  ? isZh ? "期末估值日（未卖出）" : "Valuation date (not sold)"
                                  : isZh ? "卖出交易日" : "Sell trade date"}
                              </span>
                            </span>
                          ) : row.status === "open" ? (
                            isZh ? "仍在持有" : "Still Open"
                          ) : "-"}
                        </td>
                        <td className={surface.cellStatic}>{formatBacktestQuantity(row.qty, locale)}</td>
                        <td className={surface.cellStatic}>{formatCurrency(row.entryPrice, locale)}</td>
                        <td className={surface.cellStatic}>
                          <span className={surface.surface49}>
                            <span>{formatCurrency(displayEndPrice, locale)}</span>
                            <span className={surface.surface50}>
                              {row.status === "open"
                                ? isZh ? "期末标记价（非成交）" : "Closing mark (not a fill)"
                                : isZh ? "卖出成交价" : "Sell fill price"}
                            </span>
                          </span>
                        </td>
                        <td className={surface.inline7} style={{ color: row.pnl == null ? cellStyle.color : pnlTone }}>
                          {formatCurrency(row.pnl, locale)}
                        </td>
                        <td className={surface.cellStatic}>{formatPercent(row.returnPct, 2)}</td>
                        <td className={surface.cellStatic}>
                          {row.holdingDays == null
                            ? "-"
                            : isZh
                              ? `${row.holdingDays} 天`
                              : `${row.holdingDays} d`}
                        </td>
                        <td className={surface.cellStatic}>{row.entryReason || "-"}</td>
                        <td className={surface.cellStatic}>
                          {row.exitReason ||
                            (row.status === "open"
                              ? isZh
                                ? "按最后快照估值"
                                : "Marked to latest snapshot"
                              : "-")}
                        </td>
                      </tr>
                      {expanded ? (
                        <tr>
                          <td colSpan={13} className={surface.lifecycleExpandedCellStatic}>
                            <LifecycleDetailPanel
                              runId={run.id}
                              row={row}
                              signals={run.signals}
                            />
                          </td>
                        </tr>
                      ) : null}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
          )}
        </>
      )}
    </div>
  );
}

function TransactionsCard({
  runId,
  transactions,
  totalTransactions,
}: {
  runId: string;
  transactions: BacktestTransactionOut[];
  totalTransactions: number;
}) {
  const { locale } = useI18n();
  const isZh = locale === "zh-CN";
  const [visibleTransactionCount, setVisibleTransactionCount] = useState(TRANSACTION_TABLE_BATCH_SIZE);
  const visibleTransactions = useMemo(
    () => transactions.slice(0, visibleTransactionCount),
    [transactions, visibleTransactionCount]
  );

  useEffect(() => {
    setVisibleTransactionCount(TRANSACTION_TABLE_BATCH_SIZE);
  }, [runId]);

  const transactionRows = useMemo<BacktestTransactionDenseRow[]>(() => visibleTransactions.map((txn) => ({
    id: txn.id,
    ts: txn.ts || null,
    side: txn.side,
    symbol: txn.symbol,
    qty: txn.qty,
    price: txn.price,
    fee: txn.fee ?? null,
    netCashFlow: getMetaNumber(txn.meta, "net_cash_flow"),
    signalTs: getMetaText(txn.meta, "signal_ts"),
    stage: getMetaText(txn.meta, "stage_key"),
    setupId: getMetaText(txn.meta, "setup_id"),
    targetPct: getMetaNumber(txn.meta, "stage_target_pct"),
    addedNotional: getMetaNumber(txn.meta, "gross_notional"),
    weightedCost: getMetaNumber(txn.meta, "position_avg_entry_price_after"),
    reason: getMetaText(txn.meta, "reason") || "-",
  })), [visibleTransactions]);

  return (
    <div>
      <div
        className={surface.surface51}
      >
        <div>
          <h2 className={surface.surface2}>{isZh ? "交易明细" : "Transactions"}</h2>
        </div>
        <div className={surface.surface52}>
          <Badge tone="info">
            {totalTransactions} {isZh ? "笔交易" : totalTransactions === 1 ? "trade" : "trades"}
          </Badge>
          {visibleTransactions.length < totalTransactions ? (
            <Button variant="secondary"
              type="button"
              onClick={() => setVisibleTransactionCount((current) => nextVisibleItemCount(
                current,
                totalTransactions,
                TRANSACTION_TABLE_BATCH_SIZE,
              ))}
              className={surface.tableToggleButtonStatic}
            >
              {isZh ? "再显示 10 笔" : "Show 10 More"}
            </Button>
          ) : null}
        </div>
      </div>

      {transactions.length === 0 ? (
        <div className={surface.emptyStateStatic}>
          {isZh
            ? "这次 run 还没有写入任何交易记录"
            : "This run has not written any transaction records yet"}
        </div>
      ) : (
        <>
          {totalTransactions > TRANSACTION_TABLE_BATCH_SIZE ? (
            <div className={surface.surface11}>
              {isZh
                ? `当前显示最新 ${visibleTransactions.length} / ${totalTransactions} 条交易记录。`
                : `Showing the latest ${visibleTransactions.length} / ${totalTransactions} transactions.`}
            </div>
          ) : null}
          <div className={styles.transactionTable}><BacktestTransactionsDenseTable rows={transactionRows} /></div>
        </>
      )}
    </div>
  );
}

export default function BacktestDetailPage() {
  const router = useRouter();
  const { locale } = useI18n();
  const isZh = locale === "zh-CN";
  const runId = Array.isArray(router.query.runId) ? router.query.runId[0] : router.query.runId;

  const [run, setRun] = useState<BacktestDetailOut | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [equityLoading, setEquityLoading] = useState(true);
  const [equityError, setEquityError] = useState<string | null>(null);
  const [comparisonCurvesLoading, setComparisonCurvesLoading] = useState(true);
  const [comparisonCurvesError, setComparisonCurvesError] = useState<string | null>(null);
  const [signalsLoading, setSignalsLoading] = useState(true);
  const [signalsError, setSignalsError] = useState<string | null>(null);
  const [transactionsLoading, setTransactionsLoading] = useState(true);
  const [transactionsError, setTransactionsError] = useState<string | null>(null);
  const [workerStatus, setWorkerStatus] = useState<BacktestWorkerStatus | null>(null);
  const [workerStatusUnavailable, setWorkerStatusUnavailable] = useState(false);
  const [reviewTab, setReviewTab] = useState<BacktestReviewTab>(DEFAULT_BACKTEST_REVIEW_TAB);
  const [transactionCollection, setTransactionCollection] = useState<TransactionCollectionState>(
    EMPTY_TRANSACTION_COLLECTION,
  );
  const transactionLoadGenerationRef = useRef(0);

  useEffect(() => {
    setReviewTab(DEFAULT_BACKTEST_REVIEW_TAB);
  }, [runId]);

  const loadTransactionPages = useCallback(async (
    targetRunId: string,
    generation: number,
    resumeCursor: string | null,
    loadInitialPage: boolean,
  ) => {
    let nextCursor = resumeCursor;

    if (loadInitialPage) {
      setTransactionsLoading(true);
      setTransactionsError(null);
      setTransactionCollection((current) => ({
        ...current,
        nextCursor: null,
        loading: true,
        complete: false,
        error: null,
      }));
      try {
        const firstPage = await getBacktestTransactions(targetRunId, {
          limit: INITIAL_TRANSACTION_PAGE_SIZE,
        });
        if (transactionLoadGenerationRef.current !== generation) return;
        nextCursor = firstPage.next_cursor || null;
        setRun((current) => current ? {
          ...current,
          transactions: mergeBacktestTransactions(current.transactions, firstPage.items),
          transaction_count: firstPage.total,
        } : current);
        setTransactionCollection({
          total: firstPage.total,
          nextCursor,
          loading: Boolean(nextCursor),
          complete: !nextCursor,
          error: null,
        });
        setTransactionsLoading(false);
      } catch (cause) {
        if (transactionLoadGenerationRef.current !== generation) return;
        const message = cause instanceof Error ? cause.message : BACKTEST_TRANSACTIONS_LOAD_FAILED;
        setTransactionsError(message);
        setTransactionsLoading(false);
        setTransactionCollection((current) => ({
          ...current,
          nextCursor: null,
          loading: false,
          complete: false,
          error: message,
        }));
        return;
      }
    } else {
      setTransactionCollection((current) => ({
        ...current,
        loading: true,
        error: null,
      }));
    }

    if (!nextCursor) return;

    try {
      await streamBacktestTransactionPages({
        cursor: nextCursor,
        loadPage: async (cursor) => {
          if (transactionLoadGenerationRef.current !== generation) {
            throw new Error("Transaction loading was superseded by another run");
          }
          return getBacktestTransactions(targetRunId, {
            limit: TRANSACTION_TAIL_PAGE_SIZE,
            cursor,
          });
        },
        onPage: (page) => {
          if (transactionLoadGenerationRef.current !== generation) return;
          setRun((current) => current ? {
            ...current,
            transactions: mergeBacktestTransactions(current.transactions, page.items),
            transaction_count: page.total,
          } : current);
          setTransactionCollection({
            total: page.total,
            nextCursor: page.next_cursor || null,
            loading: Boolean(page.next_cursor),
            complete: !page.next_cursor,
            error: null,
          });
        },
      });
      if (transactionLoadGenerationRef.current !== generation) return;
      setTransactionCollection((current) => ({
        ...current,
        nextCursor: null,
        loading: false,
        complete: true,
        error: null,
      }));
    } catch (cause) {
      if (transactionLoadGenerationRef.current !== generation) return;
      const pageError = cause instanceof BacktestTransactionPageError ? cause : null;
      const message = cause instanceof Error ? cause.message : BACKTEST_TRANSACTIONS_LOAD_FAILED;
      setTransactionCollection((current) => ({
        ...current,
        nextCursor: pageError?.resumeCursor || nextCursor,
        loading: false,
        complete: false,
        error: message,
      }));
    }
  }, []);

  useEffect(() => {
    if (!router.isReady || !runId) {
      return;
    }

    let cancelled = false;
    let pollTimer: number | null = null;
    const transactionLoadGeneration = transactionLoadGenerationRef.current + 1;
    transactionLoadGenerationRef.current = transactionLoadGeneration;
    setLoading(true);
    setError(null);
    setRun(null);
    setEquityLoading(true);
    setEquityError(null);
    setComparisonCurvesLoading(true);
    setComparisonCurvesError(null);
    setSignalsLoading(true);
    setSignalsError(null);
    setTransactionsLoading(true);
    setTransactionsError(null);
    setWorkerStatus(null);
    setWorkerStatusUnavailable(false);
    setTransactionCollection(EMPTY_TRANSACTION_COLLECTION);

    const loadCompletedDetails = () => {
      void loadTransactionPages(runId, transactionLoadGeneration, null, true);
      void getBacktestEquity(runId).then((points) => {
        if (cancelled) return;
        setRun((current) => current ? { ...current, equity_curve: points } : current);
      }, (cause) => {
        if (cancelled) return;
        setEquityError(cause instanceof Error ? cause.message : BACKTEST_EQUITY_LOAD_FAILED);
      }).finally(() => {
        if (!cancelled) setEquityLoading(false);
      });

      void getBacktestSignals(runId, { limit: 100 }).then((page) => {
        if (cancelled) return;
        setRun((current) => current ? { ...current, signals: page.items } : current);
      }, (cause) => {
        if (cancelled) return;
        setSignalsError(cause instanceof Error ? cause.message : BACKTEST_SIGNALS_LOAD_FAILED);
      }).finally(() => {
        if (!cancelled) setSignalsLoading(false);
      });

      void getBacktestComparisonCurves(runId).then((result) => {
        if (cancelled) return;
        setRun((current) => current ? { ...current, comparison_curves: result.comparison_curves } : current);
      }, (cause) => {
        if (cancelled) return;
        setComparisonCurvesError(cause instanceof Error ? cause.message : BACKTEST_COMPARISON_CURVES_LOAD_FAILED);
      }).finally(() => {
        if (!cancelled) setComparisonCurvesLoading(false);
      });
    };

    const refreshSummary = async () => {
      try {
        const summary = await getBacktestSummary(runId);
        if (cancelled) return;
        setRun({
          ...summary,
          equity_curve: [],
          comparison_curves: {},
          signals: [],
          transactions: [],
        });
        setTransactionCollection((current) => ({
          ...current,
          total: summary.transaction_count,
        }));
        setLoading(false);

        if (summary.status === "queued" || summary.status === "running") {
          const statusItem = await getBacktestWorkerStatus().catch(() => null);
          if (cancelled) return;
          setWorkerStatus(statusItem);
          setWorkerStatusUnavailable(statusItem == null);
          pollTimer = window.setTimeout(refreshSummary, 4000);
          return;
        }

        setWorkerStatusUnavailable(false);
        if (shouldLoadBacktestDetails(summary.status)) {
          loadCompletedDetails();
        } else {
          setEquityLoading(false);
          setComparisonCurvesLoading(false);
          setSignalsLoading(false);
          setTransactionsLoading(false);
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : BACKTEST_DETAIL_LOAD_FAILED);
          setLoading(false);
        }
      }
    };

    void refreshSummary();

    return () => {
      cancelled = true;
      if (transactionLoadGenerationRef.current === transactionLoadGeneration) {
        transactionLoadGenerationRef.current += 1;
      }
      if (pollTimer != null) window.clearTimeout(pollTimer);
    };
  }, [loadTransactionPages, router.isReady, runId]);

  const retryTransactionCollection = () => {
    if (!runId || transactionCollection.loading) return;
    const restartFromFirstPage = !transactionCollection.nextCursor;
    void loadTransactionPages(
      runId,
      transactionLoadGenerationRef.current,
      transactionCollection.nextCursor,
      restartFromFirstPage,
    );
  };

  const latestPositions = useMemo(
    () => compactBacktestPositions(run?.latest_snapshot?.positions),
    [run]
  );
  const symbolPnlRows = useMemo(
    () => (run ? buildSymbolPnlRows(run) : []),
    [run]
  );
  const totalReturn = metricNumber(run?.summary_metrics || {}, "total_return");
  const maxDrawdown = metricNumber(run?.summary_metrics || {}, "max_drawdown");
  const signalCount = metricNumber(run?.summary_metrics || {}, "signal_count");
  const tradeCount = metricNumber(run?.summary_metrics || {}, "trade_count");
  const loadedTransactionCount = run?.transactions.length || 0;
  const totalTransactionCount = transactionCollection.total || run?.transaction_count || 0;

  if (!loading && !error && !run) {
    return (
      <AppShell
        title={isZh ? "回测详情" : "Backtest Detail"}
        subtitle={
          isZh
            ? "当前没有找到目标回测记录，可能 run id 不存在，或者后端尚未完成落库"
            : "The target backtest record could not be found. The run ID may not exist or the backend may not have finished persisting it yet."
        }
        actions={<PageActionLink href="/backtests">{isZh ? "返回回测列表" : "Back To Backtests"}</PageActionLink>}
      >
        <p>{isZh ? "未找到回测记录。" : "Backtest not found."}</p>
      </AppShell>
    );
  }

  return (
    <AppShell
      title={run?.strategy_name ? (isZh ? `${run.strategy_name} 回测结果` : `${run.strategy_name} Backtest Result`) : isZh ? "回测详情" : "Backtest Detail"}
      subtitle={
        isZh
          ? "集中查看单次回测的状态、权益曲线、交易明细和精简持仓，方便快速复盘"
          : "Review run status, the equity curve, transactions, and compact positions in one place."
      }
      actions={
        <>
          {run ? <ResearchLaunchButton sourceType="backtest" sourceId={run.id} sourceName={run.strategy_name||run.id} sourceVersion={run.strategy_version} /> : null}
          <PageActionLink href="/backtests">{isZh ? "返回回测列表" : "Back To Backtests"}</PageActionLink>
          <PageActionLink href={run ? `/strategies/${encodeURIComponent(run.strategy_id)}` : "/strategies"}>
            {isZh ? "查看策略" : "View Strategy"}
          </PageActionLink>
          {run ? (
            <WorkspaceDialog triggerLabel={isZh ? "运行配置" : "Run Configuration"} title={isZh ? "运行摘要" : "Run Summary"}>
              <ContextStack>
                <ContextGroup title={run.strategy_name || (isZh ? "回测运行" : "Backtest Run")}><ContextStats><ContextStat label={isZh ? "状态" : "Status"} value={run.status} /><ContextStat label={isZh ? "总收益" : "Total return"} value={formatPercent(totalReturn, 2)} /><ContextStat label={isZh ? "最大回撤" : "Max drawdown"} value={formatPercent(maxDrawdown, 2)} /><ContextStat label={isZh ? "信号" : "Signals"} value={signalCount ?? "—"} /><ContextStat label={isZh ? "交易" : "Trades"} value={tradeCount ?? "—"} /><ContextStat label={isZh ? "已载入交易" : "Loaded transactions"} value={run.available_details.includes("transactions") ? `${loadedTransactionCount} / ${totalTransactionCount}` : (isZh ? "未保存" : "Not persisted")} /></ContextStats></ContextGroup>
                <ContextGroup title={isZh ? "数据状态" : "Data Status"}><ContextStats><ContextStat label={isZh ? "持久化级别" : "Persist level"} value={run.persist_level} /><ContextStat label={isZh ? "最新持仓" : "Latest positions"} value={run.available_details.includes("positions") ? latestPositions.length : (isZh ? "未保存" : "Not persisted")} /></ContextStats>{run.persist_level !== "full" ? <ContextNote>{isZh ? "未保存的明细不代表零信号或零交易。" : "Unavailable details do not mean zero signals or trades."}</ContextNote> : null}</ContextGroup>
                <ContextGroup title={isZh ? "快速入口" : "Quick Links"}><ContextLinks><ContextLink href={`/strategies/${encodeURIComponent(run.strategy_id)}`}>{isZh ? "查看策略" : "View strategy"}</ContextLink><ContextLink href="/backtests">{isZh ? "回测列表" : "Backtest list"}</ContextLink></ContextLinks></ContextGroup>
              </ContextStack>
            </WorkspaceDialog>
          ) : null}
        </>
      }
    >
      {run && <BacktestResearchContext context={run.research_context ?? null} />}
      {run ? <RelatedResearch sourceType="backtest" sourceId={run.id} /> : null}
      {router.query.perfProbe === "1" ? <BacktestPerformanceProbe /> : null}
      {loading ? <p>{isZh ? "加载中..." : "Loading..."}</p> : null}
      {error ? (
        <p className={surface.surface53}>
          {error === BACKTEST_DETAIL_LOAD_FAILED
            ? (isZh ? "加载回测详情失败" : "Failed to load backtest detail")
            : error}
        </p>
      ) : null}

      {!loading && !error && run ? (
        <>
          {(run.status === "queued" || run.status === "running")
          && (workerStatusUnavailable || workerStatus?.automation_available === false) ? (
            <div className={surface.static4}>
              {isZh
                ? "任务可排队，但自动执行服务不可用。manager 恢复后会继续处理。"
                : "The job remains queued, but automatic execution is unavailable. Processing will resume when the manager recovers."}
            </div>
          ) : null}
          {(run.status === "queued" || run.status === "running")
          && !workerStatusUnavailable && workerStatus?.automation_available ? (
            <BacktestWorkerCapacity status={workerStatus} isZh={isZh} />
          ) : null}
          {run.status === "queued" || run.status === "running" ? (
            <div className={surface.static5}>
              {run.progress ? <BacktestProgressBar progress={run.progress} isZh={isZh} showDetails /> : null}
              {isZh
                ? "回测正在后台处理。完成前只刷新摘要和 worker 状态，不加载权益、信号或交易明细。"
                : "The backtest is processing in the background. Until completion, only summary and worker status are refreshed; equity, signals, and transactions are not loaded."}
            </div>
          ) : null}
          {run.status === "failed" || run.status === "cancelled" ? (
            <div className={surface.inline8} style={{ color: run.status === "failed" ? "var(--danger)" : "var(--warning)" }}>
              {run.error_message || (isZh ? `回测已${run.status === "failed" ? "失败" : "取消"}` : `Backtest ${run.status}`)}
            </div>
          ) : null}
          {run.status === "completed" ? (
            <>
          {run.persist_level !== "full" ? (
            <p className={styles.warning}>
              {isZh
                ? `该回测采用 ${run.persist_level} 持久化级别；未保存的明细不是“零信号”或“零交易”。`
                : `This run uses ${run.persist_level} persistence. Details that were not persisted do not mean zero signals or zero trades.`}
            </p>
          ) : null}
          <BacktestOverview run={run} metrics={[
            { label: isZh ? "总收益" : "Total Return", value: formatPercent(totalReturn, 2) },
            { label: isZh ? "最大回撤" : "Max Drawdown", value: formatPercent(maxDrawdown, 2) },
            { label: isZh ? "信号数" : "Signals", value: signalCount != null ? String(signalCount) : "-" },
            { label: isZh ? "交易数" : "Transactions", value: String(tradeCount ?? (run.persist_level === "full" ? run.transaction_count : null) ?? "-") },
          ]} />

          <section className={styles.section}>
            <h2 className={styles.sectionTitle}>{isZh ? "权益曲线" : "Equity Curve"}</h2>
            {equityLoading ? (
              <div className={surface.emptyStateStatic}>{isZh ? "正在加载权益曲线..." : "Loading equity curve..."}</div>
            ) : equityError ? (
              <div className={surface.static6}>{detailErrorMessage(equityError, isZh)}</div>
            ) : (
              <EquityCurveCardLightweight
                run={run}
                points={run.equity_curve}
                signals={run.signals}
                transactions={run.transactions}
                initialCash={run.initial_cash}
              />
            )}
            {run.available_details.includes("transactions") ? (
              <div
                className={surface.inline9} style={{ color: transactionCollection.error ? "var(--danger)" : "var(--muted)" }}
              >
                <span>
                  {transactionsLoading
                    ? isZh
                      ? `正在加载全周期成交标记 ${loadedTransactionCount} / ${totalTransactionCount}`
                      : `Loading full-period fill markers ${loadedTransactionCount} / ${totalTransactionCount}`
                    : transactionCollection.error
                      ? isZh
                        ? `成交标记仅加载 ${loadedTransactionCount} / ${totalTransactionCount}，当前范围不完整。`
                        : `Only ${loadedTransactionCount} / ${totalTransactionCount} fill markers loaded; the current range is incomplete.`
                      : transactionCollection.loading
                        ? isZh
                          ? `正在加载全周期成交标记 ${loadedTransactionCount} / ${totalTransactionCount}`
                          : `Loading full-period fill markers ${loadedTransactionCount} / ${totalTransactionCount}`
                        : transactionCollection.complete
                          ? isZh
                            ? `已加载完整周期成交标记 ${loadedTransactionCount} / ${totalTransactionCount}`
                            : `Full-period fill markers loaded ${loadedTransactionCount} / ${totalTransactionCount}`
                          : null}
                </span>
                {transactionCollection.error ? (
                  <Button variant="secondary"
                    type="button"
                    onClick={retryTransactionCollection}
                    className={surface.tableToggleButtonStatic}
                  >
                    {isZh ? "继续加载" : "Resume Loading"}
                  </Button>
                ) : null}
              </div>
            ) : null}
            {signalsError ? <div className={surface.surface47}>{detailErrorMessage(signalsError, isZh)}</div> : null}
            {comparisonCurvesLoading ? (
              <div role="status" className={surface.inline9}>
                {isZh ? "正在加载基准曲线..." : "Loading comparison curves..."}
              </div>
            ) : null}
            {comparisonCurvesError ? <div className={surface.surface47}>{detailErrorMessage(comparisonCurvesError, isZh)}</div> : null}
          </section>

          {run.event_risk && <BacktestEventRiskPanel runId={run.id} risk={run.event_risk}/>}

          <BacktestReviewWindow activeTab={reviewTab} onTabChange={setReviewTab}>
            {reviewTab === "symbolPnl" ? <SymbolPnlCard rows={symbolPnlRows} /> : null}

            {reviewTab === "signalStrength" ? (
              !run.available_details.includes("signals") ? (
                <div className={surface.emptyStateStatic}>{isZh ? "当前持久化级别没有保存信号明细。" : "The current persistence level did not save signal details."}</div>
              ) : signalsLoading ? (
                <div className={surface.emptyStateStatic}>{isZh ? "正在加载信号强度排名..." : "Loading signal strength ranking..."}</div>
              ) : signalsError ? (
                <div className={surface.static6}>{detailErrorMessage(signalsError, isZh)}</div>
              ) : (
                <BuySignalStrengthPanel
                  signals={run.signals}
                  transactions={run.transactions}
                  locale={locale}
                />
              )
            ) : null}

            {reviewTab === "lifecycles" ? (
              !run.available_details.includes("transactions") ? (
                <div className={surface.emptyStateStatic}>
                  {isZh ? "当前持久化级别没有保存生命周期所需的交易明细。" : "The current persistence level did not save the transactions required for lifecycle review."}
                </div>
              ) : transactionsError || transactionCollection.error ? (
                <div role="alert" className={surface.static6}>
                  <p>{detailErrorMessage(transactionsError || transactionCollection.error || "", isZh)}</p>
                  <p>{isZh ? "全周期成交尚未完整加载，暂不计算生命周期，以免误判持仓。" : "Full-period transactions are incomplete. Lifecycle matching waits to avoid misleading positions."}</p>
                  <Button type="button" variant="secondary" onClick={retryTransactionCollection}>{isZh ? "继续加载" : "Resume Loading"}</Button>
                </div>
              ) : transactionsLoading || signalsLoading || !transactionCollection.complete ? (
                <div role="status" className={surface.emptyStateStatic}>{isZh
                  ? `正在加载完整周期生命周期明细 ${loadedTransactionCount} / ${totalTransactionCount}...`
                  : `Loading full-period lifecycle details ${loadedTransactionCount} / ${totalTransactionCount}...`}</div>
              ) : (
                <PositionLifecycleCard run={run} />
              )
            ) : null}

            {reviewTab === "transactions" ? (
              !run.available_details.includes("transactions") ? (
                <div className={surface.emptyStateStatic}>
                  {isZh ? "当前持久化级别没有保存交易明细。" : "The current persistence level did not save transaction details."}
                </div>
              ) : transactionsLoading ? (
                <div className={surface.emptyStateStatic}>{isZh ? "正在加载交易明细..." : "Loading transactions..."}</div>
              ) : transactionsError ? (
                <div className={surface.static6}>{detailErrorMessage(transactionsError, isZh)}</div>
              ) : (
                <TransactionsCard
                  runId={run.id}
                  transactions={run.transactions}
                  totalTransactions={totalTransactionCount}
                />
              )
            ) : null}

            {reviewTab === "positions" ? (
              <div>
                <div className={surface.surface16}>
                  <h2 className={surface.surface2}>{isZh ? "最新持仓" : "Latest Positions"}</h2>
                  <p className={surface.sectionSubtitleStatic}>
                    {isZh ? "仅展示复盘最常用的数量、成本、收盘价和市值。" : "Shows only quantity, cost, closing price, and market value for a quick review."}
                  </p>
                </div>

                {!run.available_details.includes("positions") ? (
                  <div className={surface.emptyStateStatic}>{isZh ? "当前持久化级别没有保存持仓明细。" : "The current persistence level did not save position details."}</div>
                ) : latestPositions.length === 0 ? (
                  <div className={surface.emptyStateStatic}>{isZh ? "当前没有持仓，或回测结束时已经全部平仓" : "There are no positions, or all positions were closed by the end of the backtest"}</div>
                ) : (
                  <div className={styles.positions}>
                    {latestPositions.map((position) => (
                      <article key={position.symbol} className={styles.position}>
                        <strong className={surface.surface54}>{position.symbol}</strong>
                        <div className={styles.positionMetrics}>
                          <div><span className={surface.positionLabelStatic}>{isZh ? "数量" : "Quantity"}</span><strong>{formatBacktestQuantity(position.quantity, locale)}</strong></div>
                          <div><span className={surface.positionLabelStatic}>{isZh ? "成本价" : "Avg. cost"}</span><strong>{formatCurrency(position.averageEntryPrice, locale)}</strong></div>
                          <div><span className={surface.positionLabelStatic}>{isZh ? "收盘价" : "Close"}</span><strong>{formatCurrency(position.closePrice, locale)}</strong></div>
                          <div><span className={surface.positionLabelStatic}>{isZh ? "市值" : "Market value"}</span><strong>{formatCurrency(position.marketValue, locale)}</strong></div>
                        </div>
                      </article>
                    ))}
                  </div>
                )}
              </div>
            ) : null}
          </BacktestReviewWindow>
            </>
          ) : null}
        </>
      ) : null}
    </AppShell>
  );
}

function reviewTabButtonStyle(active: boolean) {
  return { border: active ? "1px solid var(--control-line)" : "1px solid transparent", background: active ? "var(--selected)" : "transparent", color: active ? "var(--accent)" : "var(--muted)" } as const;
}

function legendLineStyle(color: string) {
  return { borderTop: `3px solid ${color}` } as const;
}

const cellStyle = {
  padding: "12px 14px",
  color: "var(--ink)",
  fontSize: "var(--font-body)",
  lineHeight: 1.5,
} as const;

function lifecycleChevronStyle(expanded: boolean) {
  return { color: expanded ? "var(--accent)" : "var(--muted)", transform: expanded ? "translateY(0)" : "translateY(-0.5px)" } as const;
}

function lifecycleSortButtonStyle(active: boolean) {
  return { color: active ? "var(--ink)" : "var(--muted)", textTransform: "inherit" as const, textAlign: "left" as const };
}

function lifecycleSortIndicatorStyle(active: boolean) {
  return { color: active ? "var(--accent)" : "var(--muted)" } as const;
}
