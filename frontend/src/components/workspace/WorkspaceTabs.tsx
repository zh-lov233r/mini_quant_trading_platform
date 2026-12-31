import {readPreference,writePreference} from './preferences';
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import type { AppProps } from 'next/app';
import { useRouter, type NextRouter } from 'next/router';
import { useI18n } from '@/i18n/provider';
import { useWorkspaceConfirm } from './ConfirmProvider';
import { WorkspaceTabContext } from './WorkspaceTabContext';
import { hrefString, nextAfterClose, restoreTabs, tabRoute, TAB_STORAGE_KEY, type TabRoute } from './workspaceTabState';
import styles from './WorkspaceTabs.module.css';
import ResearchStatusDot from '@/components/research/ResearchStatusDot';
import {navigationStatus, type ResearchNotice} from '@/utils/researchNavigationStatus';
import WorkspacePicker from './WorkspacePicker';

type Page = AppProps['Component'];
interface Tab { id: string; route: TabRoute; title?: string; researchNotice?: ResearchNotice; aliases?: string[]; Component?: Page; props?: AppProps['pageProps']; scroll: number; dirty: boolean }
interface State { tabs: Tab[]; activeId: string }
interface Controls { state: State; activate: (id: string) => void; close: (id: string) => void }
const ControlsContext = createContext<Controls | null>(null);

