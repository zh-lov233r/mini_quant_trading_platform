export const SIDEBAR_STORAGE_KEY = "quant.workspace.sidebar.v1";
export const DEFAULT_VIRTUALIZE_ABOVE = 200;

export type WorkspaceNavKey =
  | "signals"
  | "dashboard"
  | "strategies"
  | "stockBaskets"
  | "backtests"
  | "backtestTasks"
  | "research"
  | "paperTrading";

export interface WorkspaceNavItem {
  href: string;
  key: WorkspaceNavKey;
  group: "research" | "observe" | "tools";
}

export const WORKSPACE_NAV_ITEMS: WorkspaceNavItem[] = [
  { href: "/research", key: "research", group: "research" },
  { href: "/strategies", key: "strategies", group: "research" },
  { href: "/backtests", key: "backtests", group: "research" },
  { href: "/signals", key: "signals", group: "observe" },
  { href: "/paper-trading", key: "paperTrading", group: "observe" },
  { href: "/stock-baskets", key: "stockBaskets", group: "tools" },
  { href: "/backtest-tasks", key: "backtestTasks", group: "tools" },
  { href: "/dashboard", key: "dashboard", group: "tools" },
];

export function isWorkspaceRouteActive(pathname: string, href: string): boolean {
  if (pathname === href) return true;
  if (href === "/strategies" && pathname === "/strategies/new") return true;
  return pathname.startsWith(`${href}/`);
}

export function parseStoredSidebarCollapsed(value: string | null): boolean | null {
  if (value === "collapsed") return true;
  if (value === "expanded") return false;
  return null;
}

export function serializeSidebarCollapsed(collapsed: boolean): string {
  return collapsed ? "collapsed" : "expanded";
}

export function shouldVirtualizeRows(
  rowCount: number,
  virtualizeAbove = DEFAULT_VIRTUALIZE_ABOVE
): boolean {
  return Number.isFinite(rowCount) && rowCount >= Math.max(1, virtualizeAbove);
}

export function resolveStableRowId<T>(
  row: T,
  index: number,
  getRowId?: (row: T, index: number) => string
): string {
  if (getRowId) return getRowId(row, index);
  if (row && typeof row === "object" && "id" in row) {
    const value = (row as { id?: unknown }).id;
    if (typeof value === "string" || typeof value === "number") return String(value);
  }
  return String(index);
}
