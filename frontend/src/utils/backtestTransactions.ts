import type { BacktestPageOut, BacktestTransactionOut } from "@/types/backtest";

export const INITIAL_TRANSACTION_PAGE_SIZE = 100;
export const TRANSACTION_TAIL_PAGE_SIZE = 500;
export const LIFECYCLE_ROW_BATCH_SIZE = 12;

type Security = Pick<BacktestTransactionOut, "instrument_id" | "symbol">;

export function securityKey(security: Security): string {
  return security.instrument_id != null ? "id:" + security.instrument_id : "ticker:" + security.symbol.toUpperCase();
}

export function signalKey(security: Security, ts: unknown): string | null {
  const instant = typeof ts === "string" ? Date.parse(ts) : NaN;
  return Number.isFinite(instant) ? securityKey(security) + "|" + instant : null;
}

export function formatBacktestQuantity(value: number | null | undefined, locale = "en-US"): string {
  if (value == null || !Number.isFinite(value)) return "-";
  return value !== 0 && Math.abs(value) < 1e-4
    ? value.toLocaleString(locale, { notation: "scientific", maximumSignificantDigits: 17 })
    : value.toLocaleString(locale, { maximumFractionDigits: 4 });
}

export function formatLifecycleQuantity({ entryQty, qty }: Pick<BacktestLifecycleMatch, "entryQty" | "qty">, locale: string): string {
  const current = formatBacktestQuantity(qty, locale);
  if (qty === entryQty) return current;
  const original = formatBacktestQuantity(entryQty, locale);
  return original === current ? current : original + " → " + current;
}

export function remainingBacktestQuantity(quantity: number, consumed: number): number {
  const remaining = quantity - consumed;
  // Tolerate subtraction roundoff relative to this fill, never an absolute minimum share size.
  return remaining <= Number.EPSILON * Math.max(quantity, consumed) * 8 ? 0 : remaining;
}

function compareTransactions(left: BacktestTransactionOut, right: BacktestTransactionOut): number {
  const timeOrder = (Date.parse(left.ts || "") || 0) - (Date.parse(right.ts || "") || 0);
  return timeOrder || left.id.localeCompare(right.id);
}

function shareFactor(after: unknown, before: unknown): number {
  return typeof after === "number" && Number.isFinite(after) && after > 0 &&
    typeof before === "number" && Number.isFinite(before) && before > 0 ? before / after : 1;
}

/** Adjust existing shares, never costs, when a corporate action occurs between fills. */
export function* chronologicalBacktestFills(transactions: BacktestTransactionOut[]) {
  const lastQuantities = new Map<string, unknown>();
  for (const transaction of [...transactions].sort(compareTransactions)) {
    const key = securityKey(transaction);
    const factor = shareFactor(lastQuantities.get(key), transaction.meta?.position_quantity_before);
    const fullExit = transaction.side === "SELL" && transaction.meta?.position_quantity_after === 0
      && transaction.meta.position_quantity_before === transaction.qty;
    lastQuantities.set(key, transaction.meta?.position_quantity_after);
    yield { key, transaction, factor, fullExit };
  }
}

export interface BacktestLifecycleMatch {
  entry: BacktestTransactionOut;
  exit: BacktestTransactionOut | null;
  entryQty: number;
  qty: number;
  entryFee: number;
  exitFee: number;
  exitProceeds?: number;
}

/** Undo staged buys in reverse order, just as the native summary does. */
function allocateFullExit(matches: BacktestLifecycleMatch[], start: number, flow: unknown) {
  const first = matches[start];
  if (typeof flow !== "number" || !Number.isFinite(flow) ||
      first?.entry.meta?.position_quantity_before !== 0 || first.entryQty !== first.entry.qty) return;
  const fractions: { ratio: number; priorIsSmaller: boolean }[] = [];
  for (let i = start; i < matches.length; i++) {
    const match = matches[i];
    const before = match.entry.meta?.position_quantity_before;
    const post = match.entry.meta?.position_quantity_after;
    if (typeof before !== "number" || !Number.isFinite(before) || before < 0 ||
        typeof post !== "number" || !Number.isFinite(post) || post < Math.max(before, match.entryQty)) return;
    fractions.push({ ratio: Math.min(before, match.entryQty) / post, priorIsSmaller: before < match.entryQty });
  }
  let remaining = flow;
  for (let i = fractions.length - 1; i >= 0; i--) {
    // Subtract only the smaller allocation: a tiny opening lot can disappear in the total.
    const { ratio, priorIsSmaller } = fractions[i];
    const smaller = remaining * ratio;
    matches[start + i].exitProceeds = priorIsSmaller ? remaining - smaller : smaller;
    remaining = priorIsSmaller ? smaller : remaining - smaller;
  }
}

export function matchBacktestPositionLifecycles(
  transactions: BacktestTransactionOut[],
  summaries?: ReadonlyMap<string, { netQty: number }>,
): BacktestLifecycleMatch[] {
  const lotsBySecurity = new Map<string, { entry: BacktestTransactionOut; entryQty: number; qty: number; fee: number }[]>();
  const matches: BacktestLifecycleMatch[] = [];
  for (const { key, transaction, factor, fullExit } of chronologicalBacktestFills(transactions)) {
    const fee = transaction.fee ?? 0;
    const lots = lotsBySecurity.get(key) || [];
    if (factor !== 1) {
      for (const lot of lots) lot.qty *= factor;
    }
    if (transaction.side === "BUY") {
      lots.push({ entry: transaction, entryQty: transaction.qty, qty: transaction.qty, fee });
      lotsBySecurity.set(key, lots);
      continue;
    }
    if (transaction.side !== "SELL") continue;
    const start = matches.length;
    let remaining = transaction.qty;
    while ((fullExit || remaining > 0) && lots.length > 0) {
      const lot = lots[0];
      const qty = fullExit ? lot.qty : Math.min(remaining, lot.qty);
      const entryQty = lot.qty === lot.entryQty ? qty : lot.entryQty * (qty / lot.qty);
      const entryFee = lot.fee * (qty / lot.qty);
      matches.push({ entry: lot.entry, exit: transaction, entryQty, qty, entryFee, exitFee: fee * (qty / transaction.qty) });
      lot.qty = remainingBacktestQuantity(lot.qty, qty);
      lot.entryQty = remainingBacktestQuantity(lot.entryQty, entryQty);
      lot.fee = Math.max(lot.fee - entryFee, 0);
      remaining = remainingBacktestQuantity(remaining, qty);
      if (lot.qty === 0) lots.shift();
    }
    if (fullExit) allocateFullExit(matches, start, transaction.meta?.net_cash_flow);
    if (!lots.length) lotsBySecurity.delete(key);
  }
  for (const [key, lots] of lotsBySecurity) {
    const factor = shareFactor(lots.reduce((sum, lot) => sum + lot.qty, 0), summaries?.get(key)?.netQty);
    for (const lot of lots) {
      matches.push({ entry: lot.entry, exit: null, entryQty: lot.entryQty, qty: lot.qty * factor, entryFee: lot.fee, exitFee: 0 });
    }
  }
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

export function mergeBacktestTransactions(
  existing: BacktestTransactionOut[],
  incoming: BacktestTransactionOut[],
): BacktestTransactionOut[] {
  const byId = new Map<string, BacktestTransactionOut>();
  [...existing, ...incoming].forEach((transaction) => {
    if (!byId.has(transaction.id)) byId.set(transaction.id, transaction);
  });
  return Array.from(byId.values()).sort((a, b) => compareTransactions(b, a));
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
