import { useWorkspaceTab } from "@/components/workspace/WorkspaceTabContext";
import surface from "./stock-baskets.module.css";
import { Button } from "@/components/workspace/Button";
import type { CSSProperties, FormEvent } from "react";
import { useEffect, useMemo, useState } from "react";

import { getBasketHistory, createStockBasket, listStockBaskets, updateStockBasket } from "@/api/stock-baskets";
import AppShell, { PageActionLink } from "@/components/AppShell";
import Badge from "@/components/Badge";
import MetricCard from "@/components/MetricCard";
import { StockBasketSelector } from "@/components/StockBasketSelector";
import { SelectControl } from "@/components/workspace/SelectControl";
import { WorkspaceDialog } from "@/components/workspace/WorkspaceDialog";
import { useI18n } from "@/i18n/provider";
import type { BasketHistory, StockBasketCreate, StockBasketOut } from "@/types/stock-basket";
import { formatDateTime } from "@/utils/strategy";

function formatSymbolPreview(symbols: string[], limit = 20): string {
  if (symbols.length <= limit) {
    return symbols.join(", ");
  }
  return `${symbols.slice(0, limit).join(", ")} ... +${symbols.length - limit}`;
}

function BasketHistoryPanel({ id }: { id: string }) {
  const { locale } = useI18n();
  const zh = locale === "zh-CN";
  const [history, setHistory] = useState<BasketHistory | null>(null);
  const [failed, setFailed] = useState(false);
  const [loading, setLoading] = useState(false);
  const load = async () => {
    if (loading) return;
    setFailed(false);
    setLoading(true);
    try {
      setHistory(await getBasketHistory(id));
    } catch {
      setFailed(true);
    } finally {
      setLoading(false);
    }
  };
  return (
    <details onToggle={(event) => { if (event.currentTarget.open) void load(); }}>
      <summary style={{ cursor: "pointer" }}>{zh ? "自动变更记录与待核查代码" : "Automatic changes and symbols to review"}</summary>
      {loading ? <p role="status">{zh ? "正在读取…" : "Loading…"}</p> : failed ? (
        <p role="alert">{zh ? "读取失败。" : "Could not load history. "}
          <button type="button" onClick={load}>{zh ? "重试" : "Retry"}</button>
        </p>
      ) : history ? (
        <>
          {history.halted.length > 0 && <p>{zh ? "已核实停牌 " : "Confirmed trading halts "}{history.halted.join(", ")}</p>}
          {history.unresolved.length > 0 && <p>{zh ? "身份不明、已停用或代码复用，需核查 " : "Unresolved, inactive or reused symbols to review "}{history.unresolved.join(", ")}</p>}
          {history.changes.length === 0 && <p>{zh ? "暂无自动变更记录" : "No automatic changes yet"}</p>}
          {history.changes.map((entry) => (
            <div key={entry.id} style={{ marginBlock: 10, overflowWrap: "anywhere" }}>
              <strong>{formatDateTime(entry.changed_at, locale)} · {entry.market} · {entry.trigger_source}</strong>
              {entry.renames.map((r) => <p key={r.instrument_id + r.symbol + r.effective}>{r.symbol} → {r.successor} · ID {r.instrument_id} · {r.effective} · {r.evidence}</p>)}
              {entry.added.length > 0 && <p>{zh ? "新增 " : "Added "}{entry.added.join(", ")}</p>}
              {entry.removed.length > 0 && <p>{zh ? "移出 " : "Removed "}{entry.removed.join(", ")}</p>}
            </div>
          ))}
        </>
      ) : null}
    </details>
  );
}

