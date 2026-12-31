import BacktestWorkbench from "@/components/backtests/BacktestWorkbench";
import {BacktestDirectory} from "@/components/backtests/BacktestDirectory";
import { useWorkspaceTab } from "@/components/workspace/WorkspaceTabContext";
import { useWorkspaceActive } from "@/components/workspace/WorkspaceTabContext";
import surface from "./backtests.module.css";
import terminal from "@/styles/Terminal.module.css";
import { Button, buttonClassName } from "@/components/workspace/Button";
import type { CSSProperties, FormEvent } from "react";
import Link from "@/components/workspace/WorkspaceLink";
import { useWorkspaceRouter as useRouter } from "@/components/workspace/WorkspaceTabContext";
import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { createBacktest, deleteBacktest, getBacktestWorkerStatus, listBacktests } from "@/api/backtests";
import { listStockBaskets } from "@/api/stock-baskets";
import { listStrategies } from "@/api/strategies";
import AppShell, { PageActionLink } from "@/components/AppShell";
import Badge from "@/components/Badge";
import BacktestProgressBar from "@/components/BacktestProgressBar";
import BacktestWorkerCapacity from "@/components/BacktestWorkerCapacity";
import MetricCard from "@/components/MetricCard";
import { SearchableSelect } from "@/components/workspace/SearchableSelect";
import { SelectControl } from "@/components/workspace/SelectControl";
import { WorkspaceConfirmDialog, WorkspaceDialog } from "@/components/workspace/WorkspaceDialog";
import { useI18n } from "@/i18n/provider";
import motion from "@/styles/Motion.module.css";
import type { BacktestCreate, BacktestPersistLevel, BacktestRunOut, BacktestWorkerStatus } from "@/types/backtest";
import type { StockBasketOut } from "@/types/stock-basket";
import type { StrategyOut, StrategyType } from "@/types/strategy";
import {
  formatDateTime,
  formatDurationMs,
  formatPercent,
  getStrategyCategoryPresentation,
  getStrategyDescription,
} from "@/utils/strategy";
import { clampPageIndex, pageCount, paginateItems } from "@/utils/pagination";
import { defaultBenchmarkForBasket, filterBacktestRuns, isAShareBasket } from "@/utils/backtestFilters";
import styles from "@/styles/BacktestsPage.module.css";

function actionButton(label: string, onClick: () => void, primary = false) {
  return (
    <Button variant={primary ? "primary" : "secondary"}
      className={[motion.control, surface.surface1].filter(Boolean).join(" ")}
      type="button"
      onClick={onClick}

    >
      {label}
    </Button>
  );
}

function toDateInputValue(dt: Date): string {
  return dt.toISOString().slice(0, 10);
}

const BACKTEST_FORM_DRAFT_STORAGE_KEY = "backtests-page-form-draft-v1";
const DEFAULT_RUN_PAGE_SIZE = 10;
const RUN_PAGE_SIZE_OPTIONS = [10, 20, 50] as const;
const TERMINAL_RUN_STATUSES = new Set(["completed", "failed", "cancelled"]);
const A_SHARE_DEFAULT_BENCHMARK = "000001.SH";

type DeleteNotice = {
  tone: "success" | "error";
  message: string;
};

type BacktestFormDraft = {
  strategyId: string;
  basketId: string;
  startDate: string;
  endDate: string;
  initialCash: number;
  benchmarkSymbol: string;
  commissionBps: number;
  commissionMin: number;
  slippageBps: number;
  persistLevel: BacktestPersistLevel;
};

function readBacktestFormDraft(): Partial<BacktestFormDraft> | null {
  if (typeof window === "undefined") {
    return null;
  }

  const raw = window.localStorage.getItem(BACKTEST_FORM_DRAFT_STORAGE_KEY);
  if (!raw) {
    return null;
  }

  try {
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    const draft: Partial<BacktestFormDraft> = {};

    if (typeof parsed.strategyId === "string") {
      draft.strategyId = parsed.strategyId;
    }
    if (typeof parsed.basketId === "string") {
      draft.basketId = parsed.basketId;
    }
    if (typeof parsed.startDate === "string") {
      draft.startDate = parsed.startDate;
    }
    if (typeof parsed.endDate === "string") {
      draft.endDate = parsed.endDate;
    }
    if (typeof parsed.initialCash === "number" && Number.isFinite(parsed.initialCash)) {
      draft.initialCash = parsed.initialCash;
    }
    if (typeof parsed.benchmarkSymbol === "string") {
      draft.benchmarkSymbol = parsed.benchmarkSymbol;
    }
    if (typeof parsed.commissionBps === "number" && Number.isFinite(parsed.commissionBps)) {
      draft.commissionBps = parsed.commissionBps;
    }
    if (typeof parsed.commissionMin === "number" && Number.isFinite(parsed.commissionMin)) {
      draft.commissionMin = parsed.commissionMin;
    }
    if (typeof parsed.slippageBps === "number" && Number.isFinite(parsed.slippageBps)) {
      draft.slippageBps = parsed.slippageBps;
    }
    if (parsed.persistLevel === "summary" || parsed.persistLevel === "trades" || parsed.persistLevel === "full") {
      draft.persistLevel = parsed.persistLevel;
    }
    return draft;
  } catch {
    return null;
  }
}

