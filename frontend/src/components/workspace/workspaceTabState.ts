import type { ParsedUrlQuery } from 'querystring';
import type { UrlObject } from 'url';

export const TAB_STORAGE_KEY = 'quant.workspace.tabs.v1';
export interface TabRoute { href: string; pathname: string; query: ParsedUrlQuery; key: string }
export interface SavedTab { id: string; href: string; title?: string; aliases?: string[] }
export interface SavedTabs { tabs: SavedTab[]; activeId: string }
const staticRoutes = new Set(['/','/event-risk','/knowledge', '/research', '/research/new', '/research/explorations', '/research/portfolios', '/dashboard', '/strategies', '/strategies/new', '/backtests', '/backtest-tasks', '/stock-baskets', '/paper-trading', '/signals']);
const dynamicRoutes = [
  ['/strategies/[strategyId]/edit', /^\/strategies\/([^/]+)\/edit$/, 'strategyId'],
  ['/strategies/[strategyId]', /^\/strategies\/([^/]+)$/, 'strategyId'],
  ['/backtests/[runId]', /^\/backtests\/([^/]+)$/, 'runId'],
  ['/paper-trading/portfolios/[portfolioId]', /^\/paper-trading\/portfolios\/([^/]+)$/, 'portfolioId'],
  ['/signals/reports/[reportId]', /^\/signals\/reports\/([^/]+)$/, 'reportId'],
  ['/research/projects/[projectId]', /^\/research\/projects\/([^/]+)$/, 'projectId'],
  ['/research/experiments/[experimentId]', /^\/research\/experiments\/([^/]+)$/, 'experimentId'],
  ['/research/[topicId]', /^\/research\/([^/]+)$/, 'topicId'],
] as const;
export function hrefString(value: string | UrlObject): string {
  if (typeof value === 'string') return value;
  const search = new URLSearchParams(typeof value.query === 'string' ? value.query : undefined);
  if (value.query && typeof value.query !== 'string') for (const [key, item] of Object.entries(value.query)) {
    for (const part of Array.isArray(item) ? item : [item]) if (part != null) search.append(key, String(part));
  }
  const path = (value.pathname || '').replace(/\[([^\]]+)\]/g, (_, key: string) => { const id = search.get(key); search.delete(key); return encodeURIComponent(id || ''); });
  return path + (search.size ? `?${search}` : '') + (value.hash ? (value.hash.startsWith('#') ? value.hash : `#${value.hash}`) : '');
}
export function tabRoute(href: string): TabRoute | null {
  if (href.includes('[') || href.includes(']')) return null;
  if (!href.startsWith('/') || href.startsWith('//') || href.includes('\\')) return null;
  const url = new URL(href, 'http://workspace.local');
  if (url.origin !== 'http://workspace.local') return null;
  try { decodeURIComponent(url.hash); } catch { return null; }
  if (url.pathname === '/strategy-allocations') { url.pathname = '/paper-trading'; url.hash = 'allocations'; }
  const path = url.pathname.replace(/\/$/, '') || '/';
  const query: ParsedUrlQuery = {};
  for (const key of new Set(url.searchParams.keys())) { const values = url.searchParams.getAll(key); query[key] = values.length > 1 ? values : values[0]; }
  let pathname = path;
  if (!staticRoutes.has(path)) {
    const match = dynamicRoutes.find(([, pattern]) => pattern.test(path));
    if (!match) return null;
    pathname = match[0];
    try { query[match[2]] = decodeURIComponent(path.match(match[1])![1]); } catch { return null; }
  }
  // View parameters stay inside a tab; new-form seeds and draft/account identities do not.
  let key = path;
  if (path.endsWith('/new') || path === '/research') {
    const seed = new URLSearchParams(url.searchParams); seed.delete('tab'); seed.sort();
    key = `${path === '/research' ? '/research/new' : path}${seed.size ? `?${seed}` : ''}`;
  } else if (pathname === '/research/projects/[projectId]' && query.draft_id) key += `?draft_id=${encodeURIComponent(String(query.draft_id))}`;
  else if (pathname === '/strategies/[strategyId]/edit' && query.branch) key += `?branch=${encodeURIComponent(String(query.branch))}`;
  else if (pathname === '/paper-trading/portfolios/[portfolioId]' && query.accountId) key += `?accountId=${encodeURIComponent(String(query.accountId))}`;
  return { href: path + url.search + url.hash, pathname, query, key };
}
export function restoreTabs(raw: string | null): SavedTabs | null {
  if (!raw) return null;
  let value: unknown;
  try { value = JSON.parse(raw); } catch { return null; }
  if (!value || typeof value !== 'object' || !('tabs' in value) || !Array.isArray(value.tabs) || !('activeId' in value) || typeof value.activeId !== 'string') return null;
  const ids = new Set<string>(), keys = new Set<string>();
  const tabs: SavedTab[] = [];
  for (const entry of value.tabs) {
    if (!entry || typeof entry.id !== 'string' || !/^[a-zA-Z0-9-]+$/.test(entry.id) || typeof entry.href !== 'string') continue;
    const route = tabRoute(entry.href);
    if (!route || ids.has(entry.id) || keys.has(route.key)) continue;
    ids.add(entry.id); keys.add(route.key);
    const tab: SavedTab = { id: entry.id, href: route.href };
    if (typeof entry.title === 'string') tab.title = entry.title.slice(0, 240);
    if (Array.isArray(entry.aliases)) tab.aliases = entry.aliases.filter((value: unknown): value is string => typeof value === 'string' && !!tabRoute(value));
    tabs.push(tab);
  }
  return tabs.length ? { tabs, activeId: ids.has(value.activeId) ? value.activeId : tabs[0].id } : null;
}
export function nextAfterClose<T extends { id: string }>(tabs: T[], id: string): string | undefined {
  const index = tabs.findIndex(tab => tab.id === id);
  return tabs[index + 1]?.id || tabs[index - 1]?.id;
}
