import type { BacktestPageOut, BacktestSignalOut } from "@/types/backtest";

/** Never rank a partial page as the full history. */
export async function collectBacktestSignals(
  fetchPage: (cursor: string | null) => Promise<BacktestPageOut<BacktestSignalOut>>,
  progress: (loaded: number, total: number) => void,
  cancelled: () => boolean,
): Promise<BacktestSignalOut[] | null> {
  const signals = new Map<string, BacktestSignalOut>();
  const cursors = new Set<string>();
  let cursor: string | null = null;
  let total: number | undefined;
  do {
    const page = await fetchPage(cursor);
    if (cancelled()) return null;
    total ??= page.total;
    if (page.total !== total) throw new Error("Signal count changed during pagination");
    for (const item of page.items) signals.set(item.id, item);
    progress(signals.size, total);
    cursor = page.next_cursor ?? null;
    if (cursor) {
      if (cursors.has(cursor)) throw new Error("Repeated signal cursor");
      cursors.add(cursor);
    }
  } while (cursor);
  if (signals.size !== total) throw new Error("Incomplete signal history");
  return Array.from(signals.values());
}
