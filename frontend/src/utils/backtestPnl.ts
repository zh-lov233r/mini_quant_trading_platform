import type { BacktestDetailOut, BacktestTransactionOut } from "@/types/backtest";
import { compactBacktestPositions } from "./backtestPositions";
import { type BacktestLifecycleMatch, chronologicalBacktestFills, remainingBacktestQuantity, securityKey } from "./backtestTransactions";

function netCashFlow(txn: BacktestTransactionOut, qty = txn.qty, fee = (txn.fee ?? 0) * (qty / txn.qty)): number {
  const flow = txn.meta?.net_cash_flow;
  if (typeof flow === "number" && Number.isFinite(flow) && (txn.side !== "BUY" || flow < 0)) {
    return flow * (qty / txn.qty);
  }
  return (txn.side === "BUY" ? -qty : qty) * txn.price - fee;
}

export function backtestLifecyclePnl(match: BacktestLifecycleMatch, markPrice: number | null) {
  const { entry, exit, entryQty, qty, entryFee, exitFee } = match;
  const entryCost = -netCashFlow(entry, entryQty, entryFee);
  if (!exit) return { entryCost, pnl: markPrice == null ? null : qty * markPrice - entryCost };
  const proceeds = match.exitProceeds ?? netCashFlow(exit, qty, exitFee);
  const pnl = proceeds - entryCost;
  const roundoff = 8 * Number.EPSILON * Math.max(Math.abs(proceeds), Math.abs(entryCost));
  return { entryCost, pnl: Math.abs(pnl) <= roundoff ? 0 : pnl };
}

export function summarizeClosedLifecycles(rows: ReadonlyArray<{ status: "closed" | "open"; pnl: number | null }>) {
  let closedCount = 0, wins = 0, gains = 0, losses = 0;
  for (const { status, pnl } of rows) {
    if (status !== "closed" || pnl == null) continue;
    closedCount++;
    if (pnl > 0) {
      wins++;
      gains += pnl;
    } else {
      losses -= pnl;
    }
  }
  const reasons: Record<string, string> = {};
  if (!closedCount) reasons.win_rate = reasons.profit_factor = "no_closed_trades";
  else if (!losses) reasons.profit_factor = gains ? "no_losing_trades" : "all_closed_trades_flat";
  return {
    closed_batch_count: closedCount,
    win_rate: closedCount ? wins / closedCount : null,
    profit_factor: losses ? gains / losses : null,
    metric_unavailable_reasons: reasons,
  };
}

export interface SymbolPnlRow {
  key: string;
  symbol: string;
  ambiguousChart: boolean;
  realizedPnl: number;
  unrealizedPnl: number | null;
  totalPnl: number | null;
  netQty: number;
  marketValue: number | null;
  lastPrice: number | null;
  tradeCount: number;
}

/** Keep the moving-average cost of each instrument through ticker changes. */
export function buildSymbolPnlRows(run: Pick<BacktestDetailOut, "transactions" | "latest_snapshot">): SymbolPnlRow[] {
  const states = new Map<string, {
    symbols: Set<string>; qty: number; cost: number; realizedPnl: number; tradeCount: number;
  }>();
  const symbolOwners = new Map<string, Set<string>>();
  function recordSymbol(key: string, value: string) {
    const symbol = value.toUpperCase();
    const owners = symbolOwners.get(symbol) ?? new Set<string>();
    owners.add(key);
    symbolOwners.set(symbol, owners);
    states.get(key)?.symbols.add(symbol);
  }
  for (const { transaction: txn, key, factor, fullExit } of chronologicalBacktestFills(run.transactions)) {
    const state = states.get(key) ?? { symbols: new Set<string>(), qty: 0, cost: 0, realizedPnl: 0, tradeCount: 0 };
    states.set(key, state);
    recordSymbol(key, txn.symbol);
    state.tradeCount++;
    state.qty *= factor;
    if (txn.side === "BUY") {
      state.cost -= netCashFlow(txn);
      state.qty += txn.qty;
    } else if (txn.side === "SELL" && state.qty > 0) {
      const qty = fullExit ? state.qty : Math.min(state.qty, txn.qty);
      const cost = state.cost * (qty / state.qty);
      state.realizedPnl += netCashFlow(txn, fullExit ? txn.qty : qty) - cost;
      state.qty = remainingBacktestQuantity(state.qty, qty);
      state.cost = state.qty ? state.cost - cost : 0;
    }
  }

  const positions = run.latest_snapshot?.positions ?? {};
  const marks = new Map<string, { close: number | null; value: number | null; qty: number | null }>();
  for (const position of compactBacktestPositions(positions)) {
    const payload = positions[position.symbol];
    const id = payload && typeof payload === "object" && "instrument_id" in payload ? payload.instrument_id : null;
    const owners = symbolOwners.get(position.symbol.toUpperCase());
    const key = typeof id === "number" ? securityKey({ instrument_id: id, symbol: position.symbol })
      : owners?.size === 1 ? Array.from(owners)[0] : null;
    if (!key) continue;
    recordSymbol(key, position.symbol);
    marks.set(key, { close: position.closePrice, value: position.marketValue, qty: position.quantity });
  }

  const rows: SymbolPnlRow[] = [];
  for (const [key, state] of states) {
    const symbols = Array.from(state.symbols);
    const reused = symbols.some(s => (symbolOwners.get(s)?.size ?? 0) > 1);
    const mark = state.qty > 0 ? marks.get(key) : undefined;
    const marketValue = state.qty > 0 ? mark?.value ?? null : 0;
    const unrealizedPnl = marketValue == null ? null : marketValue - state.cost;
    rows.push({
      key, symbol: symbols.join(" → ") + (reused ? " · " + key : ""),
      ambiguousChart: reused || symbols.length > 1, realizedPnl: state.realizedPnl, unrealizedPnl,
      totalPnl: unrealizedPnl == null ? null : state.realizedPnl + unrealizedPnl,
      netQty: mark?.qty != null && mark.qty > 0 ? mark.qty : state.qty,
      marketValue, lastPrice: mark?.close ?? null, tradeCount: state.tradeCount,
    });
  }
  return rows.sort((a, b) => {
    if (a.totalPnl == null || b.totalPnl == null) return Number(a.totalPnl == null) - Number(b.totalPnl == null);
    if (a.totalPnl >= 0 && b.totalPnl >= 0) return b.totalPnl - a.totalPnl;
    if (a.totalPnl < 0 && b.totalPnl < 0) return a.totalPnl - b.totalPnl;
    return a.totalPnl >= 0 ? -1 : 1;
  });
}
