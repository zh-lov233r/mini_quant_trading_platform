import { describe, expect, it, vi } from "vitest";

import type { BacktestTransactionOut } from "@/types/backtest";
import {
  BacktestTransactionPageError,
  formatBacktestQuantity,
  matchBacktestPositionLifecycles,
  mergeBacktestTransactions,
  nextVisibleItemCount,
  streamBacktestTransactionPages,
} from "./backtestTransactions";

function transaction(id: string, ts: string): BacktestTransactionOut {
  return { id, ts, symbol: "AAA", side: "BUY", qty: 1, price: 10 };
}

it("allocates a signed exit across the original batches", () => {
  const matches = matchBacktestPositionLifecycles([
    { ...transaction("a", "2025-01-02T14:30:00Z"), meta: { position_quantity_before: 0, position_quantity_after: 1 } },
    { ...transaction("b", "2025-01-03T14:30:00Z"), qty: 2, meta: { position_quantity_before: 1, position_quantity_after: 3 } },
    { ...transaction("c", "2025-01-06T14:30:00Z"), side: "SELL", qty: 3, price: 1/12, fee: 1,
      meta: { position_quantity_before: 3, position_quantity_after: 0, net_cash_flow: -0.75 } },
  ]);
  expect(matches.map((m) => m.exitProceeds)).toEqual([-0.25, -0.5]);
});

describe("backtest transaction pagination", () => {
  it("streams every cursor page in order", async () => {
    const pages = {
      first: { items: [transaction("t2", "2025-01-02T14:30:00Z")], total: 3, next_cursor: "second" },
      second: { items: [transaction("t1", "2025-01-01T14:30:00Z")], total: 3, next_cursor: null },
    };
    const loadPage = vi.fn(async (cursor: string) => pages[cursor as keyof typeof pages]);
    const received: string[] = [];

    await streamBacktestTransactionPages({
      cursor: "first",
      loadPage,
      onPage: (page) => received.push(...page.items.map((item) => item.id)),
    });

    expect(loadPage.mock.calls.map(([cursor]) => cursor)).toEqual(["first", "second"]);
    expect(received).toEqual(["t2", "t1"]);
  });

  it("preserves the failed cursor for a retry", async () => {
    const failure = new Error("network unavailable");

    await expect(streamBacktestTransactionPages({
      cursor: "resume-here",
      loadPage: async () => { throw failure; },
      onPage: () => undefined,
    })).rejects.toMatchObject({
      name: "BacktestTransactionPageError",
      resumeCursor: "resume-here",
      cause: failure,
    });
  });

  it("stops a repeated cursor instead of looping forever", async () => {
    const loadPage = vi.fn(async () => ({
      items: [transaction("t1", "2025-01-01T14:30:00Z")],
      total: 2,
      next_cursor: "same",
    }));

    await expect(streamBacktestTransactionPages({
      cursor: "same",
      loadPage,
      onPage: () => undefined,
    })).rejects.toBeInstanceOf(BacktestTransactionPageError);
    expect(loadPage).toHaveBeenCalledTimes(1);
  });

  it("deduplicates and restores deterministic descending order", () => {
    const merged = mergeBacktestTransactions(
      [transaction("b", "2025-01-02T14:30:00Z"), transaction("a", "2025-01-01T14:30:00Z")],
      [transaction("b", "2025-01-02T14:30:00Z"), transaction("c", "2025-01-02T09:31:00-05:00")],
    );
    expect(merged.map((item) => item.id)).toEqual(["c", "b", "a"]);
  });

  it("advances visible windows without exceeding the total", () => {
    expect(nextVisibleItemCount(10, 25, 10)).toBe(20);
    expect(nextVisibleItemCount(20, 25, 10)).toBe(25);
  });
});

