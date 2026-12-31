import { useWorkspaceTab } from "@/components/workspace/WorkspaceTabContext";
import { useWorkspaceActive } from "@/components/workspace/WorkspaceTabContext";
import { paperExecutionLabel, paperExecutionCountsLabel } from "@/utils/paperExecution";
import surface from "./paper-trading.module.css";
import { Button } from "@/components/workspace/Button";
import { useWorkspaceConfirm } from "@/components/workspace/ConfirmProvider";
import type { CSSProperties, FormEvent } from "react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "@/components/workspace/WorkspaceLink";

import {
  createPaperAccount,
  reconcilePaperAccount,
  createStrategyPortfolio,
  deletePaperAccount,
  deleteStrategyPortfolio,
  getPaperAccountWorkspace,
  listPaperAccounts,
  updatePaperAccount,
} from "@/api/paper-accounts";
import { upsertStrategyAllocation } from "@/api/strategy-allocations";
import {
  createMultiStrategyPaperTradingRun,
  createPaperTradingRun,
  getLatestPaperTradingTradeDate,
} from "@/api/paper-trading";
import { listStrategies } from "@/api/strategies";
import AppShell from "@/components/AppShell";
import Badge from "@/components/Badge";
import MetricCard from "@/components/MetricCard";
import { SearchableSelect } from "@/components/workspace/SearchableSelect";
import {
  DialogGroup as ContextGroup,
  DialogLink as ContextLink,
  DialogLinks as ContextLinks,
  DialogNote as ContextNote,
  DialogStack as ContextStack,
  DialogStat as ContextStat,
  DialogStats as ContextStats,
  WorkspaceDialog,
} from "@/components/workspace/WorkspaceDialog";
import { DenseDataTable } from "@/components/workspace/DenseDataTable";
import responsiveGridStyles from "@/components/workspace/ResponsivePageGrid.module.css";
import { useI18n } from "@/i18n/provider";
import type {
  BrokerOrderOut,
  BrokerPortfolioHistoryOut,
  BrokerPositionOut,
  PaperAccountTransactionOut,
  PaperTradingAccountCreate,
  PaperTradingAccountOut,
  PaperTradingAccountUpdate,
  PaperTradingWorkspaceOut,
  PaperReconcileOut,
  StrategyPortfolioCreate,
  StrategyPortfolioWorkspaceOut,
} from "@/types/paper-account";
import type {
  MultiStrategyPaperTradingRunOut,
  MultiStrategyPaperTradingRunRequest,
  PaperTradingRunOut,
  PaperTradingRunRequest,
} from "@/types/paper-trading";
import type { StrategyOut } from "@/types/strategy";
import { formatDateTime, formatPercent, getStrategyCategoryPresentation } from "@/utils/strategy";
import {allocationPercentInput} from '@/utils/paperAllocations';

function toDateInputValue(dt: Date): string {
  return dt.toISOString().slice(0, 10);
}

const TODAY_INPUT_VALUE = toDateInputValue(new Date());
const LAST_SELECTED_PAPER_ACCOUNT_KEY = "paper-trading:last-selected-account-id";
const LIVE_WORKSPACE_REFRESH_MS = 15_000;

type WorkbenchPage = "account" | "portfolios";

