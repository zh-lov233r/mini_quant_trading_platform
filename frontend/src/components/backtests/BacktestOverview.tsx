import { useWorkspaceDomId } from "@/components/workspace/WorkspaceTabContext";
import Badge from "@/components/Badge";
import { useI18n } from "@/i18n/provider";
import type { BacktestSummaryOut } from "@/types/backtest";
import { formatDateTime, formatDurationMs, formatPercent } from "@/utils/strategy";
import styles from "@/styles/BacktestDetail.module.css";

function formatCurrency(value: number | null | undefined, locale: string): string {
  return typeof value === "number" && !Number.isNaN(value)
    ? value.toLocaleString(locale, { maximumFractionDigits: 2 })
    : "-";
}

export default function BacktestOverview({ run, metrics }: {
  run: Omit<BacktestSummaryOut, "research_context" | "event_risk">;
  metrics: ReadonlyArray<{ label: string; value: string }>;
}) {
  const { locale } = useI18n();
 const domId=useWorkspaceDomId();
  const isZh = locale === "zh-CN";
  const geometry = run.summary_metrics.performance?.sr_geometry_cache;
  return (
    <section className={`${styles.section} ${styles.overview}`} aria-labelledby={domId("backtest-overview-title")}>
      <h2 id={domId("backtest-overview-title")} className={styles.sectionTitle}>
          {isZh ? "回测概览" : "Backtest Overview"}
      </h2>

      <div className={styles.primaryMetrics}>
        {metrics.map(({ label, value }) => (
          <article key={label} className={styles.primaryMetric}>
            <div className={styles.primaryMetricLabel}>{label}</div>
            <div className={styles.primaryMetricValue}>{value}</div>
          </article>
        ))}
      </div>

      <details className={`${styles.snapshot} ${styles.runDetails}`}>
        <summary>{isZh ? "回测详情" : "Run Details"}</summary>
        <div className={styles.runDetailsBody}>
          <div className={styles.badges}>
            <Badge tone="info">{run.mode}</Badge>
            {run.basket_name ? <Badge>{run.basket_name}</Badge> : null}
            <Badge
              tone={
                run.status === "completed"
                  ? "success"
                  : run.status === "failed"
                    ? "warning"
                    : "neutral"
              }
            >
              {run.status}
            </Badge>
            <Badge>v{run.strategy_version}</Badge>
          </div>

          <div className={styles.infoGrid}>
            <div>
              <div className={styles.label}>Run ID</div>
              <div className={styles.value}>{run.id}</div>
            </div>
            <div>
              <div className={styles.label}>{isZh ? "策略" : "Strategy"}</div>
              <div className={styles.value}>{run.strategy_name || run.strategy_id}</div>
            </div>
            <div className={styles.windowField}>
              <div className={styles.label}>{isZh ? "区间" : "Window"}</div>
              <div className={`${styles.value} ${styles.windowValue}`}>
                {run.window_start} {"->"} {run.window_end}
              </div>
            </div>
            <div>
              <div className={styles.label}>{isZh ? "股票组合" : "Basket"}</div>
              <div className={styles.value}>
                {run.basket_name || (isZh ? "历史动态股票池" : "Historical dynamic universe")}
              </div>
            </div>
            <div>
              <div className={styles.label}>{isZh ? "初始资金" : "Initial Cash"}</div>
              <div className={styles.value}>{formatCurrency(run.initial_cash, locale)}</div>
            </div>
            <div>
              <div className={styles.label}>{isZh ? "期末权益" : "Final Equity"}</div>
              <div className={styles.value}>{formatCurrency(run.final_equity, locale)}</div>
            </div>
            <div>
              <div className={styles.label}>{isZh ? "完成时间" : "Completed At"}</div>
              <div className={styles.value}>{formatDateTime(run.finished_at || run.requested_at, locale)}</div>
            </div>
            <div>
              <div className={styles.label}>{isZh ? "总耗时" : "Runtime"}</div>
              <div className={styles.value}>{formatDurationMs(run.runtime_ms, locale)}</div>
            </div>
          </div>
        </div>
      </details>

      {geometry && (
        <details className={styles.snapshot}>
          <summary>{isZh ? "支撑 / 压力区域缓存" : "Support / resistance geometry cache"}</summary>
          <dl className={styles.infoGrid}>
            {[
              [isZh ? "状态" : "Status", ({
                hit: isZh ? "已复用" : "Reused",
                built: isZh ? "已构建" : "Built",
                bypassed: isZh ? "已绕过" : "Bypassed",
              })[geometry.status]],
              [isZh ? "等待" : "Wait", `${geometry.wait_ms.toLocaleString(locale)} ms`],
              [isZh ? "构建" : "Build", `${geometry.build_ms.toLocaleString(locale)} ms`],
              [isZh ? "读取" : "Read", `${geometry.read_ms.toLocaleString(locale)} ms`],
              [isZh ? "大小" : "Size", `${geometry.bytes.toLocaleString(locale)} B`],
            ].map(([label, value]) => <div key={label}><dt className={styles.label}>{label}</dt><dd className={styles.value}>{value}</dd></div>)}
          </dl>
        </details>
      )}

      {run.latest_snapshot ? (
        <details className={styles.snapshot}>
          <summary>
            {isZh ? "最新快照" : "Latest Snapshot"}
          </summary>
          <div className={styles.snapshotValues}>
            <div>{isZh ? "时间" : "Time"}: {formatDateTime(run.latest_snapshot.ts || null, locale)}</div>
            <div>{isZh ? "现金" : "Cash"}: {formatCurrency(run.latest_snapshot.cash, locale)}</div>
            <div>{isZh ? "权益" : "Equity"}: {formatCurrency(run.latest_snapshot.equity, locale)}</div>
            <div>{isZh ? "回撤" : "Drawdown"}: {formatPercent(run.latest_snapshot.drawdown ?? null, 2)}</div>
          </div>
        </details>
      ) : null}

      {run.error_message ? (
        <div className={styles.error}>
          {run.error_message}
        </div>
      ) : null}
    </section>
  );
}