function getMetric(summary: Record<string, unknown>, key: string): number | null {
  const value = summary[key];
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function fieldBlock(
  label: string,
  description: string,
  input: React.ReactNode,
  meta?: string
) {
  return (
    <label
      className={surface.surface2}
    >
      <div
        className={surface.surface3}
      >
        <span
          className={surface.surface4}
        >
          {label}
        </span>
        {meta ? (
          <span
            className={surface.surface5}
          >
            {meta}
          </span>
        ) : null}
      </div>
      <span
        className={surface.surface6}
      >
        {description}
      </span>
      <div className={surface.surface7}>
        {input}
      </div>
    </label>
  );
}

export default function BacktestsPage() {
  const {query}=useRouter();
  return query.manage||query.create||query.strategyId?<ManualBacktests/>:<BacktestWorkbench/>;
}

function ManualBacktests() {
  const router = useRouter();
  const workspaceTab = useWorkspaceTab();
  const workspaceActive = useWorkspaceActive();
  const { locale } = useI18n();
  const isZh = locale === "zh-CN";
  const restoredStrategyIdRef = useRef<string | null>(null);
  const preselectedStrategyId = Array.isArray(router.query.strategyId)
    ? router.query.strategyId[0]
    : router.query.strategyId;

  const [strategies, setStrategies] = useState<StrategyOut[]>([]);
  const [baskets, setBaskets] = useState<StockBasketOut[]>([]);
  const [runs, setRuns] = useState<BacktestRunOut[]>([]);
  const [workerStatus, setWorkerStatus] = useState<BacktestWorkerStatus | null>(null);
  const [workerStatusUnavailable, setWorkerStatusUnavailable] = useState(false);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [submitSuccessRun, setSubmitSuccessRun] = useState<BacktestRunOut | null>(null);
  const [draftHydrated, setDraftHydrated] = useState(false);
  const [backtestDialogOpen, setBacktestDialogOpen] = useState(false);
  const [runSearch, setRunSearch] = useState("");
  const [runStatusFilter, setRunStatusFilter] = useState("all");
  const [runTypeFilter, setRunTypeFilter] = useState("all");
  const [runPageIndex, setRunPageIndex] = useState(0);
  const [runPageSize, setRunPageSize] = useState(DEFAULT_RUN_PAGE_SIZE);
  const [deletingRunId, setDeletingRunId] = useState<string | null>(null);
  const [pendingDeleteRun, setPendingDeleteRun] = useState<BacktestRunOut | null>(null);
  const [deleteNotice, setDeleteNotice] = useState<DeleteNotice | null>(null);

  const [strategyId, setStrategyId] = useState("");
  const [runMarketFilter, setRunMarketFilter] = useState("all");
  const [basketMarketFilter, setBasketMarketFilter] = useState("all");
  const [basketId, setBasketId] = useState("");
  const [startDate, setStartDate] = useState(toDateInputValue(new Date("2024-01-01")));
  const [endDate, setEndDate] = useState(toDateInputValue(new Date("2024-12-31")));
  const [initialCash, setInitialCash] = useState(100000);
  const [benchmarkSymbol, setBenchmarkSymbol] = useState("SPY");
  const [commissionBps, setCommissionBps] = useState(1);
  const [commissionMin, setCommissionMin] = useState(1);
  const [slippageBps, setSlippageBps] = useState(5);
  const [persistLevel, setPersistLevel] = useState<BacktestPersistLevel>("full");

  useEffect(() => {
    if (!deleteNotice) return;
    const timer = window.setTimeout(() => setDeleteNotice(null), 3200);
    return () => window.clearTimeout(timer);
  }, [deleteNotice]);

  useEffect(() => {
    if (router.isReady && (preselectedStrategyId || router.query.create) && !loading) setBacktestDialogOpen(true);
  }, [loading, preselectedStrategyId, router.isReady, router.query.create]);

  useEffect(() => {
    const draft = readBacktestFormDraft();
    if (draft) {
      if (typeof draft.strategyId === "string") {
        restoredStrategyIdRef.current = draft.strategyId;
        setStrategyId(draft.strategyId);
      }
      if (typeof draft.basketId === "string") {
        setBasketId(draft.basketId);
      }
      if (typeof draft.startDate === "string") {
        setStartDate(draft.startDate);
      }
      if (typeof draft.endDate === "string") {
        setEndDate(draft.endDate);
      }
      if (typeof draft.initialCash === "number") {
        setInitialCash(draft.initialCash);
      }
      if (typeof draft.benchmarkSymbol === "string") {
        setBenchmarkSymbol(draft.benchmarkSymbol);
      }
      if (typeof draft.commissionBps === "number") {
        setCommissionBps(draft.commissionBps);
      }
      if (typeof draft.commissionMin === "number") {
        setCommissionMin(draft.commissionMin);
      }
      if (typeof draft.slippageBps === "number") {
        setSlippageBps(draft.slippageBps);
      }
      if (draft.persistLevel) {
        setPersistLevel(draft.persistLevel);
      }
    }
    setDraftHydrated(true);
  }, []);

  useEffect(() => {
    if (!draftHydrated) {
      return undefined;
    }

    let cancelled = false;

    Promise.all([
      listStrategies(),
      listBacktests(),
      listStockBaskets(),
      getBacktestWorkerStatus().catch(() => null),
    ])
      .then(([strategyItems, runItems, basketItems, statusItem]) => {
        if (cancelled) {
          return;
        }
        setStrategies(strategyItems);
        setRuns(runItems);
        setBaskets(basketItems);
        setWorkerStatus(statusItem);
        setWorkerStatusUnavailable(statusItem == null);
        setStrategyId((current) => {
          if (
            preselectedStrategyId
            && strategyItems.some((item) => item.id === preselectedStrategyId)
          ) {
            return preselectedStrategyId;
          }
          if (current && strategyItems.some((item) => item.id === current)) {
            return current;
          }

          const restoredStrategyId = restoredStrategyIdRef.current;
          if (
            restoredStrategyId
            && strategyItems.some((item) => item.id === restoredStrategyId)
          ) {
            return restoredStrategyId;
          }

          const preferred = strategyItems.find(
            (item) => item.status === "active"
          );
          return preferred?.id || strategyItems[0]?.id || "";
        });
      })
      .catch((err: Error) => {
        if (!cancelled) {
          setError(err.message || (isZh ? "加载回测页面失败" : "Failed to load the backtest page"));
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [draftHydrated, isZh, preselectedStrategyId]);

  useEffect(() => {
    if (!draftHydrated || typeof window === "undefined") {
      return;
    }

    const draft: BacktestFormDraft = {
      strategyId,
      basketId,
      startDate,
      endDate,
      initialCash,
      benchmarkSymbol,
      commissionBps,
      commissionMin,
      slippageBps,
      persistLevel,
    };
    window.localStorage.setItem(BACKTEST_FORM_DRAFT_STORAGE_KEY, JSON.stringify(draft));
  }, [
    basketId,
    benchmarkSymbol,
    commissionBps,
    commissionMin,
    draftHydrated,
    endDate,
    initialCash,
    persistLevel,
    slippageBps,
    startDate,
    strategyId,
  ]);

  useEffect(() => {
    if (!workspaceActive || loading || !runs.some((run) => run.status === "queued" || run.status === "running")) {
      return;
    }

    let cancelled = false;
    const timer = window.setInterval(() => {
      listBacktests()
        .then((items) => {
          if (!cancelled) {
            setRuns(items);
            setSubmitSuccessRun((current) =>
              current ? items.find((item) => item.id === current.id) || current : null
            );
          }
        })
        .catch(() => {
          // Ignore one-off polling failures and keep the current UI stable.
        });
    }, 4000);

    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [loading, runs, workspaceActive]);

  useEffect(() => {
    if (!workspaceActive || loading) return;
    let cancelled = false;
    const refreshWorkerStatus = () => {
      getBacktestWorkerStatus()
        .then((statusItem) => {
          if (!cancelled) {
            setWorkerStatus(statusItem);
            setWorkerStatusUnavailable(false);
          }
        })
        .catch(() => {
          if (!cancelled) setWorkerStatusUnavailable(true);
        });
    };
    refreshWorkerStatus();
    const timer = window.setInterval(refreshWorkerStatus, 4000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [loading, workspaceActive]);

  const strategyTypesById = useMemo(
    () => new Map(strategies.map((item) => [item.id, item.strategy_type])),
    [strategies]
  );

  const selectedStrategy = useMemo(
    () => strategies.find((item) => item.id === strategyId) || null,
    [strategies, strategyId]
  );
  const activeBaskets = useMemo(
    () => baskets.filter((item) => item.status === "active" && (basketMarketFilter === "all" || (isAShareBasket(item) ? "CN" : "US") === basketMarketFilter)),
    [baskets, basketMarketFilter]
  );
  const selectedBasket = useMemo(
    () => baskets.find((item) => item.id === basketId) || null,
    [baskets, basketId]
  );
  const selectedBasketIsAShare = isAShareBasket(selectedBasket);

  useEffect(() => {
    if (!selectedBasket) return;
    setBenchmarkSymbol(defaultBenchmarkForBasket(selectedBasket));
  }, [selectedBasket]);

  const runStats = useMemo(() => {
    const completed = runs.filter((run) => run.status === "completed");
    const failed = runs.filter((run) => run.status === "failed");
    const latestReturn = completed.length
      ? getMetric(completed[0].summary_metrics, "total_return")
      : null;
    return {
      total: runs.length,
      completed: completed.length,
      failed: failed.length,
      latestReturn,
    };
  }, [runs]);

  const filteredRuns = useMemo(
    () => filterBacktestRuns(runs, strategyTypesById, {
      query: runSearch,
      status: runStatusFilter,
      strategyType: runTypeFilter,
      market: runMarketFilter,
    }),
    [runSearch, runStatusFilter, runTypeFilter, runMarketFilter, runs, strategyTypesById]
  );
  const runStatuses = useMemo(
    () => Array.from(new Set(runs.map((run) => run.status))).sort(),
    [runs]
  );
  const runStrategyTypes = useMemo(
    () => Array.from(new Set(
      runs.map((run) => {
        const strategyType = strategyTypesById.get(run.strategy_id);
        if (!strategyType) throw new Error(`Missing strategy type for backtest run: ${run.id}`);
        return strategyType;
      })
    )).sort(),
    [runs, strategyTypesById]
  );
  const hasRunFilters = Boolean(runSearch.trim()) || runStatusFilter !== "all" || runTypeFilter !== "all" || runMarketFilter !== "all";
  const runPageCount = pageCount(filteredRuns.length, runPageSize);
  const pagedRuns = useMemo(
    () => paginateItems(filteredRuns, runPageIndex, runPageSize),
    [filteredRuns, runPageIndex, runPageSize]
  );

  useEffect(() => {
    setRunPageIndex((current) => clampPageIndex(current, filteredRuns.length, runPageSize));
  }, [filteredRuns.length, runPageSize]);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setSubmitError(null);
    setSubmitSuccessRun(null);

    if (!strategyId) {
      setSubmitError(isZh ? "请选择一个策略" : "Please select a strategy");
      return;
    }
    if (!basketId) {
      setSubmitError(isZh ? "请选择本次回测的股票范围" : "Choose a stock scope for this backtest");
      return;
    }

    const payload: BacktestCreate = {
      strategy_id: strategyId,
      basket_id: basketId,
      start_date: startDate,
      end_date: endDate,
      initial_cash: Number(initialCash),
      benchmark_symbol: benchmarkSymbol.trim() || null,
      commission_bps: Number(commissionBps),
      commission_min: Number(commissionMin),
      slippage_bps: Number(slippageBps),
      persist_level: persistLevel,
    };

    try {
      setSubmitting(true);
      const run = await createBacktest(payload);
      setRuns((prev) => [run, ...prev.filter((item) => item.id !== run.id)]);
      setRunPageIndex(0);
      workspaceTab?.dirty("form", false);
      setSubmitSuccessRun(run);
    } catch (err: any) {
      setSubmitError(err?.message || (isZh ? "发起回测失败" : "Failed to start the backtest"));
    } finally {
      setSubmitting(false);
    }
  };

  const handleDeleteRun = () => {
    const run = pendingDeleteRun;
    if (!run) return;
    if (!TERMINAL_RUN_STATUSES.has(run.status)) return;
    const runLabel = run.strategy_name || run.id;
    setPendingDeleteRun(null);
    setDeletingRunId(run.id);
    setDeleteNotice(null);
    void deleteBacktest(run.id)
      .then(() => {
        setRuns((current) => current.filter((item) => item.id !== run.id));
        setSubmitSuccessRun((current) => current?.id === run.id ? null : current);
        setDeleteNotice({
          tone: "success",
          message: isZh ? `已删除回测记录“${runLabel}”。` : `Deleted backtest “${runLabel}”.`,
        });
      })
      .catch((err) => {
        const detail = err instanceof Error ? err.message : String(err);
        setDeleteNotice({
          tone: "error",
          message: isZh ? `删除“${runLabel}”失败：${detail}` : `Failed to delete “${runLabel}”: ${detail}`,
        });
      })
      .finally(() => setDeletingRunId(null));
  };

  return (
    <AppShell navigation={<BacktestDirectory/>}
      title={isZh ? "回测工作台" : "Backtest Workspace"}
      subtitle={
        isZh
          ? "从策略库直接挑选策略，提交一次完整回测，并把 run、交易、净值快照沉淀到后端"
          : "Select a strategy from the library, submit a full backtest, and persist runs, transactions, and equity snapshots to the backend."
      }
      actions={
        <>
          <PageActionLink href="/stock-baskets">{isZh ? "管理股票库" : "Manage Baskets"}</PageActionLink>
          <PageActionLink href="/strategies">{isZh ? "查看策略库" : "View Strategies"}</PageActionLink>
          <PageActionLink href="/strategies/new">{isZh ? "创建策略" : "Create Strategy"}</PageActionLink>
          <PageActionLink href="/backtests">{isZh ? "回测目录" : "Backtest directory"}</PageActionLink>
          {actionButton(isZh ? "发起回测" : "Start Backtest", () => setBacktestDialogOpen(true), true)}
        </>
      }
    >
      {loading ? <p>{isZh ? "加载中..." : "Loading..."}</p> : null}
      {error ? <p className={surface.surface8}>{error}</p> : null}
      <WorkspaceConfirmDialog
        open={pendingDeleteRun !== null}
        onOpenChange={(open) => {
          if (!open) setPendingDeleteRun(null);
        }}
        title={isZh ? "删除历史回测" : "Delete historical backtest"}
        description={pendingDeleteRun?.strategy_name || pendingDeleteRun?.strategy_id}
        cancelLabel={isZh ? "取消" : "Cancel"}
        confirmLabel={deletingRunId ? (isZh ? "删除中…" : "Deleting…") : (isZh ? "确认删除" : "Delete backtest")}
        confirming={deletingRunId !== null}
        onConfirm={handleDeleteRun}
      >
        {isZh
          ? "将永久删除这条回测及其交易、信号和净值快照。策略、行情数据与共享支撑/压力数据会保留。"
          : "This permanently deletes the run and its trades, signals, and equity snapshots. The strategy, market data, and shared support/resistance data are retained."}
      </WorkspaceConfirmDialog>

      {deleteNotice && typeof document !== "undefined" ? createPortal((
        <div
          className={[styles.deleteNotice, surface.inline1].join(" ")}
          role={deleteNotice.tone === "error" ? "alert" : "status"}
          aria-live={deleteNotice.tone === "error" ? "assertive" : "polite"}
          style={{ borderColor: deleteNotice.tone === "error" ? "var(--danger)" : "var(--success)", background: deleteNotice.tone === "error" ? "var(--danger-bg)" : "var(--success-bg)", color: deleteNotice.tone === "error" ? "var(--danger)" : "var(--success)" }}
        >
          <span aria-hidden="true" className={surface.surface9}>
            {deleteNotice.tone === "error" ? "!" : "✓"}
          </span>
          <span className={surface.surface10}>{deleteNotice.message}</span>
        </div>
      ), document.body) : null}

      {!loading && (workerStatusUnavailable || workerStatus?.automation_available === false) ? (
        <div
          role="status"
          className={surface.surface11}
        >
          {isZh
            ? "任务可排队，但自动执行服务不可用。完整平台恢复 manager 后会自动处理已有任务。"
            : "Jobs can still be queued, but automatic execution is unavailable. Existing jobs will resume when the full platform manager recovers."}
        </div>
      ) : null}

      {!loading && !workerStatusUnavailable && workerStatus?.automation_available ? (
        <BacktestWorkerCapacity status={workerStatus} isZh={isZh} />
      ) : null}

      {!loading && !error ? (
        <div className={motion.enter}>
          <section
            className={surface.surface12}
          >
            <MetricCard
              label={isZh ? "可回测策略" : "Backtestable Strategies"}
              value={String(strategies.length)}
              hint={
                isZh
                  ? `当前共有 ${strategies.length} 个策略；运行前会检查参数和所需数据`
                  : `${strategies.length} strategies are available; parameters and required data are checked before execution.`
              }
            />
            <MetricCard
              label={isZh ? "累计 Runs" : "Total Runs"}
              value={String(runStats.total)}
              hint={
                isZh
                  ? "每次回测都会生成一条 strategy_run，并把交易与净值快照挂在这条运行记录下"
                  : "Every backtest generates one strategy_run and attaches transactions and equity snapshots to it."
              }
            />
            <MetricCard
              label="Completed"
              value={String(runStats.completed)}
              hint={
                isZh
                  ? "完成态的回测数量。下一步很适合接详情页和权益曲线图"
                  : "Number of completed backtests. A strong top-line indicator before drilling into detail pages and equity curves."
              }
            />
            <MetricCard
              label={isZh ? "最近收益" : "Latest Return"}
              value={formatPercent(runStats.latestReturn, 2)}
              hint={
                isZh
                  ? "最近一次已完成回测的总收益率，方便快速判断最近策略迭代有没有明显改善"
                  : "Total return of the most recent completed backtest, useful for quickly checking whether recent strategy iterations improved."
              }
            />
          </section>

          <WorkspaceDialog
            title={isZh ? "发起回测" : "Start Backtest"}
            description={isZh ? "配置策略、时间窗口、资金和交易成本后提交后台任务。" : "Configure the strategy, window, capital, and trading costs before submitting the background job."}
            size="wide"
            open={backtestDialogOpen}
            onOpenChange={setBacktestDialogOpen}
          >
              <div
                className={surface.surface13}
              >
                <h2 className={surface.surface14}>
                  {isZh ? "发起回测" : "Start Backtest"}
                </h2>
                <p
                  className={surface.surface15}
                >
                  {isZh
                    ? "这一步会先创建一条 queued run，再由后端在后台继续执行回测"
                    : "This step first creates a queued run, then the backend continues executing the backtest in the background."}
                </p>
                <div
                  className={surface.surface16}
                >
                  <div>{isZh ? "1. 选择一个策略" : "1. Choose a strategy"}</div>
                  <div>{isZh ? "2. 设定回测区间、初始资金和对标基准" : "2. Set the backtest window, starting cash, and benchmark"}</div>
                  <div>{isZh ? "3. 提交后在后台继续运行" : "3. Submit and let it continue in the background"}</div>
                </div>
              </div>

              <form
                onSubmit={handleSubmit}
                className={surface.surface17}
              >
                <section className={surface.formGroup}>
                  <div>
                    <div className={surface.formGroupTitle}>{isZh ? "策略与时间窗口" : "Strategy & Time Window"}</div>
                  </div>
                  <div className={surface.formGroup}>
                    {fieldBlock(
                      isZh ? "策略" : "Strategy",
                      isZh
                        ? "选择本次回测的策略；Draft 也可回测，执行前会检查参数和所需数据"
                        : "Choose a strategy for this run. Drafts can also be backtested; parameters and required data are checked before execution.",
                      <SearchableSelect
                        value={strategyId}
                        onValueChange={setStrategyId}
                        ariaLabel={isZh ? "选择回测策略" : "Select backtest strategy"}
                        placeholder={isZh ? "请选择策略" : "Select a strategy"}
                        searchPlaceholder={isZh ? "搜索策略名称或类型" : "Search strategy name or type"}
                        emptyText={isZh ? "没有匹配的策略" : "No matching strategies"}
                        clearSearchLabel={isZh ? "清空策略搜索" : "Clear strategy search"}
                        invalid={Boolean(submitError && !strategyId)}
                        sortOptions={false}
                        options={strategies.map((item) => {
                          const presentation = getStrategyCategoryPresentation(item.strategy_type, locale);
                          return {
                            value: item.id,
                            label: item.name,
                            description: `${presentation.label} · ${item.strategy_type} · v${item.version}`,
                            keywords: [item.strategy_type, presentation.label],
                            accent: presentation.accent,
                          };
                        })}
                      />
                    )}

                    {fieldBlock(
                      isZh ? "股票组合" : "Basket",
                      isZh
                        ? "必填。选择本次回测使用的股票池；策略本身不绑定范围"
                        : "Required. Choose the basket for this backtest; the strategy itself does not bind a scope.",
                      <>
                      <SelectControl aria-label={isZh ? "股票组合市场" : "Basket market"} value={basketMarketFilter} onValueChange={(value) => {
                        setBasketMarketFilter(value);
                        if (value !== "all" && selectedBasket && (isAShareBasket(selectedBasket) ? "CN" : "US") !== value) setBasketId("");
                      }} options={[
                        { value: "all", label: isZh ? "全部市场" : "All markets" }, { value: "CN", label: isZh ? "A 股" : "A-shares" }, { value: "US", label: isZh ? "美股" : "US stocks" },
                      ]} />
                      <SearchableSelect
                        value={basketId}
                        onValueChange={setBasketId}
                        ariaLabel={isZh ? "选择回测股票组合" : "Select backtest basket"}
                        placeholder={isZh ? "选择股票组合" : "Select a basket"}
                        searchPlaceholder={isZh ? "搜索股票组合" : "Search baskets"}
                        emptyText={isZh ? "没有匹配的股票组合" : "No matching baskets"}
                        clearSearchLabel={isZh ? "清空股票组合搜索" : "Clear basket search"}
                        invalid={Boolean(submitError && !basketId)}
                        sortOptions={false}
                        options={activeBaskets.map((item) => ({
                            value: item.id,
                            label: item.name,
                            description: isZh ? `${item.symbol_count} 只股票` : `${item.symbol_count} symbols`,
                            keywords: item.symbols,
                            accent: "var(--accent)",
                          }))}
                      />
                      </>
                    )}

                    <div className={surface.responsiveTwoColGrid}>
                      {fieldBlock(
                        isZh ? "开始日期" : "Start Date",
                        isZh
                          ? "回测窗口左边界。策略会从这一天开始读取特征和行情，日期越早，样本越长"
                          : "Left boundary of the backtest window. The strategy starts reading features and market data from this date.",
                        <input
                          type="date"
                          value={startDate}
                          onChange={(e) => setStartDate(e.target.value)}
                          className={surface.input}
                        />,
                        isZh ? "样本起点" : "Sample Start"
                      )}
                      {fieldBlock(
                        isZh ? "结束日期" : "End Date",
                        isZh
                          ? "回测窗口右边界。建议覆盖一个完整市场阶段，这样更容易看清策略在上涨、震荡和回撤时的表现"
                          : "Right boundary of the backtest window. Covering a full market phase usually gives a clearer picture across rallies, ranges, and drawdowns.",
                        <input
                          type="date"
                          value={endDate}
                          onChange={(e) => setEndDate(e.target.value)}
                          className={surface.input}
                        />,
                        isZh ? "样本终点" : "Sample End"
                      )}
                    </div>
                  </div>
                </section>

                <section className={surface.formGroup}>
                  <div>
                    <div className={surface.formGroupTitle}>{isZh ? "资金与对标" : "Capital & Benchmark"}</div>
                    <div className={surface.surface6}>
                      {isZh
                        ? "这组参数决定你的账户规模，以及回测结果拿谁做参考"
                        : "These parameters define account size and what benchmark the results are compared against."}
                    </div>
                  </div>
                  <div className={surface.responsiveTwoColGrid}>
                    {fieldBlock(
                      isZh ? "初始资金" : "Initial Cash",
                      isZh
                        ? "模拟账户在回测开始时拥有的现金。它会直接影响仓位规模、能不能买得起标的，以及最终收益的绝对值"
                        : "Cash available at the start of the simulation. It directly affects position sizing, affordability, and absolute PnL.",
                      <input
                        type="number"
                        min={1}
                        step="1"
                        value={initialCash}
                        onChange={(e) => setInitialCash(Number(e.target.value))}
                        className={surface.input}
                        placeholder={isZh ? "初始资金" : "Initial cash"}
                      />,
                      isZh ? "账户本金" : "Account Capital"
                    )}
                    {fieldBlock(
                      isZh ? "基准标的" : "Benchmark Symbol",
                      isZh
                        ? selectedBasketIsAShare
                          ? "已根据 A 股组合自动选择上证指数；结果页同时显示上证指数和深证成指"
                          : "已根据美股组合自动选择 SPY；仍可在提交前手动修改"
                        : selectedBasketIsAShare
                          ? "Selected the Shanghai Composite for this A-share basket; results also show the Shenzhen Component."
                          : "Selected SPY for this US basket; you can still edit it before submitting.",
                      <input
                        value={benchmarkSymbol}
                        onChange={(e) => setBenchmarkSymbol(e.target.value.toUpperCase())}
                        className={surface.input}
                        placeholder={selectedBasketIsAShare ? A_SHARE_DEFAULT_BENCHMARK : "SPY"}
                      />,
                      isZh ? "表现参照物" : "Reference"
                    )}
                  </div>
                </section>

                <section className={surface.formGroup}>
                  <div>
                    <div className={surface.formGroupTitle}>{isZh ? "交易成本假设" : "Trading Cost Assumptions"}</div>
                    <div className={surface.surface6}>
                      {isZh
                        ? "这组参数不会改变信号逻辑，但会直接影响成交结果和最终净值。设得越保守，结果通常越接近真实交易"
                        : "These settings do not change signal logic, but they directly affect fills and final equity. More conservative values usually get you closer to live trading."}
                    </div>
                  </div>
                  <div className={surface.responsiveTwoColGrid}>
                    {fieldBlock(
                      isZh ? "手续费 bps" : "Commission Bps",
                      isZh
                        ? "按成交金额收取的比例费用，单位是基点，1 bps = 0.01%。如果你希望模拟更便宜或更昂贵的交易环境，就调这个值"
                        : "Proportional fee charged on filled notional, measured in basis points where 1 bps = 0.01%.",
                      <input
                        type="number"
                        min={0}
                        step="0.1"
                        value={commissionBps}
                        onChange={(e) => setCommissionBps(Number(e.target.value))}
                        className={surface.input}
                        placeholder="commission bps"
                      />,
                      isZh ? "比例手续费" : "Proportional Fee"
                    )}
                    {fieldBlock(
                      isZh ? "最低手续费" : "Minimum Commission",
                      isZh
                        ? "即使按比例算出来很低，也至少收取这一笔固定费用。它对小资金、小单量交易的影响会更明显"
                        : "A fixed minimum fee per trade even when the proportional fee is tiny. It matters more for small accounts and small order sizes.",
                      <input
                        type="number"
                        min={0}
                        step="0.1"
                        value={commissionMin}
                        onChange={(e) => setCommissionMin(Number(e.target.value))}
                        className={surface.input}
                        placeholder="commission min"
                      />,
                      isZh ? "单笔最低收费" : "Per-Trade Minimum"
                    )}
                    {fieldBlock(
                      isZh ? "滑点 bps" : "Slippage Bps",
                      isZh
                        ? "模拟成交价偏离理论价格的幅度。数值越高，表示你越难按理想价格成交，适合用来给回测结果降一点乐观偏差"
                        : "Simulated distance between ideal and actual execution price. Higher values make the backtest less optimistic.",
                      <input
                        type="number"
                        min={0}
                        step="0.1"
                        value={slippageBps}
                        onChange={(e) => setSlippageBps(Number(e.target.value))}
                        className={surface.input}
                        placeholder="slippage bps"
                      />,
                      isZh ? "成交摩擦" : "Execution Friction"
                    )}
                  </div>
                </section>

                <section className={surface.formGroup}>
                  <div>
                    <div className={surface.formGroupTitle}>{isZh ? "结果明细" : "Result Detail"}</div>
                    <div className={surface.surface6}>
                      {isZh
                        ? "完整审计仍是默认值；初筛时可以只保存摘要，之后再对候选策略运行完整审计。"
                        : "Full audit remains the default. Use summary for screening, then rerun selected candidates with full detail."}
                    </div>
                  </div>
                  {fieldBlock(
                    isZh ? "持久化级别" : "Persistence Level",
                    persistLevel === "full"
                      ? (isZh ? "保存信号、成交、每日持仓和支撑/压力审计事件。" : "Save signals, fills, daily positions, and support/resistance audit events.")
                      : persistLevel === "trades"
                        ? (isZh ? "保存摘要和成交，不保存信号及每日完整持仓。" : "Save summary and fills without signals or full daily positions.")
                        : (isZh ? "只保存精确摘要和降采样权益曲线。" : "Save exact summary metrics and a downsampled equity curve only."),
                    <SelectControl
                      value={persistLevel}
                      onValueChange={(value) => setPersistLevel(value as BacktestPersistLevel)}
                      options={[
                        { value: "full", label: isZh ? "完整审计" : "Full audit", description: isZh ? "信号、成交、持仓与审计事件" : "Signals, fills, positions, and audit events" },
                        { value: "trades", label: isZh ? "成交分析" : "Trade analysis", description: isZh ? "摘要与成交明细" : "Summary and fill details" },
                        { value: "summary", label: isZh ? "快速摘要" : "Quick summary", description: isZh ? "精确指标与降采样权益" : "Exact metrics and downsampled equity" },
                      ]}
                    />,
                    isZh ? "默认完整审计" : "Full audit by default"
                  )}
                </section>

                <div
                  className={surface.surface18}
                >
                  {isZh
                    ? "当前回测引擎按“当日收盘生成信号，下一有效交易日开盘成交”的规则执行，所以这组参数更适合先验证策略方向和结果落库，而不是做超精细撮合"
                    : "The current backtest engine generates signals at today's close and fills at the next available trading session's open, so these settings are better for validating strategy direction and persistence than ultra-fine execution modeling."}
                </div>

                {selectedStrategy ? (
                  <div
                    className={surface.surface19}
                  >
                    <div className={surface.surface20}>
                      {selectedStrategy.name}
                    </div>
                    <div>{getStrategyDescription(selectedStrategy)}</div>
                  </div>
                ) : null}

                {selectedBasket ? (
                  <div
                    className={surface.surface21}
                  >
                    <div className={surface.surface20}>
                      {isZh ? "已绑定股票组合" : "Selected basket"}: {selectedBasket.name}
                    </div>
                    <div className={surface.surface22}>
                      {selectedBasket.description?.trim() ||
                        (isZh
                          ? "这次回测将使用该股票范围"
                          : "This backtest will use this stock scope.")}
                    </div>
                    <div className={surface.surface23}>
                      {selectedBasket.symbol_count} 只股票: {selectedBasket.symbols.slice(0, 8).join(", ")}
                      {selectedBasket.symbol_count > 8 ? ` +${selectedBasket.symbol_count - 8}` : ""}
                    </div>
                  </div>
                ) : null}

                <Button variant="primary"

                  className={[motion.control, surface.surface24].filter(Boolean).join(" ")}
                  type="submit"
                  disabled={submitting}

                >
                      {submitting ? (isZh ? "提交中..." : "Submitting...") : isZh ? "开始回测" : "Start Backtest"}
                </Button>
              </form>

              {submitError ? <p className={surface.surface25}>{submitError}</p> : null}
              {submitSuccessRun ? (
                <div
                  className={surface.surface26}
                >
                  <div>
                    {isZh ? "回测任务已提交到后台，当前状态是 " : "The backtest has been submitted. Current status: "}
                    <strong>{submitSuccessRun.status}</strong>
                    {isZh
                      ? ""
                      : ". You can leave this page and the run will continue in the background."}
                  </div>
                  <Link
                    href={`/backtests/${encodeURIComponent(submitSuccessRun.id)}`}
                    className={surface.surface27}
                  >
                    {isZh ? "查看本次回测结果" : "View This Backtest"}
                  </Link>
                </div>
              ) : null}
          </WorkspaceDialog>

          <section
              className={surface.surface28}
            >
              <div
                className={surface.surface29}
              >
                <div>
                  <h2 className={surface.surface30}>
                    {isZh ? "最近回测" : "Recent Backtests"}
                  </h2>
                  <p
                    className={surface.surface31}
                  >
                    {isZh
                      ? "先用 run 列表确认回测是否真的落库完成，后面再补详细图表和单次 run 详情"
                      : "Use the run list first to confirm that backtests completed and were persisted, then drill into charts and single-run details."}
                  </p>
                </div>
                {runs.length > 0 ? (
                  <div className={surface.paginationSummary}>
                    <strong>
                      {hasRunFilters
                        ? (isZh ? `筛选出 ${filteredRuns.length} / ${runs.length} 条` : `${filteredRuns.length} of ${runs.length} runs`)
                        : (isZh ? `共 ${runs.length} 条` : `${runs.length} runs`)}
                    </strong>
                    <span>{isZh ? `第 ${runPageIndex + 1} / ${runPageCount} 页` : `Page ${runPageIndex + 1} of ${runPageCount}`}</span>
                  </div>
                ) : null}
              </div>

              {runs.length > 0 ? (
                <div role="search" aria-label={isZh ? "筛选最近回测" : "Filter recent backtests"} className={surface.runFilterBar}>
                  <label className={surface.runFilterField}>
                    <span className={surface.runFilterLabel}>{isZh ? "搜索" : "Search"}</span>
                    <input
                      type="search"
                      value={runSearch}
                      onChange={(event) => {
                        setRunSearch(event.target.value);
                        setRunPageIndex(0);
                      }}
                      placeholder={isZh ? "策略名或股票组合" : "Strategy or basket"}
                      className={surface.runFilterControl}
                    />
                  </label>
                  <label className={surface.runFilterField}>
                    <span className={surface.runFilterLabel}>{isZh ? "策略大类" : "Strategy category"}</span>
                    <SelectControl
                      value={runTypeFilter}
                      onValueChange={(value) => {
                        setRunTypeFilter(value);
                        setRunPageIndex(0);
                      }}
                      options={[
                        { value: "all", label: isZh ? "全部大类" : "All categories" },
                        ...runStrategyTypes.map((strategyType) => {
                          const presentation = getStrategyCategoryPresentation(
                            strategyType,
                            locale
                          );
                          return { value: strategyType, label: presentation.label, accent: presentation.accent };
                        }),
                      ]}
                    />
                  </label>
                  <label className={surface.runFilterField}>
                    <span className={surface.runFilterLabel}>{isZh ? "运行状态" : "Run status"}</span>
                    <SelectControl
                      value={runStatusFilter}
                      onValueChange={(value) => {
                        setRunStatusFilter(value);
                        setRunPageIndex(0);
                      }}
                      options={[
                        { value: "all", label: isZh ? "全部状态" : "All statuses" },
                        ...runStatuses.map((status) => ({ value: status, label: status })),
                      ]}
                    />
                  </label>
                  <label className={surface.runFilterField}>
                    <span className={surface.runFilterLabel}>{isZh ? "市场" : "Market"}</span>
                    <SelectControl value={runMarketFilter} onValueChange={(value) => { setRunMarketFilter(value); setRunPageIndex(0); }} options={[
                      { value: "all", label: isZh ? "全部市场" : "All markets" }, { value: "CN", label: isZh ? "A 股" : "A-shares" }, { value: "US", label: isZh ? "美股" : "US stocks" },
                    ]} />
                  </label>
                  <Button variant="secondary"
                    className={[motion.control, surface.inline2].join(" ")}
                    type="button"
                    disabled={!hasRunFilters}
                    onClick={() => {
                      setRunSearch("");
                      setRunTypeFilter("all");
                      setRunStatusFilter("all");
                      setRunMarketFilter("all");
                      setRunPageIndex(0);
                    }}
                    style={{ opacity: hasRunFilters ? 1 : 0.5 }}
                  >
                    {isZh ? "重置筛选" : "Reset filters"}
                  </Button>
                </div>
              ) : null}

              {runs.length === 0 ? (
                <div
                  className={surface.surface32}
                >
                  {isZh
                    ? "还没有回测记录。先从一个 active 的策略开始"
                    : "No backtests yet. Start with one active strategy."}
                </div>
              ) : filteredRuns.length === 0 ? (
                <div className={surface.surface33}>
                  <strong className={surface.surface34}>{isZh ? "没有匹配的回测" : "No matching backtests"}</strong>
                  <span>{isZh ? "调整关键词或筛选条件后再试。" : "Try changing the search or filter criteria."}</span>
                </div>
              ) : (
                <div className={surface.surface35}>
                  <div className={terminal.tableScroll} tabIndex={0} role="region" aria-label={isZh ? "回测结果" : "Backtest results"}>
                    <table className={terminal.table}><thead><tr>{(isZh ? ["策略 / 股票池", "窗口", "运行状态", "总收益", "最大回撤", "期末权益", "总耗时", "更新时间", "操作"] : ["Strategy / basket", "Window", "Run status", "Total return", "Max drawdown", "Final equity", "Runtime", "Updated", "Actions"]).map(label => <th key={label} scope="col">{label}</th>)}</tr></thead>
                    <tbody>{pagedRuns.map(run => {
                      const strategyType = strategyTypesById.get(run.strategy_id);
                      if (!strategyType) throw new Error(`Missing strategy type for backtest run: ${run.id}`);
                      const category = getStrategyCategoryPresentation(strategyType, locale);
                      return <tr key={run.id}>
                        <td className={terminal.name}><Link href={`/backtests/${encodeURIComponent(run.id)}`} className={buttonClassName("ghost")}>{run.strategy_name || run.strategy_id}</Link><div className={terminal.category}><span className={terminal.dot} style={{ "--category-color": category.accent } as CSSProperties} />{category.label} · v{run.strategy_version}</div><div className={terminal.meta}>{run.basket_name} · {run.mode}</div></td>
                        <td className={terminal.nowrap}>{run.window_start}<br />{run.window_end}</td>
                        <td><Badge tone={run.status === "failed" ? "danger" : run.status === "running" || run.status === "queued" ? "info" : "neutral"}>{run.status}</Badge>{(run.status === "queued" || run.status === "running") && run.progress ? <BacktestProgressBar progress={run.progress} isZh={isZh} /> : null}{run.error_message && <p className={terminal.error}>{run.error_message}</p>}</td>
                        <td className={terminal.number}>{formatPercent(getMetric(run.summary_metrics, "total_return"), 2)}</td>
                        <td className={terminal.number}>{formatPercent(getMetric(run.summary_metrics, "max_drawdown"), 2)}</td>
                        <td className={terminal.number}>{typeof run.final_equity === "number" ? run.final_equity.toLocaleString(locale, { maximumFractionDigits: 2 }) : "-"}</td>
                        <td className={terminal.nowrap}>{formatDurationMs(run.runtime_ms, locale)}</td>
                        <td className={terminal.nowrap}>{formatDateTime(run.finished_at || run.requested_at, locale)}</td>
                        <td>{TERMINAL_RUN_STATUSES.has(run.status) && <Button variant="danger" aria-label={isZh ? `删除 ${run.strategy_name || "回测"}` : `Delete ${run.strategy_name || "backtest"}`} disabled={deletingRunId !== null} onClick={() => { setDeleteNotice(null); setPendingDeleteRun(run); }}>{deletingRunId === run.id ? (isZh ? "删除中…" : "Deleting…") : (isZh ? "删除记录" : "Delete")}</Button>}</td>
                      </tr>;
                    })}</tbody></table>
                  </div>
                  <nav aria-label={isZh ? "回测结果分页" : "Backtest results pagination"} className={styles.paginationBar}>
                    <label className={styles.paginationSize}>
                      <span>{isZh ? "每页" : "Per page"}</span>
                      <SelectControl
                        aria-label={isZh ? "每页回测数量" : "Backtests per page"}
                        value={runPageSize}
                        onValueChange={(value) => {
                          setRunPageSize(Number(value));
                          setRunPageIndex(0);
                        }}
                        density="compact"
                        options={RUN_PAGE_SIZE_OPTIONS.map((pageSize) => ({ value: pageSize, label: pageSize }))}
                      />
                    </label>
                    <div className={styles.paginationControls}>
                      <Button variant="secondary"
                        type="button"
                        disabled={runPageIndex === 0}
                        onClick={() => setRunPageIndex((current) => Math.max(0, current - 1))}

                        className={[`${motion.control} ${styles.paginationButton}`, surface.paginationButton].filter(Boolean).join(" ")}
                      >
                        {isZh ? "上一页" : "Previous"}
                      </Button>
                      <Button variant="secondary"
                        type="button"
                        disabled={runPageIndex >= runPageCount - 1}
                        onClick={() => setRunPageIndex((current) => Math.min(runPageCount - 1, current + 1))}

                        className={[`${motion.control} ${styles.paginationButton}`, surface.paginationButton].filter(Boolean).join(" ")}
                      >
                        {isZh ? "下一页" : "Next"}
                      </Button>
                    </div>
                    <span className={styles.paginationPage}>
                      {isZh ? `第 ${runPageIndex + 1} / ${runPageCount} 页` : `Page ${runPageIndex + 1} of ${runPageCount}`}
                    </span>
                  </nav>
                </div>
              )}
          </section>
        </div>
      ) : null}
    </AppShell>
  );
}