export default function PaperTradingPage() {
  const confirm = useWorkspaceConfirm();
  const { locale } = useI18n();
  const isZh = locale === "zh-CN";
  const txt = useCallback(
    (zh: string, en: string) => (isZh ? zh : en),
    [isZh]
  );

  const [accounts, setAccounts] = useState<PaperTradingAccountOut[]>([]);
  const [strategies, setStrategies] = useState<StrategyOut[]>([]);
  const [workspace, setWorkspace] = useState<PaperTradingWorkspaceOut | null>(null);
  const [selectedAccountId, setSelectedAccountId] = useState("");
  const [activeWorkbenchPage, setActiveWorkbenchPage] =
    useState<WorkbenchPage>("account");
  const [accountMenuOpen, setAccountMenuOpen] = useState(false);

  const [loading, setLoading] = useState(true);
  const [workspaceLoading, setWorkspaceLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [creatingAccount, setCreatingAccount] = useState(false);
  const [editingAccount, setEditingAccount] = useState(false);
  const [deletingAccount, setDeletingAccount] = useState(false);
  const [creatingPortfolio, setCreatingPortfolio] = useState(false);
  const [deletingPortfolioId, setDeletingPortfolioId] = useState<string | null>(null);
  const [runningSingle, setRunningSingle] = useState(false);
  const [runningMulti, setRunningMulti] = useState(false);

  const [accountName, setAccountName] = useState("");
  const [apiKeyEnv, setApiKeyEnv] = useState("ALPACA_API_KEY");
  const [secretKeyEnv, setSecretKeyEnv] = useState("ALPACA_SECRET_KEY");
  const [baseUrl, setBaseUrl] = useState("https://paper-api.alpaca.markets");
  const [timeoutSeconds, setTimeoutSeconds] = useState(20);
  const workspaceTab = useWorkspaceTab();
  const workspaceActive = useWorkspaceActive();
  const [accountNotes, setAccountNotes] = useState("");

  const [portfolioName, setPortfolioName] = useState("");
  const [portfolioDescription, setPortfolioDescription] = useState("");
  const [portfolioStrategyIds, setPortfolioStrategyIds] = useState<string[]>([]);

  const [selectedPortfolioName, setSelectedPortfolioName] = useState("");
  const [selectedStrategyId, setSelectedStrategyId] = useState("");
  const [singleTradeDate, setSingleTradeDate] = useState(TODAY_INPUT_VALUE);
  const [multiTradeDate, setMultiTradeDate] = useState(TODAY_INPUT_VALUE);
  const [submitSingleOrders, setSubmitSingleOrders] = useState(false);
  const [submitMultiOrders, setSubmitMultiOrders] = useState(false);
  const [continueOnError, setContinueOnError] = useState(false);
  const [latestTradeDate, setLatestTradeDate] = useState<string | null>(null);
  const [reconciling, setReconciling] = useState(false);
  const [reconcilePreview, setReconcilePreview] = useState<PaperReconcileOut | null>(null);
  const [reconcileError, setReconcileError] = useState<string | null>(null);
  const [latestSingleRun, setLatestSingleRun] = useState<PaperTradingRunOut | null>(null);
  const [latestMultiRun, setLatestMultiRun] =
    useState<MultiStrategyPaperTradingRunOut | null>(null);

  const [accountError, setAccountError] = useState<string | null>(null);
  const [portfolioError, setPortfolioError] = useState<string | null>(null);
  const [executionError, setExecutionError] = useState<string | null>(null);
  const [editingAccountId, setEditingAccountId] = useState<string | null>(null);
  const [allocationDrafts, setAllocationDrafts] = useState<Record<string, string>>({});
  const [autoRunDrafts, setAutoRunDrafts] = useState<Record<string, boolean>>({});
  const [allocationErrors, setAllocationErrors] = useState<Record<string, string>>({});
  const [savingPortfolioId, setSavingPortfolioId] = useState<string | null>(null);
  const accountMenuRef = useRef<HTMLDivElement | null>(null);
  const workspaceRequestIdRef = useRef(0);
  const activeAccount = useRef("");
  const executionScope = useRef(0);
  const catalogRequestId = useRef(0);

  const activeStrategies = useMemo(
    () => strategies.filter((item) => item.status === "active"),
    [strategies]
  );
  const currentPortfolios = useMemo(
    () =>
      workspace && workspace.account.id === selectedAccountId
        ? workspace.portfolios ?? []
        : [],
    [selectedAccountId, workspace]
  );
  const currentAccount = useMemo(
    () => accounts.find((item) => item.id === selectedAccountId) ?? null,
    [accounts, selectedAccountId]
  );
  const displayedWorkspace = useMemo(
    () =>
      workspace && workspace.account.id === selectedAccountId
        ? workspace
        : null,
    [selectedAccountId, workspace]
  );
  const runnablePortfolios = useMemo(
    () => currentPortfolios.filter((item) => item.status === "active"),
    [currentPortfolios]
  );
  const isEditingAccount = Boolean(editingAccountId);

  const formatMoney = useCallback(
    (value?: number | null, currency = "USD") => {
      if (typeof value !== "number" || Number.isNaN(value)) {
        return "-";
      }
      return new Intl.NumberFormat(locale, {
        style: "currency",
        currency,
        maximumFractionDigits: 2,
      }).format(value);
    },
    [locale]
  );

  const formatSignedMoney = useCallback(
    (value?: number | null, currency = "USD") => {
      if (typeof value !== "number" || Number.isNaN(value)) {
        return "-";
      }
      const formatted = formatMoney(Math.abs(value), currency);
      if (formatted === "-") {
        return formatted;
      }
      return `${value > 0 ? "+" : value < 0 ? "-" : ""}${formatted}`;
    },
    [formatMoney]
  );

  const formatSignedPercent = useCallback((value?: number | null, digits = 2) => {
    if (typeof value !== "number" || Number.isNaN(value)) {
      return "-";
    }
    const formatted = formatPercent(Math.abs(value), digits);
    return `${value > 0 ? "+" : value < 0 ? "-" : ""}${formatted}`;
  }, []);

  const formatNumber = useCallback(
    (value?: number | null, digits = 2) => {
      if (typeof value !== "number" || Number.isNaN(value)) {
        return "-";
      }
      return value.toLocaleString(locale, {
        minimumFractionDigits: digits,
        maximumFractionDigits: digits,
      });
    },
    [locale]
  );

  const resetAccountForm = useCallback(() => {
    setEditingAccountId(null);
    setAccountName("");
    setApiKeyEnv("ALPACA_API_KEY");
    setSecretKeyEnv("ALPACA_SECRET_KEY");
    setBaseUrl("https://paper-api.alpaca.markets");
    setTimeoutSeconds(20);
    setAccountNotes("");
    setAccountError(null);
  }, []);

  const populateAccountForm = useCallback((account: PaperTradingAccountOut) => {
    setEditingAccountId(account.id);
    setAccountName(account.name);
    setApiKeyEnv(account.api_key_env);
    setSecretKeyEnv(account.secret_key_env);
    setBaseUrl(account.base_url);
    setTimeoutSeconds(Number(account.timeout_seconds || 20));
    setAccountNotes(account.notes || "");
    setAccountError(null);
  }, []);

  const refreshCatalog = useCallback(
    async (preferredAccountId?: string) => {
      const requestId = ++catalogRequestId.current;
      const [accountItems, strategyItems, latestTradeDatePayload] = await Promise.all([
        listPaperAccounts(),
        listStrategies(),
        getLatestPaperTradingTradeDate(),
      ]);

      if (requestId !== catalogRequestId.current) return;
      const storedAccountId =
        typeof window !== "undefined"
          ? window.localStorage.getItem(LAST_SELECTED_PAPER_ACCOUNT_KEY) || ""
          : "";
      if (!accountItems.length) window.localStorage.removeItem(LAST_SELECTED_PAPER_ACCOUNT_KEY);
      const preferredStrategy = strategyItems.find(
        (item) => item.status === "active"
      );

      setAccounts(accountItems);
      setStrategies(strategyItems);
      setSelectedAccountId((current) =>
        [preferredAccountId, current, storedAccountId].find((id) => accountItems.some((item) => item.id === id))
        ?? accountItems[0]?.id ?? ""
      );
      setSelectedStrategyId(
        (current) => current || preferredStrategy?.id || strategyItems[0]?.id || ""
      );
      setLatestTradeDate(latestTradeDatePayload.latest_trade_date || null);

      if (latestTradeDatePayload.latest_trade_date) {
        setSingleTradeDate((current) =>
          current === TODAY_INPUT_VALUE ? latestTradeDatePayload.latest_trade_date || current : current
        );
        setMultiTradeDate((current) =>
          current === TODAY_INPUT_VALUE ? latestTradeDatePayload.latest_trade_date || current : current
        );
      }
    },
    []
  );

  const refreshWorkspace = useCallback(
    async (
      accountId: string,
      options?: { silent?: boolean }
    ) => {
      if (accountId !== activeAccount.current) return;
      const requestId = ++workspaceRequestIdRef.current;
      if (!accountId) {
        setWorkspace(null);
        return;
      }

      try {
        if (!options?.silent) {
          setWorkspaceLoading(true);
        }
        setError(null);
        const payload = await getPaperAccountWorkspace(accountId);
        if (requestId !== workspaceRequestIdRef.current) {
          return;
        }
        setWorkspace(payload);
      } catch (err: any) {
        if (requestId !== workspaceRequestIdRef.current) {
          return;
        }
        setError(
          err?.message ||
            txt(
              "加载 Paper Trading 工作台失败，请检查账户配置或后端日志。",
              "Failed to load the paper trading workspace. Check the account setup or backend logs."
          )
        );
      } finally {
        if (requestId === workspaceRequestIdRef.current) {
          setWorkspaceLoading(false);
        }
      }
    },
    [txt]
  );

  const handleSelectAccount = useCallback(
    (accountId: string) => {
      setSelectedAccountId(accountId);
      setAccountMenuOpen(false);
    },
    []
  );

  useEffect(() => {
    let cancelled = false;

    void (async () => {
      try {
        await refreshCatalog();
      } catch (err: any) {
        if (!cancelled) {
          setError(
            err?.message ||
              txt(
                "初始化 Paper Trading 工作台失败。",
                "Failed to initialize the paper trading workspace."
              )
          );
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [refreshCatalog, txt]);

  useEffect(() => {
    ++workspaceRequestIdRef.current;
    activeAccount.current = selectedAccountId;
    if (workspaceActive) void refreshWorkspace(selectedAccountId);
  }, [refreshWorkspace, selectedAccountId, workspaceActive]);

  useEffect(() => {
    if (!workspaceActive || !selectedAccountId || typeof window === "undefined") {
      return;
    }

    const handleVisibilityChange = () => {
      if (document.visibilityState !== "visible") {
        return;
      }
      void refreshWorkspace(selectedAccountId, { silent: true });
    };

    const intervalId = window.setInterval(() => {
      if (document.visibilityState !== "visible") {
        return;
      }
      void refreshWorkspace(selectedAccountId, { silent: true });
    }, LIVE_WORKSPACE_REFRESH_MS);

    document.addEventListener("visibilitychange", handleVisibilityChange);

    return () => {
      window.clearInterval(intervalId);
      document.removeEventListener("visibilitychange", handleVisibilityChange);
    };
  }, [refreshWorkspace, selectedAccountId, workspaceActive]);

  useEffect(() => {
    if (selectedAccountId) window.localStorage.setItem(LAST_SELECTED_PAPER_ACCOUNT_KEY, selectedAccountId);
  }, [selectedAccountId]);

  useEffect(() => {
    if (!accountMenuOpen) {
      return;
    }

    const handlePointerDown = (event: MouseEvent) => {
      if (!accountMenuRef.current?.contains(event.target as Node)) {
        setAccountMenuOpen(false);
      }
    };

    window.addEventListener("mousedown", handlePointerDown);
    return () => {
      window.removeEventListener("mousedown", handlePointerDown);
    };
  }, [accountMenuOpen]);

  useEffect(() => {
    setAllocationDrafts({});
    setAutoRunDrafts({});
    setAllocationErrors({});
    setSavingPortfolioId(null);
  }, [selectedAccountId]);

  useEffect(() => {
    if (!runnablePortfolios.length) {
      setSelectedPortfolioName("");
      return;
    }
    setSelectedPortfolioName((current) =>
      runnablePortfolios.some((item) => item.name === current)
        ? current
        : runnablePortfolios[0]?.name || ""
    );
  }, [runnablePortfolios]);

  useEffect(() => {
    if (!activeStrategies.length) {
      setSelectedStrategyId("");
      return;
    }
    setSelectedStrategyId((current) =>
      activeStrategies.some((item) => item.id === current)
        ? current
        : activeStrategies[0]?.id || ""
    );
  }, [activeStrategies]);

  const handleRefreshClick = async () => {
    await refreshCatalog(selectedAccountId);
    if (selectedAccountId) {
      await refreshWorkspace(selectedAccountId);
    }
  };

  const handleSaveAccount = async (event: FormEvent) => {
    event.preventDefault();
    setAccountError(null);

    const basePayload: PaperTradingAccountUpdate = {
      name: accountName.trim(),
      api_key_env: apiKeyEnv.trim(),
      secret_key_env: secretKeyEnv.trim(),
      base_url: baseUrl.trim(),
      timeout_seconds: Number(timeoutSeconds),
      notes: accountNotes.trim() || null,
      status: "active",
    };

    if (!basePayload.name) {
      setAccountError(txt("请输入账户名称", "Please enter an account name"));
      return;
    }

    try {
      if (isEditingAccount && editingAccountId) {
        setEditingAccount(true);
      } else {
        setCreatingAccount(true);
      }
      const saved = isEditingAccount && editingAccountId
        ? await updatePaperAccount(editingAccountId, basePayload)
        : await createPaperAccount({
            ...basePayload,
            broker: "alpaca",
            mode: "paper",
          } satisfies PaperTradingAccountCreate);
      await refreshCatalog(saved.id);
      await refreshWorkspace(saved.id);
      if (isEditingAccount) {
        populateAccountForm(saved);
      } else {
        workspaceTab?.dirty("form", false);
    resetAccountForm();
      }
    } catch (err: any) {
      setAccountError(
        err?.message ||
          (isEditingAccount
            ? txt("更新 Paper Account 失败", "Failed to update the paper account")
            : txt("创建 Paper Account 失败", "Failed to create the paper account"))
      );
    } finally {
      setCreatingAccount(false);
      setEditingAccount(false);
    }
  };

  const handleDeleteAccount = async () => {
    if (!selectedAccountId) {
      return;
    }

    const account = accounts.find((item) => item.id === selectedAccountId);
    const confirmed = await confirm(
      txt(
        `确认删除账户 "${account?.name || selectedAccountId}" 吗？它下面的 portfolios 和 allocations 也会一起删除。`,
        `Delete account "${account?.name || selectedAccountId}"? Its portfolios and allocations will be deleted as well.`
      )
    );
    if (!confirmed) {
      return;
    }

    try {
      setDeletingAccount(true);
      await deletePaperAccount(selectedAccountId);
      if (editingAccountId === selectedAccountId) {
        workspaceTab?.dirty("form", false);
    resetAccountForm();
      }
      const remainingAccounts = accounts.filter((item) => item.id !== selectedAccountId);
      const nextAccountId = remainingAccounts[0]?.id || "";
      await refreshCatalog(nextAccountId);
      if (nextAccountId) {
        await refreshWorkspace(nextAccountId);
      } else {
        setWorkspace(null);
      }
    } catch (err: any) {
      setError(
        err?.message ||
          txt("删除 Paper Account 失败", "Failed to delete the paper account")
      );
    } finally {
      setDeletingAccount(false);
    }
  };

  const handleEditAccount = () => {
    if (!currentAccount) {
      return;
    }
    setActiveWorkbenchPage("account");
    populateAccountForm(currentAccount);
  };

  const handleCancelAccountEdit = () => {
    workspaceTab?.dirty("form", false);
    resetAccountForm();
  };

  const handleCreatePortfolio = async (event: FormEvent) => {
    event.preventDefault();
    setPortfolioError(null);

    if (!selectedAccountId) {
      setPortfolioError(
        txt("请先选择一个账户", "Please select an account first")
      );
      return;
    }

    const payload: StrategyPortfolioCreate = {
      paper_account_id: selectedAccountId,
      name: portfolioName.trim(),
      description: portfolioDescription.trim() || null,
      strategy_ids: portfolioStrategyIds,
    };

    if (!payload.name) {
      setPortfolioError(txt("请输入 portfolio 名称", "Please enter a portfolio name"));
      return;
    }

    try {
      setCreatingPortfolio(true);
      const saved = await createStrategyPortfolio(payload);
      await refreshWorkspace(selectedAccountId);
      workspaceTab?.dirty("form", false);
      setPortfolioName("");
      setPortfolioDescription("");
      setPortfolioStrategyIds([]);
      setSelectedPortfolioName(saved.name);
    } catch (err: any) {
      setPortfolioError(
        err?.message ||
          txt("创建 portfolio 失败", "Failed to create the portfolio")
      );
    } finally {
      setCreatingPortfolio(false);
    }
  };

  const handleDeletePortfolio = async (portfolio: StrategyPortfolioWorkspaceOut) => {
    const confirmed = await confirm(
      txt(
        `确认删除 portfolio "${portfolio.name}" 吗？它下面的 allocations 会一起删除。`,
        `Delete portfolio "${portfolio.name}"? Its allocations will be deleted as well.`
      )
    );
    if (!confirmed) {
      return;
    }

    try {
      setDeletingPortfolioId(portfolio.id);
      await deleteStrategyPortfolio(portfolio.id);
      await refreshWorkspace(selectedAccountId);
    } catch (err: any) {
      setError(
        err?.message ||
          txt("删除 portfolio 失败", "Failed to delete the portfolio")
      );
    } finally {
      setDeletingPortfolioId(null);
    }
  };

  const handleRunSingle = async (event: FormEvent) => {
    event.preventDefault();
    setExecutionError(null);

    const scope = executionScope.current;
    if (!currentAccount || !runnablePortfolios.some(p => p.name === selectedPortfolioName && p.paper_account_id === selectedAccountId)) {
      setExecutionError(
        txt("请先选择一个 portfolio", "Please choose a portfolio first")
      );
      return;
    }
    if (!selectedStrategyId) {
      setExecutionError(
        txt("请先选择一个策略", "Please choose a strategy first")
      );
      return;
    }

    if (submitSingleOrders && (liveExecutionBlocked || !await confirmSubmission(currentAccount.name, singleTradeDate, false) || executionScope.current !== scope)) return;
    const payload: PaperTradingRunRequest = {
      strategy_id: selectedStrategyId,
      trade_date: singleTradeDate,
      portfolio_name: selectedPortfolioName,
      submit_orders: submitSingleOrders,
    };

    try {
      setRunningSingle(true);
      const result = await createPaperTradingRun(payload);
      if (executionScope.current !== scope) return;
      setLatestSingleRun(result);
      await refreshWorkspace(selectedAccountId);
    } catch (err: any) {
      if (executionScope.current !== scope) return;
      setExecutionError(
        err?.message ||
          txt("发起单策略运行失败", "Failed to start the single-strategy run")
      );
    } finally {
      if (executionScope.current === scope) setRunningSingle(false);
    }
  };

  useEffect(() => {
    ++executionScope.current;
    setSubmitSingleOrders(false);
    setSubmitMultiOrders(false);
    setRunningSingle(false);
    setRunningMulti(false);
    setLatestSingleRun(null);
    setLatestMultiRun(null);
    setExecutionError(null);
    setReconcilePreview(null);
    setReconcileError(null);
    setReconciling(false);
  }, [selectedAccountId, selectedPortfolioName]);

  const handleReconcile = async (apply: boolean) => {
    if (!selectedAccountId) return;
    const scope = executionScope.current;
    setReconciling(true);
    setReconcileError(null);
    try {
      const result = await reconcilePaperAccount(selectedAccountId, apply);
      if (executionScope.current !== scope) return;
      setReconcilePreview(result);
      if (apply) await refreshWorkspace(selectedAccountId);
    } catch (error) {
      if (executionScope.current !== scope) return;
      setReconcileError(error instanceof Error ? error.message : txt("对账失败", "Reconciliation failed"));
    } finally { if (executionScope.current === scope) setReconciling(false); }
  };

  const handleRunMulti = async () => {
    setExecutionError(null);

    const scope = executionScope.current;
    if (!currentAccount || !runnablePortfolios.some(p => p.name === selectedPortfolioName && p.paper_account_id === selectedAccountId)) {
      setExecutionError(
        txt("请先选择一个 portfolio", "Please choose a portfolio first")
      );
      return;
    }

    if (submitMultiOrders && (liveExecutionBlocked || !await confirmSubmission(currentAccount.name, multiTradeDate, true) || executionScope.current !== scope)) return;
    const payload: MultiStrategyPaperTradingRunRequest = {
      trade_date: multiTradeDate,
      portfolio_name: selectedPortfolioName,
      submit_orders: submitMultiOrders,
      continue_on_error: continueOnError,
    };

    try {
      setRunningMulti(true);
      const result = await createMultiStrategyPaperTradingRun(payload);
      if (executionScope.current !== scope) return;
      setLatestMultiRun(result);
      await refreshWorkspace(selectedAccountId);
    } catch (err: any) {
      if (executionScope.current !== scope) return;
      setExecutionError(
        err?.message ||
          txt("发起多策略调度失败", "Failed to start the multi-strategy run")
      );
    } finally {
      if (executionScope.current === scope) setRunningMulti(false);
    }
  };

  const brokerAccount = displayedWorkspace?.broker_account;
  const brokerCurrency = brokerAccount?.currency || "USD";
  const portfolioHistory = displayedWorkspace?.portfolio_history || null;
  const brokerIsolation = displayedWorkspace?.broker_isolation || null;
  const ledgerSync = displayedWorkspace?.ledger_sync;
  const reconciliationReport = reconcilePreview ?? ledgerSync;
  const ledgerSyncFailed = Boolean(reconcileError || ledgerSync?.status === "failed");
  const liveExecutionBlocked = ledgerSyncFailed || displayedWorkspace?.ledger_sync?.status !== "ok" || displayedWorkspace?.ledger_sync?.isolation_status === "blocked" || brokerIsolation?.status === "blocked";
  const confirmSubmission = (account: string, date: string, multi: boolean) => {
    const strategy = multi ? txt("多策略", "Multi-strategy") : activeStrategies.find(item => item.id === selectedStrategyId)?.name;
    return confirm(txt(
      `确认提交至 Alpaca 模拟账户「${account}」？组合「${selectedPortfolioName}」 · ${strategy} · ${date}`,
      `Submit to Alpaca paper account “${account}”? Portfolio “${selectedPortfolioName}” · ${strategy} · ${date}`
    ));
  };
  const liveOpenPnL = useMemo(
    () =>
      (displayedWorkspace?.positions || []).reduce(
        (sum, item) => sum + (typeof item.unrealized_pl === "number" ? item.unrealized_pl : 0),
        0
      ),
    [displayedWorkspace?.positions]
  );
  const liveOpenCostBasis = useMemo(
    () =>
      (displayedWorkspace?.positions || []).reduce(
        (sum, item) => sum + (typeof item.cost_basis === "number" ? item.cost_basis : 0),
        0
      ),
    [displayedWorkspace?.positions]
  );
  const liveMarketValue = useMemo(
    () =>
      (displayedWorkspace?.positions || []).reduce(
        (sum, item) => sum + (typeof item.market_value === "number" ? item.market_value : 0),
        0
      ),
    [displayedWorkspace?.positions]
  );
  const liveOpenReturnPct =
    liveOpenCostBasis > 0 ? liveOpenPnL / liveOpenCostBasis : null;
  const liveDailyPnL =
    typeof brokerAccount?.equity === "number" && typeof brokerAccount?.last_equity === "number"
      ? brokerAccount.equity - brokerAccount.last_equity
      : null;
  const liveDailyReturnPct =
    typeof brokerAccount?.equity === "number" &&
    typeof brokerAccount?.last_equity === "number" &&
    brokerAccount.last_equity > 0
      ? (brokerAccount.equity / brokerAccount.last_equity) - 1
      : null;

  const getAllocationDraftKey = useCallback(
    (portfolioId: string, strategyId: string) => `${portfolioId}:${strategyId}`,
    []
  );

  const getAllocationDraftValue = useCallback(
    (portfolioId: string, strategyId: string, allocationPct: number) => {
      const key = getAllocationDraftKey(portfolioId, strategyId);
      return allocationDrafts[key] ?? allocationPercentInput(allocationPct);
    },
    [allocationDrafts, getAllocationDraftKey]
  );

  const handleAllocationDraftChange = (
    portfolioId: string,
    strategyId: string,
    value: string
  ) => {
    const key = getAllocationDraftKey(portfolioId, strategyId);
    setAllocationDrafts((current) => ({
      ...current,
      [key]: value,
    }));
    setAllocationErrors((current) => ({
      ...current,
      [portfolioId]: "",
    }));
  };

  const getAutoRunDraftValue = useCallback(
    (portfolioId: string, strategyId: string, autoRunEnabled: boolean) => {
      const key = getAllocationDraftKey(portfolioId, strategyId);
      return autoRunDrafts[key] ?? autoRunEnabled;
    },
    [autoRunDrafts, getAllocationDraftKey]
  );

  const handleAutoRunDraftChange = (
    portfolioId: string,
    strategyId: string,
    value: boolean
  ) => {
    const key = getAllocationDraftKey(portfolioId, strategyId);
    setAutoRunDrafts((current) => ({
      ...current,
      [key]: value,
    }));
    setAllocationErrors((current) => ({
      ...current,
      [portfolioId]: "",
    }));
  };

  const getPortfolioDraftTotal = useCallback(
    (portfolio: StrategyPortfolioWorkspaceOut) =>
      portfolio.strategies.reduce((sum, item) => {
        const rawValue = getAllocationDraftValue(portfolio.id, item.strategy_id, item.allocation_pct);
        const parsed = Number(rawValue);
        return sum + (Number.isFinite(parsed) ? parsed : 0);
      }, 0),
    [getAllocationDraftValue]
  );

  const getPortfolioAutoRunEnabledCount = useCallback(
    (portfolio: StrategyPortfolioWorkspaceOut) =>
      portfolio.strategies.reduce(
        (count, item) =>
          count +
          (getAutoRunDraftValue(portfolio.id, item.strategy_id, item.auto_run_enabled) ? 1 : 0),
        0
      ),
    [getAutoRunDraftValue]
  );

  const handleSavePortfolioAllocations = async (
    portfolio: StrategyPortfolioWorkspaceOut
  ) => {
    const draftTotalPct = getPortfolioDraftTotal(portfolio);
    if (draftTotalPct > 100.0001) {
      setAllocationErrors((current) => ({
        ...current,
        [portfolio.id]: txt(
          `当前总配比为 ${draftTotalPct.toFixed(2)}%，不能超过 100%。`,
          `The current total allocation is ${draftTotalPct.toFixed(2)}%, which cannot exceed 100%.`
        ),
      }));
      return;
    }

    try {
      setSavingPortfolioId(portfolio.id);
      setAllocationErrors((current) => ({
        ...current,
        [portfolio.id]: "",
      }));

      for (const item of portfolio.strategies) {
        const rawValue = getAllocationDraftValue(portfolio.id, item.strategy_id, item.allocation_pct);
        const parsed = Number(rawValue);
        if (!Number.isFinite(parsed) || parsed < 0 || parsed > 100) {
          throw new Error(
            txt(
              `策略 ${item.strategy_name} 的配比必须在 0 到 100 之间。`,
              `Allocation for ${item.strategy_name} must be between 0 and 100.`
            )
          );
        }

        await upsertStrategyAllocation({
          strategy_id: item.strategy_id,
          portfolio_name: portfolio.name,
          allocation_pct: parsed / 100,
          capital_base: item.capital_base ?? null,
          allow_fractional: item.allow_fractional,
          auto_run_enabled: portfolio.status === "draft" ? false : getAutoRunDraftValue(
            portfolio.id,
            item.strategy_id,
            item.auto_run_enabled
          ),
          notes: item.notes ?? null,
          status: portfolio.status === "draft" ? "draft" : item.allocation_status,
        });
      }

      setAllocationDrafts((current) => {
        const next = { ...current };
        for (const item of portfolio.strategies) {
          delete next[getAllocationDraftKey(portfolio.id, item.strategy_id)];
        }
        return next;
      });
      setAutoRunDrafts((current) => {
        const next = { ...current };
        for (const item of portfolio.strategies) {
          delete next[getAllocationDraftKey(portfolio.id, item.strategy_id)];
        }
        return next;
      });
      await refreshWorkspace(selectedAccountId);
    } catch (err: any) {
      setAllocationErrors((current) => ({
        ...current,
        [portfolio.id]:
          err?.message ||
          txt("保存 portfolio 资金配比失败", "Failed to save portfolio allocations"),
      }));
    } finally {
      setSavingPortfolioId(null);
    }
  };

  return (
    <AppShell
      title={txt("Paper Trading 账户工作台", "Paper Trading Account Workbench")}
      subtitle={txt(
        "围绕 Alpaca paper account 查看账户状态、挂接的 portfolios、收益、持仓、订单和本地交易明细，并支持快速切换账户。",
        "View Alpaca paper account status, attached portfolios, returns, positions, orders, and local trade history from one workspace."
      )}
      actions={
        <>
          <Button variant="secondary" type="button" onClick={() => void handleRefreshClick()} className={surface.headerButton}>
            {txt("刷新", "Refresh")}
          </Button>
          {activeWorkbenchPage !== "portfolios" ? <WorkspaceDialog triggerLabel={txt("账户与风险", "Account & Risk")} title={txt("账户与风险", "Account & Risk")}>
            <ContextStack>
              <ContextGroup title={currentAccount?.name || txt("账户概览", "Account Overview")}>
                <ContextStats>
                  <ContextStat label={txt("账户", "Accounts")} value={accounts.length} />
                  <ContextStat label="Portfolios" value={currentPortfolios.length} />
                  <ContextStat label={txt("可运行", "Runnable")} value={runnablePortfolios.length} />
                  <ContextStat label={txt("可分配策略", "Strategies")} value={activeStrategies.length} />
                </ContextStats>
              </ContextGroup>
              <ContextGroup title={txt("券商状态", "Broker Status")}>
                <ContextStats>
                  <ContextStat label={txt("同步", "Sync")} value={displayedWorkspace?.broker_sync.status || "-"} />
                  <ContextStat label={txt("市场", "Market")} value={displayedWorkspace?.broker_clock?.is_open ? txt("开市", "Open") : txt("休市", "Closed")} />
                  <ContextStat label={txt("购买力", "Buying Power")} value={formatMoney(brokerAccount?.buying_power, brokerCurrency)} />
                  <ContextStat label={txt("持仓", "Positions")} value={displayedWorkspace?.positions.length || 0} />
                </ContextStats>
              </ContextGroup>
              {brokerIsolation && brokerIsolation.status !== "clean" ? (
                <ContextNote tone="warning">
                  {txt(
                    `检测到 ${brokerIsolation.warnings.length} 条券商隔离警告；高风险操作仍保留在主工作区。`,
                    `${brokerIsolation.warnings.length} broker-isolation warnings detected. High-risk actions remain visible in the main workspace.`
                  )}
                </ContextNote>
              ) : (
                <ContextNote>
                  {txt(
                    "这里只汇总账户与风险状态，不会隐藏或代替主区的券商操作和安全警告。",
                    "This dialog summarizes account and risk state without hiding or replacing broker actions and safety warnings in the main workspace."
                  )}
                </ContextNote>
              )}
              <ContextLinks>
                <ContextLink href="/strategies">{txt("策略库", "Strategy Library")}</ContextLink>
                <ContextLink href="/backtests">{txt("回测工作台", "Backtest Workbench")}</ContextLink>
              </ContextLinks>
            </ContextStack>
          </WorkspaceDialog> : null}
        </>
      }
    >
      {loading ? <div className={surface.panel}>{txt("加载中...", "Loading...")}</div> : null}
      {error ? <div className={surface.surface1}>{error}</div> : null}

      {!loading && accounts.length === 0 ? (
        <div className={surface.emptyHero}>
          <div className={surface.surface2}>
            <div className={surface.eyebrow}>{txt("从账户开始", "Start From Accounts")}</div>
            <h2 className={surface.heroTitle}>
              {txt("先接入一套 Alpaca paper account", "Connect an Alpaca paper account first")}
            </h2>
            <p className={surface.heroBody}>
              {txt(
                "新工作台不再自动创建 default 账户或 default portfolio。你创建的每个账户和 portfolio 都是显式数据，也都可以删除。",
                "The new workspace no longer auto-creates default accounts or portfolios. Every account and portfolio is explicit and deletable."
              )}
            </p>
          </div>

          <form onSubmit={handleSaveAccount} className={surface.formCard}>
            <div className={surface.sectionTitleRow}>
              <h3 className={surface.sectionTitle}>{txt("创建 Paper Account", "Create Paper Account")}</h3>
              <Badge tone="info">Alpaca</Badge>
            </div>
            <label className={surface.field}>
              <span className={surface.fieldLabel}>{txt("账户名", "Account Name")}</span>
              <input
                value={accountName}
                onChange={(event) => setAccountName(event.target.value)}
                placeholder={txt("例如 us-paper-main", "For example us-paper-main")}
                className={surface.input}
              />
            </label>
            <label className={surface.field}>
              <span className={surface.fieldLabel}>{txt("API Key 环境变量", "API Key Env")}</span>
              <input
                value={apiKeyEnv}
                onChange={(event) => setApiKeyEnv(event.target.value)}
                placeholder="ALPACA_KEY_1"
                className={surface.input}
              />
            </label>
            <label className={surface.field}>
              <span className={surface.fieldLabel}>{txt("Secret Key 环境变量", "Secret Key Env")}</span>
              <input
                value={secretKeyEnv}
                onChange={(event) => setSecretKeyEnv(event.target.value)}
                placeholder="ALPACA_SECRET_1"
                className={surface.input}
              />
            </label>
            <label className={surface.field}>
              <span className={surface.fieldLabel}>{txt("Base URL", "Base URL")}</span>
              <input
                value={baseUrl}
                onChange={(event) => setBaseUrl(event.target.value)}
                placeholder="https://paper-api.alpaca.markets"
                className={surface.input}
              />
            </label>
            <label className={surface.field}>
              <span className={surface.fieldLabel}>{txt("超时秒数", "Timeout Seconds")}</span>
              <input
                value={timeoutSeconds}
                onChange={(event) => setTimeoutSeconds(Number(event.target.value))}
                type="number"
                min="1"
                step="1"
                className={surface.input}
              />
            </label>
            <label className={surface.field}>
              <span className={surface.fieldLabel}>{txt("备注", "Notes")}</span>
              <textarea
                value={accountNotes}
                onChange={(event) => setAccountNotes(event.target.value)}
                rows={3}
                className={surface.surface3}
              />
            </label>
            {accountError ? <div className={surface.errorText}>{accountError}</div> : null}
            <Button variant="primary" type="submit" disabled={creatingAccount} className={surface.primaryButton}>
              {creatingAccount
                ? txt("创建中...", "Creating...")
                : txt("创建账户", "Create Account")}
            </Button>
          </form>
        </div>
      ) : null}

      {!loading && accounts.length > 0 ? (
        <div className={surface.surface4}>
          <section className={surface.heroPanel} aria-label={txt("本地账本对账", "Local ledger reconciliation")}>
            <h2>{txt("本地账本对账", "Local ledger reconciliation")}</h2>
            <p>{txt("读取券商数据不会更新本地成交账本。对账只读取券商并同步本地记录，不下单或撤单。", "Fetching broker data does not update the local fill ledger. Reconciliation reads the broker and updates local records without placing or canceling orders.")}</p>
            <div className={surface.toolbarActions}>
              <Badge className={surface.executionBadge} tone={!ledgerSyncFailed && ledgerSync?.status === "ok" ? "success" : "warning"}>
                {ledgerSyncFailed ? txt("同步失败，已阻止新单", "Synchronization failed; new orders blocked") : ledgerSync?.status === "ok" ? txt("账本已同步", "Ledger synchronized") : txt("账本待同步", "Ledger needs synchronization")}
              </Badge>
              <span>{txt("最近成功", "Last success")}: {displayedWorkspace?.ledger_sync?.last_success_at ? formatDateTime(displayedWorkspace.ledger_sync.last_success_at, locale) : "—"}</span>
              <span>{txt("未终态订单", "Unsettled orders")}: {displayedWorkspace?.ledger_sync?.pending_order_count ?? "—"}</span>
              <Button variant="secondary" disabled={reconciling} onClick={() => void handleReconcile(false)}>{txt("预览对账差异", "Preview reconciliation")}</Button>
              <Button variant="secondary" disabled={reconciling} onClick={() => void handleReconcile(true)}>{txt("同步本地账本", "Synchronize local ledger")}</Button>
            </div>
            {reconciliationReport?.isolation_status === "blocked" ? <p className={surface.warningStrip}>{txt("新单已阻止：存在持仓差异或待确认提交", "New orders blocked: position differences or unconfirmed submissions")}</p> : null}
            {reconcileError || displayedWorkspace?.ledger_sync?.error ? <p role="alert">{reconcileError || displayedWorkspace?.ledger_sync?.error}</p> : null}
            {reconciliationReport ? <div aria-live="polite">
              {reconcilePreview ? <p>{reconcilePreview.applied ? txt("本地同步完成", "Local synchronization completed") : txt("预览完成，未写入", "Preview completed, no records written")}: {reconcilePreview.changed_orders.length} {txt("笔订单变化", "order changes")}</p> : null}
              {reconciliationReport.changed_orders.map(order => <p key={order.order_id}>{order.symbol}: {order.before} → {order.after} ({order.filled_qty})</p>)}
              {reconciliationReport.position_differences.map(position => <p key={position.symbol}>{position.symbol}: {txt("本地 / 券商", "Local / broker")} {position.local_qty} / {position.broker_qty}</p>)}
              {reconciliationReport.warnings.map(warning => <p key={warning}>{warning}</p>)}
            </div> : null}
          </section>
          <section className={surface.heroPanel}>
            <div className={surface.toolbarRow}>
              <div>
                <div className={surface.eyebrow}>{txt("当前账户", "Current Account")}</div>
                <h2 className={surface.sectionHeroTitle}>
                  {currentAccount?.name || displayedWorkspace?.account.name || "-"}
                </h2>
                <p className={surface.heroMeta}>
                  {txt("支持切换账户、查看实时账户状态和本地工作台数据。", "Switch accounts and inspect both live broker data and local workspace records.")}
                </p>
              </div>
              <div className={surface.toolbarActions}>
                <Badge tone={displayedWorkspace?.broker_sync.status === "ok" ? "success" : "warning"}>
                  {displayedWorkspace?.broker_sync.status === "ok"
                    ? txt("券商数据已读取", "Broker data fetched")
                    : txt("券商读取失败", "Broker fetch failed")}
                </Badge>
                {displayedWorkspace?.broker_sync.fetched_at ? (
                  <span className={surface.mutedText}>
                    {txt("最近读取", "Last fetched")} {formatDateTime(displayedWorkspace.broker_sync.fetched_at, locale)}
                  </span>
                ) : null}
                <span className={surface.mutedText}>
                  {txt("市场价格与收益每 15 秒自动刷新", "Market prices and P/L refresh every 15 seconds")}
                </span>
                <div className={surface.accountSwitcherWrap} ref={accountMenuRef}>
                  <Button variant="secondary"
                    type="button"
                    onClick={() => setAccountMenuOpen((current) => !current)}
                    className={surface.accountMenuButtonBase} style={accountMenuButtonStyle(accountMenuOpen)}
                  >
                    <span className={surface.accountMenuButtonText}>
                      {currentAccount?.name || txt("暂无账户", "No accounts yet")}
                    </span>
                    <span className={surface.accountMenuChevronBase} style={accountMenuChevronStyle(accountMenuOpen)}>▾</span>
                  </Button>
                  {accountMenuOpen ? (
                    <div className={surface.accountMenuList}>
                      {accounts.length === 0 ? (
                        <div className={surface.accountMenuEmpty}>
                          {txt("暂无账户", "No accounts yet")}
                        </div>
                      ) : (
                        accounts.map((item) => (
                          <Button variant="secondary"
                            key={item.id}
                            type="button"
                            onClick={() => handleSelectAccount(item.id)}
                            className={surface.accountMenuItemBase} style={accountMenuItemStyle(item.id === selectedAccountId)}
                          >
                            {item.name}
                          </Button>
                        ))
                      )}
                    </div>
                  ) : null}
                </div>
                <Button variant="secondary"
                  type="button"
                  onClick={handleEditAccount}
                  className={surface.primaryButton}
                >
                  {txt("编辑账户", "Edit Account")}
                </Button>
                <Button variant="danger"
                  type="button"
                  onClick={() => void handleDeleteAccount()}
                  disabled={deletingAccount}
                  className={surface.dangerButton}
                >
                  {deletingAccount
                    ? txt("删除中...", "Deleting...")
                    : txt("删除账户", "Delete Account")}
                </Button>
              </div>
            </div>
            {displayedWorkspace?.broker_sync.error ? (
              <div className={surface.warningStrip}>{displayedWorkspace.broker_sync.error}</div>
            ) : null}
          </section>

          <section className={surface.workbenchSwitchBar}>
            <Button variant="secondary"
              type="button"
              onClick={() => setActiveWorkbenchPage("account")}
              className={surface.workbenchPageButtonBase} style={workbenchPageButtonStyle(activeWorkbenchPage === "account")}
            >
              {txt("账户概览", "Account Overview")}
            </Button>
            <Button variant="secondary"
              type="button"
              onClick={() => setActiveWorkbenchPage("portfolios")}
              className={surface.workbenchPageButtonBase} style={workbenchPageButtonStyle(activeWorkbenchPage === "portfolios")}
            >
              {txt("Portfolio 管理", "Portfolio Management")}
            </Button>
          </section>

          {activeWorkbenchPage === "account" ? (
            <>
              <section className={surface.metricGrid}>
                <MetricCard

                  label={txt("账户权益", "Account Equity")}
                  value={formatMoney(brokerAccount?.equity, brokerCurrency)}
                  hint={txt("来自 Alpaca 实时账户的 equity。", "Live equity from the Alpaca account.")}
                />
                <MetricCard

                  label={txt("实时浮盈", "Live Unrealized P/L")}
                  value={formatSignedMoney(liveOpenPnL, brokerCurrency)}
                  hint={txt(
                    `按当前市场价格汇总全部持仓的未实现盈亏。当前收益率 ${formatSignedPercent(liveOpenReturnPct, 2)}。`,
                    `Aggregated unrealized P/L across all open positions at current market prices. Current return ${formatSignedPercent(liveOpenReturnPct, 2)}.`
                  )}
                />
                <MetricCard

                  label={txt("今日权益变化", "Today's Equity Change")}
                  value={formatSignedMoney(liveDailyPnL, brokerCurrency)}
                  hint={txt(
                    `相对上一笔 equity 快照的账户级变化，当前为 ${formatSignedPercent(liveDailyReturnPct, 2)}。`,
                    `Account-level change versus the last equity snapshot, currently ${formatSignedPercent(liveDailyReturnPct, 2)}.`
                  )}
                />
                <MetricCard

                  label={txt("实时持仓市值", "Live Position Value")}
                  value={formatMoney(liveMarketValue, brokerCurrency)}
                  hint={txt(
                    "按 Alpaca 当前市场价格计算的全部持仓市值。",
                    "Combined market value of all open positions using current Alpaca prices."
                  )}
                />
                <MetricCard

                  label={txt("可用现金", "Cash")}
                  value={formatMoney(brokerAccount?.cash, brokerCurrency)}
                  hint={txt("可用现金会直接影响后续 paper order 的可执行性。", "Available cash directly affects what can be submitted next.")}
                />
                <MetricCard

                  label={txt("Buying Power", "Buying Power")}
                  value={formatMoney(brokerAccount?.buying_power, brokerCurrency)}
                  hint={txt("当前账户 buying power。", "Current account buying power.")}
                />
                <MetricCard

                  label={txt("当前 portfolios", "Current Portfolios")}
                  value={String(displayedWorkspace?.stats.portfolio_count || 0)}
                  hint={txt("这是当前账户下挂接的 portfolio 数量。", "Number of portfolios attached to this account.")}
                />
              </section>

              <section className={surface.panel}>
                <div className={surface.sectionTitleRow}>
                  <div>
                    <h3 className={surface.sectionTitle}>{txt("账户资金变动", "Account Equity History")}</h3>
                    <p className={surface.sectionSubtitle}>
                      {portfolioHistory?.range_label === "SINCE_INCEPTION"
                        ? txt("从账户创建至今的 Alpaca 账户资金变化。", "Alpaca account equity from account creation through now.")
                        : txt("账户创建已超过一年，当前展示最近一年的资金变化。", "The account is older than one year, so this chart shows the most recent year.")}
                    </p>
                  </div>
                  {portfolioHistory ? (
                    <div className={surface.chartSummary}>
                      <div className={surface.chartHeadline}>
                        {formatMoney(portfolioHistory.end_value, brokerCurrency)}
                      </div>
                      <div
                        className={surface.inline1} style={{ color: portfolioHistory.absolute_change >= 0 ? "var(--success)" : "var(--danger)" }}
                      >
                        {portfolioHistory.absolute_change >= 0 ? "+" : ""}
                        {formatMoney(portfolioHistory.absolute_change, brokerCurrency)} ·{" "}
                        {formatPercent(portfolioHistory.percent_change ?? null, 2)}
                      </div>
                    </div>
                  ) : null}
                </div>
                {portfolioHistory ? (
                  <AccountBalanceChart
                    history={portfolioHistory}
                    currency={brokerCurrency}
                    locale={locale}
                    titleFormatter={formatMoney}
                    numberFormatter={formatNumber}
                    text={txt}
                  />
                ) : (
                  <div className={surface.emptyBlock}>
                    {txt(
                      "当前还没有可展示的账户资金历史，可能是 Alpaca 尚未返回 portfolio history。",
                      "There is no account equity history to show yet. Alpaca may not have returned portfolio history."
                    )}
                  </div>
                )}
              </section>

              {brokerIsolation ? (
                <section
                  className={surface.inline2} style={{ borderColor: brokerIsolation.status === "clean"
                        ? "var(--line)"
                        : "var(--line)" }}
                >
                  <div className={surface.sectionTitleRow}>
                    <h3 className={surface.sectionTitle}>{txt("账户隔离状态", "Broker Isolation")}</h3>
                    <Badge
                      tone={brokerIsolation.status === "clean" ? "success" : "warning"}
                    >
                      {brokerIsolationStatusLabel(brokerIsolation.status, txt)}
                    </Badge>
                  </div>
                  <div className={surface.detailGrid}>
                    <DetailItem
                      label={txt("历史外部订单", "Recent External Orders")}
                      value={String(brokerIsolation.recent_external_order_count)}
                    />
                    <DetailItem
                      label={txt("历史未落库系统单", "Recent Untracked System Orders")}
                      value={String(brokerIsolation.recent_system_untracked_order_count)}
                    />
                    <DetailItem
                      label={txt("活跃外部订单", "Active External Orders")}
                      value={String(brokerIsolation.active_external_order_count)}
                    />
                    <DetailItem
                      label={txt("活跃未落库系统单", "Active Untracked System Orders")}
                      value={String(brokerIsolation.active_system_untracked_order_count)}
                    />
                    <DetailItem
                      label={txt("外部持仓", "External Positions")}
                      value={String(brokerIsolation.active_external_position_count)}
                    />
                    <DetailItem
                      label={txt("持仓数量不一致", "Position Mismatches")}
                      value={String(brokerIsolation.position_mismatch_count)}
                    />
                  </div>
                  {brokerIsolation.warnings.length > 0 ? (
                    <div className={surface.surface5}>
                      {brokerIsolation.warnings.map((warning) => (
                        <div key={warning} className={surface.mutedText}>
                          {warning}
                        </div>
                      ))}
                    </div>
                  ) : (
                    <div className={surface.surface6}>
                      {txt(
                        "当前没有发现会影响本地 paper ledger 的外部订单或持仓。",
                        "No broker-side activity outside the local paper ledger was detected."
                      )}
                    </div>
                  )}
                </section>
              ) : null}

              <div className={responsiveGridStyles.paperTradingWorkspace}>
                <div className={surface.surface7}>
                  <section className={surface.panel}>
                    <div className={surface.sectionTitleRow}>
                      <h3 className={surface.sectionTitle}>{txt("账户明细", "Account Details")}</h3>
                      <Badge tone="info">{brokerAccount?.account_number || "Alpaca"}</Badge>
                    </div>
                    <div className={surface.detailGrid}>
                      <DetailItem label={txt("状态", "Status")} value={brokerAccount?.status || "-"} />
                      <DetailItem label={txt("币种", "Currency")} value={brokerAccount?.currency || "-"} />
                      <DetailItem label={txt("Portfolio Value", "Portfolio Value")} value={formatMoney(brokerAccount?.portfolio_value, brokerCurrency)} />
                      <DetailItem label={txt("Long Market Value", "Long Market Value")} value={formatMoney(brokerAccount?.long_market_value, brokerCurrency)} />
                      <DetailItem label={txt("Short Market Value", "Short Market Value")} value={formatMoney(brokerAccount?.short_market_value, brokerCurrency)} />
                      <DetailItem label={txt("Last Equity", "Last Equity")} value={formatMoney(brokerAccount?.last_equity, brokerCurrency)} />
                      <DetailItem label={txt("Day Trade Count", "Day Trade Count")} value={String(brokerAccount?.daytrade_count ?? "-")} />
                      <DetailItem label={txt("Clock", "Clock")} value={displayedWorkspace?.broker_clock?.is_open ? txt("开市", "Open") : txt("休市", "Closed")} />
                      <DetailItem label={txt("下次开市", "Next Open")} value={formatDateTime(displayedWorkspace?.broker_clock?.next_open, locale)} />
                      <DetailItem label={txt("下次收市", "Next Close")} value={formatDateTime(displayedWorkspace?.broker_clock?.next_close, locale)} />
                    </div>
                  </section>

                  <section className={surface.panel}>
                    <div className={surface.sectionTitleRow}>
                      <h3 className={surface.sectionTitle}>{txt("本地交易明细", "Local Transaction History")}</h3>
                      <Badge>{String(displayedWorkspace?.recent_transactions.length || 0)}</Badge>
                    </div>
                    <DataTable
                      columns={[
                        txt("时间", "Time"),
                        txt("Portfolio", "Portfolio"),
                        txt("策略", "Strategy"),
                        txt("标的", "Symbol"),
                        txt("方向", "Side"),
                        txt("数量", "Qty"),
                        txt("价格", "Price"),
                        txt("净现金流", "Net Cash Flow"),
                      ]}
                      rows={(displayedWorkspace?.recent_transactions || []).map((item) => ({ id: item.id, cells: [
                        formatDateTime(item.ts, locale),
                        item.portfolio_name || "-",
                        item.strategy_name || item.strategy_id,
                        item.symbol,
                        item.side,
                        formatNumber(item.qty, 4),
                        formatMoney(item.price, brokerCurrency),
                        <span
                          key={`${item.id}-cash-flow`}
                          className={surface.inline3} style={{ color: item.net_cash_flow >= 0 ? "var(--success)" : "var(--danger)" }}
                        >
                          {formatMoney(item.net_cash_flow, brokerCurrency)}
                        </span>,
                      ] }))}
                      emptyText={txt("还没有本地交易记录。", "No local transactions yet.")}
                    />
                  </section>
                </div>

                <div className={surface.surface7}>
                  <section className={surface.panel}>
                    <div className={surface.sectionTitleRow}>
                      <h3 className={surface.sectionTitle}>{txt("Alpaca 持仓", "Alpaca Positions")}</h3>
                      <Badge>{String(displayedWorkspace?.positions.length || 0)}</Badge>
                    </div>
                    <DataTable
                      columns={[
                        txt("标的", "Symbol"),
                        txt("跟踪状态", "Tracking"),
                        txt("方向", "Side"),
                        txt("数量", "Qty"),
                        txt("成本价", "Avg Entry"),
                        txt("现价", "Current"),
                        txt("成本市值", "Cost Basis"),
                        txt("市值", "Market Value"),
                        txt("未实现盈亏", "Unrealized P/L"),
                        txt("收益率", "Return"),
                      ]}
                      rows={(displayedWorkspace?.positions || []).map((item: BrokerPositionOut) => ({ id: item.symbol, cells: [
                        item.symbol,
                        brokerPositionOriginLabel(item, txt),
                        item.side || "-",
                        formatNumber(item.qty, 4),
                        formatMoney(item.avg_entry_price, brokerCurrency),
                        formatMoney(item.current_price, brokerCurrency),
                        formatMoney(item.cost_basis, brokerCurrency),
                        formatMoney(item.market_value, brokerCurrency),
                        <span
                          key={`${item.symbol}-pl`}
                          className={surface.inline4} style={{ color: (item.unrealized_pl || 0) >= 0 ? "var(--success)" : "var(--danger)" }}
                        >
                          {formatMoney(item.unrealized_pl, brokerCurrency)}
                        </span>,
                        <span
                          key={`${item.symbol}-plpc`}
                          className={surface.inline5} style={{ color: (item.unrealized_plpc || 0) >= 0 ? "var(--success)" : "var(--danger)" }}
                        >
                          {formatSignedPercent(item.unrealized_plpc ?? null, 2)}
                        </span>,
                      ] }))}
                      emptyText={txt("当前没有 Alpaca 持仓。", "There are no Alpaca positions right now.")}
                    />
                  </section>

                  <section className={surface.panel}>
                    <div className={surface.sectionTitleRow}>
                      <h3 className={surface.sectionTitle}>{txt("最近订单", "Recent Orders")}</h3>
                      <Badge>{String(displayedWorkspace?.recent_orders.length || 0)}</Badge>
                    </div>
                    <DataTable
                      columns={[
                        txt("时间", "Time"),
                        txt("标的", "Symbol"),
                        txt("来源", "Origin"),
                        txt("方向", "Side"),
                        txt("状态", "Status"),
                        txt("数量", "Qty"),
                        txt("成交均价", "Fill Avg"),
                      ]}
                      rows={(displayedWorkspace?.recent_orders || []).map((item: BrokerOrderOut, index) => ({ id: item.id || item.client_order_id || `${item.symbol || "order"}-${index}`, cells: [
                        formatDateTime(item.submitted_at, locale),
                        item.symbol || "-",
                        brokerOrderOriginLabel(item, txt),
                        item.side || "-",
                        item.status || "-",
                        formatNumber(item.qty, 4),
                        formatMoney(item.filled_avg_price, brokerCurrency),
                      ] }))}
                      emptyText={txt("最近没有 Alpaca 订单。", "There are no recent Alpaca orders.")}
                    />
                  </section>

                  <section className={surface.panel}>
                    <div className={surface.sectionTitleRow}>
                      <h3 className={surface.sectionTitle}>{txt("快速执行", "Quick Execution")}</h3>
                      <Badge tone="warning">{txt("可选 dry run", "Dry Run Ready")}</Badge>
                    </div>
                    <form onSubmit={handleRunSingle} className={surface.formGrid}>
                      <div className={surface.field}>
                        <span className={surface.fieldLabel}>{txt("Portfolio", "Portfolio")}</span>
                        <SearchableSelect
                          value={selectedPortfolioName}
                          onValueChange={setSelectedPortfolioName}
                          options={runnablePortfolios.map((item) => ({
                            value: item.name,
                            label: item.name,
                            description: item.description?.trim() || txt(
                              `${item.active_allocation_count} 条活跃分配`,
                              `${item.active_allocation_count} active allocations`,
                            ),
                            keywords: [item.id],
                            accent: "var(--accent)",
                          }))}
                          ariaLabel={txt("选择 Portfolio", "Select portfolio")}
                          placeholder={txt("请选择 Portfolio", "Select a portfolio")}
                          searchPlaceholder={txt("搜索 Portfolio", "Search portfolios")}
                          emptyText={txt("没有匹配的 Portfolio", "No matching portfolios")}
                          clearSearchLabel={txt("清空 Portfolio 搜索", "Clear portfolio search")}
                          disabled={runnablePortfolios.length === 0}
                        />
                      </div>
                      <div className={surface.field}>
                        <span className={surface.fieldLabel}>{txt("策略", "Strategy")}</span>
                        <SearchableSelect
                          value={selectedStrategyId}
                          onValueChange={setSelectedStrategyId}
                          options={activeStrategies.map((item) => {
                            const presentation = getStrategyCategoryPresentation(item.strategy_type, locale);
                            return {
                              value: item.id,
                              label: item.name,
                              description: `${presentation.label} · ${item.strategy_type} · v${item.version}`,
                              keywords: [item.strategy_type, presentation.label],
                              accent: presentation.accent,
                            };
                          })}
                          ariaLabel={txt("选择执行策略", "Select execution strategy")}
                          placeholder={txt("请选择策略", "Select a strategy")}
                          searchPlaceholder={txt("搜索策略名称或类型", "Search strategy name or type")}
                          emptyText={txt("没有匹配的策略", "No matching strategies")}
                          clearSearchLabel={txt("清空策略搜索", "Clear strategy search")}
                          disabled={activeStrategies.length === 0}
                        />
                      </div>
                      <label className={surface.field}>
                        <span className={surface.fieldLabel}>{txt("单策略日期", "Single Run Date")}</span>
                        <input
                          type="date"
                          value={singleTradeDate}
                          onChange={(event) => setSingleTradeDate(event.target.value)}
                          className={surface.input}
                        />
                      </label>
                      <label className={surface.field}>
                        <span className={surface.fieldLabel}>{txt("多策略日期", "Multi Run Date")}</span>
                        <input
                          type="date"
                          value={multiTradeDate}
                          onChange={(event) => setMultiTradeDate(event.target.value)}
                          className={surface.input}
                        />
                      </label>
                      <label className={surface.checkbox}>
                        <input
                          type="checkbox"
                          checked={submitSingleOrders}
                          onChange={(event) => setSubmitSingleOrders(event.target.checked)}
                        />
                        <span>{txt("单策略真实提交到 Alpaca", "Submit single run orders to Alpaca")}</span>
                      </label>
                      <label className={surface.checkbox}>
                        <input
                          type="checkbox"
                          checked={submitMultiOrders}
                          onChange={(event) => setSubmitMultiOrders(event.target.checked)}
                        />
                        <span>{txt("多策略真实提交到 Alpaca", "Submit multi-run orders to Alpaca")}</span>
                      </label>
                      <label className={surface.checkbox}>
                        <input
                          type="checkbox"
                          checked={continueOnError}
                          onChange={(event) => setContinueOnError(event.target.checked)}
                        />
                        <span>{txt("多策略遇错继续", "Continue multi-run after errors")}</span>
                      </label>
                      {latestTradeDate ? (
                        <div className={surface.mutedText}>
                          {txt("最新可用交易日", "Latest available trade date")}: {latestTradeDate}
                        </div>
                      ) : null}
                      {executionError ? <div className={surface.errorText}>{executionError}</div> : null}
                      <div className={surface.buttonRow}>
                        <Button variant="primary" type="submit" disabled={runningSingle || (submitSingleOrders && liveExecutionBlocked)} className={surface.primaryButton}>
                          {runningSingle
                            ? txt("执行中...", "Running...")
                            : txt("运行单策略", "Run Single")}
                        </Button>
                        <Button variant="secondary"
                          type="button"
                          onClick={() => void handleRunMulti()}
                          disabled={runningMulti || (submitMultiOrders && liveExecutionBlocked)}
                          className={surface.primaryButton}
                        >
                          {runningMulti
                            ? txt("调度中...", "Dispatching...")
                            : txt("运行多策略", "Run Multi")}
                        </Button>
                      </div>
                    </form>

                    {(submitSingleOrders || submitMultiOrders) && liveExecutionBlocked ? <p role="alert">{txt("真实 Paper 执行已阻止：请先同步账本并处理持仓差异。", "Paper execution is blocked: synchronize the ledger and resolve position differences first.")}</p> : null}
                    {latestSingleRun ? (
                      <div className={surface.resultCard}>
                        <div className={surface.badgeRow}>
                          <Badge tone={latestSingleRun.status === "completed" ? "neutral" : "warning"}>
                            {paperExecutionLabel(latestSingleRun.execution_status, locale)}
                          </Badge>
                          <Badge tone="info">{latestSingleRun.portfolio_name}</Badge>
                        </div>
                        <div className={surface.detailGrid}>
                          <DetailItem label={txt("信号数", "Signals")} value={String(latestSingleRun.signal_count)} />
                          <DetailItem label={txt("订单数", "Orders")} value={String(latestSingleRun.order_count)} />
                          <DetailItem label={txt("提交数", "Submitted")} value={String(latestSingleRun.submitted_order_count)} />
                          <DetailItem label={txt("失败订单", "Failed orders")} value={String(latestSingleRun.failed_order_count)} />
                          <DetailItem label={txt("待执行 / 待确认", "Pending execution / confirmation")} value={String(latestSingleRun.pending_order_count)} />
                          <DetailItem label={txt("交易执行明细", "Execution counts")} value={paperExecutionCountsLabel(latestSingleRun.execution_counts, locale)} />
                          <DetailItem label={txt("执行原因", "Execution details")} value={latestSingleRun.execution_errors.join("; ") || "—"} />
                          <DetailItem label={txt("最终权益", "Final Equity")} value={formatMoney(latestSingleRun.final_equity, brokerCurrency)} />
                        </div>
                      </div>
                    ) : null}

                    {latestMultiRun ? (
                      <div className={surface.resultCard}>
                        <div className={surface.badgeRow}>
                          <Badge tone={latestMultiRun.failed_runs > 0 ? "warning" : "success"}>
                            {txt("已完成计算", "Evaluations finished")}: {latestMultiRun.completed_runs}/{latestMultiRun.total_runs}
                          </Badge>
                          <Badge tone="info">{latestMultiRun.portfolio_name}</Badge>
                        </div>
                        <div className={surface.mutedText}>
                          {txt("失败数", "Failed")}: {latestMultiRun.failed_runs}
                          {latestMultiRun.results.map(result => <p key={result.run_id}>{paperExecutionLabel(result.execution_status, locale)} · {paperExecutionCountsLabel(result.execution_counts, locale)}{result.execution_errors.length ? ` · ${result.execution_errors.join("; ")}` : ""}</p>)}
                        </div>
                      </div>
                    ) : null}
                  </section>

                  <section className={surface.panel}>
                    <div className={surface.sectionTitleRow}>
                      <h3 className={surface.sectionTitle}>
                        {isEditingAccount
                          ? txt("编辑当前账户", "Edit Current Account")
                          : txt("新增账户", "Add Another Account")}
                      </h3>
                      <Badge tone={isEditingAccount ? "info" : "warning"}>
                        {isEditingAccount ? txt("更新配置", "Update Config") : txt("支持切换", "Switchable")}
                      </Badge>
                    </div>
                    <form onSubmit={handleSaveAccount} className={surface.formGrid}>
                      <label className={surface.field}>
                        <span className={surface.fieldLabel}>{txt("账户名", "Account Name")}</span>
                        <input
                          value={accountName}
                          onChange={(event) => setAccountName(event.target.value)}
                          placeholder={txt("例如 us-paper-alt", "For example us-paper-alt")}
                          className={surface.input}
                        />
                      </label>
                      <label className={surface.field}>
                        <span className={surface.fieldLabel}>{txt("API Key Env", "API Key Env")}</span>
                        <input
                          value={apiKeyEnv}
                          onChange={(event) => setApiKeyEnv(event.target.value)}
                          placeholder="ALPACA_KEY_1"
                          className={surface.input}
                        />
                      </label>
                      <label className={surface.field}>
                        <span className={surface.fieldLabel}>{txt("Secret Key Env", "Secret Key Env")}</span>
                        <input
                          value={secretKeyEnv}
                          onChange={(event) => setSecretKeyEnv(event.target.value)}
                          placeholder="ALPACA_SECRET_1"
                          className={surface.input}
                        />
                      </label>
                      <label className={surface.field}>
                        <span className={surface.fieldLabel}>{txt("Base URL", "Base URL")}</span>
                        <input
                          value={baseUrl}
                          onChange={(event) => setBaseUrl(event.target.value)}
                          placeholder="https://paper-api.alpaca.markets"
                          className={surface.input}
                        />
                      </label>
                      <label className={surface.field}>
                        <span className={surface.fieldLabel}>{txt("超时秒数", "Timeout Seconds")}</span>
                        <input
                          value={timeoutSeconds}
                          onChange={(event) => setTimeoutSeconds(Number(event.target.value))}
                          type="number"
                          min="1"
                          step="1"
                          className={surface.input}
                        />
                      </label>
                      <label className={surface.field}>
                        <span className={surface.fieldLabel}>{txt("备注", "Notes")}</span>
                        <textarea
                          value={accountNotes}
                          onChange={(event) => setAccountNotes(event.target.value)}
                          rows={2}
                          className={surface.surface3}
                        />
                      </label>
                      {accountError ? <div className={surface.errorText}>{accountError}</div> : null}
                      <div className={surface.buttonRow}>
                        <Button variant="primary"
                          type="submit"
                          disabled={creatingAccount || editingAccount}
                          className={surface.primaryButton}
                        >
                          {isEditingAccount
                            ? editingAccount
                              ? txt("保存中...", "Saving...")
                              : txt("保存修改", "Save Changes")
                            : creatingAccount
                              ? txt("创建中...", "Creating...")
                              : txt("新增账户", "Add Account")}
                        </Button>
                        {isEditingAccount ? (
                          <Button variant="secondary"
                            type="button"
                            onClick={handleCancelAccountEdit}
                            className={surface.primaryButton}
                          >
                            {txt("取消编辑", "Cancel")}
                          </Button>
                        ) : null}
                      </div>
                    </form>
                  </section>
                </div>
              </div>
            </>
          ) : null}

          {activeWorkbenchPage === "portfolios" ? (
            <>
              <WorkspaceDialog
                triggerLabel={txt("创建 Portfolio", "Create Portfolio")}
                title={txt("创建 Portfolio", "Create Portfolio")}
                description={txt("为当前 Paper Account 创建草稿组合，所有策略分配均为草稿且关闭自动运行。", "Create a draft portfolio with draft allocations and automatic runs disabled.")}
                size="form"
                triggerTone="primary"
              >
                <div className={surface.sectionTitleRow}>
                  <div>
                    <h3 className={surface.sectionTitle}>{txt("创建 Portfolio", "Create Portfolio")}</h3>
                    <p className={surface.sectionSubtitle}>
                      {txt(
                        "这个子页面专门管理当前账户下的 portfolios。创建、删除和选择执行目标都在这里完成。",
                        "This subpage is dedicated to managing portfolios under the current account. Creation, deletion, and execution-target selection all happen here."
                      )}
                    </p>
                  </div>
                  <Badge tone="info">{currentAccount?.name || displayedWorkspace?.account.name || "-"}</Badge>
                </div>
                <form onSubmit={handleCreatePortfolio} className={surface.formGrid}>
                  <label className={surface.field}>
                    <span className={surface.fieldLabel}>{txt("组合名称", "Portfolio Name")}</span>
                    <input
                      value={portfolioName}
                      onChange={(event) => setPortfolioName(event.target.value)}
                      placeholder={txt("例如 us-growth", "For example us-growth")}
                      className={surface.input}
                    />
                  </label>
                  <label className={surface.field}>
                    <span className={surface.fieldLabel}>{txt("说明", "Description")}</span>
                    <textarea
                      value={portfolioDescription}
                      onChange={(event) => setPortfolioDescription(event.target.value)}
                      rows={3}
                      className={surface.surface3}
                    />
                  </label>
                  <div className={surface.field}>
                    <span className={surface.fieldLabel}>{txt("初始化策略", "Seed Strategies")}</span>
                    <div className={surface.seedPanel}>
                      {activeStrategies.map((item) => {
                        const checked = portfolioStrategyIds.includes(item.id);
                        return (
                          <label key={item.id} className={surface.seedItem}>
                            <input
                              type="checkbox"
                              checked={checked}
                              onChange={(event) =>
                                setPortfolioStrategyIds((current) =>
                                  event.target.checked
                                    ? [...current, item.id]
                                    : current.filter((value) => value !== item.id)
                                )
                              }
                            />
                            <span>{item.name}</span>
                          </label>
                        );
                      })}
                    </div>
                  </div>
                  {portfolioError ? <div className={surface.errorText}>{portfolioError}</div> : null}
                  <div className={surface.buttonRow}>
                    <Button variant="primary" type="submit" disabled={creatingPortfolio} className={surface.primaryButton}>
                      {creatingPortfolio
                        ? txt("创建中...", "Creating...")
                        : txt("创建 Portfolio", "Create Portfolio")}
                    </Button>
                  </div>
                </form>
              </WorkspaceDialog>

              <section className={surface.panel}>
                <div className={surface.sectionTitleRow}>
                  <div>
                    <h3 className={surface.sectionTitle}>{txt("当前账户的 Portfolios", "Portfolios In This Account")}</h3>
                    <p className={surface.sectionSubtitle}>
                      {txt(
                        "切换账户后，这里的 portfolio 列表和创建目标都会自动切换。",
                        "After you switch accounts, both the portfolio list here and the creation target update automatically."
                      )}
                    </p>
                  </div>
                  <Badge>{String(currentPortfolios.length)}</Badge>
                </div>

                {workspaceLoading ? (
                  <p className={surface.mutedText}>{txt("正在刷新账户工作台...", "Refreshing workspace...")}</p>
                ) : null}

                {currentPortfolios.length === 0 ? (
                  <div className={surface.emptyBlock}>
                    {txt(
                      "当前账户下还没有 portfolio。先在左侧创建一个。",
                      "There are no portfolios under this account yet. Create one on the left first."
                    )}
                  </div>
                ) : (
                  <div className={surface.portfolioGrid}>
                    {currentPortfolios.map((portfolio) => (
                      <article key={portfolio.id} className={surface.portfolioCard}>
                        <div className={surface.sectionTitleRow}>
                          <div>
                            <h4 className={surface.portfolioTitle}>{portfolio.name}</h4>
                            <p className={surface.portfolioBody}>
                              {portfolio.description || txt("暂无说明", "No description yet")}
                            </p>
                          </div>
                          <div className={surface.buttonRow}>
                            <Link
                              href={{
                                pathname: "/paper-trading/portfolios/[portfolioId]",
                                query: {
                                  portfolioId: portfolio.id,
                                  accountId: portfolio.paper_account_id,
                                },
                              }}
                              className={surface.surface8}
                            >
                              {txt("查看详情", "View Details")}
                            </Link>
                            <Button variant="secondary"
                              type="button"
                              onClick={() => {
                                setSelectedPortfolioName(portfolio.name);
                                setActiveWorkbenchPage("account");
                              }}
                              className={surface.smallSecondaryButton}
                            >
                              {selectedPortfolioName === portfolio.name
                                ? txt("当前执行组合", "Selected For Runs")
                                : txt("用于执行", "Use For Runs")}
                            </Button>
                            <Button variant="danger"
                              type="button"
                              onClick={() => void handleDeletePortfolio(portfolio)}
                              disabled={deletingPortfolioId === portfolio.id}
                              className={surface.smallDangerButton}
                            >
                              {deletingPortfolioId === portfolio.id
                                ? txt("删除中...", "Deleting...")
                                : txt("删除", "Delete")}
                            </Button>
                          </div>
                        </div>
                        <div className={surface.badgeRow}>
                          <Badge tone={portfolio.status === "active" ? "info" : "warning"}>
                            {portfolio.status}
                          </Badge>
                          {selectedPortfolioName === portfolio.name ? (
                            <Badge tone="info">{txt("执行目标", "Execution Target")}</Badge>
                          ) : null}
                          <Badge tone="info">{formatPercent(portfolio.active_allocation_pct_total, 0)}</Badge>
                          <Badge>{txt(`${portfolio.active_allocation_count} 条 active allocations`, `${portfolio.active_allocation_count} active allocations`)}</Badge>
                          <Badge tone="info">
                            {txt(
                              `${getPortfolioAutoRunEnabledCount(portfolio)} 条日调度开启`,
                              `${getPortfolioAutoRunEnabledCount(portfolio)} daily auto-run enabled`
                            )}
                          </Badge>
                        </div>
                        <div className={surface.detailGrid}>
                          <DetailItem
                            label={txt("最新虚拟权益", "Latest Virtual Equity")}
                            value={formatMoney(portfolio.latest_run_equity, brokerCurrency)}
                          />
                          <DetailItem
                            label={txt("最新收益率", "Latest Return")}
                            value={formatPercent(portfolio.latest_run_return_pct ?? null, 2)}
                          />
                          <DetailItem
                            label={txt("本地交易数", "Local Trades")}
                            value={String(portfolio.transaction_count)}
                          />
                          <DetailItem
                            label={txt("净现金流", "Net Cash Flow")}
                            value={formatMoney(portfolio.net_cash_flow, brokerCurrency)}
                          />
                          <DetailItem
                            label={txt("最近运行", "Latest Run")}
                            value={paperExecutionLabel(portfolio.latest_execution_status, locale)}
                          />
                          <DetailItem label={txt("交易执行明细", "Execution counts")} value={paperExecutionCountsLabel(portfolio.latest_execution_counts, locale)} />
                          <DetailItem label={txt("执行原因", "Execution details")} value={portfolio.latest_execution_errors?.join("; ") || "—"} />
                          <DetailItem
                            label={txt("最近交易", "Latest Trade")}
                            value={formatDateTime(portfolio.latest_transaction_at, locale)}
                          />
                        </div>
                        {portfolio.strategies.length > 0 ? (
                          <div className={surface.strategyList}>
                            <div className={surface.allocationSummaryRow}>
                              <div className={surface.mutedText}>
                                {txt("当前总配比", "Current Total Allocation")}:{" "}
                                <strong
                                  style={{
                                    color:
                                      getPortfolioDraftTotal(portfolio) > 100.0001
                                        ? "var(--danger)"
                                        : "var(--ink)",
                                  }}
                                >
                                  {formatNumber(getPortfolioDraftTotal(portfolio), 2)}%
                                </strong>
                              </div>
                              <div className={surface.mutedText}>
                                {txt(
                                  "日调度开关只影响每日 scheduler，不影响手动 Run Single / Run Multi。",
                                  "Daily auto-run only affects the scheduler, not manual Run Single / Run Multi."
                                )}
                              </div>
                              <Button variant="secondary"
                                type="button"
                                onClick={() => void handleSavePortfolioAllocations(portfolio)}
                                disabled={savingPortfolioId === portfolio.id}
                                className={surface.smallSecondaryButton}
                              >
                                {savingPortfolioId === portfolio.id
                                  ? txt("保存中...", "Saving...")
                                  : txt("保存配比", "Save Allocations")}
                              </Button>
                            </div>
                            {allocationErrors[portfolio.id] ? (
                              <div className={surface.errorText}>{allocationErrors[portfolio.id]}</div>
                            ) : null}
                            {portfolio.strategies.map((item) => (
                              <div key={`${portfolio.id}-${item.strategy_id}`} className={surface.strategyRow}>
                                <div className={surface.surface9}>
                                  <div className={surface.strategyName}>{item.strategy_name}</div>
                                  <div className={surface.mutedText}>
                                    {item.strategy_type} · {item.allocation_status} ·{" "}
                                    {getAutoRunDraftValue(
                                      portfolio.id,
                                      item.strategy_id,
                                      item.auto_run_enabled
                                    )
                                      ? txt("日调度开启", "Daily Auto-Run On")
                                      : txt("日调度关闭", "Daily Auto-Run Off")}
                                  </div>
                                </div>
                                <div className={surface.strategyControls}>
                                  <label className={surface.autoRunToggle}>
                                    <input
                                      type="checkbox"
                                      disabled={portfolio.status === "draft"}
                                      checked={getAutoRunDraftValue(
                                        portfolio.id,
                                        item.strategy_id,
                                        item.auto_run_enabled
                                      )}
                                      onChange={(event) =>
                                        handleAutoRunDraftChange(
                                          portfolio.id,
                                          item.strategy_id,
                                          event.target.checked
                                        )
                                      }
                                    />
                                    <span>{txt("每日自动跑", "Daily Auto-Run")}</span>
                                  </label>
                                  <div className={surface.allocationEditor}>
                                    <input
                                      type="number"
                                      min="0"
                                      max="100"
                                      step="0.01"
                                      value={getAllocationDraftValue(
                                        portfolio.id,
                                        item.strategy_id,
                                        item.allocation_pct
                                      )}
                                      onChange={(event) =>
                                        handleAllocationDraftChange(
                                          portfolio.id,
                                          item.strategy_id,
                                          event.target.value
                                        )
                                      }
                                      className={surface.allocationInput}
                                    />
                                    <span className={surface.allocationSuffix}>%</span>
                                  </div>
                                </div>
                              </div>
                            ))}
                          </div>
                        ) : null}
                      </article>
                    ))}
                  </div>
                )}
              </section>
            </>
          ) : null}
        </div>
      ) : null}
    </AppShell>
  );
}

function DetailItem({ label, value }: { label: string; value: string }) {
  return (
    <div className={surface.detailItem}>
      <div className={surface.detailLabel}>{label}</div>
      <div className={surface.detailValue}>{value}</div>
    </div>
  );
}

function DataTable({
  columns,
  rows,
  emptyText,
}: {
  columns: string[];
  rows: Array<{ id: string; cells: Array<string | JSX.Element> }>;
  emptyText: string;
}) {
  return <DenseDataTable
    ariaLabel={columns.join(", ")}
    columns={columns.map((column, index) => ({
      id: `column-${index}`,
      header: column,
      accessor: (row: { id: string; cells: Array<string | JSX.Element> }) => row.cells[index],
      cell: (value: unknown) => value as string | JSX.Element,
      sortable: false,
      width: index === 0 ? 180 : 150,
    }))}
    rows={rows}
    getRowId={(row) => row.id}
    emptyText={emptyText}
  />;
}

function AccountBalanceChart({
  history,
  currency,
  locale,
  titleFormatter,
  numberFormatter,
  text,
}: {
  history: BrokerPortfolioHistoryOut;
  currency: string;
  locale: string;
  titleFormatter: (value?: number | null, currency?: string) => string;
  numberFormatter: (value?: number | null, digits?: number) => string;
  text: (zh: string, en: string) => string;
}) {
  const width = 960;
  const height = 260;
  const paddingLeft = 18;
  const paddingRight = 18;
  const paddingTop = 18;
  const paddingBottom = 54;
  const values = history.points.map((item) => item.equity);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const yRange = max - min || Math.max(Math.abs(max) * 0.02, 1);
  const drawableWidth = width - paddingLeft - paddingRight;
  const drawableHeight = height - paddingTop - paddingBottom;

  const points = history.points.map((item, index) => {
    const ratio = history.points.length === 1 ? 0 : index / (history.points.length - 1);
    const x = paddingLeft + ratio * drawableWidth;
    const y =
      paddingTop +
      (1 - (item.equity - min) / yRange) * drawableHeight;
    return { ...item, x, y };
  });

  const linePath = points
    .map((point, index) => `${index === 0 ? "M" : "L"} ${point.x.toFixed(2)} ${point.y.toFixed(2)}`)
    .join(" ");
  const areaPath = points.length
    ? `${linePath} L ${points[points.length - 1].x.toFixed(2)} ${(height - paddingBottom).toFixed(2)} L ${points[0].x.toFixed(2)} ${(height - paddingBottom).toFixed(2)} Z`
    : "";

  const tickValues = [max, max - yRange / 2, min];
  const dateLabelFormatter = new Intl.DateTimeFormat(locale, {
    month: "short",
    day: "numeric",
  });
  const dateLabelWithYearFormatter = new Intl.DateTimeFormat(locale, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
  const startDate = history.points[0] ? new Date(history.points[0].ts) : null;
  const endDate = history.points[history.points.length - 1]
    ? new Date(history.points[history.points.length - 1].ts)
    : null;
  const showYearOnAxis =
    startDate !== null &&
    endDate !== null &&
    startDate.getFullYear() !== endDate.getFullYear();
  const xAxisTickIndices = Array.from(
    new Set(
      [0, Math.floor((history.points.length - 1) / 2), history.points.length - 1].filter(
        (index) => index >= 0 && index < history.points.length
      )
    )
  );
  const xAxisTicks = xAxisTickIndices.map((index) => {
    const point = points[index];
    const timestamp = new Date(point.ts);
    const label = showYearOnAxis
      ? dateLabelWithYearFormatter.format(timestamp)
      : dateLabelFormatter.format(timestamp);

    let textAnchor: "start" | "middle" | "end" = "middle";
    if (index === 0) {
      textAnchor = "start";
    } else if (index === history.points.length - 1) {
      textAnchor = "end";
    }

    return {
      index,
      point,
      label,
      textAnchor,
    };
  });
  const xAxisY = height - paddingBottom;

  return (
    <div className={surface.surface10}>
      <div className={surface.allocationSummaryRow}>
        <div className={surface.mutedText}>
          {text("起点", "Start")}: {titleFormatter(history.start_value, currency)} ·{" "}
          {formatDateTime(history.start_at, locale)}
        </div>
        <div className={surface.mutedText}>
          {text("终点", "End")}: {titleFormatter(history.end_value, currency)} ·{" "}
          {formatDateTime(history.end_at, locale)}
        </div>
      </div>
      <div className={surface.chartWrap}>
        <svg viewBox={`0 0 ${width} ${height}`} className={surface.surface11}>
          <defs>
            <linearGradient id="account-balance-fill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="var(--chart-equity)" stopOpacity={0.32} />
              <stop offset="100%" stopColor="var(--chart-equity)" stopOpacity={0.02} />
            </linearGradient>
          </defs>
          {tickValues.map((tick, index) => {
            const y =
              paddingTop +
              (1 - (tick - min) / yRange) * drawableHeight;
            return (
              <g key={`${tick}-${index}`}>
                <line
                  x1={paddingLeft}
                  x2={width - paddingRight}
                  y1={y}
                  y2={y}
                  stroke="var(--line)"
                  strokeDasharray="4 6"
                />
                <text
                  x={width - paddingRight}
                  y={y - 6}
                  textAnchor="end"
                  fill="var(--muted)"
                  fontSize="12"
                  fontFamily="Avenir Next, Segoe UI, Helvetica Neue, sans-serif"
                >
                  {titleFormatter(tick, currency)}
                </text>
              </g>
            );
          })}
          {areaPath ? <path d={areaPath} fill="url(#account-balance-fill)" /> : null}
          {linePath ? (
            <path
              d={linePath}
              fill="none"
              stroke="var(--chart-equity)"
              strokeWidth="3"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          ) : null}
          {points.length ? (
            <>
              <circle cx={points[0].x} cy={points[0].y} r="4" fill="var(--chart-benchmark-1)" />
              <circle cx={points[points.length - 1].x} cy={points[points.length - 1].y} r="4.5" fill="var(--chart-equity)" />
            </>
          ) : null}
          {xAxisTicks.length ? (
            <>
              <line
                x1={paddingLeft}
                x2={width - paddingRight}
                y1={xAxisY}
                y2={xAxisY}
                stroke="var(--line)"
              />
              {xAxisTicks.map((tick) => (
                <g key={`${tick.index}-${tick.label}`}>
                  <line
                    x1={tick.point.x}
                    x2={tick.point.x}
                    y1={xAxisY}
                    y2={xAxisY + 6}
                    stroke="var(--line)"
                  />
                  <text
                    x={tick.point.x}
                    y={xAxisY + 22}
                    textAnchor={tick.textAnchor}
                    fill="var(--muted)"
                    fontSize="12"
                    fontFamily="Avenir Next, Segoe UI, Helvetica Neue, sans-serif"
                  >
                    {tick.label}
                  </text>
                </g>
              ))}
            </>
          ) : null}
        </svg>
      </div>
      <div className={surface.allocationSummaryRow}>
        <div className={surface.mutedText}>
          {history.range_label === "SINCE_INCEPTION"
            ? text("区间: 自创建以来", "Range: Since inception")
            : text("区间: 最近一年", "Range: Last 1 year")}
        </div>
        <div className={surface.mutedText}>
          {text("样本点", "Points")}: {numberFormatter(history.points.length, 0)}
        </div>
      </div>
    </div>
  );
}

function brokerIsolationStatusLabel(
  status: string | null | undefined,
  text: (zh: string, en: string) => string
): string {
  switch (status) {
    case "blocked":
      return text("存在活跃冲突", "Active Conflict");
    case "warning":
      return text("发现历史异常", "Historical Warning");
    case "clean":
      return text("隔离正常", "Clean");
    default:
      return text("未知", "Unknown");
  }
}

function brokerOrderOriginLabel(
  order: BrokerOrderOut,
  text: (zh: string, en: string) => string
): JSX.Element {
  let label = text("本地已跟踪", "Tracked Locally");
  if (order.origin === "system_untracked") {
    label = text("系统风格但未落库", "System, Untracked");
  } else if (order.origin === "system_cleanup") {
    label = text("系统清仓", "System Cleanup");
  } else if (order.origin === "external_api") {
    label = text("外部 API", "External API");
  }

  return (
    <div className={surface.surface12}>
      <span>{label}</span>
      {order.portfolio_name ? (
        <span className={surface.mutedText}>{order.portfolio_name}</span>
      ) : null}
    </div>
  );
}

function brokerPositionOriginLabel(
  position: BrokerPositionOut,
  text: (zh: string, en: string) => string
): JSX.Element {
  let label = text("本地已跟踪", "Tracked Locally");
  if (position.origin === "qty_mismatch") {
    label = text("数量不一致", "Qty Mismatch");
  } else if (position.origin === "external_api") {
    label = text("外部持仓", "External Position");
  }

  return (
    <div className={surface.surface12}>
      <span>{label}</span>
      {typeof position.local_qty === "number" ? (
        <span className={surface.mutedText}>
          {text("本地数量", "Local Qty")}: {position.local_qty.toFixed(4)}
        </span>
      ) : null}
    </div>
  );
}

function accountMenuButtonStyle(open: boolean): CSSProperties {
  return { border: open
      ? "1px solid var(--control-line)"
      : "1px solid var(--control-line)" };
}

function accountMenuChevronStyle(open: boolean): CSSProperties {
  return { transform: open ? "rotate(180deg)" : "rotate(0deg)" };
}

function accountMenuItemStyle(active: boolean): CSSProperties {
  return { border: active
      ? "1px solid var(--line)"
      : "1px solid transparent", background: active ? "var(--selected)" : "var(--raised)", color: active ? "var(--accent)" : "var(--ink)", fontWeight: active ? 700 : 500 };
}

function workbenchPageButtonStyle(active: boolean): CSSProperties {
  return { border: active
      ? "1px solid var(--control-line)"
      : "1px solid var(--control-line)", background: active
      ? "var(--panel)"
      : "var(--panel)", color: active ? "var(--accent)" : "var(--ink)" };
}