export default function WorkspaceTabs({ Component, pageProps }: Pick<AppProps, 'Component' | 'pageProps'>) {
  const router = useRouter();
  const [mounted,setMounted] = useState(false);
  useEffect(() => setMounted(true), []);
  const { locale } = useI18n();
  const confirm = useWorkspaceConfirm();
  const initial = tabRoute(router.asPath);
  const [state, setState] = useState<State>(() => ({ tabs: initial ? [{ id: 'initial', route: initial, Component, props: pageProps, scroll: 0, dirty: false }] : [], activeId: initial ? 'initial' : '' }));
  const live = useRef(state), nextRouter = useRef(router), ready = useRef(false);
  nextRouter.current = router;
  const pending = useRef<{ id: string; href: string; close?: string } | null>(null);
  const focusTab = useRef(false);
  const owners = useRef(new Map<string, Set<string>>());
  const commit = useCallback((next: State) => { live.current = next; setState(next); }, []);
  const saveScroll = useCallback(() => {
    const current = live.current;
    commit({ ...current, tabs: current.tabs.map(tab => tab.id === current.activeId ? { ...tab, scroll: window.scrollY } : tab) });
  }, [commit]);

  useEffect(() => {
    if (!router.isReady) return;
    const route = tabRoute(router.asPath);
    if (!route) return;
    let current = live.current;
    if (!ready.current) {
      ready.current = true;
      const restored = restoreTabs(readPreference(TAB_STORAGE_KEY));
      if (restored) current = { tabs: restored.tabs.map(tab => ({ id: tab.id, route: tabRoute(tab.href)!, title: tab.title, aliases: tab.aliases, scroll: 0, dirty: false })), activeId: restored.activeId };
    }
    const intent = pending.current?.href === route.href ? pending.current : null;
    if (intent) pending.current = null;
    const existing = current.tabs.find(tab => tab.id === intent?.id) || current.tabs.find(tab => tab.route.key === route.key || tab.aliases?.some(href => tabRoute(href)?.key === route.key));
    const id = existing?.id || intent?.id || crypto.randomUUID();
    const tab: Tab = { ...existing, id, route, Component, props: pageProps, scroll: existing?.scroll || 0, dirty: existing?.dirty || false };
    const tabs = existing ? current.tabs.map(value => value.id === id ? tab : value) : [...current.tabs, tab];
    commit({ tabs: tabs.filter(value => value.id !== intent?.close && (value.id === id || value.route.key !== route.key)), activeId: id });
  }, [router.asPath, router.isReady, Component, pageProps, commit]);

  useEffect(() => {
    if (ready.current) writePreference(TAB_STORAGE_KEY, JSON.stringify({ tabs: state.tabs.map(tab => ({ id: tab.id, href: tab.route.href, title: tab.title, aliases: tab.aliases })), activeId: state.activeId }));
  }, [state]);
  const activeHref = state.tabs.find(tab => tab.id === state.activeId)?.route.href;
  useEffect(() => {
    const frame = requestAnimationFrame(() => {
      const tab = live.current.tabs.find(tab => tab.id === live.current.activeId);
      window.scrollTo(0, tab?.scroll || 0);
      const hash = tab?.route.href.split('#')[1];
      if (hash) {
        const anchor = decodeURIComponent(hash);
        (document.getElementById(`${tab?.id}-${anchor}`) || document.getElementById(anchor))?.scrollIntoView();
      }
      if (focusTab.current) {
        document.querySelector<HTMLButtonElement>(`[data-workspace-tab]:not([hidden]) [role=tab][aria-selected=true]`)?.focus({ preventScroll: true });
        focusTab.current = false;
      }
      window.dispatchEvent(new Event('workspace-layout-change'));
      window.dispatchEvent(new Event('resize'));
    });
    return () => cancelAnimationFrame(frame);
  }, [state.activeId, activeHref]);
  useEffect(() => {
    const save = () => saveScroll();
    router.events.on('routeChangeStart', save);
    router.events.on('hashChangeStart', save);
    return () => { router.events.off('routeChangeStart', save); router.events.off('hashChangeStart', save); };
  }, [router.events, saveScroll]);

  const navigate = useCallback(async (sourceId: string, href: string, replaceHistory = false, replacePage = false): Promise<boolean> => {
    let target = tabRoute(href);
    const source = live.current.tabs.find(tab => tab.id === sourceId);
    if (!target) return nextRouter.current[replaceHistory ? 'replace' : 'push'](href);
    if (!source) return false;
    const targetKey = target.key;
    const existing = live.current.tabs.find(tab => tab.route.key === targetKey || tab.aliases?.some(href => tabRoute(href)?.key === targetKey));
    // A bare topic link reactivates its open workspace. Explicit view links and
    // actions in the current tab (including closing the split) own their query.
    if (existing && existing.id !== sourceId && target.href === target.key &&
        (target.pathname === '/research/[topicId]' || target.query.draft_id)) {
      target = existing.route;
    } else if (existing && existing.route.key !== target.key) {
      const params = new URLSearchParams(target.href.split('?')[1]);
      const url = new URL(existing.route.href, 'http://workspace.local');
      for (const key of ['tab','experiment','run']) if (params.has(key)) url.searchParams.set(key,params.get(key)!);
      target = tabRoute(url.pathname + url.search + url.hash)!;
    }
    const replace = replacePage || source.route.key === target.key;
    const id = replace ? (replacePage && existing ? existing.id : sourceId) : existing?.id || crypto.randomUUID();
    if (sourceId !== live.current.activeId) {
      // A submitted operation may finish in a hidden tab. Never navigate the active page.
      if (replacePage) {
        owners.current.delete(sourceId);
        if (existing && existing.id !== sourceId) { commit({ ...live.current, tabs: live.current.tabs.filter(tab => tab.id !== sourceId) }); return true; }
        commit({ ...live.current, tabs: live.current.tabs.filter(tab => tab.id === sourceId || tab.route.key !== target.key).map(tab => tab.id === sourceId ? { ...tab, route: target, title: undefined, Component: tab.route.pathname === target.pathname ? tab.Component : undefined, dirty: false } : tab) });
      }
      return true;
    }
    saveScroll();
    if (replacePage) owners.current.delete(sourceId);
    if (replacePage) commit({ ...live.current, tabs: live.current.tabs.map(tab => tab.id === sourceId ? { ...tab, dirty: false, title: undefined } : tab) });
    const intent = { id, href: target.href, close: replacePage && id !== sourceId ? sourceId : undefined };
    pending.current = intent;
    if (nextRouter.current.asPath === target.href) {
      pending.current = null;
      commit({ ...live.current, tabs: replacePage && id !== sourceId ? live.current.tabs.filter(tab => tab.id !== sourceId) : live.current.tabs, activeId: existing?.id || id });
      return true;
    }
    try {
      const completed = await nextRouter.current[replaceHistory ? 'replace' : 'push'](target.href, undefined, { scroll: false });
      if (!completed && pending.current === intent) pending.current = null;
      return completed;
    } catch (error) {
      if (pending.current === intent) pending.current = null;
      if (error && typeof error === 'object' && 'cancelled' in error && error.cancelled) return false;
      throw error;
    }
  }, [commit, saveScroll]);
  const activate = useCallback((id: string) => {
    const target = live.current.tabs.find(tab => tab.id === id);
    if (target && id !== live.current.activeId) { focusTab.current = true; void navigate(live.current.activeId, target.route.href); }
  }, [navigate]);
  const close = useCallback(async (id: string) => {
    const tab = live.current.tabs.find(value => value.id === id);
    if (!tab || (tab.dirty && !await confirm(locale === 'zh-CN' ? '此标签有未保存的内容。仍要关闭吗？' : 'This tab has unsaved changes. Close it?'))) return;
    const current = live.current;
    if (!current.tabs.some(value => value.id === id)) return;
    if (id !== current.activeId) { owners.current.delete(id); commit({ ...current, tabs: current.tabs.filter(value => value.id !== id) }); return; }
    const neighbor = nextAfterClose(current.tabs, id);
    const target = current.tabs.find(value => value.id === neighbor);
    const href = target?.route.href || '/';
    const intent = { id: neighbor || crypto.randomUUID(), href, close: id };
    pending.current = intent;
    focusTab.current = true;
    if (nextRouter.current.asPath === href) {
      const route = tabRoute(href)!;
      const fresh = { id: pending.current.id, route, Component, props: pageProps, scroll: 0, dirty: false };
      pending.current = null;
      commit({ tabs: target ? current.tabs.filter(value => value.id !== id) : [fresh], activeId: target?.id || fresh.id });
      owners.current.delete(id);
      return;
    }
    try {
      if (await nextRouter.current.replace(href, undefined, { scroll: false })) owners.current.delete(id);
      else if (pending.current === intent) pending.current = null;
    } catch (error) {
      if (pending.current === intent) pending.current = null;
      if (error && typeof error === 'object' && 'cancelled' in error && error.cancelled) return;
      throw error;
    }
  }, [Component, pageProps, commit, confirm, locale]);
  const title = useCallback((id: string, value: string) => {
    if (live.current.tabs.find(tab => tab.id === id)?.title === value) return;
    commit({ ...live.current, tabs: live.current.tabs.map(tab => tab.id === id ? { ...tab, title: value } : tab) });
  }, [commit]);
  const researchStatus = useCallback((id: string, value: ResearchNotice | undefined) => {
    if (live.current.tabs.find(tab => tab.id === id)?.researchNotice === value) return;
    commit({ ...live.current, tabs: live.current.tabs.map(tab => tab.id === id ? { ...tab, researchNotice: value } : tab) });
  }, [commit]);
  const alias = useCallback((id: string, href: string) => {
    const tab = live.current.tabs.find(value => value.id === id);
    if (!tab || !tabRoute(href) || tab.aliases?.includes(href)) return;
    commit({ ...live.current, tabs: live.current.tabs.map(value => value.id === id ? { ...value, aliases: [...(value.aliases || []), href] } : value) });
  }, [commit]);
  const dirty = useCallback((id: string, owner: string, value: boolean) => {
    if (!live.current.tabs.some(tab => tab.id === id)) return;
    const set = owners.current.get(id) || new Set<string>();
    if (value) set.add(owner); else set.delete(owner);
    owners.current.set(id, set);
    if (live.current.tabs.find(tab => tab.id === id)?.dirty === !!set.size) return;
    commit({ ...live.current, tabs: live.current.tabs.map(tab => tab.id === id ? { ...tab, dirty: !!set.size } : tab) });
  }, [commit]);
  if (!mounted || !router.isReady) return null;
  return <ControlsContext.Provider value={{ state, activate, close: id => { void close(id); } }}>
    {!initial && <Component {...pageProps} />}
    {state.tabs.map(tab => <TabPage key={tab.id} tab={tab} active={!!initial && tab.id === state.activeId} router={router} navigate={navigate} title={title} alias={alias} dirty={dirty} researchStatus={researchStatus} />)}
  </ControlsContext.Provider>;
}

