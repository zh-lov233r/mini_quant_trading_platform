import { describe, expect, it, vi } from "vitest";
import type { BacktestSignalOut, BacktestTransactionOut } from "@/types/backtest";
import { backtestLifecyclePnl, buildSymbolPnlRows, summarizeClosedLifecycles } from "./backtestPnl";
import { collectBacktestSignals } from "./backtestSignals";
import { matchBacktestPositionLifecycles, signalKey } from "./backtestTransactions";
import { signalStrengthResultLabel } from "./signalStrength";
import { toTradeDateKey } from "./tradingDate";

const buy: BacktestTransactionOut = {
  id: "b", instrument_id: 77, symbol: "OLD", qty: 10, price: 10, side: "BUY", ts: "2025-01-02T14:30:00Z",
};
const sell: BacktestTransactionOut = {
  ...buy, id: "s", symbol: "NEW", price: 12, side: "SELL", ts: "2025-01-03T14:30:00Z",
};

describe("backtest review identities", () => {
  it("closes by instrument across a rename and keeps reused symbols separate", () => {
    const reused = { ...buy, id: "r", instrument_id: 78, ts: "2025-01-06T14:30:00Z" };
    const transactions = [sell, reused, buy];
    const rows = buildSymbolPnlRows({ transactions });
    expect(rows).toMatchObject([
      { key: "id:77", netQty: 0, realizedPnl: 20, totalPnl: 20, ambiguousChart: true },
      { key: "id:78", netQty: 10, unrealizedPnl: null, totalPnl: null, ambiguousChart: true },
    ]);
    expect(matchBacktestPositionLifecycles(transactions)).toMatchObject([
      { entry: buy, exit: sell, qty: 10 }, { entry: reused, exit: null, qty: 10 },
    ]);
  });

  it("finds the open mark by ID even with an unrelated same-ticker snapshot", () => {
    const latest_snapshot = {
      ts: "2025-01-03T21:00:00Z", equity: 999,
      positions: {
        OLD: { instrument_id: 78, qty: 10, close: 1, market_value: 10 },
        NEW: { instrument_id: 77, qty: 10, close: 12, market_value: 120 },
      },
    };
    expect(buildSymbolPnlRows({ transactions: [buy], latest_snapshot })[0]).toMatchObject({
      marketValue: 120, lastPrice: 12, unrealizedPnl: 20, totalPnl: 20,
    });
  });

  it("joins a UTC fill reference to the same instant and displays the New York trading date", () => {
    const key = signalKey(buy, "2025-01-02T21:00:00+00:00");
    expect(signalKey(sell, "2025-01-02T13:00:00-08:00")).toEqual(key);
    expect(signalKey({ ...buy, instrument_id: 78 }, "2025-01-02T21:00:00Z")).not.toEqual(key);
    expect(signalKey(buy, null)).toBeNull();
    expect(toTradeDateKey("2025-07-03T20:00:00-07:00")).toEqual("2025-07-03");
    expect(signalStrengthResultLabel(null, null, "zh-CN")).toBe("待核实");
  });
});

