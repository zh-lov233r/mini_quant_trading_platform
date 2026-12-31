import { useWorkspaceActive, useWorkspaceDomId } from "@/components/workspace/WorkspaceTabContext";
import surface from "./[strategyId].module.css";
import { Button } from "@/components/workspace/Button";
import { useWorkspaceConfirm } from "@/components/workspace/ConfirmProvider";
import StrategyEvidencePanel from '@/components/research/StrategyEvidence';
import researchStyles from '@/styles/Research.module.css';
import RelatedResearch from "@/components/research/RelatedResearch";
import ResearchLaunchButton from "@/components/research/ResearchLaunchButton";
import type { CSSProperties, FormEvent } from "react";
import Link from "@/components/workspace/WorkspaceLink";
import { useWorkspaceRouter as useRouter } from "@/components/workspace/WorkspaceTabContext";
import { useEffect, useMemo, useState } from "react";

import { getBacktest, listBacktests } from "@/api/backtests";
import {
  deleteStrategy,
  extractStrategyDeleteConflictMessage,
  getStrategy,
  getStrategyCatalog,
  getStrategyRuntime,
  getStrategyHistory,
  updateStrategyStatus,
  isStrategyDeleteCloseRequired,
  renameStrategy,
} from "@/api/strategies";
import AppShell, { PageActionLink } from "@/components/AppShell";
import Badge from "@/components/Badge";
import { SelectControl } from "@/components/workspace/SelectControl";
import MetricCard from "@/components/MetricCard";
import responsiveGridStyles from "@/components/workspace/ResponsivePageGrid.module.css";
import { DialogGroup as ContextGroup, DialogLink as ContextLink, DialogLinks as ContextLinks, DialogNote as ContextNote, DialogStack as ContextStack, DialogStat as ContextStat, DialogStats as ContextStats, WorkspaceDialog } from "@/components/workspace/WorkspaceDialog";
import { useI18n } from "@/i18n/provider";
import { parameterName, parameterValue } from "@/utils/researchWorkspace";
import { strategyVersionChanges } from "@/utils/strategyVersions";
import { strategyLibraryMessages } from "@/i18n/messages/strategy-library";
import StrategyUsagePanel from "@/components/strategies/StrategyUsagePanel";
import StrategyCurrentDialog from "@/components/strategies/StrategyCurrentDialog";
import VersionControl from "@/components/strategies/VersionControl";
import versionStyles from "@/components/strategies/StrategyVersions.module.css";
import { getStrategyCategoryPresentation } from "@/utils/strategy";
import type { BacktestDetailOut, BacktestRunOut } from "@/types/backtest";
import type {
  StrategyCatalogItem,
  StrategyHistory,
  StrategyOut,
  StrategyRuntimeOut,
  StrategyStatus,
} from "@/types/strategy";
import {
  formatDateTime,
  formatPercent,
  getStrategyDescription,
  getStrategyFieldNumber,
  getStrategyFieldText,
  getTypeLabel,
  getUniverseSymbols,
} from "@/utils/strategy";

function infoRow(label: string, value: string) {
  return (
    <div
      className={surface.surface1}
    >
      <div className={surface.surface2}>{label}</div>
      <div className={surface.surface3}>{value}</div>
    </div>
  );
}

function formatCurrency(value?: number | null, locale = "en-US"): string {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return "-";
  }
  return new Intl.NumberFormat(locale, {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 2,
  }).format(value);
}

function getMetric(summary: Record<string, unknown>, key: string): number | null {
  const value = summary[key];
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function getRunTone(status: string): "neutral" | "danger" | "warning" | "info" {
  if (status === "completed") {
    return "neutral";
  }
  if (status === "failed") {
    return "danger";
  }
  if (status === "running" || status === "queued") {
    return "info";
  }
  return "neutral";
}

function previewSymbols(symbols: string[], limit = 8, locale = "zh-CN"): string {
  if (symbols.length === 0) {
    return locale === "zh-CN" ? "运行时选择或空" : "Runtime-selected or empty";
  }
  if (symbols.length <= limit) {
    return symbols.join(", ");
  }
  return `${symbols.slice(0, limit).join(", ")} ... +${symbols.length - limit}`;
}

function jsonSummary(value: unknown, locale = "zh-CN"): string {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return locale === "zh-CN"
      ? "没有可展示的结构化字段"
      : "No structured fields to preview";
  }
  const keys = Object.keys(value as Record<string, unknown>);
  if (keys.length === 0) {
    return locale === "zh-CN" ? "当前对象为空" : "This object is empty";
  }
  const preview = keys.slice(0, 5).join(", ");
  return locale === "zh-CN"
    ? keys.length > 5
      ? `顶层字段 ${keys.length} 个: ${preview} ...`
      : `顶层字段 ${keys.length} 个: ${preview}`
    : keys.length > 5
      ? `${keys.length} top-level fields: ${preview} ...`
      : `${keys.length} top-level fields: ${preview}`;
}

function sectionCard(title: string, subtitle: string, children: React.ReactNode) {
  return (
    <section
      className={surface.surface4}
    >
      <div className={surface.surface5}>
        <h2 className={surface.surface6}>{title}</h2>
        <p
          className={surface.surface7}
        >
          {subtitle}
        </p>
      </div>
      {children}
    </section>
  );
}

