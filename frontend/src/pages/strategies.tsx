import surface from "./strategies.module.css";
import terminal from "@/styles/Terminal.module.css";
import researchStyles from "@/styles/Research.module.css";
import motion from "@/styles/Motion.module.css";
import { useEffect, useState, type CSSProperties } from "react";
import {
  deleteStrategy, extractStrategyDeleteConflictMessage, getStrategyCatalog,
  isStrategyDeleteCloseRequired, listStrategyFamilies,
} from "@/api/strategies";
import { ApiError } from "@/api/client";
import AppShell from "@/components/AppShell";
import Badge from "@/components/Badge";
import MetricCard from "@/components/MetricCard";
import { StrategyEvidenceSummary, useStrategyEvidence } from "@/components/research/StrategyEvidence";
import { strategyOriginLabel } from "@/components/strategies/StrategyUsagePanel";
import { Button, buttonClassName } from "@/components/workspace/Button";
import { useWorkspaceConfirm } from "@/components/workspace/ConfirmProvider";
import { SelectControl } from "@/components/workspace/SelectControl";
import Link from "@/components/workspace/WorkspaceLink";
import {
  DialogGroup as ContextGroup, DialogLink as ContextLink, DialogLinks as ContextLinks,
  DialogStack as ContextStack, DialogStat as ContextStat, DialogStats as ContextStats, WorkspaceDialog,
} from "@/components/workspace/WorkspaceDialog";
import { strategyLibraryMessages } from "@/i18n/messages/strategy-library";
import { useI18n } from "@/i18n/provider";
import type { StrategyCatalogItem, StrategyFamilyPage, StrategyOriginKind, StrategyOut, StrategyStatus, StrategyType } from "@/types/strategy";
import {
  formatDateTime, formatPercent, getStrategyDescription, getStrategyCategoryPresentation,
  getStrategyFieldNumber, getStrategyFieldText, getUniverseSummary,
} from "@/utils/strategy";

const PAGE_SIZE = 20;

