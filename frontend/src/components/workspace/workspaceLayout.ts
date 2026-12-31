export const SIDEBAR_STORAGE_KEY = "quant.workspace.sidebar.v1";
export const SIDEBAR_WIDTH_STORAGE_KEY = "quant.workspace.sidebar-width.v1";
export const SIDEBAR_DEFAULT_WIDTH = 188;
export const SIDEBAR_MAX_WIDTH = 360;
export const DEFAULT_VIRTUALIZE_ABOVE = 200;

export type WorkspaceNavKey =
  | "home"
  | "signals"
  | "dashboard"
  | "strategies"
  | "stockBaskets"
  | "backtests"
  | "backtestTasks"
  | "knowledge"
  | "eventRisk"
  | "research"
  | "paperTrading";

export interface WorkspaceNavItem {
  href: string;
  key: WorkspaceNavKey;
  group: "research" | "observe" | "tools";
}

export const WORKSPACE_NAV_ITEMS: WorkspaceNavItem[] = [
  { href: "/", key: "home", group: "research" },
  { href: "/research", key: "research", group: "research" },
  { href: "/backtests", key: "backtests", group: "research" },
  { href: "/knowledge", key: "knowledge", group: "research" },
  { href: "/strategies", key: "strategies", group: "research" },
  { href: "/signals", key: "signals", group: "observe" },
  { href: "/paper-trading", key: "paperTrading", group: "observe" },
  { href: "/stock-baskets", key: "stockBaskets", group: "tools" },
  { href: "/event-risk", key: "eventRisk", group: "tools" },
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

export function clampSidebarWidth(width: number): number {
  return Math.min(SIDEBAR_MAX_WIDTH, Math.max(SIDEBAR_DEFAULT_WIDTH, Math.round(width)));
}

export function parseStoredSidebarWidth(value: string | null): number {
  const width = Number(value);
  return Number.isFinite(width) ? clampSidebarWidth(width) : SIDEBAR_DEFAULT_WIDTH;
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
