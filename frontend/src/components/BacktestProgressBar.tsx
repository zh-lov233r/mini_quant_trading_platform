import surface from "./BacktestProgressBar.module.css";
import type { BacktestProgress } from "@/types/backtest";
import motion from "@/styles/Motion.module.css";
import {
  backtestFinalizingStageLabel,
  backtestPhaseLabel,
  backtestProgressAria,
  clampBacktestPercent,
} from "@/utils/backtestProgress";

interface BacktestProgressBarProps {
  progress: BacktestProgress;
  isZh: boolean;
  showDetails?: boolean;
}

export default function BacktestProgressBar({
  progress,
  isZh,
  showDetails = false,
}: BacktestProgressBarProps) {
  const percent = clampBacktestPercent(progress.percent);
  const roundedPercent = Math.round(percent * 10) / 10;
  const hasDayProgress = progress.completed_days != null && progress.total_days != null;
  const hasItemProgress = progress.completed_items != null && progress.total_items != null;
  const indeterminate = progress.phase === 'preparing' || (progress.phase === 'running' && progress.total_days == null) || (progress.phase === 'finalizing' && !hasItemProgress);
  const preparingLabels = {
    input_validation: isZh ? '校验研究输入' : 'Validating inputs',
    input_loading: isZh ? '读取行情与特征' : 'Reading market data and features',
    warmup: isZh ? '预热策略状态' : 'Warming up strategy state',
  };
  const stageLabel = progress.phase === "finalizing" && progress.finalizing_stage
    ? backtestFinalizingStageLabel(progress.finalizing_stage, isZh)
    : progress.phase === 'preparing' && progress.preparing_stage ? preparingLabels[progress.preparing_stage] : null;
  const itemFormatter = new Intl.NumberFormat(isZh ? "zh-CN" : "en-US");

  return (
    <div
      className={surface.inline1} style={{ padding: showDetails ? 16 : 0, borderRadius: showDetails ? "var(--radius-panel)" : 0, border: showDetails ? "1px solid var(--line)" : "none", background: showDetails ? "var(--panel)" : "transparent" }}
    >
      <div className={surface.surface1}>
        <span className={surface.surface2}>
          {stageLabel || backtestPhaseLabel(progress.phase, isZh)}
        </span>
        <span className={surface.surface3}>
          {indeterminate ? (isZh ? '进行中' : 'In progress') : `${roundedPercent.toFixed(1)}%`}
        </span>
      </div>
      <div
        {...backtestProgressAria(percent, isZh)}
        aria-valuenow={indeterminate ? undefined : percent}
        aria-valuetext={indeterminate ? (isZh ? '进行中' : 'In progress') : undefined}
        className={surface.surface4}
      >
        <div
          className={[motion.progress, surface.inline2].join(" ")}
          data-phase={progress.phase}
          data-indeterminate={indeterminate || undefined}
          style={{ width: indeterminate ? '35%' : `${percent}%`, background: progress.phase === "failed" ? "var(--danger)" : progress.phase === "completed" ? "var(--muted)" : "var(--accent)" }}
        />
      </div>
      {showDetails ? (
        <div className={surface.surface5}>
          {hasDayProgress
            ? `${progress.completed_days} / ${progress.total_days} ${isZh ? "个交易日" : "trading days"}`
            : progress.completed_days != null
              ? `${isZh ? "已处理" : "Processed"} ${progress.completed_days} ${isZh ? "个交易日，总数待确认" : "trading days; total not yet known"}`
              : (isZh ? "尚未开始逐日计算" : "Daily processing has not started")}
          {progress.trade_date
            ? ` · ${isZh ? "最近交易日" : "Latest trading day"}: ${progress.trade_date}`
            : ""}
          {hasItemProgress
            ? ` · ${itemFormatter.format(progress.completed_items as number)} / ${itemFormatter.format(progress.total_items as number)}`
            : ""}
          {` · ${isZh ? "尝试" : "Attempt"} ${progress.attempt}/${progress.max_attempts}`}
        </div>
      ) : null}
    </div>
  );
}