export function StockBasketForm({ basket, onSaved }: { basket: StockBasketOut | null; onSaved: (basket: StockBasketOut) => void }) {
  const { locale } = useI18n();
  const isZh = locale === "zh-CN";
  const [name, setName] = useState(basket?.name ?? "");
  const [description, setDescription] = useState(basket?.description ?? "");
  const [symbols, setSymbols] = useState<string[]>(() => basket?.symbols.slice() ?? []);
  const [status, setStatus] = useState(basket?.status ?? "active");
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const workspaceTab = useWorkspaceTab();

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setSubmitError(null);
    if (!name.trim()) {
      setSubmitError(isZh ? "请输入股票组合名称" : "Please enter a basket name");
      return;
    }
    if (symbols.length === 0) {
      setSubmitError(isZh ? "请至少添加一只股票" : "Please add at least one stock");
      return;
    }

    const payload: StockBasketCreate = {
      name: name.trim(),
      description: description.trim() || null,
      symbols,
      status,
    };

    try {
      setSubmitting(true);
      if (basket && !basket.updated_at) throw new Error("basket_changed_refresh_required");
      const created = basket?.updated_at
        ? await updateStockBasket(basket.id, { ...payload, expected_updated_at: basket.updated_at })
        : await createStockBasket(payload);
      workspaceTab?.dirty("form", false);
      onSaved(created);
    } catch (err) {
      if (err instanceof Error && err.message.includes("basket_changed_refresh_required")) {
        setSubmitError(isZh ? "股票组合已更新，请刷新后重新编辑。" : "This basket changed. Refresh before editing again.");
        return;
      }
      setSubmitError(err instanceof Error ? err.message : (isZh ? "保存股票组合失败" : "Failed to save the stock basket"));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <>
      <div className={surface.surface1}>
        <h2 className={surface.surface2}>
          {basket ? (isZh ? "编辑股票组合" : "Edit Stock Basket") : (isZh ? "创建股票组合" : "Create Stock Basket")}
        </h2>
        <p className={surface.subtitleStatic}>
          {isZh
            ? "组合可以是主题篮子、行业观察池、白名单或者你自己的高 conviction list"
            : "A basket can be a thematic list, sector watchlist, whitelist, or your own high-conviction set."}
        </p>
      </div>

      <form onSubmit={handleSubmit} className={surface.surface3}>
        <input
          aria-label={isZh ? "组合名称" : "Basket name"}
          value={name}
          maxLength={128}
          onChange={(e) => setName(e.target.value)}
          placeholder={isZh ? "组合名称，例如 Mega Cap Core" : "Basket name, for example Mega Cap Core"}
          className={surface.inputStatic}
        />
        <textarea
          aria-label={isZh ? "组合说明" : "Basket description"}
          value={description}
          maxLength={500}
          onChange={(e) => setDescription(e.target.value)}
          placeholder={
            isZh
              ? "描述这个组合的用途，例如：用于趋势策略的美股核心科技篮子"
              : "Describe what this basket is for, for example a US large-cap tech core basket for trend strategies"
          }
          rows={4}
          className={surface.static1}
        />
        <SelectControl
          aria-label={isZh ? "股票组合状态" : "Basket status"}
          value={status}
          onValueChange={setStatus}
          options={[
            { value: "active", label: "active" },
            { value: "draft", label: "draft" },
            { value: "archived", label: "archived" },
          ]}
        />

        <StockBasketSelector symbols={symbols} onChange={setSymbols} />

        <Button variant="primary" type="submit" disabled={submitting} className={surface.buttonStatic}>
          {submitting ? (isZh ? "保存中..." : "Saving...") : isZh ? "保存到股票库" : "Save Basket"}
        </Button>
      </form>

      {submitError ? <p className={surface.surface4}>{submitError}</p> : null}
    </>
  );
}