describe("backtest review net P&L", () => {
  it("keeps each entry cost through a split, a staged buy and a reverse split", () => {
    const transactions = [
      { ...sell, ts: "2025-01-06T14:30:00Z", qty: 5, price: 32, fee: 2,
        meta: { position_quantity_before: 5, position_quantity_after: 0, net_cash_flow: 158 } },
      { ...buy, fee: 1, meta: { position_quantity_before: 0, position_quantity_after: 10, net_cash_flow: -101 } },
      { ...buy, id: "add", ts: sell.ts, qty: 5, price: 8.8, fee: 1,
        meta: { position_quantity_before: 20, position_quantity_after: 25, net_cash_flow: -45 } },
    ];
    const rows = buildSymbolPnlRows({ transactions });
    expect(rows[0]).toMatchObject({ netQty: 0, realizedPnl: 12, totalPnl: 12 });
    const matches = matchBacktestPositionLifecycles(transactions);
    expect(matches.map(m => [m.entryQty, m.qty, m.exit?.id])).toEqual([[10, 4, "s"], [5, 1, "s"]]);
    const [winner, loser] = matches.map(m => backtestLifecyclePnl(m, null));
    expect(winner.pnl).toBeCloseTo(25.4, 12);
    expect(loser.pnl).toBeCloseTo(-13.4, 12);
  });

  it.each([[3, 7], [.001, 1], [1e-20, 1]])("keeps a flat exit flat for %s and %s shares", (first, second) => {
    const total = first + second;
    const transactions = [
      { ...buy, qty: first, price: 9, meta: { position_quantity_before: 0, position_quantity_after: first, net_cash_flow: -9 * first } },
      { ...buy, id: "add", ts: sell.ts, qty: second, price: 9,
        meta: { position_quantity_before: first, position_quantity_after: total, net_cash_flow: -9 * second } },
      { ...sell, ts: "2025-01-06T14:30:00Z", qty: total, price: 9,
        meta: { position_quantity_before: total, position_quantity_after: 0, net_cash_flow: 9 * total } },
    ];
    const matches = matchBacktestPositionLifecycles(transactions);
    expect(matches.map(m => backtestLifecyclePnl(m, null).pnl)).toEqual([0, 0]);
  });

  it("preserves a real gain on a tiny lot", () => {
    const [tiny] = matchBacktestPositionLifecycles([{ ...buy, qty: 1e-20 }, { ...sell, qty: 1e-20 }]);
    expect(backtestLifecyclePnl(tiny, null).pnl).toBeCloseTo(2e-20, 32);
  });

  it("rescales the remaining lot to its terminal snapshot without changing cost", () => {
    const transactions = [
      { ...buy, qty: 4, fee: 1, meta: { position_quantity_after: 4 } },
      { ...sell, qty: 1, price: 11, fee: .25, meta: { position_quantity_before: 4, position_quantity_after: 3 } },
    ];
    const latest_snapshot = {
      ts: "2025-01-06T21:00:00Z", equity: 999,
      positions: { NEW: { instrument_id: 77, qty: 6, close: 5.5, market_value: 33 } },
    };
    const [row] = buildSymbolPnlRows({ transactions, latest_snapshot });
    expect(row).toMatchObject({ netQty: 6, realizedPnl: .5, unrealizedPnl: 2.25, totalPnl: 2.75 });
    const [closed, open] = matchBacktestPositionLifecycles(transactions, new Map([[row.key, row]]));
    expect(backtestLifecyclePnl(closed, null)).toMatchObject({ entryCost: 10.25, pnl: .5 });
    expect(open).toMatchObject({ entryQty: 3, qty: 6, entryFee: .75 });
    expect(backtestLifecyclePnl(open, row.lastPrice)).toMatchObject({ entryCost: 30.75, pnl: 2.25 });
    expect(backtestLifecyclePnl(open, null).pnl).toBeNull();
  });

  it("uses actual net proceeds when the minimum fee exceeds the sale value", () => {
    const transactions = [
      { ...buy, qty: .005, fee: .1, meta: { net_cash_flow: -.15 } },
      { ...sell, qty: .005, price: 10, fee: .1, meta: { net_cash_flow: 0 } },
    ];
    expect(buildSymbolPnlRows({ transactions })[0].realizedPnl).toBe(-.15);
    const [match] = matchBacktestPositionLifecycles(transactions);
    expect(backtestLifecyclePnl(match, null).pnl).toBe(-.15);
  });

  it("counts flat closes in the win rate and excludes all open lots from both metrics", () => {
    const closed = (pnl: number) => ({ status: "closed" as const, pnl });
    const open = { status: "open" as const, pnl: 200 };
    expect(summarizeClosedLifecycles([closed(10), closed(-4), closed(0), open])).toEqual({
      closed_batch_count: 3, win_rate: 1 / 3, profit_factor: 2.5, metric_unavailable_reasons: {},
    });
    expect(summarizeClosedLifecycles([open])).toMatchObject({
      win_rate: null, profit_factor: null, metric_unavailable_reasons: { win_rate: "no_closed_trades", profit_factor: "no_closed_trades" },
    });
    expect(summarizeClosedLifecycles([closed(0)])).toMatchObject({
      win_rate: 0, profit_factor: null, metric_unavailable_reasons: { profit_factor: "all_closed_trades_flat" },
    });
    expect(summarizeClosedLifecycles([closed(2)])).toMatchObject({
      win_rate: 1, profit_factor: null, metric_unavailable_reasons: { profit_factor: "no_losing_trades" },
    });
    expect(summarizeClosedLifecycles([closed(-1)])).toMatchObject({ win_rate: 0, profit_factor: 0, metric_unavailable_reasons: {} });
  });
});

describe("backtest signal pagination", () => {
  const signal = (id: number): BacktestSignalOut => ({ id: String(id), signal: "BUY", symbol: "X" });
  it("reads every page and reports progress", async () => {
    const first = Array.from({length: 500}, (_, i) => signal(i));
    const progress = vi.fn();
    const items = await collectBacktestSignals(async cursor => cursor === "tail"
      ? { items: [signal(500)], total: 501 }
      : { items: first, total: 501, next_cursor: "tail" }, progress, () => false);
    expect(items?.at(-1)).toEqual(signal(500));
    expect(progress.mock.calls).toEqual([[500, 501], [501, 501]]);
  });

  it("does not return a truncated or stale ranking", async () => {
    const fetch = async () => ({ items: [signal(1)], total: 2 });
    const progress = vi.fn();
    await expect(collectBacktestSignals(fetch, progress, () => true)).resolves.toBeNull();
    expect(progress).not.toHaveBeenCalled();
    await expect(collectBacktestSignals(fetch, progress, () => false)).rejects.toThrow("Incomplete");
    await expect(collectBacktestSignals(async () => ({ ...await fetch(), next_cursor: "loop" }),
      progress, () => false)).rejects.toThrow("Repeated");
  });
});