describe("continuous fractional lifecycle matching", () => {
  function fill(id: string, side: "BUY" | "SELL", qty: number, day: number, fee = 0): BacktestTransactionOut {
    return { id, ts: `2025-01-${String(day).padStart(2, "0")}T14:30:00Z`, symbol: "MSI", side, qty, price: side === "BUY" ? 100 : 110, fee };
  }

  it("closes the real MSI tiny buy/sell instead of leaving a phantom open lot", () => {
    const qty = 2.835704595607984e-15;
    const rows = matchBacktestPositionLifecycles([fill("sell", "SELL", qty, 2), fill("buy", "BUY", qty, 1)]);
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({ qty, entry: { id: "buy" }, exit: { id: "sell" } });
  });

  it("keeps FIFO quantities and proportional fees for normal partial fills", () => {
    const transactions = [fill("buy1", "BUY", 10, 1, 1), fill("buy2", "BUY", 5, 2, 0.5), fill("sell", "SELL", 12, 3, 1.2)];
    const original = structuredClone(transactions);
    const rows = matchBacktestPositionLifecycles(transactions);
    expect(rows.map(row => [row.entry.id, row.exit?.id || null, row.qty])).toEqual([
      ["buy1", "sell", 10], ["buy2", "sell", 2], ["buy2", null, 3],
    ]);
    expect(rows.map(row => row.entryFee)).toEqual([1, 0.2, 0.3]);
    expect(rows[0].exitFee).toBeCloseTo(1, 14);
    expect(rows[1].exitFee).toBeCloseTo(0.2, 14);
    expect(transactions).toEqual(original);
  });

  it("does not create open lots from ordinary floating subtraction tails", () => {
    for (const transactions of [
      [fill("buy", "BUY", 0.3, 1), fill("sell1", "SELL", 0.1, 2), fill("sell2", "SELL", 0.2, 3)],
      [fill("buy1", "BUY", 0.1, 1), fill("buy2", "BUY", 0.2, 2), fill("sell", "SELL", 0.3, 3)],
    ]) {
      const rows = matchBacktestPositionLifecycles(transactions);
      expect(rows).toHaveLength(2);
      expect(rows.every(row => row.exit !== null)).toBe(true);
      expect(rows.reduce((total, row) => total + row.qty, 0)).toBeCloseTo(0.3, 15);
    }
  });

  it("preserves an independent tiny lot beside a rounded normal fill", () => {
    const qty = 2.835704595607984e-15;
    const transactions = [fill("buy1", "BUY", 0.1, 1), fill("buy2", "BUY", 0.2, 2), fill("tiny", "BUY", qty, 3), fill("normal-sell", "SELL", 0.3, 4)];
    const open = matchBacktestPositionLifecycles(transactions).filter(row => row.exit === null);
    expect(open).toHaveLength(1);
    expect(open[0]).toMatchObject({ qty, entry: { id: "tiny" } });
    const closed = matchBacktestPositionLifecycles([...transactions, fill("tiny-sell", "SELL", qty, 5)]);
    expect(closed).toHaveLength(3);
    expect(closed.every(row => row.exit !== null)).toBe(true);
    expect(closed[2]).toMatchObject({ qty, entry: { id: "tiny" }, exit: { id: "tiny-sell" } });
  });

  it("honors an explicit full liquidation even if the summed shares round away a tiny lot", () => {
    const exit = { ...fill("close", "SELL", 1, 3), meta: { position_quantity_before: 1, position_quantity_after: 0 } };
    const rows = matchBacktestPositionLifecycles([fill("first", "BUY", 1, 1), fill("tiny", "BUY", 1e-20, 2), exit]);
    expect(rows.map(m => [m.qty, m.exit?.id])).toEqual([[1, "close"], [1e-20, "close"]]);
  });

  it("retains a genuine small partial position without an absolute share cutoff", () => {
    const rows = matchBacktestPositionLifecycles([fill("buy", "BUY", 1e-12, 1), fill("sell", "SELL", 4e-13, 2)]);
    expect(rows).toHaveLength(2);
    expect(rows[0].qty).toBe(4e-13);
    expect(rows[1].exit).toBeNull();
    expect(rows[1].qty).toBeCloseTo(6e-13, 27);
  });

  it("displays nonzero tiny quantities with round-trip significant digits in both locales", () => {
    const qty = 2.835704595607984e-15;
    for (const locale of ["zh-CN", "en-US"]) {
      const text = formatBacktestQuantity(qty, locale);
      expect(text).toMatch(/E-15$/);
      expect(Number(text)).toBe(qty);
      expect(formatBacktestQuantity(1000.125, locale)).toBe("1,000.125");
      expect(formatBacktestQuantity(0, locale)).toBe("0");
      expect(formatBacktestQuantity(null, locale)).toBe("-");
    }
  });
});