export default function StockBasketsPage() {
  const { locale } = useI18n();
  const isZh = locale === "zh-CN";
  const [items, setItems] = useState<StockBasketOut[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [editorOpen, setEditorOpen] = useState(false);
  const [editingBasket, setEditingBasket] = useState<StockBasketOut | null>(null);

  useEffect(() => {
    let cancelled = false;
    listStockBaskets()
      .then((baskets) => {
        if (!cancelled) {
          setItems(baskets);
        }
      })
      .catch((err: Error) => {
        if (!cancelled) {
          setError(err.message || (isZh ? "加载股票库失败" : "Failed to load stock baskets"));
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
  }, [isZh]);

  const stats = useMemo(() => {
    const active = items.filter((item) => item.status === "active").length;
    const archived = items.filter((item) => item.status === "archived").length;
    const symbols = items.reduce((sum, item) => sum + item.symbol_count, 0);
    return {
      total: items.length,
      active,
      archived,
      avgSize: items.length > 0 ? (symbols / items.length).toFixed(1) : "0",
    };
  }, [items]);

  return (
    <AppShell
      title={isZh ? "股票库" : "Stock Baskets"}
      subtitle={
        isZh
          ? "把常用股票组合沉淀成可复用的库，回测时直接绑定到策略上，不用每次手动改 universe"
          : "Turn commonly used stock groups into a reusable library so backtests can bind them directly instead of editing the universe every time."
      }
      actions={
        <>
          <PageActionLink href="/backtests">{isZh ? "去回测" : "Open Backtests"}</PageActionLink>
          <PageActionLink href="/stock-baskets" primary>{isZh ? "刷新股票库" : "Refresh Baskets"}</PageActionLink>
        </>
      }
    >
      {loading ? <p>{isZh ? "加载中..." : "Loading..."}</p> : null}
      {error ? <p className={surface.surface5}>{error}</p> : null}

      {!loading && !error ? (
        <>
          <section
            className={surface.surface6}
          >
            <MetricCard
              label={isZh ? "股票组合数" : "Basket Count"}
              value={String(stats.total)}
              hint={isZh ? "股票库里当前存了多少个可复用组合" : "How many reusable baskets are currently stored"}
            />
            <MetricCard
              label="Active"
              value={String(stats.active)}
              hint={isZh ? "这些组合会直接出现在回测工作台的下拉框里" : "These baskets appear directly in the backtest selector"}
            />
            <MetricCard
              label="Archived"
              value={String(stats.archived)}
              hint={isZh ? "历史上用过、但暂时不希望继续出现在默认选择里的组合" : "Baskets used before but currently hidden from default selection"}
            />
            <MetricCard
              label={isZh ? "平均规模" : "Average Size"}
              value={stats.avgSize}
              hint={isZh ? "平均每个组合里包含多少只股票" : "Average number of symbols per basket"}
            />
          </section>

          <WorkspaceDialog
            open={editorOpen}
            onOpenChange={(open) => {
              setEditorOpen(open);
              if (!open) return;
              setEditingBasket(null);
            }}
            triggerLabel={isZh ? "创建股票组合" : "Create Stock Basket"}
            title={editingBasket ? (isZh ? "编辑股票组合" : "Edit Stock Basket") : (isZh ? "创建股票组合" : "Create Stock Basket")}
            description={isZh ? "创建可供策略和回测复用的股票池。" : "Create a reusable stock universe for strategies and backtests."}
            size="form"
            triggerTone="primary"
          >
              <StockBasketForm
                key={editingBasket?.id ?? "create"}
                basket={editingBasket}
                onSaved={(saved) => {
                  setItems((prev) => [saved, ...prev.filter((item) => item.id !== saved.id)]);
                  setEditorOpen(false);
                }}
              />
          </WorkspaceDialog>

          <section className={surface.card}>
              <div
                className={surface.surface7}
              >
                <div>
                  <h2 className={surface.surface2}>
                    {isZh ? "已保存的组合" : "Saved Baskets"}
                  </h2>
                  <p className={surface.subtitleStatic}>
                    {isZh
                      ? "回测工作台会优先列出这里状态为 `active` 的股票组合"
                      : "The backtest workspace prioritizes baskets here that are marked `active`."}
                  </p>
                </div>
              </div>

              {items.length === 0 ? (
                <div className={surface.emptyStateStatic}>
                  {isZh
                    ? "还没有股票组合。先创建一个，回测时就能直接绑定到策略上"
                    : "No stock baskets yet. Create one first so backtests can bind it directly."}
                </div>
              ) : (
                <div className={surface.surface8}>
                  {items.map((item) => (
                    <article key={item.id} className={surface.listItem}>
                      <div
                        className={surface.surface9}
                      >
                        <div>
                          <h3 className={surface.surface10}>{item.name}</h3>
                          <div className={surface.surface11}>
                            <Badge tone={item.status === "active" ? "info" : "neutral"}>
                              {item.status}
                            </Badge>
                            <Badge tone="info">
                              {item.symbol_count} {isZh ? "symbols" : "symbols"}
                            </Badge>
                          </div>
                        </div>
                        <div className={surface.static2}>
                          {formatDateTime(item.updated_at || item.created_at, locale)}
                        </div>
                      </div>
                      <div className={surface.static3}>
                        {item.description?.trim() || (isZh ? "暂无说明" : "No description yet")}
                      </div>
                      <div className={surface.static4}>
                        {formatSymbolPreview(item.symbols, 20)}
                        <BasketHistoryPanel key={item.updated_at} id={item.id} />
                      </div>
                      <div className={surface.surface12}>
                        <Button variant="secondary"
                          type="button"
                          disabled={["All Common Stock", "All A Shares (Tushare)"].includes(item.name)}
                          title={["All Common Stock", "All A Shares (Tushare)"].includes(item.name) ? (isZh ? "系统维护组合；请新建独立组合" : "System-managed basket; create a separate basket") : undefined}
                          className={surface.inline1} style={{ opacity: ["All Common Stock", "All A Shares (Tushare)"].includes(item.name) ? 0.5 : 1 }}
                          onClick={() => {
                            setEditingBasket(item);
                            setEditorOpen(true);
                          }}
                        >{isZh ? "编辑" : "Edit"}</Button>
                      </div>
                    </article>
                  ))}
                </div>
              )}
          </section>
        </>
      ) : null}
    </AppShell>
  );
}

const bodyFont = "\"Avenir Next\", \"Segoe UI\", \"Helvetica Neue\", sans-serif";