function TabPage({ tab, active, router, navigate, title, alias, dirty, researchStatus }: {
  tab: Tab; active: boolean; router: NextRouter;
  researchStatus: (id: string, value: ResearchNotice | undefined) => void;
  navigate: (id: string, href: string, replaceHistory?: boolean, replacePage?: boolean) => Promise<boolean>;
  alias: (id: string, href: string) => void;
  title: (id: string, value: string) => void; dirty: (id: string, owner: string, value: boolean) => void;
}) {
  const scoped = useMemo<NextRouter>(() => ({
    ...router, pathname: tab.route.pathname, route: tab.route.pathname, asPath: tab.route.href, query: tab.route.query,
    push: url => navigate(tab.id, hrefString(url)),
    replace: url => navigate(tab.id, hrefString(url), true),
    back: () => { if (active) router.back(); },
    reload: () => { if (active) router.reload(); },
  }), [router, tab.id, tab.route, active, navigate]);
  const setResearchStatus = useCallback((value: ResearchNotice | undefined) => researchStatus(tab.id, value), [tab.id, researchStatus]);
  const setAlias = useCallback((href: string) => alias(tab.id, href), [tab.id, alias]);
  const setTitle = useCallback((value: string) => title(tab.id, value), [tab.id, title]);
  const setDirty = useCallback((owner: string, value: boolean) => dirty(tab.id, owner, value), [tab.id, dirty]);
  const replacePage = useCallback((href: string) => navigate(tab.id, href, false, true), [tab.id, navigate]);
  const context = useMemo(() => ({ id: tab.id, active, route: tab.route, router: scoped, title: setTitle, alias: setAlias, dirty: setDirty, researchStatus: setResearchStatus, replacePage }), [tab.id, active, tab.route, scoped, setTitle, setAlias, setDirty, setResearchStatus, replacePage]);
  const PageComponent = tab.Component;
  return <WorkspaceTabContext.Provider value={context}><div hidden={!active} id={`panel-${tab.id}`} role="tabpanel" aria-labelledby={`tab-${tab.id}`} data-workspace-tab={tab.id} data-workspace-href={tab.route.href} onChangeCapture={event => {
    if (event.target instanceof HTMLElement && event.target.closest('form') && !event.target.closest('[data-workspace-filter], [data-workspace-dirty-managed]')) setDirty('form', true);
  }}>{PageComponent && <PageComponent {...tab.props} />}</div></WorkspaceTabContext.Provider>;
}