export default function StrategiesPage() {
  const confirm = useWorkspaceConfirm();
  const { locale } = useI18n();
  const isZh = locale === "zh-CN";
  const copy = strategyLibraryMessages[locale];
  const [data, setData] = useState<StrategyFamilyPage | null>(null);
  const [catalog, setCatalog] = useState<StrategyCatalogItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [deletingStrategyId, setDeletingStrategyId] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<StrategyStatus | "all">("all");
  const [typeFilter, setTypeFilter] = useState<StrategyType | "all">("all");
  const [originFilter, setOriginFilter] = useState<StrategyOriginKind | "all">("all");
  const [selectedStrategy, setSelectedStrategy] = useState<StrategyOut | null>(null);
  const [page, setPage] = useState(0);
  const [reload, setReload] = useState(0);
  const items = data?.items ?? [];
  const total = data?.total ?? 0;
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const visiblePage = data ? Math.floor(data.offset / PAGE_SIZE) : page;
  const filtering = Boolean(search.trim()) || statusFilter !== "all" || typeFilter !== "all" || originFilter !== "all";
  const evidenceQuery = useStrategyEvidence(items.flatMap((family) => family.current ? [family.current.id] : []));
  const categoryEntries = catalog.map(({ strategy_type }) => ({
    strategyType: strategy_type,
    count: data?.category_counts[strategy_type] ?? 0,
    presentation: getStrategyCategoryPresentation(strategy_type, locale),
  }));

  useEffect(() => {
    let cancelled = false;
    setLoading(true); setError(null);
    Promise.all([
      listStrategyFamilies({ q: search, strategyType: typeFilter === "all" ? undefined : typeFilter,
        status: statusFilter === "all" ? undefined : statusFilter, origin: originFilter === "all" ? undefined : originFilter,
        limit: PAGE_SIZE, offset: page * PAGE_SIZE }),
      getStrategyCatalog(),
    ]).then(([families, nextCatalog]) => {
      if (cancelled) return;
      const lastPage = Math.max(0, Math.ceil(families.total / PAGE_SIZE) - 1);
      if (page > lastPage) { setPage(lastPage); return; }
      setData(families); setCatalog(nextCatalog);
    }).catch((cause: unknown) => {
      if (!cancelled) setError(cause instanceof Error ? cause.message : String(cause));
    }).finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [search, statusFilter, typeFilter, originFilter, page, reload]);

  const handleDelete = async (item: StrategyOut) => {
    const accepted = await confirm(isZh
      ? `确认删除策略 "${item.name}" 吗？有历史、研究或执行引用的版本不能删除，请改为归档。这个操作不能撤销。`
      : `Delete strategy "${item.name}"? Versions with history, research or execution references must be archived instead. This action cannot be undone.`);
    if (!accepted) return;
    try {
      setDeletingStrategyId(item.id); setDeleteError(null);
      await deleteStrategy(item.id);
      setSelectedStrategy(null); setReload((value) => value + 1);
    } catch (cause) {
      const detail = cause instanceof ApiError ? cause.detail : undefined;
      if (isStrategyDeleteCloseRequired(detail)) {
        const message = extractStrategyDeleteConflictMessage(detail);
        const closeAccepted = await confirm(isZh
          ? `检测到 Alpaca 上还有这条策略的持仓：${message}\n\n如果继续删除，系统会先尝试市价平仓，再删除策略。是否继续？`
          : `Alpaca still has open positions for this strategy: ${message}\n\nIf you continue, the system will try to flatten them first and then delete the strategy. Continue?`);
        if (!closeAccepted) return;
        try {
          await deleteStrategy(item.id, { closePositions: true });
          setSelectedStrategy(null); setReload((value) => value + 1);
        } catch (retryCause) {
          setDeleteError(retryCause instanceof Error ? retryCause.message : String(retryCause));
        }
      } else {
        setDeleteError(extractStrategyDeleteConflictMessage(detail) || (cause instanceof Error ? cause.message : String(cause)));
      }
    } finally { setDeletingStrategyId(null); }
  };

  return <AppShell title={isZh ? "策略库" : "Strategy Library"}
    subtitle={isZh ? "按家族管理策略，查看当前版本、历史来源、研究证据与实际使用。" : "Manage strategy families, their current versions, origins, evidence and usage."}
    actions={<>
      <Link href="/strategies/new" className={buttonClassName("primary")}>{isZh ? "新建策略" : "New Strategy"}</Link>
      <WorkspaceDialog triggerLabel={isZh ? "筛选概览" : "Filter Summary"} title={isZh ? "筛选与概览" : "Filters & Summary"}>
        <ContextStack>
          <ContextGroup title={copy.families}><ContextStats><ContextStat label={copy.families} value={total} /><ContextStat label={copy.versions} value={data?.total_versions ?? 0} /></ContextStats></ContextGroup>
          <ContextGroup title={isZh ? "当前筛选" : "Current Filters"}><ContextStats><ContextStat label={isZh ? "搜索" : "Search"} value={search || (isZh ? "全部" : "All")} /><ContextStat label={isZh ? "类别" : "Category"} value={typeFilter} /><ContextStat label={copy.lifecycle} value={statusFilter} /><ContextStat label={copy.source} value={originFilter === "all" ? (isZh ? "全部" : "All") : strategyOriginLabel(originFilter, locale)} /></ContextStats></ContextGroup>
          <ContextGroup title={isZh ? "快速入口" : "Quick Links"}><ContextLinks><ContextLink href="/strategies/new">{isZh ? "新建策略" : "New strategy"}</ContextLink><ContextLink href="/research">{isZh ? "Agent 研究" : "Agent research"}</ContextLink><ContextLink href="/backtests">{isZh ? "回测工作台" : "Backtests"}</ContextLink></ContextLinks></ContextGroup>
        </ContextStack>
      </WorkspaceDialog>
    </>}>
    {loading && <p role="status">{isZh ? "加载中..." : "Loading..."}</p>}
    {error && <p role="alert" className={surface.surface2}>{error} <Button variant="secondary" disabled={loading} onClick={() => setReload((value) => value + 1)}>{copy.retry}</Button></p>}
    {deleteError && <p role="alert" className={surface.surface2}>{deleteError}</p>}
    {data && <div className={`${motion.enter} ${surface.libraryResults}`}>
      <section className={surface.surface3}>
        <MetricCard label={copy.families} value={String(data.total)} hint={copy.familyTotalHint} />
        <MetricCard label={copy.versions} value={String(data.total_versions)} hint={isZh ? "匹配家族的全部历史版本。" : "All historical versions of the matching families."} />
      </section>
      <section aria-labelledby="strategy-category-heading" className={surface.surface4}>
        <div className={surface.surface5}><h2 id="strategy-category-heading" className={surface.surface6}>{isZh ? "策略大类" : "Strategy Categories"}</h2>
          <p className={surface.surface7}>{isZh ? "类别数量按全库家族的当前版本统计；混合家族可通过任何版本的大类匹配。" : "Category counts use current versions across the full library. Mixed families can match any version’s category."}</p></div>
        <div role="group" aria-label={isZh ? "按策略大类筛选" : "Filter by strategy category"} className={surface.surface8}>
          <Button variant="secondary" className={`${surface.inline1} strategy-category-filter`} aria-pressed={typeFilter === "all"} onClick={() => { setTypeFilter("all"); setPage(0); }}>
            {isZh ? "全部策略" : "All Strategies"}<span className={surface.surface9}>{Object.values(data.category_counts).reduce((sum, count) => sum + (count ?? 0), 0)}</span>
          </Button>
          {categoryEntries.filter((entry) => entry.count > 0 || entry.strategyType === typeFilter).map((entry) => <Button variant="secondary" key={entry.strategyType}
            className={`${surface.inline2} strategy-category-filter`} aria-pressed={typeFilter === entry.strategyType} onClick={() => { setTypeFilter(entry.strategyType); setPage(0); }}>
            <span aria-hidden="true" className={surface.inline3} style={{ background: entry.presentation.accent }} />{entry.presentation.label}<span className={surface.inline4}>{entry.count}</span>
          </Button>)}
        </div>
      </section>
      <section className={surface.surface4}><div className={surface.surface10}>
        <input aria-label={copy.search} className={surface.surface11} value={search} onChange={(event) => { setSearch(event.target.value); setPage(0); }} placeholder={copy.search} />
        <SelectControl aria-label={isZh ? "策略状态" : "Strategy status"} value={statusFilter} onValueChange={(value) => { setStatusFilter(value as StrategyStatus | "all"); setPage(0); }} options={[
          { value: "all", label: isZh ? "全部状态" : "All Statuses" }, { value: "draft", label: "draft" }, { value: "active", label: "active" }, { value: "archived", label: "archived" },
        ]} />
        <SelectControl aria-label={isZh ? "策略大类" : "Strategy category"} value={typeFilter} onValueChange={(value) => { setTypeFilter(value as StrategyType | "all"); setPage(0); }} options={[
          { value: "all", label: isZh ? "全部类型" : "All Types" }, ...categoryEntries.map((entry) => ({ value: entry.strategyType, label: entry.presentation.label, accent: entry.presentation.accent })),
        ]} />
        <SelectControl aria-label={copy.source} value={originFilter} onValueChange={(value) => { setOriginFilter(value as StrategyOriginKind | "all"); setPage(0); }} options={[
          { value: "all", label: isZh ? "全部来源" : "All sources" }, ...(["research", "adopted", "unknown"] as const).map((kind) => ({ value: kind, label: strategyOriginLabel(kind, locale) })),
        ]} />
      </div></section>
      <p className={surface.surface13}>{isZh ? "当前显示 " : "Showing "}<strong>{items.length}</strong> / {total} {copy.families}</p>
      {evidenceQuery.error && <p role="alert" className={researchStyles.error}>{evidenceQuery.error}<Button variant="secondary" onClick={() => void evidenceQuery.refresh()}>{isZh ? "重试证据加载" : "Retry evidence"}</Button></p>}
      <div className={researchStyles.footer}>
        <Button variant="secondary" disabled={loading || visiblePage === 0} onClick={() => { setPage(visiblePage - 1); setReload((value) => value + 1); }}>{isZh ? "上一页" : "Previous"}</Button>
        <span>{visiblePage + 1} / {pageCount}</span>
        <Button variant="secondary" disabled={loading || visiblePage + 1 >= pageCount} onClick={() => { setPage(visiblePage + 1); setReload((value) => value + 1); }}>{isZh ? "下一页" : "Next"}</Button>
      </div>
      {items.length === 0 ? <p className={surface.surface12}>{search || statusFilter !== "all" || typeFilter !== "all" || originFilter !== "all" ? copy.noMatches : copy.noFamilies}</p> :
        <div className={terminal.tableScroll} tabIndex={0} role="region" aria-label={isZh ? "策略列表" : "Strategies"}>
          <table className={terminal.table}>
            <thead><tr>{(isZh ? ["家族 / 当前版本", "策略大类", "生命周期", "可用性", "来源", "研究证据", "更新时间", "操作"] : ["Family / current version", "Category", "Lifecycle", "Availability", "Source", "Research evidence", "Updated", "Actions"]).map((label) => <th scope="col" key={label}>{label}</th>)}</tr></thead>
            <tbody>{items.map((family) => {
              const item = family.current;
              const targetId = item?.id ?? family.matched_version.id;
              const category = getStrategyCategoryPresentation(item?.strategy_type ?? family.matched_version.strategy_type, locale);
              return <tr key={family.strategy_key} style={{ "--category-color": category.accent, "--category-rgb": category.accentRgb } as CSSProperties}>
                <td className={`${terminal.name} ${surface.strategyName}`}>
                  {item ? <Button variant="ghost" className={terminal.preview} onClick={() => setSelectedStrategy(item)}>{family.name}</Button> : <Link href={`/strategies/${targetId}`}>{family.name}</Link>}
                  <div className={terminal.meta}>{item ? `${copy.currentVersion} v${item.version}` : copy.noCurrent} · {family.version_count} {copy.versions}</div>
                  <div className={terminal.meta}>{family.strategy_key}</div>
                  {filtering && family.matched_version.id !== item?.id && <Link href={`/strategies/${family.matched_version.id}`} className={surface.matchLink}>{isZh ? "匹配" : "Matches"} v{family.matched_version.version} · {getStrategyCategoryPresentation(family.matched_version.strategy_type, locale).label}</Link>}
                </td>
                <td><span className={terminal.category}><span className={terminal.dot} />{category.label}</span>
                  {family.strategy_types.length > 1 && <div className={terminal.meta}><Badge>{copy.mixedTypes}</Badge><div>{family.strategy_types.map((kind) => getStrategyCategoryPresentation(kind, locale).label).join(" · ")}</div></div>}
                </td>
                <td>{item ? <Badge tone={item.status === "active" ? "info" : "neutral"}>{item.status}</Badge> : "—"}</td>
                <td>{item ? <Badge tone={item.execution_unavailable_reason ? "warning" : "neutral"}>{item.execution_unavailable_reason === "algorithm_revision_unknown" ? copy.unknownAlgorithm : item.execution_unavailable_reason ? copy.unavailable : copy.available}</Badge> : "—"}</td>
                <td>{family.current_origin ? strategyOriginLabel(family.current_origin, locale) : "—"}</td>
                <td><StrategyEvidenceSummary compact evidence={evidenceQuery.data?.items.find((evidence) => evidence.strategy_id === item?.id)} /></td>
                <td className={terminal.nowrap}>{formatDateTime(family.updated_at, locale)}</td>
                <td><div className={terminal.actions}>
                  <Link className={buttonClassName("ghost")} href={`/strategies/${targetId}`}>{isZh ? "查看详情" : "View Details"}</Link>
                  <Link className={buttonClassName("ghost")} href={`/strategies/${targetId}?section=history`}>{copy.history}</Link>
                  {item && !item.execution_unavailable_reason && <Link className={buttonClassName("ghost")} href={`/strategies/${targetId}/edit`}>{copy.createVersion}</Link>}
                  <Link className={buttonClassName("ghost")} href={`/strategies/new?cloneFrom=${encodeURIComponent(targetId)}`}>{copy.copyIndependent}</Link>
                  <Link className={buttonClassName("ghost")} href={`/strategies/${targetId}?section=evidence`}>{copy.viewEvidence}</Link>
                  <Link className={buttonClassName("ghost")} href={`/strategies/${targetId}?section=usage`}>{copy.viewUsage}</Link>
                  {item && <Button variant="danger" disabled={deletingStrategyId === item.id} onClick={() => void handleDelete(item)}>{deletingStrategyId === item.id ? (isZh ? "删除中..." : "Deleting...") : (isZh ? "删除策略" : "Delete")}</Button>}
                </div></td>
              </tr>;
            })}</tbody>
          </table>
        </div>}
      <WorkspaceDialog open={selectedStrategy !== null} onOpenChange={(open) => { if (!open) setSelectedStrategy(null); }} title={selectedStrategy?.name || (isZh ? "策略预览" : "Strategy Preview")}>
        {selectedStrategy && <ContextStack>
          <ContextGroup title={isZh ? "策略身份" : "Strategy Identity"}><ContextStats>
            <ContextStat label={isZh ? "技术类型" : "Technical type"} value={selectedStrategy.strategy_type} />
            <ContextStat label={isZh ? "版本" : "Version"} value={`v${selectedStrategy.version}`} />
            <ContextStat label={copy.lifecycle} value={selectedStrategy.status} />
            <ContextStat label={copy.availability} value={selectedStrategy.execution_unavailable_reason ? copy.unavailable : copy.available} />
            <ContextStat label={isZh ? "股票池" : "Universe"} value={getUniverseSummary(selectedStrategy)} />
            <ContextStat label={isZh ? "最大持仓" : "Max positions"} value={getStrategyFieldNumber(selectedStrategy, "risk", "max_positions") ?? "-"} />
            <ContextStat label={isZh ? "单票仓位" : "Position size"} value={formatPercent(getStrategyFieldNumber(selectedStrategy, "risk", "position_size_pct"), 0)} />
            <ContextStat label={isZh ? "调仓频率" : "Rebalance"} value={getStrategyFieldText(selectedStrategy, "execution", "rebalance") || "-"} />
            <ContextStat label={isZh ? "运行时机" : "Run at"} value={getStrategyFieldText(selectedStrategy, "execution", "run_at") || "-"} />
            <ContextStat label="ID" value={selectedStrategy.id} />
          </ContextStats></ContextGroup>
          <ContextGroup title={isZh ? "策略说明" : "Description"}>{getStrategyDescription(selectedStrategy)}</ContextGroup>
          <ContextGroup title={copy.evidence}><StrategyEvidenceSummary evidence={evidenceQuery.data?.items.find((evidence) => evidence.strategy_id === selectedStrategy.id)} /></ContextGroup>
          <ContextLinks>
            <ContextLink href={`/strategies/${selectedStrategy.id}`}>{isZh ? "打开策略详情" : "Open strategy detail"}</ContextLink>
            {!selectedStrategy.execution_unavailable_reason && <ContextLink href={`/strategies/${selectedStrategy.id}/edit`}>{copy.createVersion}</ContextLink>}
            <ContextLink href={`/strategies/new?cloneFrom=${encodeURIComponent(selectedStrategy.id)}`}>{copy.copyIndependent}</ContextLink>
            {!selectedStrategy.execution_unavailable_reason && <ContextLink href={`/backtests?strategyId=${selectedStrategy.id}`}>{isZh ? "使用此策略回测" : "Backtest this strategy"}</ContextLink>}
            <ContextLink href={`/strategies/${selectedStrategy.id}?section=usage`}>{copy.viewUsage}</ContextLink>
          </ContextLinks>
        </ContextStack>}
      </WorkspaceDialog>
    </div>}
  </AppShell>;
}