export default function StrategyDetailPage() {
  const confirm = useWorkspaceConfirm();
  const router = useRouter();
  const domId=useWorkspaceDomId();
  const active = useWorkspaceActive();
  const { locale, messages } = useI18n();
  const isZh = locale === "zh-CN";
  const libraryCopy = strategyLibraryMessages[locale];
  const createdFromWizard = router.query.created === "1";
  const clonedFromStrategy = router.query.cloned === "1";
  const createCopy = messages.strategyCreate.success;
  const strategyId = Array.isArray(router.query.strategyId)
    ? router.query.strategyId[0]
    : router.query.strategyId;

  const [strategy, setStrategy] = useState<StrategyOut | null>(null);
  const unavailableAlgorithmMessage = strategy?.execution_unavailable_reason === "algorithm_revision_unknown"
    ? libraryCopy.unknownExplanation : libraryCopy.unavailableExplanation;
  const [history, setHistory] = useState<StrategyHistory | null>(null);
  const [historyError, setHistoryError] = useState("");
  const [historyRevision, setHistoryRevision] = useState(0);
  const refreshHistory = () => setHistoryRevision(value => value + 1);
  const versions = useMemo(() => history?.versions ?? [], [history]);
  const [versionSaving, setVersionSaving] = useState(false);
  const [versionError, setVersionError] = useState<string | null>(null);
  const [switchTarget, setSwitchTarget] = useState<StrategyOut | null>(null);
  const [usageRevision, setUsageRevision] = useState(0);
  const [externalParent, setExternalParent] = useState<StrategyOut | null>(null);
  const [parentLoading, setParentLoading] = useState(false);
  const [parentError, setParentError] = useState("");
  const [parentRetry, setParentRetry] = useState(0);
  const [runtime, setRuntime] = useState<StrategyRuntimeOut | null>(null);
  const [catalog, setCatalog] = useState<StrategyCatalogItem[]>([]);
  const [recentRuns, setRecentRuns] = useState<BacktestRunOut[]>([]);
  const [latestRunDetail, setLatestRunDetail] = useState<BacktestDetailOut | null>(null);
  const [showLatestEvents, setShowLatestEvents] = useState(false);
  const [showParamsJson, setShowParamsJson] = useState(false);
  const [showRuntimeJson, setShowRuntimeJson] = useState(false);
  const [renameValue, setRenameValue] = useState("");
  const [renameError, setRenameError] = useState<string | null>(null);
  const [renameSuccess, setRenameSuccess] = useState<string | null>(null);
  const [renameSaving, setRenameSaving] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [deleteSaving, setDeleteSaving] = useState(false);
  const [loading, setLoading] = useState(true);
  const [runsLoading, setRunsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [runsError, setRunsError] = useState<string | null>(null);
  const parentVersion = versions.find((item) => item.id === strategy?.parent_strategy_id)
    ?? (externalParent?.id === strategy?.parent_strategy_id ? externalParent : null);
  const versionChanges = useMemo(() => {
    if (!strategy || !parentVersion) return [];
    return strategyVersionChanges(parentVersion, strategy);
  }, [strategy, parentVersion]);

  useEffect(() => {
    const parentId = strategy?.parent_strategy_id;
    setExternalParent(null); setParentError(""); setParentLoading(false);
    if (!parentId || versions.some((item) => item.id === parentId)) return;
    let cancelled = false;
    setParentLoading(true);
    getStrategy(parentId).then((parent) => { if (!cancelled) setExternalParent(parent); })
      .catch((cause: unknown) => { if (!cancelled) setParentError(cause instanceof Error ? cause.message : String(cause)); })
      .finally(() => { if (!cancelled) setParentLoading(false); });
    return () => { cancelled = true; };
  }, [strategy?.parent_strategy_id, versions, parentRetry]);

  const selectedSection = Array.isArray(router.query.section) ? router.query.section[0] : router.query.section;
  const selectedSectionId = selectedSection === "usage" || selectedSection === "evidence" || selectedSection === "history" ? domId(`strategy-${selectedSection}`) : null;
  const loadedStrategyId = strategy?.id;
  useEffect(() => {
    if (!active || !strategyId) return;
    let cancelled = false;
    setHistoryError("");
    getStrategyHistory(strategyId).then(data => {
      if (!cancelled) setHistory(data);
    }).catch((cause: unknown) => {
      if (!cancelled) setHistoryError(cause instanceof Error ? cause.message : String(cause));
    });
    return () => { cancelled = true; };
  }, [strategyId, active, historyRevision, usageRevision]);
  useEffect(() => {
    if (loading || !loadedStrategyId || !selectedSectionId) return;
    const frame = window.requestAnimationFrame(() => document.getElementById(selectedSectionId)?.scrollIntoView({ block: "start" }));
    return () => window.cancelAnimationFrame(frame);
  }, [loading, loadedStrategyId, selectedSectionId]);

  useEffect(() => {
    if (!router.isReady || !strategyId) {
      return;
    }

    let cancelled = false;
    setLoading(true);
    setRunsLoading(false);
    setError(null);
    setRunsError(null);
    setShowLatestEvents(false);
    setLatestRunDetail(null);

    const load = async () => {
      try {
        const [strategyData, catalogData, runs] = await Promise.all([
          getStrategy(strategyId),
          getStrategyCatalog(),
          listBacktests(strategyId),
        ]);
        const runtimeData = strategyData.execution_unavailable_reason ? null : await getStrategyRuntime(strategyId);
        if (cancelled) {
          return;
        }
        setStrategy(strategyData);
        setRuntime(runtimeData);
        setRenameValue(strategyData.name);
        setCatalog(catalogData);
        setRecentRuns(runs.slice(0, 5));
        setLoading(false);
      } catch (err: any) {
        if (!cancelled) {
          setError(err?.message || (isZh ? "加载策略详情失败" : "Failed to load strategy detail"));
          setRecentRuns([]);
          setLatestRunDetail(null);
          setLoading(false);
        }
      }
    };

    load();

    return () => {
      cancelled = true;
    };
  }, [isZh, router.isReady, strategyId]);

  const universeSymbols = useMemo(
    () => (strategy ? getUniverseSymbols(strategy) : []),
    [strategy]
  );
  const latestSignalPreview = useMemo(
    () =>
      latestRunDetail?.signals
        ? latestRunDetail.signals.slice(-3).reverse()
        : [],
    [latestRunDetail]
  );
  const latestTransactionPreview = useMemo(
    () => (latestRunDetail?.transactions ? latestRunDetail.transactions.slice(0, 3) : []),
    [latestRunDetail]
  );

  const handleToggleLatestEvents = async () => {
    if (showLatestEvents) {
      setShowLatestEvents(false);
      return;
    }

    setShowLatestEvents(true);
    if (latestRunDetail || recentRuns.length === 0) {
      return;
    }

    try {
      setRunsLoading(true);
      setRunsError(null);
      const detail = await getBacktest(recentRuns[0].id);
      setLatestRunDetail(detail);
    } catch (runErr: any) {
      setLatestRunDetail(null);
      setRunsError(
        runErr?.message || (isZh ? "加载最近回测详情失败" : "Failed to load the latest backtest detail")
      );
    } finally {
      setRunsLoading(false);
    }
  };

  const changeVersion = async (targetId: string, status: StrategyStatus) => {
    setVersionSaving(true); setVersionError(null);
    try {
      const updated = await updateStrategyStatus(targetId, status);
      refreshHistory();
      setStrategy((item) => item?.id === updated.id ? updated : item);
    } catch (error) {
      setVersionError(error instanceof Error ? error.message : String(error));
    } finally { setVersionSaving(false); }
  };

  const handleSwitched = (updated: StrategyOut) => {
    setStrategy((item) => item?.id === updated.id ? updated : item ? { ...item, is_current: false } : item);
    setUsageRevision((value) => value + 1);
  };

  const handleRename = async (event: FormEvent) => {
    event.preventDefault();
    if (!strategy) {
      return;
    }

    const nextName = renameValue.trim();
    if (!nextName) {
      setRenameSuccess(null);
      setRenameError("策略名不能为空");
      if (!isZh) {
        setRenameError("Strategy name cannot be empty");
      }
      return;
    }

    try {
      setRenameSaving(true);
      setRenameError(null);
      setRenameSuccess(null);
      const updated = await renameStrategy(strategy.id, { name: nextName });
      setStrategy(updated);
      refreshHistory();
      setRuntime((prev) =>
        prev
          ? {
              ...prev,
              name: updated.name,
            }
          : prev
      );
      setRenameValue(updated.name);
      setRenameSuccess(isZh ? "策略名称保存成功" : "Strategy name saved successfully");
    } catch (err: any) {
      setRenameSuccess(null);
      setRenameError(err?.message || (isZh ? "改名失败" : "Rename failed"));
    } finally {
      setRenameSaving(false);
    }
  };

  const handleDelete = async () => {
    if (!strategy || deleteSaving) {
      return;
    }

    const confirmed = await confirm(
      isZh
        ? `确认删除策略 "${strategy.name}" 的 v${strategy.version} 吗？有历史记录或其他引用的版本不能删除，可将其归档。`
        : `Delete v${strategy.version} of "${strategy.name}"? Versions with history or other references cannot be deleted; archive them instead.`
    );
    if (!confirmed) {
      return;
    }

    try {
      setDeleteSaving(true);
      setDeleteError(null);
      await deleteStrategy(strategy.id);
      await router.push("/strategies");
    } catch (err: any) {
      if (isStrategyDeleteCloseRequired(err?.detail)) {
        const conflictMessage = extractStrategyDeleteConflictMessage(err?.detail);
        const closeConfirmed = await confirm(
          isZh
            ? `检测到 Alpaca 上还有这条策略的持仓：${conflictMessage}\n\n如果继续删除，系统会先尝试市价平仓，再删除策略。是否继续？`
            : `Alpaca still has open positions for this strategy: ${conflictMessage}\n\nIf you continue, the system will try to flatten them first and then delete the strategy. Continue?`
        );
        if (!closeConfirmed) {
          return;
        }

        try {
          await deleteStrategy(strategy.id, { closePositions: true });
          await router.push("/strategies");
          return;
        } catch (retryErr: any) {
          setDeleteError(
            extractStrategyDeleteConflictMessage(retryErr?.detail) ||
              retryErr?.message ||
              (isZh ? "删除策略失败" : "Failed to delete the strategy")
          );
          return;
        }
      }

      setDeleteError(
        extractStrategyDeleteConflictMessage(err?.detail) ||
          err?.message ||
          (isZh ? "删除策略失败" : "Failed to delete the strategy")
      );
    } finally {
      setDeleteSaving(false);
    }
  };

  if (!loading && !error && !strategy) {
    return (
      <AppShell
        title={isZh ? "策略详情" : "Strategy Detail"}
        subtitle={
          isZh
            ? "当前没有找到目标策略，可能是链接失效，或者后端里还不存在这个 ID"
            : "The target strategy could not be found. The link may be stale or the backend may not have this ID yet."
        }
        actions={<PageActionLink href="/strategies">{isZh ? "返回策略库" : "Back To Strategies"}</PageActionLink>}
      >
        <p>{isZh ? "未找到策略。" : "Strategy not found."}</p>
      </AppShell>
    );
  }

  return (
    <AppShell
      title={strategy?.name || "策略详情"}
      subtitle={
        isZh
          ? "把单个策略的定义、运行时标准化结果和执行条件放在一个页面里，后面接回测和运行记录时就能自然扩展"
          : "Keep the strategy definition, normalized runtime payload, and execution readiness in one place so backtests and run history can extend naturally."
      }
      actions={
        <>
          {strategy ? <ResearchLaunchButton sourceType="strategy" sourceId={strategy.id} sourceName={strategy.name} sourceVersion={strategy.version} /> : null}
          <PageActionLink href="/strategies">{isZh ? "返回策略库" : "Back To Strategies"}</PageActionLink>
          {strategy && !strategy.execution_unavailable_reason && <PageActionLink href={`/strategies/${encodeURIComponent(strategy.id)}/edit`}>
            {isZh ? "创建新版本" : "Create Version"}
          </PageActionLink>}
          {strategy && !strategy.execution_unavailable_reason ? <PageActionLink href={`/backtests?strategyId=${encodeURIComponent(strategy.id)}`}>
            {isZh ? "用它回测" : "Backtest It"}
          </PageActionLink> : null}
          <PageActionLink href={strategy ? `/strategies/new?cloneFrom=${encodeURIComponent(strategy.id)}` : "/strategies/new"} primary>
            {libraryCopy.copyIndependent}
          </PageActionLink>
          {strategy ? (
            <WorkspaceDialog triggerLabel={isZh ? "策略摘要" : "Strategy Summary"} title={isZh ? "策略上下文" : "Strategy Context"}>
              <ContextStack>
                <ContextGroup title={strategy.name}><ContextStats><ContextStat label={isZh ? "类型" : "Type"} value={strategy.strategy_type} /><ContextStat label={isZh ? "版本" : "Version"} value={`v${strategy.version}`} /><ContextStat label={isZh ? "状态" : "Status"} value={strategy.status} /><ContextStat label={isZh ? "近期回测" : "Recent runs"} value={recentRuns.length} /></ContextStats></ContextGroup>
                <ContextGroup title={isZh ? "运行时" : "Runtime"}><ContextNote>{runtime ? jsonSummary(runtime, locale) : (isZh ? "运行时信息尚不可用。" : "Runtime information is unavailable.")}</ContextNote></ContextGroup>
                <ContextGroup title={isZh ? "快速入口" : "Quick Links"}><ContextLinks>{!strategy.execution_unavailable_reason && <ContextLink href={`/strategies/${encodeURIComponent(strategy.id)}/edit`}>{isZh ? "编辑参数" : "Edit parameters"}</ContextLink>}<ContextLink href={`/strategies/new?cloneFrom=${encodeURIComponent(strategy.id)}`}>{libraryCopy.copyIndependent}</ContextLink>{!strategy.execution_unavailable_reason && <ContextLink href={`/backtests?strategyId=${encodeURIComponent(strategy.id)}`}>{isZh ? "使用此策略回测" : "Backtest this strategy"}</ContextLink>}</ContextLinks></ContextGroup>
              </ContextStack>
            </WorkspaceDialog>
          ) : null}
        </>
      }
    >
      {strategy && <section className={researchStyles.panel}><strong>{strategy.name} · v{strategy.version}</strong><p>{getStrategyCategoryPresentation(strategy.strategy_type, locale).label} · <Badge>{strategy.status}</Badge> · <Badge tone={strategy.execution_unavailable_reason ? "warning" : "neutral"}>{strategy.execution_unavailable_reason === "algorithm_revision_unknown" ? libraryCopy.unknownAlgorithm : strategy.execution_unavailable_reason ? libraryCopy.unavailable : libraryCopy.available}</Badge></p><p>{getStrategyDescription(strategy)}</p>
        <div className={versionStyles.links}><Link href={`/strategies/${strategy.id}?section=evidence`}>{libraryCopy.viewEvidence}</Link><Link href={`/strategies/${strategy.id}?section=usage`}>{libraryCopy.viewUsage}</Link></div>
      </section>}
      {strategy && <section id={domId("strategy-history")} className={researchStyles.panel} aria-label={isZh ? "策略版本历史" : "Strategy version history"}>
        <h2>{isZh ? "版本历史" : "Version history"}</h2>
        <p>{libraryCopy.versionNote}</p>
        {new Set(versions.map((item) => item.strategy_type)).size > 1 && <p><Badge>{libraryCopy.mixedTypes}</Badge> · {[...new Set(versions.map((item) => item.strategy_type))].map((kind) => getStrategyCategoryPresentation(kind, locale).label).join(" · ")}</p>}
        {(strategy.parent_strategy_id || strategy.version > 1) && <div>
          <h3>{!strategy.parent_strategy_id ? libraryCopy.source : parentVersion && parentVersion.strategy_key !== strategy.strategy_key ? libraryCopy.independentCopy : libraryCopy.derived}</h3>
          {!strategy.parent_strategy_id ? <p role="status">{libraryCopy.noParent}</p> : parentLoading ? <p role="status">{libraryCopy.sourceLoading}</p> : parentVersion ? <p><Link href={`/strategies/${parentVersion.id}`}>{parentVersion.name} · v{parentVersion.version}</Link> · {getStrategyCategoryPresentation(parentVersion.strategy_type, locale).label}</p> : <p role="status">{libraryCopy.sourceMissing} · {strategy.parent_strategy_id}</p>}
          {parentError && <p className={researchStyles.error}>{parentError} <Button variant="secondary" onClick={() => setParentRetry((value) => value + 1)}>{libraryCopy.retry}</Button></p>}
        </div>}
        {strategy.execution_unavailable_reason && <p role="status">{unavailableAlgorithmMessage}</p>}
        <label>{isZh ? "此版本状态" : "Version status"}<SelectControl
          value={strategy.status} disabled={versionSaving}
          onValueChange={(value) => void changeVersion(strategy.id, value as StrategyStatus)}
          options={[{ value: "draft", label: isZh ? "草稿" : "Draft" }, { value: "active", label: isZh ? "启用" : "Active" }, { value: "archived", label: isZh ? "归档" : "Archived" }]}
        /></label>
        {historyError ? <p role="alert" className={researchStyles.error}>{historyError} <Button onClick={refreshHistory}>{libraryCopy.retry}</Button></p>
          : history && versions.some(v => v.id === strategy.id)
            ? <VersionControl key={strategy.id} history={history} strategy={strategy} refresh={refreshHistory} publish={setSwitchTarget}
                revision={catalog.find(item => item.strategy_type === strategy.strategy_type)?.algorithm_revision ?? null} />
            : <p role="status">{isZh ? "正在加载版本历史…" : "Loading version history…"}</p>}
        {parentVersion && <details>
          <summary>{isZh ? "与来源版本比较" : "Compare with parent"} · v{parentVersion.version} → v{strategy.version}</summary>
          {!versionChanges.length ? <p>{isZh ? "规则与算法版本一致。" : "Rules and algorithm revision are unchanged."}</p> :
            <div className={researchStyles.tableScroll}><table className={researchStyles.table}>
              <thead><tr><th>{isZh ? "参数" : "Parameter"}</th><th>v{parentVersion.version}</th><th>v{strategy.version}</th></tr></thead>
              <tbody>{versionChanges.map((change) => <tr key={change.key}>
                <th title={change.key}>{parameterName(change.key, locale)}</th>
                <td>{parameterValue(change.key, change.before, locale)}</td>
                <td>{parameterValue(change.key, change.after, locale)}</td>
              </tr>)}</tbody>
            </table></div>}
        </details>}
        {versionError && <p role="alert">{versionError}</p>}
      </section>}
      <StrategyCurrentDialog target={switchTarget} onClose={() => setSwitchTarget(null)} onSwitched={handleSwitched} />
      {strategy && <div id={domId("strategy-evidence")} className={versionStyles.anchor}><StrategyEvidencePanel strategyId={strategy.id} /></div>}
      {strategy && <div id={domId("strategy-usage")} className={versionStyles.anchor}><StrategyUsagePanel key={`${strategy.id}-${usageRevision}`} strategyId={strategy.id} /></div>}
      {strategy ? <RelatedResearch sourceType="strategy" sourceId={strategy.id} /> : null}
      {loading ? <p>{isZh ? "加载中..." : "Loading..."}</p> : null}
      {error ? <p className={surface.surface8}>{error}</p> : null}
      {deleteError ? <p className={surface.surface8}>{deleteError}</p> : null}

      {createdFromWizard && strategy ? (
        <section
          className={surface.surface9}
        >
          <h2 className={surface.surface10}>{clonedFromStrategy ? messages.strategyCreate.clone.successTitle : createCopy.title}</h2>
          <p className={surface.surface11}>{clonedFromStrategy ? messages.strategyCreate.clone.successDescription : createCopy.description}</p>
          <div className={surface.surface12}>
            {!strategy.execution_unavailable_reason && <PageActionLink href={`/backtests?strategyId=${encodeURIComponent(strategy.id)}`} primary>{createCopy.backtest}</PageActionLink>}
            {!strategy.execution_unavailable_reason && <PageActionLink href={`/strategies/${encodeURIComponent(strategy.id)}/edit`}>{createCopy.edit}</PageActionLink>}
            <PageActionLink href="/strategies">{createCopy.library}</PageActionLink>
          </div>
        </section>
      ) : null}

      {!loading && !error && strategy ? (
        <>

          {sectionCard(
            isZh ? "与之相关的运行与回测" : "Relevant Runs & Backtests",
            isZh ? "" : "",
            <div
              className={surface.surface13}
            >
              {recentRuns.length === 0 && !runsLoading ? (
                <div
                  className={surface.surface14}
                >
                  {strategy.execution_unavailable_reason ? unavailableAlgorithmMessage : isZh
                    ? "这个策略还没有回测记录。你可以直接点上面的“用它回测”，把最近一次运行结果回挂到这里。"
                    : "This strategy does not have any backtest records yet. Use the backtest action above and the latest run will show up here."}
                </div>
              ) : null}

              {recentRuns.length > 0 ? (
                <>
                  <div
                    className={surface.surface15}
                  >
                    <div
                      className={surface.surface16}
                    >
                      <div className={surface.surface17}>
                        <div className={surface.surface18}>
                          {isZh ? "最近一次运行" : "Latest Run"}
                        </div>
                        <div className={surface.surface19}>
                          {formatDateTime(recentRuns[0].finished_at || recentRuns[0].updated_at, locale)}
                        </div>
                      </div>
                      <div className={surface.surface20}>
                        <Badge tone={getRunTone(recentRuns[0].status)}>{recentRuns[0].status}</Badge>
                        <Badge tone="info">v{recentRuns[0].strategy_version}</Badge>
                      </div>
                    </div>

                    <div
                      className={surface.surface21}
                    >
                      <div className={surface.miniCard}>
                        <div className={surface.miniLabel}>{isZh ? "总收益" : "Total Return"}</div>
                        <div className={surface.miniValue}>
                          {formatPercent(getMetric(recentRuns[0].summary_metrics, "total_return"), 2)}
                        </div>
                      </div>
                      <div className={surface.miniCard}>
                        <div className={surface.miniLabel}>{isZh ? "最大回撤" : "Max Drawdown"}</div>
                        <div className={surface.miniValue}>
                          {formatPercent(getMetric(recentRuns[0].summary_metrics, "max_drawdown"), 2)}
                        </div>
                      </div>
                      <div className={surface.miniCard}>
                        <div className={surface.miniLabel}>{isZh ? "终点权益" : "Final Equity"}</div>
                        <div className={surface.miniValue}>{formatCurrency(recentRuns[0].final_equity, locale)}</div>
                      </div>
                      <div className={surface.miniCard}>
                        <div className={surface.miniLabel}>{isZh ? "交易数" : "Trade Count"}</div>
                        <div className={surface.miniValue}>
                          {String(getMetric(recentRuns[0].summary_metrics, "trade_count") ?? "-")}
                        </div>
                      </div>
                    </div>

                    <div
                      className={surface.surface22}
                    >
                      <div>
                        {isZh ? "区间" : "Window"}: {recentRuns[0].window_start || "-"} {isZh ? "到" : "to"} {recentRuns[0].window_end || "-"}
                      </div>
                      <div>
                        {isZh ? "基准" : "Benchmark"}: {recentRuns[0].benchmark_symbol || (isZh ? "未设置" : "Not set")}，{isZh ? "初始资金" : "Initial Cash"}{" "}
                        {formatCurrency(recentRuns[0].initial_cash, locale)}
                      </div>
                      {recentRuns[0].basket_name ? <div>{isZh ? "股票组合" : "Basket"}: {recentRuns[0].basket_name}</div> : null}
                    </div>

                    <div className={surface.surface12}>
                      <PageActionLink href={`/backtests/${encodeURIComponent(recentRuns[0].id)}`}>
                        {isZh ? "查看本次回测" : "View This Backtest"}
                      </PageActionLink>
                      <PageActionLink href="/backtests" primary>
                        {isZh ? "查看全部记录" : "View All Runs"}
                      </PageActionLink>
                    </div>
                  </div>

                  <div className={surface.surface23}>
                    <div className={surface.surface24}>
                      {isZh ? "最近运行记录" : "Recent Runs"}
                    </div>
                    {recentRuns.map((run) => (
                      <Link
                        key={run.id}
                        href={`/backtests/${encodeURIComponent(run.id)}`}
                        className={surface.surface25}
                      >
                        <div
                          className={surface.surface26}
                        >
                          <div className={surface.surface27}>
                            <Badge tone={getRunTone(run.status)}>{run.status}</Badge>
                            <span className={surface.surface28}>
                              {run.window_start || "-"} {"->"} {run.window_end || "-"}
                            </span>
                          </div>
                          <span className={surface.surface29}>
                            {formatDateTime(run.finished_at || run.updated_at, locale)}
                          </span>
                        </div>
                        <div
                          className={surface.surface30}
                        >
                          <div>{isZh ? "收益" : "Return"} {formatPercent(getMetric(run.summary_metrics, "total_return"), 2)}</div>
                          <div>{isZh ? "回撤" : "Drawdown"} {formatPercent(getMetric(run.summary_metrics, "max_drawdown"), 2)}</div>
                          <div>{isZh ? "终点" : "Final"} {formatCurrency(run.final_equity, locale)}</div>
                        </div>
                      </Link>
                    ))}
                  </div>

                  <div className={surface.surface31}>
                    <div
                      className={surface.surface32}
                    >
                      <div className={surface.surface24}>
                        {isZh ? "最近信号与成交" : "Recent Signals & Transactions"}
                      </div>
                      <Button variant="secondary"
                        type="button"
                        onClick={handleToggleLatestEvents}
                        className={surface.inline1} style={{ background: showLatestEvents ? "var(--selected)" : "var(--selected)", color: showLatestEvents ? "var(--accent)" : "var(--ink)" }}
                      >
                        {showLatestEvents
                          ? isZh
                            ? "收起详情"
                            : "Collapse"
                          : isZh
                            ? "展开查看"
                            : "Expand"}
                      </Button>
                    </div>
                    {!showLatestEvents ? (
                      <div className={surface.emptyRunBlock}>
                        {isZh
                          ? "默认先不加载最近信号与成交，点“展开查看”后再请求最近一次回测详情。"
                          : "Recent signals and transactions stay collapsed by default. Expand this section to fetch the latest backtest detail."}
                      </div>
                    ) : null}
                    {showLatestEvents && runsLoading ? (
                      <div className={surface.emptyRunBlock}>{isZh ? "正在加载最近一次回测详情..." : "Loading the latest backtest detail..."}</div>
                    ) : null}
                    {showLatestEvents && !runsLoading && runsError ? <div className={surface.errorBlock}>{runsError}</div> : null}
                    {showLatestEvents && !runsLoading && !runsError && latestRunDetail ? (
                      <div className={responsiveGridStyles.strategyEventGrid}>
                        <div className={surface.eventPanel}>
                          <div className={surface.eventPanelTitle}>{isZh ? "最近信号" : "Recent Signals"}</div>
                          {latestSignalPreview.length === 0 ? (
                            <div className={surface.eventEmpty}>{isZh ? "这次运行还没有可展示的 BUY / SELL 信号。" : "This run does not have any visible BUY / SELL signals yet."}</div>
                          ) : (
                            latestSignalPreview.map((signal) => (
                              <div key={signal.id} className={surface.eventRow}>
                                <div className={surface.surface27}>
                                  <Badge tone={signal.signal === "BUY" ? "info" : "warning"}>
                                    {signal.signal}
                                  </Badge>
                                  <strong className={surface.surface33}>{signal.symbol}</strong>
                                </div>
                                <div className={surface.eventMeta}>
                                  {formatDateTime(signal.ts, locale)}{signal.reason ? ` · ${signal.reason}` : ""}
                                </div>
                              </div>
                            ))
                          )}
                        </div>

                        <div className={surface.eventPanel}>
                          <div className={surface.eventPanelTitle}>{isZh ? "最近成交" : "Recent Transactions"}</div>
                          {latestTransactionPreview.length === 0 ? (
                            <div className={surface.eventEmpty}>{isZh ? "这次运行还没有成交记录。" : "This run does not have any transactions yet."}</div>
                          ) : (
                            latestTransactionPreview.map((txn) => (
                              <div key={txn.id} className={surface.eventRow}>
                                <div className={surface.surface27}>
                                  <Badge tone={txn.side === "BUY" ? "success" : "warning"}>
                                    {txn.side}
                                  </Badge>
                                  <strong className={surface.surface33}>{txn.symbol}</strong>
                                </div>
                                <div className={surface.eventMeta}>
                                  {formatDateTime(txn.ts, locale)} · {txn.qty} @ {formatCurrency(txn.price, locale)}
                                </div>
                              </div>
                            ))
                          )}
                        </div>
                      </div>
                    ) : null}
                  </div>
                </>
              ) : null}
            </div>
          )}

          <details className={researchStyles.panel}><summary>{isZh ? '配置、身份与管理' : 'Configuration, identity & management'}</summary>
          <section
            className={surface.surface34}
          >
            <MetricCard
              label={isZh ? "策略版本" : "Strategy Version"}
              value={`v${strategy.version}`}
              hint={
                isZh
                  ? "每个版本保存独立规则。版本历史可选择当前版本，并追溯来源。"
                  : "Each version preserves its own rules. Use history to select the current version and inspect its parent."
              }
            />
            <MetricCard
              label={isZh ? "股票池规模" : "Universe Size"}
              value={String(universeSymbols.length)}
              hint={
                isZh
                  ? "当前策略显式配置的手动股票池数量。没有配置时，通常意味着你后续会在运行时决定 universe"
                  : "Number of explicitly configured symbols in the manual universe. If empty, the universe is usually resolved at runtime."
              }
            />
            <MetricCard
              label={isZh ? "最大持仓" : "Max Positions"}
              value={String(getStrategyFieldNumber(strategy, "risk", "max_positions") ?? "-")}
              hint={
                isZh
                  ? "这个指标和回测的持仓上限、信号选股过程直接相关，适合放在详情页顶上"
                  : "This metric is directly tied to backtest position limits and signal selection, so it belongs near the top."
              }
            />
            <MetricCard
              label={isZh ? "最低信号强度" : "Minimum Strength"}
              value={String(getStrategyFieldNumber(strategy, "signal", "min_strength_score") ?? "-")}
              hint={
                isZh
                  ? "低于该阈值的 BUY 信号会保留审计记录，但不会进入选仓。"
                  : "BUY signals below this threshold remain auditable but are excluded from position selection."
              }
            />
            <MetricCard
              label={isZh ? "单票仓位" : "Position Size"}
              value={formatPercent(
                getStrategyFieldNumber(strategy, "risk", "position_size_pct"),
                0
              )}
              hint={
                isZh
                  ? "当前策略的单票 sizing 约束。后面做回测页时，也建议默认从这里自动带出"
                  : "Current single-position sizing constraint. This is also a good candidate for defaulting into backtests later."
              }
            />
          </section>

          <section className={surface.surface5}>
            {sectionCard(
              isZh ? "概览" : "Overview",
              isZh
                ? "把策略身份、运行约束和执行检查放在同一块横向总览里，首屏就能把这套策略看完整"
                : "Put identity, runtime constraints, and execution checks into one overview so the first screen already explains the strategy clearly.",
              <div className={responsiveGridStyles.strategyOverview}>
                <div>
                  <div className={surface.surface35}>
                    <Badge>{strategy.status}</Badge>
                    <Badge tone="info">{getTypeLabel(strategy.strategy_type, catalog)}</Badge>
                  </div>

                  <div
                    className={surface.surface36}
                  >
                    {getStrategyDescription(strategy)}
                  </div>

                  {infoRow(isZh ? "策略 ID" : "Strategy ID", strategy.id)}
                  {infoRow(isZh ? "策略族 Key" : "Strategy Family Key", strategy.strategy_key)}
                  {infoRow(isZh ? "类型" : "Type", String(strategy.strategy_type))}
                  {infoRow(
                    isZh ? "调仓频率" : "Rebalance",
                    getStrategyFieldText(strategy, "execution", "rebalance") || "-"
                  )}
                  {infoRow(
                    isZh ? "运行时机" : "Run Timing",
                    getStrategyFieldText(strategy, "execution", "run_at") || "-"
                  )}
                  {infoRow(
                    isZh ? "时间框架" : "Timeframe",
                    getStrategyFieldText(strategy, "execution", "timeframe") || "-"
                  )}
                  {infoRow(
                    isZh ? "股票池" : "Universe",
                    previewSymbols(universeSymbols, 20, locale)
                  )}
                  {infoRow(isZh ? "创建时间" : "Created At", formatDateTime(strategy.created_at, locale))}
                  {infoRow(isZh ? "更新时间" : "Updated At", formatDateTime(strategy.updated_at, locale))}
                </div>

                <div
                  className={surface.surface37}
                >
                  <div className={surface.surface17}>
                    <div className={surface.surface24}>
                      {isZh ? "执行检查" : "Execution Checks"}
                    </div>
                    <div className={surface.surface38}>
                      {isZh
                        ? "执行时仍会检查参数、行情数据和交易权限。"
                        : "Execution still checks parameters, market data, and trading permissions."}
                    </div>
                  </div>

                  <div
                    className={surface.inline2} style={{ background: getStrategyFieldText(strategy, "execution", "timeframe") === "1d"
                          ? "var(--selected)"
                          : "var(--danger-bg)", border: getStrategyFieldText(strategy, "execution", "timeframe") === "1d"
                          ? "1px solid var(--line)"
                          : "1px solid var(--line)", color: getStrategyFieldText(strategy, "execution", "timeframe") === "1d"
                          ? "var(--muted)"
                          : "var(--danger)" }}
                  >
                    {isZh ? "时间框架检查" : "Timeframe Check"}:{" "}
                    {getStrategyFieldText(strategy, "execution", "timeframe") || (isZh ? "未设置" : "Not set")}
                  </div>
                  <div
                    className={surface.inline3} style={{ background: universeSymbols.length > 0
                        ? "var(--panel)"
                        : "var(--danger-bg)", border: universeSymbols.length > 0
                        ? "1px solid var(--line)"
                        : "1px solid var(--line)", color: universeSymbols.length > 0 ? "var(--ink)" : "var(--danger)" }}
                  >
                    {isZh ? "股票池检查" : "Universe Check"}:{" "}
                    {universeSymbols.length > 0
                      ? isZh
                        ? `已配置 ${universeSymbols.length} 个 symbol`
                        : `${universeSymbols.length} symbols configured`
                      : isZh
                        ? "当前没有手动股票池，回测可能无法直接运行"
                        : "No manual universe is configured, so backtests may not run directly."}
                  </div>
                </div>
              </div>
            )}
          </section>

          <section id={domId("rename")} className={surface.surface5}>
            {sectionCard(
              isZh ? "改名" : "Rename",
              isZh
                ? "改名更新整个策略族的展示名称，不改变版本 ID 或参数，也不会并入其他策略族。"
                : "Renaming updates the display name of every version in this family, without changing version IDs or rules.",
              <form
                onSubmit={handleRename}
                className={surface.surface39}
              >
                <label className={surface.surface40}>
                  <span className={surface.surface41}>
                    {isZh ? "新的策略名" : "New Strategy Name"}
                  </span>
                  <input
                    value={renameValue}
                    onChange={(e) => {
                      setRenameValue(e.target.value);
                      setRenameSuccess(null);
                    }}
                    placeholder={isZh ? "输入新的策略名称" : "Enter a new strategy name"}
                    className={surface.surface42}
                  />
                </label>
                <Button variant="secondary"
                  type="submit"
                  disabled={renameSaving}
                  className={surface.surface43}
                >
                  {renameSaving ? (isZh ? "保存中..." : "Saving...") : isZh ? "保存新名称" : "Save New Name"}
                </Button>
                {renameSuccess ? (
                  <div
                    className={surface.surface44}
                  >
                    {renameSuccess}
                  </div>
                ) : null}
                {renameError ? (
                  <div
                    className={surface.surface45}
                  >
                    {renameError}
                  </div>
                ) : null}
                <div
                  className={surface.surface46}
                >
                  {isZh
                    ? "改名会更新同一策略全部版本的展示名称，不改变版本 ID、规则、回测和 allocation 引用。"
                    : "Renaming updates every version’s display name without changing version IDs, rules, backtests or allocation references."}
                </div>
              </form>
            )}
          </section>

          <section id={domId("danger-zone")} className={surface.surface5}>
            {sectionCard(
              isZh ? "删除策略" : "Delete Strategy",
              isZh
                ? "只能删除没有历史或其他引用的版本。有回测、研究、信号、交易或 allocation 引用时，请归档以保留证据。"
                : "Only unreferenced versions can be deleted. Archive versions with backtests, research, signals, transactions or allocations to preserve evidence.",
              <div
                className={surface.surface13}
              >
                <div
                  className={surface.errorBlock}
                >
                  {isZh
                    ? "归档可保留完整规则与历史。当前版本存在其他兄弟版本时，删除前需先设定另一个当前版本。"
                    : "Archiving preserves rules and history. Select another current version before deleting a current version that has siblings."}
                </div>
                <div className={surface.surface47}>
                  <Button variant="danger"
                    type="button"
                    onClick={() => void handleDelete()}
                    disabled={deleteSaving}
                    className={surface.inline4} style={{ background: deleteSaving ? "var(--danger-bg)" : "var(--danger-bg)", cursor: deleteSaving ? "not-allowed" : "pointer" }}
                  >
                    {deleteSaving
                      ? (isZh ? "删除中..." : "Deleting...")
                      : isZh
                        ? "删除这条策略"
                        : "Delete This Strategy"}
                  </Button>
                </div>
              </div>
            )}
          </section>
          </details>
          <details className={researchStyles.panel}><summary>{isZh ? '高级参数与技术检查' : 'Advanced parameters & technical inspection'}</summary>
          <section className={responsiveGridStyles.strategyPayloadGrid}>
            {sectionCard(
              isZh ? "标准化参数" : "Normalized Params",
              isZh
                ? "这里展示后端返回的标准化策略参数，也就是你真正持久化并拿去驱动执行逻辑的配置"
                : "This shows the normalized strategy params returned by the backend, which are the actual persisted settings driving execution logic.",
              <div className={surface.surface48}>
                <div className={surface.collapsedSummary}>
                  <div className={surface.collapsedSummaryText}>
                    {jsonSummary(strategy.params, locale)}
                  </div>
                  <Button variant="secondary"
                    type="button"
                    onClick={() => setShowParamsJson((current) => !current)}
                    className={surface.collapseButton}
                  >
                    {showParamsJson ? (isZh ? "收起详情" : "Hide Details") : isZh ? "展开详情" : "Show Details"}
                  </Button>
                </div>
                {showParamsJson ? (
                  <pre
                    className={surface.surface49}
                  >
                    {JSON.stringify(strategy.params, null, 2)}
                  </pre>
                ) : null}
              </div>
            )}

            {sectionCard(
              "Runtime Payload",
              isZh
                ? "这里展示 `/runtime` 返回的运行时 payload。以后接引擎、回测和调仓时，前端就可以明确看到后端实际消费的那份结构"
                : "This shows the payload returned by `/runtime`, so the frontend can see the exact structure consumed by the backend.",
              <div className={surface.surface48}>
                <div className={surface.collapsedSummary}>
                  <div className={surface.collapsedSummaryText}>
                    {jsonSummary(runtime, locale)}
                  </div>
                  <Button variant="secondary"
                    type="button"
                    onClick={() => setShowRuntimeJson((current) => !current)}
                    className={surface.collapseButton}
                  >
                    {showRuntimeJson ? (isZh ? "收起详情" : "Hide Details") : isZh ? "展开详情" : "Show Details"}
                  </Button>
                </div>
                {showRuntimeJson ? (
                  <pre
                    className={surface.surface49}
                  >
                    {JSON.stringify(runtime, null, 2)}
                  </pre>
                ) : null}
              </div>
            )}
          </section>
          </details>
        </>
      ) : null}
    </AppShell>
  );
}
