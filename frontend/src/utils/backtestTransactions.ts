import type { BacktestPageOut, BacktestTransactionOut } from "@/types/backtest";

export const INITIAL_TRANSACTION_PAGE_SIZE = 100;
export const TRANSACTION_TAIL_PAGE_SIZE = 500;
export const TRANSACTION_TABLE_BATCH_SIZE = 10;
export const LIFECYCLE_ROW_BATCH_SIZE = 12;

export function formatBacktestQuantity(value: number | null | undefined, locale = "en-US"): string {
  if (value == null || !Number.isFinite(value)) return "-";
  return value !== 0 && Math.abs(value) < 1e-4
    ? value.toLocaleString(locale, { notation: "scientific", maximumSignificantDigits: 17 })
    : value.toLocaleString(locale, { maximumFractionDigits: 4 });
}

export function remainingBacktestQuantity(quantity: number, consumed: number): number {
  const remaining = quantity - consumed;
  // Tolerate subtraction roundoff relative to this fill, never an absolute minimum share size.
  return remaining <= Number.EPSILON * Math.max(quantity, consumed) * 8 ? 0 : remaining;
}

export function sortTransactionsChronologically(transactions: BacktestTransactionOut[]): BacktestTransactionOut[] {
  return [...transactions].sort((left, right) => {
    const timeOrder = (Date.parse(left.ts || "") || 0) - (Date.parse(right.ts || "") || 0);
    return timeOrder || left.id.localeCompare(right.id);
  });
}

export interface BacktestLifecycleMatch {
  entry: BacktestTransactionOut;
  exit: BacktestTransactionOut | null;
  qty: number;
  entryFee: number;
  exitFee: number;
}

export function matchBacktestPositionLifecycles(transactions: BacktestTransactionOut[]): BacktestLifecycleMatch[] {
  const lotsBySymbol = new Map<string, { entry: BacktestTransactionOut; qty: number; fee: number }[]>();
  const matches: BacktestLifecycleMatch[] = [];
  for (const transaction of sortTransactionsChronologically(transactions)) {
    const symbol = transaction.symbol.toUpperCase();
    const fee = transaction.fee ?? 0;
    const lots = lotsBySymbol.get(symbol) || [];
    if (transaction.side === "BUY") {
      lots.push({ entry: transaction, qty: transaction.qty, fee });
      lotsBySymbol.set(symbol, lots);
      continue;
    }
    if (transaction.side !== "SELL") continue;
    let remaining = transaction.qty;
    while (remaining > 0 && lots.length > 0) {
      const lot = lots[0];
      const qty = Math.min(remaining, lot.qty);
      const entryFee = lot.fee * (qty / lot.qty);
      matches.push({ entry: lot.entry, exit: transaction, qty, entryFee, exitFee: fee * (qty / transaction.qty) });
      lot.qty = remainingBacktestQuantity(lot.qty, qty);
      lot.fee = Math.max(lot.fee - entryFee, 0);
      remaining = remainingBacktestQuantity(remaining, qty);
      if (lot.qty === 0) lots.shift();
    }
    if (lots.length) lotsBySymbol.set(symbol, lots);
    else lotsBySymbol.delete(symbol);
  }
  lotsBySymbol.forEach(lots => lots.forEach(lot => matches.push({
    entry: lot.entry, exit: null, qty: lot.qty, entryFee: lot.fee, exitFee: 0,
  })));
  return matches;
}

export class BacktestTransactionPageError extends Error {
  readonly resumeCursor: string;
  readonly cause: unknown;

  constructor(resumeCursor: string, cause: unknown) {
    super(cause instanceof Error ? cause.message : "Failed to load a transaction page");
    this.name = "BacktestTransactionPageError";
    this.resumeCursor = resumeCursor;
    this.cause = cause;
  }
}

function compareTransactionsDescending(
  left: BacktestTransactionOut,
  right: BacktestTransactionOut,
): number {
  const tsOrder = (right.ts || "").localeCompare(left.ts || "");
  return tsOrder || right.id.localeCompare(left.id);
}

export function mergeBacktestTransactions(
  existing: BacktestTransactionOut[],
  incoming: BacktestTransactionOut[],
): BacktestTransactionOut[] {
  const byId = new Map<string, BacktestTransactionOut>();
  [...existing, ...incoming].forEach((transaction) => {
    if (!byId.has(transaction.id)) byId.set(transaction.id, transaction);
  });
  return Array.from(byId.values()).sort(compareTransactionsDescending);
}

export function nextVisibleItemCount(current: number, total: number, step: number): number {
  return Math.min(Math.max(0, total), Math.max(0, current) + Math.max(1, step));
}

export async function streamBacktestTransactionPages({
  cursor,
  loadPage,
  onPage,
}: {
  cursor: string;
  loadPage: (cursor: string) => Promise<BacktestPageOut<BacktestTransactionOut>>;
  onPage: (page: BacktestPageOut<BacktestTransactionOut>) => void;
}): Promise<void> {
  let nextCursor: string | null = cursor;
  const requestedCursors = new Set<string>();

  while (nextCursor) {
    const requestedCursor = nextCursor;
    if (requestedCursors.has(requestedCursor)) {
      throw new BacktestTransactionPageError(
        requestedCursor,
        new Error("The transaction API returned a repeated cursor"),
      );
    }
    requestedCursors.add(requestedCursor);

    let page: BacktestPageOut<BacktestTransactionOut>;
    try {
      page = await loadPage(requestedCursor);
    } catch (cause) {
      throw new BacktestTransactionPageError(requestedCursor, cause);
    }

    onPage(page);
    nextCursor = page.next_cursor || null;
  }
}