export function useResearchDestination() {
  const controls = useContext(ControlsContext);
  const tabs = controls?.state.tabs;
  const selected = tabs?.find(tab=>tab.id===controls?.state.activeId);
  const isResearch = (tab:Tab) => tab.route.pathname==='/research/[topicId]' || !!tab.route.query.draft_id;
  useEffect(()=>{
    if (selected && isResearch(selected)) writePreference('quant.lastResearch',selected.id);
  },[selected]);
  const last = readPreference('quant.lastResearch');
  return (tabs?.find(tab=>tab.id===last && isResearch(tab)) || tabs?.find(isResearch))?.route.href || '/research';
}

export function WorkspaceTabBar() {
  const controls = useContext(ControlsContext);
  const currentTab = useContext(WorkspaceTabContext);
  const { locale } = useI18n();
  const ref = useRef<HTMLDivElement>(null);
  const activeId = controls?.state.activeId;
  const [pickerOpen,setPickerOpen]=useState(false),[search,setSearch]=useState('');
  useEffect(() => {
    const bar = ref.current;
    if (!bar) return;
    const reveal = () => bar.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    reveal();
    const observer = new ResizeObserver(reveal);
    observer.observe(bar);
    return () => observer.disconnect();
  }, [activeId]);
  if (!controls || !currentTab?.active) return null;
  const { state, activate, close } = controls;
  const zh = locale === 'zh-CN';
  return <div className={styles.barLayout}><div className={styles.bar} role="tablist" aria-label={zh ? '工作台标签' : 'Workspace tabs'} ref={ref}>
    {state.tabs.map((tab, index) => <div className={styles.item} key={tab.id} data-active={tab.id === state.activeId}>
      <button type="button" role="tab" id={`tab-${tab.id}`} aria-controls={`panel-${tab.id}`} aria-selected={tab.id === state.activeId} tabIndex={tab.id === state.activeId ? 0 : -1} title={`${tab.title || tab.route.href}${tab.researchNotice ? ` · ${navigationStatus(tab.researchNotice,locale)}` : ''}`} onClick={() => activate(tab.id)} onKeyDown={event => {
        let next: number | undefined;
        if (event.key === 'ArrowRight') next = (index + 1) % state.tabs.length;
        if (event.key === 'ArrowLeft') next = (index + state.tabs.length - 1) % state.tabs.length;
        if (event.key === 'Home') next = 0;
        if (event.key === 'End') next = state.tabs.length - 1;
        if (next !== undefined) { event.preventDefault(); activate(state.tabs[next].id); }
        if (event.key === 'Delete') { event.preventDefault(); close(tab.id); }
      }}><span className={styles.tabTitle}>{tab.dirty && <span aria-label={zh ? '未保存' : 'Unsaved'}>● </span>}{tab.title || tab.route.href}</span><ResearchStatusDot notice={tab.researchNotice}/></button>
      <button type="button" className={styles.close} aria-label={`${zh ? '关闭标签' : 'Close tab'} ${tab.title || tab.route.href}`} onClick={() => close(tab.id)}>×</button>
    </div>)}
  </div><WorkspacePicker label={zh?`已打开页面（${state.tabs.length}）`:`Open pages (${state.tabs.length})`} open={pickerOpen} onOpenChange={setPickerOpen}>
    <input className={styles.pickerSearch} aria-label={zh?'搜索已打开页面':'Search open pages'} placeholder={zh?'搜索已打开页面':'Search open pages'} value={search} onChange={event=>setSearch(event.target.value)}/>
    {state.tabs.filter(tab=>(tab.title||tab.route.href).toLocaleLowerCase().includes(search.toLocaleLowerCase())).map(tab=><button type='button' className={styles.pickerRow} key={tab.id} aria-current={tab.id===state.activeId?'page':undefined} onClick={()=>{activate(tab.id);setPickerOpen(false);}}>{tab.id===state.activeId&&'✓ '}{tab.title||tab.route.href}{tab.dirty&&<span> · {zh?'未保存':'Unsaved'}</span>}</button>)}
    {!state.tabs.some(tab=>(tab.title||tab.route.href).toLocaleLowerCase().includes(search.toLocaleLowerCase()))&&<p>{zh?'没有匹配页面':'No matching pages'}</p>}
  </WorkspacePicker></div>;
}
