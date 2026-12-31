import type { ReactNode } from "react";
import { benchMessages } from "@/i18n/messages/workbench";
import { useI18n } from "@/i18n/provider";
import surface from "@/pages/backtests/[runId].module.css";
import styles from "@/styles/BacktestDetail.module.css";
import type { ClosedBatchMetrics } from "@/types/backtest";
import { formatPercent } from "@/utils/strategy";

export default function BacktestLifecycleStats({ metrics, unmatchedCount, children }: {
  metrics: ClosedBatchMetrics;
  unmatchedCount?: number;
  children?: ReactNode;
}) {
  const { locale } = useI18n();
  const labels = benchMessages[locale];
  const { closed_batch_count, win_rate, profit_factor, metric_unavailable_reasons: reasons } = metrics;
  if (closed_batch_count == null) return null;
  const reason = reasons?.profit_factor ?? reasons?.win_rate;
  const factor = reason === "no_losing_trades" ? labels.noLosses :
    profit_factor?.toLocaleString(locale, { minimumFractionDigits: 3, maximumFractionDigits: 3 }) ?? "-";
  const hint = reason === "no_closed_trades" ? labels.noClosedTrades
    : reason === "all_closed_trades_flat" ? labels.allClosedFlat : labels.closedMetricsHint;
  return (
    <>
      <div className={unmatchedCount == null ? styles.closedStats : styles.lifecycleStats}>
        <div className={styles.stat}>
          <div className={surface.labelStatic}>{labels.closedBatchCount}</div>
          <div className={surface.miniMetricValueStatic}>{closed_batch_count}</div>
        </div>
        {unmatchedCount != null && (
          <div className={styles.stat}>
            <div className={surface.labelStatic}>{labels.noMatchingSale}</div>
            <div className={surface.miniMetricValueStatic}>{unmatchedCount}</div>
          </div>
        )}
        <div className={styles.stat}>
          <div className={surface.labelStatic}>{labels.winRate}</div>
          <div className={surface.miniMetricValueStatic}>{formatPercent(win_rate ?? null, 2)}</div>
        </div>
        <div className={styles.stat}>
          <div className={surface.labelStatic}>{labels.netProfitFactor}</div>
          <div className={surface.miniMetricValueStatic}>{factor}</div>
        </div>
        {children}
      </div>
      <div className={styles.lifecycleScope}>{hint}{unmatchedCount ? " " + labels.unmatchedHint : ""}</div>
    </>
  );
}
